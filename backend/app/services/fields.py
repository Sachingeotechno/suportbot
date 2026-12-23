"""Dynamic validation of record data from entity_fields (design §4, §7 slot filling).

Entities are handled as plain dicts (the same shape the bot snapshot stores), so the admin
API and the engine validate the same way. Reference fields resolve server-side: the input
may be a record id or a display name ("Cardiology", "CARD").
"""

import re
from datetime import date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Entity, EntityField, Record

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_DEFAULT = re.compile(r"^\+?[0-9]{7,15}$")
TRUE = {"true", "yes", "y", "1", "haan", "han", "ha", "हाँ", "हां"}
FALSE = {"false", "no", "n", "0", "nahi", "nahin", "नहीं"}
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


# ---------- loading ----------

def field_dict(f: EntityField, ref_keys: dict) -> dict:
    return {
        "id": str(f.id), "key": f.key, "label": f.label, "type": f.type, "required": f.required,
        "ask_prompt": f.ask_prompt, "validation": f.validation or {}, "options": f.options,
        "ref_entity_id": str(f.ref_entity_id) if f.ref_entity_id else None,
        "ref_entity_key": ref_keys.get(f.ref_entity_id), "default_value": f.default_value,
        "pii": f.pii, "visible_to_bot": f.visible_to_bot, "ord": f.ord,
    }


def entity_dict(e: Entity, fields: list[EntityField], ref_keys: dict) -> dict:
    return {
        "id": str(e.id), "key": e.key, "label": e.label, "description": e.description,
        "display_field": e.display_field, "bot_can_read": e.bot_can_read, "bot_can_create": e.bot_can_create,
        "bot_can_update_own": e.bot_can_update_own,
        "fields": [field_dict(f, ref_keys) for f in sorted(fields, key=lambda f: (f.ord, f.key))],
    }


async def load_entities(s: AsyncSession, bot_id: UUID) -> list[dict]:
    ents = (await s.scalars(select(Entity).where(Entity.bot_id == bot_id).order_by(Entity.created_at, Entity.key))).all()
    if not ents:
        return []
    keys = {e.id: e.key for e in ents}
    fields = (await s.scalars(select(EntityField).where(EntityField.entity_id.in_(keys)))).all()
    by_ent: dict = {}
    for f in fields:
        by_ent.setdefault(f.entity_id, []).append(f)
    return [entity_dict(e, by_ent.get(e.id, []), keys) for e in ents]


async def load_entity(s: AsyncSession, entity_id: UUID) -> dict:
    e = await s.get(Entity, entity_id)
    fields = (await s.scalars(select(EntityField).where(EntityField.entity_id == e.id))).all()
    ref_ids = {f.ref_entity_id for f in fields if f.ref_entity_id}
    keys = {r.id: r.key for r in (await s.scalars(select(Entity).where(Entity.id.in_(ref_ids)))).all()} if ref_ids else {}
    return entity_dict(e, list(fields), keys)


def display_key(entity: dict) -> str | None:
    if entity.get("display_field"):
        return entity["display_field"]
    return next((f["key"] for f in entity["fields"] if f["type"] == "text"), None)


def label_of(field: dict, lang: str = "en") -> str:
    lab = field.get("label") or {}
    return lab.get(lang) or lab.get("en") or field["key"]


def ask_of(field: dict, lang: str = "en") -> str:
    ask = field.get("ask_prompt") or {}
    return ask.get(lang) or ask.get("en") or f"{label_of(field, lang)}?"


# ---------- dates ----------

def today(tz: str) -> date:
    return datetime.now(ZoneInfo(tz or "Asia/Kolkata")).date()


def resolve_date(expr: str, tz: str) -> date:
    m = re.match(r"^today([+-]\d+)?$", expr.strip())
    if m:
        return today(tz) + timedelta(days=int(m.group(1) or 0))
    return date.fromisoformat(expr)


def parse_date(v) -> date:
    if isinstance(v, date):
        return v
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return datetime.fromisoformat(s).date()


def parse_time(v) -> str:
    s = str(v).strip().upper().replace(".", ":")
    for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I %p", "%I:%M%p", "%I%p"):
        try:
            return datetime.strptime(s, fmt).strftime("%H:%M")
        except ValueError:
            pass
    raise ValueError


# ---------- references ----------

async def resolve_reference(s: AsyncSession, field: dict, value, *, match_on: str | None = None,
                            ref_entity: dict | None = None) -> Record | None:
    """Find the referenced record by id, then exact (case-insensitive) match on match_on /
    display field / any text field, then a unique partial match on the display field."""
    ref_id = UUID(field["ref_entity_id"])
    base = select(Record).where(Record.entity_id == ref_id)
    sval = str(value).strip()
    try:
        rid = UUID(sval)
        rec = await s.scalar(base.where(Record.id == rid))
        if rec is not None:
            return rec
    except ValueError:
        pass
    if not sval:
        return None
    if ref_entity is None:
        ref_entity = await load_entity(s, ref_id)
    disp = display_key(ref_entity)
    keys = [k for k in [match_on, disp] if k]
    keys += [f["key"] for f in ref_entity["fields"] if f["type"] == "text" and f["key"] not in keys]
    for k in keys:
        rows = (await s.scalars(base.where(func.lower(Record.data[k].astext) == sval.lower()).limit(2))).all()
        if len(rows) == 1:
            return rows[0]
    if disp:
        rows = (await s.scalars(base.where(Record.data[disp].astext.ilike(f"%{sval}%")).limit(2))).all()
        if len(rows) == 1:
            return rows[0]
    return None


# ---------- one value ----------

class FieldError(ValueError):
    pass


def coerce(field: dict, value, tz: str):
    """Type coercion + static validation. Raises FieldError with a user-facing message."""
    t, v_rules = field["type"], field.get("validation") or {}
    try:
        if t in ("text", "long_text", "file"):
            out = str(value).strip()
        elif t == "number":
            out = float(str(value).replace(",", "").strip())
        elif t == "integer":
            f = float(str(value).replace(",", "").strip())
            if f != int(f):
                raise FieldError("must be a whole number")
            out = int(f)
        elif t == "boolean":
            if isinstance(value, bool):
                out = value
            elif str(value).strip().lower() in TRUE:
                out = True
            elif str(value).strip().lower() in FALSE:
                out = False
            else:
                raise FieldError("must be yes or no")
        elif t == "date":
            out = parse_date(value).isoformat()
        elif t == "time":
            out = parse_time(value)
        elif t == "datetime":
            out = datetime.fromisoformat(str(value).strip()).isoformat()
        elif t == "phone":
            out = re.sub(r"[\s\-().]", "", str(value))
            if not v_rules.get("regex") and not PHONE_DEFAULT.match(out):
                raise FieldError("is not a valid phone number")
        elif t == "email":
            out = str(value).strip().lower()
            if not EMAIL.match(out):
                raise FieldError("is not a valid email address")
        elif t == "enum":
            opts = field.get("options") or []
            vals = value if isinstance(value, list) else ([x for x in re.split(r"\s*,\s*", value) if x] if v_rules.get("multiple") and isinstance(value, str) else [value])
            picked = []
            for x in vals:
                m = next((o for o in opts if str(o).lower() == str(x).strip().lower()), None)
                if m is None:
                    raise FieldError(f"must be one of: {', '.join(map(str, opts))}")
                picked.append(m)
            if not v_rules.get("multiple") and len(picked) > 1:
                raise FieldError("only one option is allowed")
            out = picked if v_rules.get("multiple") else picked[0]
        elif t == "token":
            out = str(value).strip()
        else:  # reference is resolved by the caller
            out = value
    except FieldError:
        raise
    except (ValueError, TypeError):
        raise FieldError({
            "number": "must be a number", "integer": "must be a whole number", "date": "must be a date (YYYY-MM-DD)",
            "time": "must be a time like 09:30", "datetime": "must be a date and time",
        }.get(t, "is invalid")) from None

    if isinstance(out, str):
        if t not in ("date", "time", "datetime") and out == "":
            return None
        if v_rules.get("min_length") is not None and len(out) < v_rules["min_length"]:
            raise FieldError(f"must be at least {v_rules['min_length']} characters")
        if v_rules.get("max_length") is not None and len(out) > v_rules["max_length"]:
            raise FieldError(f"must be at most {v_rules['max_length']} characters")
        if v_rules.get("regex") and t not in ("date", "time", "datetime", "enum") and not re.fullmatch(v_rules["regex"], out):
            raise FieldError("is not in the expected format")
    if t in ("number", "integer"):
        if v_rules.get("min") is not None and out < v_rules["min"]:
            raise FieldError(f"must be at least {v_rules['min']:g}")
        if v_rules.get("max") is not None and out > v_rules["max"]:
            raise FieldError(f"must be at most {v_rules['max']:g}")
    if t == "date":
        d = date.fromisoformat(out)
        if v_rules.get("min_date") and d < resolve_date(v_rules["min_date"], tz):
            raise FieldError(f"must be on or after {resolve_date(v_rules['min_date'], tz).isoformat()}")
        if v_rules.get("max_date") and d > resolve_date(v_rules["max_date"], tz):
            raise FieldError(f"must be on or before {resolve_date(v_rules['max_date'], tz).isoformat()}")
    return out


# ---------- whole record ----------

async def validate_data(
    s: AsyncSession,
    entity: dict,
    data: dict,
    *,
    tz: str,
    source: str = "admin",          # admin | bot | import
    only: list[str] | None = None,  # restrict to these keys (action input_fields)
    require_all: bool = True,       # False: partial (slot filling) -> missing is reported, not an error
    match_on: dict[str, str] | None = None,
    lang: str = "en",
    entities_by_id: dict | None = None,
) -> tuple[dict, dict[str, str], list[str]]:
    """Returns (clean_data, errors {key: message}, missing [keys]).

    Unknown keys are dropped. Token fields are server-generated: ignored from the bot,
    accepted as plain text from admins/imports. Reference values come back as record ids.
    """
    clean: dict = {}
    errors: dict[str, str] = {}
    missing: list[str] = []
    for f in entity["fields"]:
        k = f["key"]
        if only is not None and k not in only:
            continue
        if f["type"] == "token" and source == "bot":
            continue
        raw = data.get(k)
        if raw is None or (isinstance(raw, str) and not raw.strip()) or raw == []:
            if f.get("default_value") is not None and k not in data:
                raw = f["default_value"]
            else:
                if f["required"] and f["type"] != "token":
                    missing.append(k)
                continue
        try:
            if f["type"] == "reference":
                rec = await resolve_reference(s, f, raw, match_on=(match_on or {}).get(k),
                                              ref_entity=(entities_by_id or {}).get(f["ref_entity_id"]))
                if rec is None:
                    raise FieldError(f"no match found for {raw!r}")
                clean[k] = str(rec.id)
            else:
                val = coerce(f, raw, tz)
                if val is None:
                    if f["required"]:
                        missing.append(k)
                    continue
                clean[k] = val
        except FieldError as e:
            errors[k] = f"{label_of(f, lang)} {e}"
    if require_all and missing:
        for k in missing:
            errors.setdefault(k, "is required")
    return clean, errors, missing


def weekday_name(d: date) -> str:
    return WEEKDAYS[d.weekday()]


def normalise_weekdays(values) -> set[str]:
    out = set()
    for v in values if isinstance(values, list) else [values]:
        s = str(v).strip()[:3].title()
        if s in WEEKDAYS:
            out.add(s)
    return out


def mask(value) -> str:
    s = str(value)
    if len(s) <= 4:
        return "x" * len(s)
    return s[:2] + "x" * (len(s) - 4) + s[-2:]
