"""Template packs and bot import/export (design §5 module 2, §15 phase 5).

A template and an exported bot share one JSON format ("spec"):
  {key, name, description, bot: {name, slug, config}, entities: [...], actions: [...],
   records: {entity_key: [rows]}, knowledge: [{kind: qa|url, ...}]}
Entities refer to each other by key (`ref_entity`), actions by `entity` key. No domain code
anywhere: every domain pack exists only as JSON in app/templates/.
"""

import json
from functools import lru_cache
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError, not_found
from app.models import Action, Bot, Entity, EntityField, KnowledgeSource, Record
from app.schemas.actions import ActionCreate
from app.schemas.entities import EntityCreate, FieldCreate
from app.services import actions, audit, bots, entities, knowledge, records
from app.services.fields import display_key, load_entities

DIR = Path(__file__).resolve().parent.parent / "templates"
EXPORT_FORMAT = "supportbot.bot/v1"
FIELD_KEYS = ("key", "label", "type", "required", "ask_prompt", "validation", "options", "default_value", "pii", "visible_to_bot")
MAX_EXPORT_ROWS = 1000


@lru_cache
def load_template(key: str) -> dict:
    path = DIR / f"{key}.json"
    if not key.replace("_", "").isalnum() or not path.is_file():
        raise not_found("template")
    return json.loads(path.read_text("utf-8"))


def list_templates() -> list[dict]:
    out = []
    for p in sorted(DIR.glob("*.json")):
        t = load_template(p.stem)
        out.append({"key": t["key"], "name": t["name"], "description": t.get("description", ""),
                    "entities": [e["key"] for e in t["entities"]], "actions": [a["name"] for a in t["actions"]]})
    return out


def _fields(raw: list[dict], ids: dict[str, UUID]) -> list[dict]:
    out = []
    for f in raw:
        f = dict(f)
        ref = f.pop("ref_entity", None)
        if ref:
            if ref not in ids:
                raise AppError(422, "validation_error", f"field {f.get('key')} refers to unknown entity {ref!r}")
            f["ref_entity_id"] = ids[ref]
        m = FieldCreate.model_validate(f).model_dump(mode="python")
        m["validation"] = {k: v for k, v in m["validation"].items() if v not in (None, False)}
        out.append(m)
    return out


async def create_from_spec(s: AsyncSession, spec: dict, *, org_id: UUID, name: str | None, slug: str | None, config: dict | None,
                           sample_data: bool, actor: UUID, ip: str | None, source: str) -> tuple[Bot, list[str]]:
    """Create a bot with its entities, actions, sample records and Q&A/URL knowledge.
    Returns (bot, notes about anything skipped)."""
    notes: list[str] = []
    cfg = bots.deep_merge(spec["bot"]["config"], config or {})
    bot = await bots.create_bot(s, org_id=org_id, name=name or spec["bot"]["name"], slug=slug or spec["bot"]["slug"], config=cfg,
                                actor=actor, ip=ip)
    try:
        ids: dict[str, UUID] = {}
        # Pass 1: entities without reference fields (refs may point forward); pass 2: the rest.
        for e in spec["entities"]:
            plain = [f for f in e["fields"] if f.get("type") != "reference"]
            body = EntityCreate.model_validate({**e, "fields": []}).model_dump(mode="python", exclude={"fields"})
            body["display_field"] = None
            body["fields"] = _fields(plain, ids)
            row = await entities.create_entity(s, bot, body, actor=actor, ip=ip)
            ids[e["key"]] = row.id
        for e in spec["entities"]:
            row = await s.get(Entity, ids[e["key"]])
            for f in e["fields"]:
                if f.get("type") == "reference":
                    await entities.add_field(s, row, _fields([f], ids)[0], actor=actor, ip=ip)
            if e.get("display_field"):
                row.display_field = e["display_field"]
        await s.flush()
        for e in spec["entities"]:  # keep the spec's field order (reference fields were appended in pass 2)
            order = {f["key"]: i for i, f in enumerate(e["fields"])}
            for fr in (await s.scalars(select(EntityField).where(EntityField.entity_id == ids[e["key"]]))).all():
                fr.ord = order.get(fr.key, fr.ord)
        await s.flush()
        for a in spec["actions"]:
            if a.get("type") == "external_query":
                notes.append(f"action {a['name']} skipped: it needs a data source; add one and recreate the action")
                continue
            if a.get("entity") not in ids:
                raise AppError(422, "validation_error", f"action {a.get('name')} refers to unknown entity {a.get('entity')!r}")
            body = ActionCreate.model_validate({**{k: v for k, v in a.items() if k not in ("entity", "data_source")}, "entity_id": ids[a["entity"]]})
            data = body.model_dump(mode="python")
            data["config"] = body.config.model_dump(mode="json", exclude_none=True)
            await actions.create_action(s, bot, data, actor=actor, ip=ip)
        if sample_data:
            ents = {e["key"]: e for e in await load_entities(s, bot.id)}
            by_id = {e["id"]: e for e in ents.values()}
            tz = cfg.get("timezone") or "Asia/Kolkata"
            for ekey, rows in (spec.get("records") or {}).items():
                if not rows or ekey not in ids:
                    continue
                row = await s.get(Entity, ids[ekey])
                cols = {k for r in rows for k in r}
                res = await records.import_rows(s, row, ents[ekey], [dict(r) for r in rows], {k: k for k in cols},
                                                tz=tz, dry_run=False, actor=actor, ip=ip, entities_by_id=by_id)
                if res["errors"]:
                    raise AppError(422, "validation_error", f"{source}: sample {ekey} rows failed", {"rows": str(res["errors"][:3])})
        for k in spec.get("knowledge") or []:
            if k.get("kind") == "qa" and k.get("question") and k.get("answer"):
                await knowledge.create_source(s, org_id=org_id, bot_id=bot.id, kind="qa", title=k.get("title"), upload=None, url=None,
                                              question=k["question"], answer=k["answer"], actor=actor, ip=ip)
            elif k.get("kind") == "url" and k.get("url"):
                try:
                    await knowledge.create_source(s, org_id=org_id, bot_id=bot.id, kind="url", title=k.get("title"), upload=None,
                                                  url=k["url"], question=None, answer=None, actor=actor, ip=ip)
                except AppError as e:
                    notes.append(f"URL {k['url']} skipped: {e.message}")
    except ValidationError as e:
        raise AppError(422, "validation_error", f"{source} is invalid: {e.errors()[:2]}") from e
    except KeyError as e:
        raise AppError(422, "validation_error", f"{source} is missing {e}") from e
    return bot, notes


async def create_from_template(s: AsyncSession, *, org_id: UUID, key: str, name: str | None, slug: str | None,
                               config: dict | None, sample_data: bool, actor: UUID, ip: str | None) -> Bot:
    bot, _ = await create_from_spec(s, load_template(key), org_id=org_id, name=name, slug=slug, config=config, sample_data=sample_data,
                                    actor=actor, ip=ip, source=f"template {key}")
    await audit.log(s, action="bot.from_template", org_id=org_id, user_id=actor, target_type="bot", target_id=bot.id, diff={"template": key}, ip=ip)
    return bot


async def import_bot(s: AsyncSession, spec: dict, *, org_id: UUID, name: str | None, slug: str | None, sample_data: bool,
                     actor: UUID, ip: str | None) -> tuple[Bot, list[str]]:
    if not isinstance(spec, dict) or not isinstance(spec.get("bot"), dict) or not isinstance(spec.get("entities"), list) \
            or not isinstance(spec.get("actions"), list):
        raise AppError(422, "validation_error", "not a SupportBot export: bot, entities and actions are required")
    bot, notes = await create_from_spec(s, spec, org_id=org_id, name=name, slug=slug, config=None, sample_data=sample_data,
                                        actor=actor, ip=ip, source="import")
    await audit.log(s, action="bot.import", org_id=org_id, user_id=actor, target_type="bot", target_id=bot.id,
                    diff={"from": spec.get("key") or spec.get("bot", {}).get("slug"), "notes": notes}, ip=ip)
    return bot, notes


# ---------- export ----------

async def export_bot(s: AsyncSession, bot: Bot, *, include_records: bool) -> dict:
    """The bot's DRAFT config as a spec. Secret names are removed (secrets belong to the org).
    With include_records, rows of entities WITHOUT a token field (catalogues such as departments)
    are included, PII fields left out, references written as display values."""
    cfg = json.loads(json.dumps(bot.draft_config))
    for part in ("llm", "embedding", "voice"):
        (cfg.get(part) or {}).pop("api_key_secret", None)
    ents = await load_entities(s, bot.id)
    by_id = {e["id"]: e for e in ents}
    spec_entities = []
    for e in ents:
        fields = []
        for f in e["fields"]:
            out = {k: f[k] for k in FIELD_KEYS if f.get(k) not in (None, {}, [])}
            if f["type"] == "reference":
                out["ref_entity"] = f["ref_entity_key"]
            fields.append(out)
        spec_entities.append({k: e[k] for k in ("key", "label", "description", "display_field", "bot_can_read", "bot_can_create",
                                                 "bot_can_update_own") if e.get(k) is not None} | {"fields": fields})
    spec_actions = []
    for a in (await s.scalars(select(Action).where(Action.bot_id == bot.id).order_by(Action.name))).all():
        item = {"name": a.name, "type": a.type, "description": a.description, "config": a.config or {},
                "requires_confirmation": a.requires_confirmation, "enabled": a.enabled}
        if a.entity_id:
            item["entity"] = by_id[str(a.entity_id)]["key"]
        spec_actions.append(item)
    spec_records: dict[str, list[dict]] = {}
    if include_records:
        labels: dict[str, str] = {}  # record id -> display value, for references
        for e in ents:
            dk = display_key(e)
            for r in (await s.scalars(select(Record).where(Record.entity_id == UUID(e["id"])).limit(5000))).all():
                labels[str(r.id)] = str(r.data.get(dk)) if dk else str(r.id)
        for e in ents:
            if any(f["type"] == "token" for f in e["fields"]):
                continue
            keep = {f["key"]: f for f in e["fields"] if not f["pii"] and f["type"] != "file"}
            rows = (await s.scalars(select(Record).where(Record.entity_id == UUID(e["id"])).order_by(Record.created_at, Record.id).limit(MAX_EXPORT_ROWS))).all()
            out_rows = []
            for r in rows:
                row = {}
                for k, f in keep.items():
                    v = r.data.get(k)
                    if v is None:
                        continue
                    row[k] = labels.get(str(v), v) if f["type"] == "reference" else v
                out_rows.append(row)
            if out_rows:
                spec_records[e["key"]] = out_rows
    spec_knowledge = []
    for k in (await s.scalars(select(KnowledgeSource).where(KnowledgeSource.bot_id == bot.id, KnowledgeSource.kind.in_(("qa", "url")))
                              .order_by(KnowledgeSource.created_at))).all():
        if k.kind == "qa":
            spec_knowledge.append({"kind": "qa", "title": k.title, "question": k.config.get("question"), "answer": k.config.get("answer")})
        else:
            spec_knowledge.append({"kind": "url", "title": k.title, "url": k.url})
    return {"format": EXPORT_FORMAT, "key": bot.slug, "name": bot.name, "description": f"Exported from {bot.name}",
            "bot": {"name": bot.name, "slug": bot.slug, "config": cfg}, "entities": spec_entities, "actions": spec_actions,
            "records": spec_records, "knowledge": spec_knowledge}
