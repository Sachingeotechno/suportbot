"""Records: admin CRUD, filters, CSV/XLSX import and export (design §5 module 5, §10)."""

import csv
import io
from datetime import date, datetime, time, timedelta
from uuid import UUID

from sqlalchemy import Text, cast, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError, conflict, not_found
from app.models import Entity, Record
from app.services import audit
from app.services.fields import display_key, label_of, mask, validate_data

MAX_IMPORT_ROWS = 5000


def derived(entity: dict, data: dict) -> tuple[str | None, str | None]:
    """records.status mirrors a 'status' field; records.ref_code mirrors the first token field."""
    status = data.get("status") if any(f["key"] == "status" for f in entity["fields"]) else None
    tok = next((f["key"] for f in entity["fields"] if f["type"] == "token"), None)
    return (str(status) if status is not None else None), (str(data[tok]) if tok and data.get(tok) else None)


async def get_record(s: AsyncSession, org_id: UUID, record_id: UUID) -> Record:
    r = await s.scalar(select(Record).where(Record.id == record_id, Record.org_id == org_id))
    if r is None:
        raise not_found("record")
    return r


def _masked(entity: dict, data: dict) -> dict:
    pii = {f["key"] for f in entity["fields"] if f["pii"]}
    return {k: (mask(v) if k in pii and v is not None else v) for k, v in data.items()}


async def save_new(s: AsyncSession, *, entity_row: Entity, entity: dict, data: dict, created_via: str, **extra) -> Record:
    status, ref_code = derived(entity, data)
    rec = Record(org_id=entity_row.org_id, bot_id=entity_row.bot_id, entity_id=entity_row.id, data=data,
                 status=status, ref_code=ref_code, created_via=created_via, **extra)
    s.add(rec)
    try:
        async with s.begin_nested():
            await s.flush()
    except IntegrityError as e:
        raise conflict("a record with this token already exists", {"ref_code": "duplicate"}) from e
    await s.refresh(rec)
    return rec


async def create(s: AsyncSession, entity_row: Entity, entity: dict, raw: dict, *, tz: str, actor: UUID, ip: str | None) -> Record:
    data, errors, _ = await validate_data(s, entity, raw, tz=tz, source="admin")
    if errors:
        raise AppError(422, "validation_error", "invalid record", {f"data.{k}": v for k, v in errors.items()})
    rec = await save_new(s, entity_row=entity_row, entity=entity, data=data, created_via="admin")
    await audit.log(s, action="record.create", org_id=entity_row.org_id, user_id=actor, target_type="record", target_id=rec.id,
                    diff={"entity": entity["key"], "data": _masked(entity, data)}, ip=ip)
    return rec


async def patch(s: AsyncSession, rec: Record, entity: dict, changes: dict, *, tz: str, actor: UUID, ip: str | None) -> Record:
    merged = {**rec.data, **changes}
    data, errors, _ = await validate_data(s, entity, merged, tz=tz, source="admin")
    # Admin edits of old records must not fail on relative date windows (e.g. a past appointment).
    for k in list(errors):
        f = next(f for f in entity["fields"] if f["key"] == k)
        if f["type"] == "date" and k not in changes:
            data[k] = rec.data.get(k)
            errors.pop(k)
    if errors:
        raise AppError(422, "validation_error", "invalid record", {f"data.{k}": v for k, v in errors.items()})
    known = {f["key"] for f in entity["fields"]}
    data.update({k: v for k, v in rec.data.items() if k not in known})  # keep values of deleted fields
    rec.data = data
    rec.status, rec.ref_code = derived(entity, data)
    try:
        async with s.begin_nested():
            await s.flush()
    except IntegrityError as e:
        raise conflict("a record with this token already exists", {"ref_code": "duplicate"}) from e
    await audit.log(s, action="record.update", org_id=rec.org_id, user_id=actor, target_type="record", target_id=rec.id,
                    diff={"entity": entity["key"], "changes": _masked(entity, {k: data.get(k) for k in changes})}, ip=ip)
    await s.refresh(rec)
    return rec


# ---------- listing ----------

def filtered(entity: dict, entity_id: UUID, *, q: str | None, status: str | None, date_from: date | None,
             date_to: date | None, field_filters: dict[str, str]):
    stmt = select(Record).where(Record.entity_id == entity_id)
    if q:
        stmt = stmt.where(or_(cast(Record.data, Text).ilike(f"%{q}%"), Record.ref_code.ilike(f"%{q}%")))
    if status:
        stmt = stmt.where(Record.status == status)
    if date_from:
        stmt = stmt.where(Record.created_at >= datetime.combine(date_from, time.min))
    if date_to:
        stmt = stmt.where(Record.created_at < datetime.combine(date_to + timedelta(days=1), time.min))
    known = {f["key"]: f for f in entity["fields"]}
    for k, v in field_filters.items():
        if k not in known:
            raise AppError(422, "validation_error", f"unknown field filter {k}", {f"f.{k}": "unknown field"})
        if known[k]["type"] == "enum" and (known[k].get("validation") or {}).get("multiple"):
            stmt = stmt.where(Record.data[k].contains([v]))
        else:
            stmt = stmt.where(func.lower(Record.data[k].astext) == v.lower())
    return stmt


async def reference_labels(s: AsyncSession, entity: dict, records: list[Record], entities_by_id: dict) -> dict[str, str]:
    """{record_id: label} for every referenced record in `records` (one query per ref entity)."""
    out: dict[str, str] = {}
    for f in entity["fields"]:
        if f["type"] != "reference" or not f["ref_entity_id"]:
            continue
        ids = set()
        for r in records:
            try:
                ids.add(UUID(str(r.data.get(f["key"]))))
            except ValueError:
                pass
        if not ids:
            continue
        ref = entities_by_id.get(f["ref_entity_id"])
        dk = display_key(ref) if ref else None
        for rr in (await s.scalars(select(Record).where(Record.id.in_(ids)))).all():
            out[str(rr.id)] = str(rr.data.get(dk) if dk else rr.ref_code or rr.id)
    return out


def record_out(entity: dict, r: Record, labels: dict[str, str]) -> dict:
    display = {f["key"]: labels.get(str(r.data.get(f["key"])), r.data.get(f["key"])) for f in entity["fields"] if f["type"] == "reference" and r.data.get(f["key"])}
    return {"id": r.id, "entity_id": r.entity_id, "data": r.data, "display": display, "status": r.status, "ref_code": r.ref_code,
            "created_via": r.created_via, "created_at": r.created_at, "updated_at": r.updated_at}


# ---------- import ----------

def read_table(filename: str, content: bytes) -> list[dict]:
    name = filename.lower()
    if name.endswith(".csv"):
        text = content.decode("utf-8-sig", errors="replace")
        return [dict(r) for r in csv.DictReader(io.StringIO(text))]
    if name.endswith(".xlsx"):
        from openpyxl import load_workbook

        try:
            wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception as e:
            raise AppError(422, "invalid_file", "could not read the XLSX file") from e
        rows = list(wb.worksheets[0].iter_rows(values_only=True))
        if not rows:
            return []
        head = [str(h).strip() if h is not None else "" for h in rows[0]]
        out = []
        for row in rows[1:]:
            if all(v is None or str(v).strip() == "" for v in row):
                continue
            out.append({head[i]: (v.isoformat() if isinstance(v, (date, datetime)) else v) for i, v in enumerate(row) if i < len(head) and head[i]})
        return out
    raise AppError(422, "invalid_file", "upload a .csv or .xlsx file")


async def import_rows(s: AsyncSession, entity_row: Entity, entity: dict, rows: list[dict], mapping: dict[str, str] | None,
                      *, tz: str, dry_run: bool, actor: UUID, ip: str | None, entities_by_id: dict) -> dict:
    if len(rows) > MAX_IMPORT_ROWS:
        raise AppError(422, "too_many_rows", f"at most {MAX_IMPORT_ROWS} rows per import")
    keys = {f["key"] for f in entity["fields"]}
    labels = {label_of(f).strip().lower(): f["key"] for f in entity["fields"]}
    if mapping is None:  # auto-map by key or English label
        cols = rows[0].keys() if rows else []
        mapping = {c: (c if c in keys else labels.get(str(c).strip().lower())) for c in cols}
        mapping = {c: k for c, k in mapping.items() if k}
    bad = {c: k for c, k in mapping.items() if k not in keys}
    if bad:
        raise AppError(422, "validation_error", "mapping points to unknown fields", {f"mapping.{c}": "unknown field" for c in bad})
    created, errors = 0, []
    for i, row in enumerate(rows, start=2):  # row 1 is the header
        raw = {k: row.get(c) for c, k in mapping.items() if row.get(c) not in (None, "")}
        data, errs, _ = await validate_data(s, entity, raw, tz=tz, source="import", entities_by_id=entities_by_id)
        if errs:
            errors.append({"row": i, "errors": errs})
            continue
        if not dry_run:
            try:
                await save_new(s, entity_row=entity_row, entity=entity, data=data, created_via="import")
            except AppError as e:
                errors.append({"row": i, "errors": {"_": e.message}})
                continue
        created += 1
    if not dry_run:
        await audit.log(s, action="record.import", org_id=entity_row.org_id, user_id=actor, target_type="entity", target_id=entity_row.id,
                        diff={"created": created, "errors": len(errors)}, ip=ip)
    return {"created": created, "errors": errors[:200], "dry_run": dry_run}


# ---------- export ----------

def export_rows(entity: dict, records: list[Record], labels: dict[str, str], include_pii: bool) -> tuple[list[str], list[list]]:
    fields = entity["fields"]
    head = ["ref_code", "status", "created_at"] + [f["key"] for f in fields if f["type"] != "token"]
    out = []
    for r in records:
        row = [r.ref_code or "", r.status or "", r.created_at.isoformat()]
        for f in fields:
            if f["type"] == "token":
                continue
            v = r.data.get(f["key"])
            if f["type"] == "reference" and v:
                v = labels.get(str(v), v)
            if isinstance(v, list):
                v = ", ".join(map(str, v))
            if f["pii"] and not include_pii and v is not None:
                v = mask(v)
            row.append("" if v is None else v)
        out.append(row)
    return head, out


def to_csv(head: list[str], rows: list[list]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(head)
    for r in rows:
        # Neutralise spreadsheet formulas (CSV injection).
        w.writerow([("'" + v) if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v for v in r])
    return ("﻿" + buf.getvalue()).encode()


def to_xlsx(title: str, head: list[str], rows: list[list]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook(write_only=True)
    ws = wb.create_sheet(title[:31] or "records")
    ws.append(head)
    for r in rows:
        ws.append([("'" + v) if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v for v in r])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
