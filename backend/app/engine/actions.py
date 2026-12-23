"""Action execution (design §9): built-in action types and composite steps.

All writes of one execution run inside ONE savepoint: a failed step rolls back everything,
including the token sequence (no gaps, no duplicates). Modes:
  precheck - validation + rules/capacity/duplicate checks, then roll back (before confirmation)
  dry_run  - every step incl. token + insert, then roll back (admin "Test" button)
  execute  - every step, kept
"""

import json
import re
import secrets as pysecrets
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Job, Record
from app.services.fields import (FieldError, coerce, label_of, mask, normalise_weekdays, parse_date, resolve_date,
                                 today, validate_data, weekday_name)

Mode = Literal["precheck", "dry_run", "execute"]
WRITE_TYPES = {"composite", "create_record", "update_record_status"}
CHECK_STEPS = {"validate", "resolve_reference", "check_rule", "check_capacity", "check_duplicate"}
WINDOWS = {"1h": timedelta(hours=1), "1d": timedelta(days=1), "7d": timedelta(days=7), "30d": timedelta(days=30)}
DATE_TOKENS = {"YYYYMMDD": "%Y%m%d", "YYYY": "%Y", "YYMM": "%y%m", "MM": "%m", "DD": "%d", "YYYYMM": "%Y%m"}
PLACEHOLDER = re.compile(r"\{([^{}:]+)(?::([^{}]+))?\}")
TEMPLATE = re.compile(r"\{\{\s*([^{}:]+?)(?::([^{}]+))?\s*\}\}")
RAND_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I


class StepFail(Exception):
    def __init__(self, message: str, code: str = "failed"):
        super().__init__(message)
        self.message, self.code = message, code


@dataclass
class ActionCtx:
    s: AsyncSession
    org_id: UUID
    bot_id: UUID
    action: dict                      # {name, type, config, requires_confirmation, entity_id, ...}
    entities_by_id: dict[str, dict]   # snapshot-shaped entity dicts
    tz: str = "Asia/Kolkata"
    lang: str = "en"
    created_via: str = "bot"
    conversation_id: UUID | None = None
    idempotency_key: str | None = None
    refs: dict[str, dict] = field(default_factory=dict)   # field key -> referenced record data (+id, ref_code)
    existing: dict | None = None

    @property
    def entity(self) -> dict:
        return self.entities_by_id[str(self.action["entity_id"])]

    @property
    def cfg(self) -> dict:
        return self.action.get("config") or {}


# ---------- formatting ----------

def fmt_date(value, fmt: str) -> str:
    try:
        d = parse_date(value)
    except (ValueError, TypeError):
        return str(value)
    py = fmt
    for tok, rep in (("YYYY", "%Y"), ("MMMM", "%B"), ("MMM", "%b"), ("dddd", "%A"), ("ddd", "%a"), ("YY", "%y"), ("MM", "%m"), ("DD", "%d")):
        py = py.replace(tok, rep)
    return d.strftime(py)


def get_path(ac: ActionCtx, data: dict, path: str):
    path = path.strip().lstrip("$")
    if path == "today":
        return today(ac.tz).isoformat()
    head, _, rest = path.partition(".")
    if head == "existing":
        base = ac.existing or {}
        return base.get(rest) if rest else base
    if head in ac.refs and rest:
        return ac.refs[head].get(rest)
    val = data.get(head)
    return val if not rest else None


def render_template(ac: ActionCtx, data: dict, template: str) -> str:
    def sub(m):
        v = get_path(ac, data, m.group(1))
        if v is None and m.group(1).strip() in ac.refs:  # {{department}} -> its display label
            v = ac.refs[m.group(1).strip()].get("_label")
        if v is None:
            return ""
        if m.group(2):
            return fmt_date(v, m.group(2))
        if isinstance(v, list):
            return ", ".join(map(str, v))
        if isinstance(v, float) and v.is_integer():
            return str(int(v))
        return str(v)

    return TEMPLATE.sub(sub, template)


def pick_lang(templates: dict, lang: str) -> str:
    return templates.get(lang) or templates.get("en") or next(iter(templates.values()), "") if templates else ""


# ---------- references / views ----------

async def load_refs(ac: ActionCtx, data: dict) -> None:
    for f in ac.entity["fields"]:
        if f["type"] != "reference" or not data.get(f["key"]):
            continue
        rec = await ac.s.get(Record, UUID(str(data[f["key"]])))
        if rec is not None:
            ref = ac.entities_by_id.get(f["ref_entity_id"]) or {}
            dk = ref.get("display_field")
            ac.refs[f["key"]] = {**rec.data, "id": str(rec.id), "ref_code": rec.ref_code, "_label": rec.data.get(dk) if dk else rec.ref_code}


def display_value(ac: ActionCtx, f: dict, v, *, masked: bool):
    if v is None:
        return None
    if f["type"] == "reference":
        return (ac.refs.get(f["key"]) or {}).get("_label") or v
    if f["type"] == "date":
        return fmt_date(v, "DD MMM YYYY")
    if isinstance(v, list):
        v = ", ".join(map(str, v))
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return mask(v) if masked and f["pii"] else v


def public_view(ac: ActionCtx, data: dict) -> dict:
    """What the bot may read back: visible_to_bot, non-PII fields; references as labels."""
    return {f["key"]: display_value(ac, f, data.get(f["key"]), masked=False)
            for f in ac.entity["fields"] if f["visible_to_bot"] and not f["pii"] and data.get(f["key"]) is not None}


def summary(ac: ActionCtx, data: dict) -> str:
    parts = []
    for f in ac.entity["fields"]:
        v = display_value(ac, f, data.get(f["key"]), masked=True)
        if v is not None and f["type"] != "token":
            parts.append(f"{label_of(f, ac.lang)}: {v}")
    return " · ".join(parts)


# ---------- inputs ----------

def input_fields(action: dict, entity: dict) -> list[str]:
    cfg = action.get("config") or {}
    if cfg.get("input_fields"):
        return list(cfg["input_fields"])
    preset = set()
    for st in cfg.get("steps") or []:
        if st.get("type") in ("insert_record", "update_record"):
            preset |= set((st.get("set") or {}).keys())
        if st.get("type") == "generate_token":
            preset.add(st.get("target_field"))
    return [f["key"] for f in entity["fields"] if f["type"] != "token" and f["key"] not in preset]


def verify_field(action: dict, entity: dict) -> str | None:
    vf = (action.get("config") or {}).get("verify_field")
    if vf:
        return vf
    for t in ("phone", "email"):
        f = next((f["key"] for f in entity["fields"] if f["type"] == t), None)
        if f:
            return f
    return None


async def validate_args(ac: ActionCtx, args: dict, *, require_all: bool) -> tuple[dict, dict, list[str]]:
    """Slot-filling validation for write actions. Returns (clean, errors, missing)."""
    match_on = {st["field"]: st["match_on"] for st in ac.cfg.get("steps") or [] if st.get("type") == "resolve_reference" and st.get("match_on")}
    return await validate_data(ac.s, ac.entity, args, tz=ac.tz, source=ac.created_via, only=input_fields(ac.action, ac.entity),
                               require_all=require_all, match_on=match_on, lang=ac.lang, entities_by_id=ac.entities_by_id)


# ---------- conditions ----------

def _where(ac: ActionCtx, data: dict, where: dict):
    conds, resolved = [Record.entity_id == UUID(ac.entity["id"])], {}
    for k, v in where.items():
        if isinstance(v, list):
            vals = [str(get_path(ac, data, x) if isinstance(x, str) and x.startswith("$") else x) for x in v]
            conds.append(Record.data[k].astext.in_(vals))
            resolved[k] = sorted(vals)
        else:
            val = get_path(ac, data, v) if isinstance(v, str) and v.startswith("$") else v
            conds.append(Record.data[k].astext == str(val))
            resolved[k] = str(val)
    return conds, resolved


async def _rate_limit(ac: ActionCtx, data: dict) -> None:
    rl = ac.cfg.get("rate_limit")
    if not rl or data.get(rl["per"]) is None:
        return
    since = datetime.now().astimezone() - WINDOWS[rl["window"]]
    n = await ac.s.scalar(select(func.count()).select_from(Record).where(
        Record.entity_id == UUID(ac.entity["id"]), Record.data[rl["per"]].astext == str(data[rl["per"]]), Record.created_at >= since))
    if n >= rl["max"]:
        raise StepFail(f"Limit reached: at most {rl['max']} per {rl['per']} in {rl['window']}. Please try again later.", "rate_limited")


async def _check_rule(ac: ActionCtx, data: dict, st: dict) -> None:
    val = data.get(st["field"])
    if val is None:
        return
    rule = st["rule"]
    if rule == "weekday_allowed":
        allowed = normalise_weekdays(st.get("days") or get_path(ac, data, st.get("source") or "") or [])
        day = weekday_name(parse_date(val))
        if allowed and day not in allowed:
            msg = st.get("message") or f"Not available on {day}. Open days: {', '.join(d for d in ['Mon','Tue','Wed','Thu','Fri','Sat','Sun'] if d in allowed)}."
            raise StepFail(render_template(ac, data, msg), "rule")
    elif rule == "date_range":
        d = parse_date(val)
        lo = resolve_date(st["min"], ac.tz) if st.get("min") else None
        hi = resolve_date(st["max"], ac.tz) if st.get("max") else None
        if (lo and d < lo) or (hi and d > hi):
            raise StepFail(render_template(ac, data, st.get("message") or f"Please choose a date between {lo or 'today'} and {hi or 'later'}."), "rule")
    elif rule == "time_window":
        def tval(x):
            if not x:
                return None
            v = get_path(ac, data, x) if not re.match(r"^\d", x) else x
            return coerce({"type": "time", "validation": {}}, v, ac.tz) if v else None
        t, start, end = coerce({"type": "time", "validation": {}}, val, ac.tz), tval(st.get("start")), tval(st.get("end"))
        if (start and t < start) or (end and t > end):
            raise StepFail(render_template(ac, data, st.get("message") or f"Please choose a time between {start} and {end}."), "rule")


async def _check_capacity(ac: ActionCtx, data: dict, st: dict) -> None:
    conds, resolved = _where(ac, data, st["count_where"])
    # Serialise bookings for the same scope (e.g. department + day) until this transaction ends.
    key = f"{ac.bot_id}:{ac.entity['id']}:{json.dumps(resolved, sort_keys=True)}"
    await ac.s.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": key})
    limit = st.get("max")
    if limit is None:
        raw = get_path(ac, data, st["max_from"])
        try:
            limit = int(float(raw))
        except (TypeError, ValueError):
            return  # no capacity configured on the referenced record -> unlimited
    n = await ac.s.scalar(select(func.count()).select_from(Record).where(*conds))
    if n >= limit:
        raise StepFail(render_template(ac, data, st.get("message") or "Sorry, no slots are left for that day. Please choose another date."), "full")


async def _check_duplicate(ac: ActionCtx, data: dict, st: dict) -> None:
    conds, _ = _where(ac, data, st["where"])
    rec = await ac.s.scalar(select(Record).where(*conds).limit(1))
    if rec is not None:
        ac.existing = {**rec.data, "ref_code": rec.ref_code, "status": rec.status}
        raise StepFail(render_template(ac, data, st.get("message") or "A matching record already exists: {{existing.ref_code}}"), "duplicate")


async def _next_seq(ac: ActionCtx, scope: str) -> int:
    return (await ac.s.execute(text(
        "INSERT INTO sequences (bot_id, scope_key, value) VALUES (:b, :k, 1) "
        "ON CONFLICT (bot_id, scope_key) DO UPDATE SET value = sequences.value + 1 RETURNING value"),
        {"b": ac.bot_id, "k": scope})).scalar_one()


def render_format(ac: ActionCtx, data: dict, fmt: str, seq: int | None = None) -> str:
    def sub(m):
        name, spec = m.group(1).strip(), m.group(2)
        if name == "seq":
            return str(seq).zfill(int(spec or 0)) if seq is not None else ""
        if name == "rand":
            return "".join(pysecrets.choice(RAND_ALPHABET) for _ in range(int(spec or 6)))
        if name in DATE_TOKENS and spec is None:
            return today(ac.tz).strftime(DATE_TOKENS[name])
        v = get_path(ac, data, name)
        if v is None:
            return ""
        return fmt_date(v, spec) if spec else str(v)

    return PLACEHOLDER.sub(sub, fmt)


async def _generate_token(ac: ActionCtx, data: dict, st: dict) -> None:
    seq = None
    if "{seq" in st["format"]:
        scope = render_format(ac, data, st.get("scope") or f"{ac.entity['key']}:{st['target_field']}")
        if st.get("reset") == "daily":
            scope += ":" + today(ac.tz).isoformat()
        elif st.get("reset") == "monthly":
            scope += ":" + today(ac.tz).strftime("%Y-%m")
        seq = await _next_seq(ac, f"{ac.action['name']}:{scope}")
    data[st["target_field"]] = render_format(ac, data, st["format"], seq)


def _set_values(ac: ActionCtx, data: dict, values: dict) -> dict:
    out = {}
    fields = {f["key"]: f for f in ac.entity["fields"]}
    for k, v in values.items():
        val = get_path(ac, data, v) if isinstance(v, str) and v.startswith("$") else (render_template(ac, data, v) if isinstance(v, str) else v)
        if k in fields and fields[k]["type"] not in ("reference", "token"):
            try:
                val = coerce(fields[k], val, ac.tz)
            except FieldError as e:
                raise StepFail(f"configuration error: {k} {e}", "config") from e
        out[k] = val
    return out


async def _insert(ac: ActionCtx, data: dict, st: dict) -> Record:
    from app.services.records import derived

    data.update(_set_values(ac, data, st.get("set") or {}))
    for f in ac.entity["fields"]:
        if data.get(f["key"]) is None and f.get("default_value") is not None:
            data[f["key"]] = f["default_value"]
    status, ref_code = derived(ac.entity, data)
    rec = Record(org_id=ac.org_id, bot_id=ac.bot_id, entity_id=UUID(ac.entity["id"]), data=data, status=status, ref_code=ref_code,
                 created_via=ac.created_via, conversation_id=ac.conversation_id, idempotency_key=ac.idempotency_key)
    ac.s.add(rec)
    await ac.s.flush()
    return rec


async def _notify(ac: ActionCtx, data: dict, st: dict, rec: Record | None) -> None:
    if st.get("channel") == "sms":
        to = str(data.get(st.get("to_field") or "") or "").strip()
        tmpl = pick_lang(st.get("template") or {}, ac.lang)
        if not to or not tmpl:
            if st.get("optional", True):
                return
            raise StepFail("notification failed: no phone number")
        ctx = {**data, "ref_code": rec.ref_code if rec else None}
        ac.s.add(Job(kind="notify_sms", payload={"org_id": str(ac.org_id), "to": to, "text": render_template(ac, ctx, tmpl)}))
        return
    if not st.get("url"):
        return
    from app.rag.extract import ExtractError
    from app.rag.urlfetch import check_url

    try:
        await check_url(st["url"])
    except ExtractError as e:
        if st.get("optional", True):
            return
        raise StepFail(f"notification failed: {e}") from e
    from app.models import WebhookDelivery

    event = f"{ac.action['name']}.success"
    d = WebhookDelivery(org_id=ac.org_id, bot_id=ac.bot_id, action_name=ac.action["name"], event=event, url=st["url"],
                        secret=st.get("secret"),
                        body={"event": event, "entity": ac.entity["key"], "ref_code": rec.ref_code if rec else None,
                              "record_id": str(rec.id) if rec else None, "data": public_view(ac, data)})
    ac.s.add(d)
    await ac.s.flush()
    ac.s.add(Job(kind="notify_webhook", payload={"org_id": str(ac.org_id), "delivery_id": str(d.id)}))


# ---------- lookups (lookup_record / update_record_status) ----------

async def find_own(ac: ActionCtx, args: dict) -> Record | None:
    """Return the record only if BOTH the reference code and the verifier match (design §9 privacy)."""
    vf = verify_field(ac.action, ac.entity)
    code = str(args.get("ref_code") or "").strip()
    if not code or not vf or not args.get(vf):
        return None
    f = next(f for f in ac.entity["fields"] if f["key"] == vf)
    try:
        ver = coerce({**f, "validation": {}}, args[vf], ac.tz)
    except FieldError:
        return None
    return await ac.s.scalar(select(Record).where(Record.entity_id == UUID(ac.entity["id"]), func.upper(Record.ref_code) == code.upper(),
                                                  Record.data[vf].astext == str(ver)))


def ref_format(snapshot_actions: list[dict], entity_id: str) -> str | None:
    """The token format a create action of this entity generates, e.g. 'ADM-{YYYY}-{seq:05}'."""
    for a in snapshot_actions:
        if a.get("entity_id") == entity_id:
            for st in (a.get("config") or {}).get("steps") or []:
                if st.get("type") == "generate_token" and st.get("format"):
                    return st["format"]
    return None


def ref_example(fmt: str) -> str:
    """'ADM-{YYYY}-{seq:05}' -> 'ADM-2026-00001' (shown to the model so it asks for the right number)."""
    today = date.today()

    def one(m: re.Match) -> str:
        body = m.group(1)
        if body.startswith("seq"):
            width = re.search(r":0?(\d+)", body)
            return "1".zfill(int(width.group(1)) if width else 1)
        spec = body.split(":")[-1]
        return today.strftime(spec.replace("YYYY", "%Y").replace("MM", "%m").replace("DD", "%d")) if "YY" in spec or "MM" in spec else "X"

    return re.sub(r"\{([^}]*)\}", one, fmt)


def ref_regex(fmt: str) -> str:
    parts = re.split(r"\{[^}]*\}", fmt)
    return "[A-Za-z0-9]+".join(re.escape(p) for p in parts)


def reference_problem(ac: "ActionCtx", args: dict) -> dict | None:
    """Catch a missing or impossible reference before searching (e.g. the model put the phone number in it)."""
    tok = next((f for f in ac.entity["fields"] if f["type"] == "token"), None)
    label = label_of(tok) if tok else "reference number"
    code = str(args.get("ref_code") or "").strip()
    vf = verify_field(ac.action, ac.entity)
    digits = re.sub(r"\D", "", code)
    fmt = ac.action.get("_ref_format")
    if code and not (vf and digits and digits == re.sub(r"\D", "", str(args.get(vf) or ""))) \
            and not (fmt and not re.fullmatch(ref_regex(fmt), code, re.IGNORECASE)):
        return None
    hint = f" It looks like {ref_example(fmt)}." if fmt else ""
    return {"status": "need_reference",
            "message": f"Ask the user for their {label}.{hint} It was given when they booked. The mobile number is not the {label}; "
                       f"if they cannot find it, tell them to contact the office."}


NOT_FOUND = {"status": "not_found", "message": "No matching record found. Please check the reference number and the details you gave."}


async def run(ac: ActionCtx, args: dict, mode: Mode) -> dict:
    """Validate + execute an action. Returns a tool-result dict (never raises for user errors)."""
    typ = ac.action["type"]
    async with ac.s.begin_nested() as sp:
        try:
            result = await _run(ac, args, mode, typ)
        except StepFail as e:
            await sp.rollback()
            return {"status": "failed", "code": e.code, "message": e.message}
        except IntegrityError:
            await sp.rollback()
            if ac.idempotency_key:  # a concurrent confirm of the same pending action won the race
                rec = await ac.s.scalar(select(Record).where(Record.bot_id == ac.bot_id, Record.idempotency_key == ac.idempotency_key))
                if rec is not None:
                    return await _success(ac, dict(rec.data), rec)
            return {"status": "failed", "code": "conflict", "message": "Could not save, please try again."}
        if mode != "execute" or result.get("status") not in ("success",):
            await sp.rollback()
    return result


async def _success(ac: ActionCtx, data: dict, rec: Record | None) -> dict:
    await load_refs(ac, data)
    tmpl = pick_lang(ac.cfg.get("success_template") or {}, ac.lang)
    out = {"status": "success", "ref_code": rec.ref_code if rec else None, "record": public_view(ac, data)}
    if rec is not None and rec.status:
        out["record"]["status"] = rec.status
    if tmpl:
        out["message"] = render_template(ac, data, tmpl)
    return out


async def _run(ac: ActionCtx, args: dict, mode: Mode, typ: str) -> dict:
    if typ in ("lookup_record", "update_record_status") and (problem := reference_problem(ac, args)):
        return problem
    if typ == "lookup_record":
        rec = await find_own(ac, args)
        if rec is None:
            return NOT_FOUND
        await load_refs(ac, rec.data)
        return {"status": "found", "ref_code": rec.ref_code, "record": {**public_view(ac, rec.data), "status": rec.status}}

    if typ == "update_record_status":
        rec = await find_own(ac, args)
        if rec is None:
            return NOT_FOUND
        await load_refs(ac, rec.data)
        allowed = ac.cfg.get("allowed_from")
        if allowed and rec.status not in allowed:
            raise StepFail(f"This cannot be changed because its status is {rec.status}.", "not_allowed")
        if mode == "precheck":
            return {"status": "ok", "record": public_view(ac, rec.data), "summary": f"{rec.ref_code} → {ac.cfg.get('set_status')}"}
        data = {**rec.data, "status": ac.cfg["set_status"]}
        for st in ac.cfg.get("steps") or []:
            if st["type"] == "update_record":
                data.update(_set_values(ac, data, st["set"]))
        rec.data, rec.status = data, data.get("status")
        await ac.s.flush()
        return await _success(ac, data, rec)

    # composite / create_record / check_availability
    if mode == "execute" and ac.idempotency_key:
        prev = await ac.s.scalar(select(Record).where(Record.bot_id == ac.bot_id, Record.idempotency_key == ac.idempotency_key))
        if prev is not None:
            return await _success(ac, dict(prev.data), prev)
    data, errors, missing = await validate_args(ac, args, require_all=True)
    if errors:
        return {"status": "incomplete", "missing": [k for k in missing], "invalid": errors}
    await load_refs(ac, data)
    await _rate_limit(ac, data)
    steps = ac.cfg.get("steps") or [{"type": "validate"}, {"type": "insert_record"}]
    if typ == "check_availability":
        mode = "precheck"
    rec = None
    for st in steps:
        t = st["type"]
        if mode == "precheck" and t not in CHECK_STEPS:
            break
        if t == "resolve_reference":
            if not st.get("optional") and st["field"] not in ac.refs:
                f = next(f for f in ac.entity["fields"] if f["key"] == st["field"])
                raise StepFail(f"Please tell me the {label_of(f, ac.lang).lower()}.", "missing")
        elif t == "check_rule":
            await _check_rule(ac, data, st)
        elif t == "check_capacity":
            await _check_capacity(ac, data, st)
        elif t == "check_duplicate":
            await _check_duplicate(ac, data, st)
        elif t == "generate_token":
            await _generate_token(ac, data, st)
        elif t == "insert_record":
            rec = await _insert(ac, data, st)
        elif t == "notify":
            await _notify(ac, data, st, rec)
    if mode == "precheck":
        return {"status": "available" if typ == "check_availability" else "ok", "summary": summary(ac, data), "data": data}
    return await _success(ac, data, rec)
