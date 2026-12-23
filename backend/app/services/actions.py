"""Actions CRUD + semantic config checks (design §4 'Action anatomy', §9)."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError, conflict, not_found
from app.models import Action, Bot, Entity
from app.services import audit
from app.services.fields import load_entities

RESERVED = {"search_knowledge", "handoff_to_human"}
READ_TYPES = {"lookup_record", "check_availability", "external_query"}


def action_dict(a: Action) -> dict:
    return {"id": str(a.id), "name": a.name, "type": a.type, "description": a.description,
            "entity_id": str(a.entity_id) if a.entity_id else None, "config": a.config or {},
            "data_source_id": str(a.data_source_id) if a.data_source_id else None,
            "requires_confirmation": a.requires_confirmation, "enabled": a.enabled}


async def get_action(s: AsyncSession, org_id: UUID, action_id: UUID) -> Action:
    a = await s.scalar(select(Action).where(Action.id == action_id, Action.org_id == org_id))
    if a is None:
        raise not_found("action")
    return a


def check_config(typ: str, cfg: dict, entity: dict, entities: list[dict]) -> None:
    """Every field a step names must exist on the entity; type-specific requirements."""
    fields = {f["key"]: f for f in entity["fields"]}
    by_key = {e["key"]: e for e in entities}
    errs: dict[str, str] = {}

    def need(path: str, key: str | None, types: tuple[str, ...] | None = None):
        if key and key not in fields:
            errs[path] = f"{entity['key']} has no field {key!r}"
        elif key and types and fields[key]["type"] not in types:
            errs[path] = f"{key} must be a {' or '.join(types)} field"

    for i, k in enumerate(cfg.get("input_fields") or []):
        need(f"config.input_fields.{i}", k)
    for i, st in enumerate(cfg.get("steps") or []):
        p = f"config.steps.{i}"
        t = st["type"]
        if t == "resolve_reference":
            need(p + ".field", st["field"], ("reference",))
            if st["entity"] not in by_key:
                errs[p + ".entity"] = f"no entity {st['entity']!r}"
        elif t == "check_rule":
            need(p + ".field", st["field"], {"weekday_allowed": ("date",), "date_range": ("date",), "time_window": ("time",)}[st["rule"]])
            if st["rule"] == "weekday_allowed" and not st.get("source") and not st.get("days"):
                errs[p + ".source"] = "weekday_allowed needs days (e.g. Mon to Sat) or source, e.g. department.working_days"
        elif t in ("check_capacity", "check_duplicate"):
            for k in (st.get("count_where") or st.get("where") or {}):
                need(f"{p}.where.{k}", k)
        elif t == "generate_token":
            need(p + ".target_field", st["target_field"], ("token", "text"))
        elif t in ("insert_record", "update_record"):
            for k in st.get("set") or {}:
                need(f"{p}.set.{k}", k)
        elif t == "notify" and st.get("channel") == "sms":
            need(p + ".to_field", st.get("to_field"), ("phone",))
    if cfg.get("rate_limit"):
        need("config.rate_limit.per", cfg["rate_limit"]["per"])
    if typ in ("lookup_record", "update_record_status"):
        vf = cfg.get("verify_field") or next((f["key"] for f in entity["fields"] if f["type"] in ("phone", "email")), None)
        if not vf:
            errs["config.verify_field"] = "set verify_field (or add a phone/email field): lookups need a second factor"
        else:
            need("config.verify_field", vf)
        if not any(f["type"] == "token" for f in entity["fields"]):
            errs["entity_id"] = "lookups need an entity with a token field"
    if cfg.get("verify_otp"):
        need("config.verify_otp.field", cfg["verify_otp"]["field"], ("phone",))
    if typ == "update_record_status":
        if not cfg.get("set_status"):
            errs["config.set_status"] = "required, e.g. Cancelled"
        elif "status" in fields and fields["status"].get("options") and cfg["set_status"] not in fields["status"]["options"]:
            errs["config.set_status"] = f"must be one of {fields['status']['options']}"
    if errs:
        raise AppError(422, "validation_error", "invalid action config", errs)


def check_external(cfg: dict, kind: str) -> None:
    from app.connectors.checks import ConnectorError, check_select, path_params

    declared = {p["name"] for p in cfg.get("params") or []}
    errs: dict[str, str] = {}
    used: list[str] = []
    if kind == "postgres":
        if not cfg.get("query"):
            errs["config.query"] = "required: a SELECT with :param placeholders"
        else:
            try:
                used = check_select(cfg["query"])
            except ConnectorError as e:
                errs["config.query"] = str(e)
    elif kind == "rest":
        if cfg.get("path") is None:
            errs["config.path"] = "required, e.g. /beds?ward={ward}"
        else:
            used = path_params(cfg["path"])
    for name in used:
        if name not in declared:
            errs["config.params"] = f"{name!r} is used but not declared in params"
    for k in ("steps", "verify_otp", "rate_limit", "input_fields"):
        if cfg.get(k):
            errs[f"config.{k}"] = "not used by external_query"
    if errs:
        raise AppError(422, "validation_error", "invalid action config", errs)


async def _data_source_for(s: AsyncSession, bot: Bot, data_source_id: UUID):
    from app.models import DataSource

    ds = await s.scalar(select(DataSource).where(DataSource.id == data_source_id, DataSource.org_id == bot.org_id))
    if ds is None or (ds.bot_id is not None and ds.bot_id != bot.id):
        raise AppError(422, "validation_error", "invalid data source", {"data_source_id": "must be a data source of this bot"})
    return ds


async def _entity_for(s: AsyncSession, bot_id: UUID, entity_id: UUID) -> tuple[dict, list[dict]]:
    ents = await load_entities(s, bot_id)
    ent = next((e for e in ents if e["id"] == str(entity_id)), None)
    if ent is None:
        raise AppError(422, "validation_error", "invalid entity", {"entity_id": "must be an entity of this bot"})
    return ent, ents


async def create_action(s: AsyncSession, bot: Bot, body: dict, *, actor: UUID, ip: str | None) -> Action:
    if body["name"] in RESERVED:
        raise AppError(422, "validation_error", "reserved name", {"name": "reserved"})
    if await s.scalar(select(Action.id).where(Action.bot_id == bot.id, Action.name == body["name"])):
        raise conflict("action name already in use", {"name": "already in use"})
    if body["type"] == "external_query":
        ds = await _data_source_for(s, bot, body["data_source_id"])
        check_external(body["config"], ds.kind)
    else:
        body.pop("data_source_id", None)
        ent, ents = await _entity_for(s, bot.id, body["entity_id"])
        check_config(body["type"], body["config"], ent, ents)
    if body.get("requires_confirmation") is None:
        body["requires_confirmation"] = body["type"] not in READ_TYPES
    a = Action(org_id=bot.org_id, bot_id=bot.id, **body)
    s.add(a)
    await s.flush()
    await s.refresh(a)
    await audit.log(s, action="action.create", org_id=bot.org_id, user_id=actor, target_type="action", target_id=a.id,
                    diff={"name": a.name, "type": a.type}, ip=ip)
    return a


async def update_action(s: AsyncSession, a: Action, changes: dict, *, actor: UUID, ip: str | None) -> Action:
    if "config" in changes and a.type == "external_query":
        bot = await s.get(Bot, a.bot_id)
        check_external(changes["config"], (await _data_source_for(s, bot, a.data_source_id)).kind)
    elif "config" in changes:
        ent, ents = await _entity_for(s, a.bot_id, a.entity_id)
        check_config(a.type, changes["config"], ent, ents)
    for k, v in changes.items():
        if v is not None or k == "description":
            setattr(a, k, v)
    await s.flush()
    await s.refresh(a)
    await audit.log(s, action="action.update", org_id=a.org_id, user_id=actor, target_type="action", target_id=a.id,
                    diff={k: v for k, v in changes.items() if k != "config"} | ({"config": "changed"} if "config" in changes else {}), ip=ip)
    return a


async def entity_key(s: AsyncSession, entity_id: UUID | None) -> str | None:
    if not entity_id:
        return None
    e = await s.get(Entity, entity_id)
    return e.key if e else None
