"""Entities, fields and records (design §10 Entities / Records)."""

import json
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select

from app.config import get_settings
from app.deps import OrgContext, require, tenant_session
from app.errors import AppError, forbidden
from app.models import Entity
from app.schemas.common import Page
from app.schemas.entities import (EntityCreate, EntityOut, EntityUpdate, FieldCreate, FieldOut, FieldUpdate, ImportResult,
                                  RecordIn, RecordOut, RecordPatch, ReorderIn)
from app.services import audit, bots, entities, records
from app.services.fields import load_entities

router = APIRouter(tags=["entities"])
Viewer = Annotated[OrgContext, Depends(require("viewer"))]
Operator = Annotated[OrgContext, Depends(require("operator"))]
Editor = Annotated[OrgContext, Depends(require("editor"))]


def _dump(model, **kw) -> dict:
    d = model.model_dump(mode="python", **kw)
    if "validation" in d and d["validation"] is not None:
        d["validation"] = {k: v for k, v in d["validation"].items() if v not in (None, False)}
    return d


# ---------- entities ----------

@router.get("/bots/{bot_id}/entities", response_model=list[EntityOut])
async def list_entities(bot_id: UUID, ctx: Viewer):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        rows = (await s.scalars(select(Entity).where(Entity.bot_id == bot.id).order_by(Entity.created_at, Entity.key))).all()
        return [await entities.entity_out(s, e) for e in rows]


@router.post("/bots/{bot_id}/entities", response_model=EntityOut, status_code=201)
async def create_entity(bot_id: UUID, body: EntityCreate, ctx: Editor):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        data = body.model_dump(mode="python", exclude={"fields"})
        data["fields"] = [_dump(f) for f in body.fields]
        e = await entities.create_entity(s, bot, data, actor=ctx.user.id, ip=ctx.ip)
        return await entities.entity_out(s, e)


@router.get("/entities/{entity_id}", response_model=EntityOut)
async def get_entity(entity_id: UUID, ctx: Viewer):
    async with tenant_session(ctx) as s:
        return await entities.entity_out(s, await entities.get_entity(s, ctx.org_id, entity_id))


@router.patch("/entities/{entity_id}", response_model=EntityOut)
async def update_entity(entity_id: UUID, body: EntityUpdate, ctx: Editor):
    async with tenant_session(ctx) as s:
        e = await entities.get_entity(s, ctx.org_id, entity_id)
        e = await entities.update_entity(s, e, body.model_dump(exclude_unset=True), actor=ctx.user.id, ip=ctx.ip)
        return await entities.entity_out(s, e)


@router.delete("/entities/{entity_id}", status_code=204)
async def delete_entity(entity_id: UUID, ctx: Editor):
    async with tenant_session(ctx) as s:
        await entities.delete_entity(s, await entities.get_entity(s, ctx.org_id, entity_id), actor=ctx.user.id, ip=ctx.ip)


@router.post("/entities/{entity_id}/fields", response_model=FieldOut, status_code=201)
async def add_field(entity_id: UUID, body: FieldCreate, ctx: Editor):
    async with tenant_session(ctx) as s:
        e = await entities.get_entity(s, ctx.org_id, entity_id)
        return await entities.add_field(s, e, _dump(body), actor=ctx.user.id, ip=ctx.ip)


@router.patch("/fields/{field_id}", response_model=FieldOut)
async def update_field(field_id: UUID, body: FieldUpdate, ctx: Editor):
    async with tenant_session(ctx) as s:
        f, e = await entities.get_field(s, ctx.org_id, field_id)
        return await entities.update_field(s, f, e, _dump(body, exclude_unset=True), actor=ctx.user.id, ip=ctx.ip)


@router.delete("/fields/{field_id}", status_code=204)
async def delete_field(field_id: UUID, ctx: Editor):
    async with tenant_session(ctx) as s:
        f, e = await entities.get_field(s, ctx.org_id, field_id)
        await entities.delete_field(s, f, e, actor=ctx.user.id, ip=ctx.ip)


@router.post("/entities/{entity_id}/fields/reorder", response_model=EntityOut)
async def reorder_fields(entity_id: UUID, body: ReorderIn, ctx: Editor):
    async with tenant_session(ctx) as s:
        e = await entities.get_entity(s, ctx.org_id, entity_id)
        await entities.reorder(s, e, body.field_ids, actor=ctx.user.id, ip=ctx.ip)
        await s.flush()
        return await entities.entity_out(s, e)


# ---------- records ----------

def _field_filters(request: Request) -> dict[str, str]:
    return {k[2:]: v for k, v in request.query_params.items() if k.startswith("f.") and v != ""}


async def _ctx(s, ctx: OrgContext, entity_id: UUID):
    row = await entities.get_entity(s, ctx.org_id, entity_id)
    all_ents = await load_entities(s, row.bot_id)
    by_id = {e["id"]: e for e in all_ents}
    return row, by_id[str(row.id)], by_id, await entities.bot_tz(s, row.bot_id)


@router.get("/entities/{entity_id}/records", response_model=Page[RecordOut])
async def list_records(entity_id: UUID, request: Request, ctx: Viewer, q: str | None = None, status: str | None = None,
                       from_: Annotated[date | None, Query(alias="from")] = None, to: date | None = None,
                       page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=100)):
    async with tenant_session(ctx) as s:
        row, ent, by_id, _ = await _ctx(s, ctx, entity_id)
        stmt = records.filtered(ent, row.id, q=q, status=status, date_from=from_, date_to=to, field_filters=_field_filters(request))
        total = await s.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = (await s.scalars(stmt.order_by(records.Record.created_at.desc()).offset((page - 1) * size).limit(size))).all()
        labels = await records.reference_labels(s, ent, list(rows), by_id)
        return Page(items=[records.record_out(ent, r, labels) for r in rows], total=total, page=page, size=size)


@router.post("/entities/{entity_id}/records", response_model=RecordOut, status_code=201)
async def create_record(entity_id: UUID, body: RecordIn, ctx: Operator):
    async with tenant_session(ctx) as s:
        row, ent, by_id, tz = await _ctx(s, ctx, entity_id)
        rec = await records.create(s, row, ent, body.data, tz=tz, actor=ctx.user.id, ip=ctx.ip)
        return records.record_out(ent, rec, await records.reference_labels(s, ent, [rec], by_id))


@router.get("/records/{record_id}", response_model=RecordOut)
async def get_record(record_id: UUID, ctx: Viewer):
    async with tenant_session(ctx) as s:
        rec = await records.get_record(s, ctx.org_id, record_id)
        _, ent, by_id, _ = await _ctx(s, ctx, rec.entity_id)
        return records.record_out(ent, rec, await records.reference_labels(s, ent, [rec], by_id))


@router.patch("/records/{record_id}", response_model=RecordOut)
async def patch_record(record_id: UUID, body: RecordPatch, ctx: Operator):
    async with tenant_session(ctx) as s:
        rec = await records.get_record(s, ctx.org_id, record_id)
        _, ent, by_id, tz = await _ctx(s, ctx, rec.entity_id)
        rec = await records.patch(s, rec, ent, body.data, tz=tz, actor=ctx.user.id, ip=ctx.ip)
        return records.record_out(ent, rec, await records.reference_labels(s, ent, [rec], by_id))


@router.delete("/records/{record_id}", status_code=204)
async def delete_record(record_id: UUID, ctx: Editor):
    async with tenant_session(ctx) as s:
        rec = await records.get_record(s, ctx.org_id, record_id)
        await s.delete(rec)
        await audit.log(s, action="record.delete", org_id=ctx.org_id, user_id=ctx.user.id, target_type="record", target_id=rec.id,
                        diff={"ref_code": rec.ref_code}, ip=ctx.ip)


@router.post("/entities/{entity_id}/import", response_model=ImportResult)
async def import_records(entity_id: UUID, ctx: Editor, file: UploadFile = File(...), mapping: str | None = Form(None),
                         dry_run: bool = Form(False)):
    content = await file.read(get_settings().max_upload_mb * 1024 * 1024 + 1)
    if len(content) > get_settings().max_upload_mb * 1024 * 1024:
        raise AppError(413, "too_large", f"file is larger than {get_settings().max_upload_mb} MB")
    try:
        mp = json.loads(mapping) if mapping else None
        if mp is not None and not isinstance(mp, dict):
            raise ValueError
    except ValueError as e:
        raise AppError(422, "validation_error", "mapping must be a JSON object {column: field_key}", {"mapping": "invalid JSON"}) from e
    rows = records.read_table(file.filename or "", content)
    async with tenant_session(ctx) as s:
        row, ent, by_id, tz = await _ctx(s, ctx, entity_id)
        return await records.import_rows(s, row, ent, rows, mp, tz=tz, dry_run=dry_run, actor=ctx.user.id, ip=ctx.ip, entities_by_id=by_id)


@router.get("/entities/{entity_id}/export")
async def export_records(entity_id: UUID, request: Request, ctx: Viewer, format: Literal["csv", "xlsx"] = "csv",
                         include_pii: bool = False, q: str | None = None, status: str | None = None):
    if include_pii and not ctx.has("org_admin"):
        raise forbidden("exporting PII requires org_admin")
    async with tenant_session(ctx) as s:
        row, ent, by_id, _ = await _ctx(s, ctx, entity_id)
        stmt = records.filtered(ent, row.id, q=q, status=status, date_from=None, date_to=None, field_filters=_field_filters(request))
        rows = (await s.scalars(stmt.order_by(records.Record.created_at.desc()).limit(50_000))).all()
        labels = await records.reference_labels(s, ent, list(rows), by_id)
        head, data = records.export_rows(ent, list(rows), labels, include_pii)
        await audit.log(s, action="record.export", org_id=ctx.org_id, user_id=ctx.user.id, target_type="entity", target_id=row.id,
                        diff={"format": format, "rows": len(data), "include_pii": include_pii}, ip=ctx.ip)
    if format == "csv":
        body, mt = records.to_csv(head, data), "text/csv; charset=utf-8"
    else:
        body, mt = records.to_xlsx(ent["key"], head, data), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(body, media_type=mt, headers={"Content-Disposition": f'attachment; filename="{ent["key"]}.{format}"'})
