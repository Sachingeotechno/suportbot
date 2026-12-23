"""Data sources (design §10): connection settings (credentials via secrets) + connection test.
Queries live in actions of type external_query."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.run import test_connection
from app.deps import OrgContext, require, tenant_session
from app.errors import AppError, conflict, not_found
from app.models import Action, DataSource, Secret
from app.schemas.datasources import DataSourceCreate, DataSourceOut, DataSourceUpdate, validate_config
from app.security import decrypt_secret
from app.services import audit, bots

router = APIRouter(tags=["data sources"])
Editor = Annotated[OrgContext, Depends(require("editor"))]
Admin = Annotated[OrgContext, Depends(require("org_admin"))]
SECRET_KIND = {"postgres": "db_password", "rest": "api_token"}


async def _secret_id(s: AsyncSession, org_id: UUID, kind: str, name: str | None) -> UUID | None:
    if not name:
        return None
    sec = await s.scalar(select(Secret).where(Secret.org_id == org_id, Secret.name == name))
    if sec is None:
        raise AppError(422, "validation_error", "unknown secret", {"secret": f"no secret named {name!r}"})
    if sec.kind != SECRET_KIND[kind]:
        raise AppError(422, "validation_error", "wrong secret kind", {"secret": f"must be a {SECRET_KIND[kind]} secret"})
    return sec.id


async def _out(s: AsyncSession, ds: DataSource) -> DataSourceOut:
    name = (await s.get(Secret, ds.secret_id)).name if ds.secret_id else None
    return DataSourceOut(id=ds.id, bot_id=ds.bot_id, name=ds.name, kind=ds.kind, description=ds.description, config=ds.config,
                         secret=name, created_at=ds.created_at)


async def _get(s: AsyncSession, org_id: UUID, ds_id: UUID) -> DataSource:
    ds = await s.scalar(select(DataSource).where(DataSource.id == ds_id, DataSource.org_id == org_id))
    if ds is None:
        raise not_found("data source")
    return ds


@router.get("/bots/{bot_id}/datasources", response_model=list[DataSourceOut])
async def list_sources(bot_id: UUID, ctx: Editor):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        rows = (await s.scalars(select(DataSource).where(DataSource.org_id == ctx.org_id,
                                                         (DataSource.bot_id == bot.id) | DataSource.bot_id.is_(None))
                                .order_by(DataSource.name))).all()
        return [await _out(s, d) for d in rows]


@router.post("/bots/{bot_id}/datasources", response_model=DataSourceOut, status_code=201)
async def create_source(bot_id: UUID, body: DataSourceCreate, ctx: Admin):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        if await s.scalar(select(DataSource.id).where(DataSource.org_id == ctx.org_id, DataSource.bot_id == bot.id, DataSource.name == body.name)):
            raise conflict("name already in use", {"name": "already in use"})
        ds = DataSource(org_id=ctx.org_id, bot_id=bot.id, name=body.name, kind=body.kind, description=body.description,
                        config=body.config, secret_id=await _secret_id(s, ctx.org_id, body.kind, body.secret))
        s.add(ds)
        await s.flush()
        await s.refresh(ds)
        await audit.log(s, action="datasource.create", org_id=ctx.org_id, user_id=ctx.user.id, target_type="data_source", target_id=ds.id,
                        diff={"name": ds.name, "kind": ds.kind}, ip=ctx.ip)
        return await _out(s, ds)


@router.patch("/datasources/{ds_id}", response_model=DataSourceOut)
async def update_source(ds_id: UUID, body: DataSourceUpdate, ctx: Admin):
    async with tenant_session(ctx) as s:
        ds = await _get(s, ctx.org_id, ds_id)
        changes = body.model_dump(exclude_unset=True)
        if "config" in changes and changes["config"] is not None:
            try:
                ds.config = validate_config(ds.kind, changes["config"])
            except ValidationError as e:
                raise AppError(422, "validation_error", "invalid config",
                               {"config." + ".".join(str(x) for x in err["loc"]): err["msg"] for err in e.errors()}) from e
        if "description" in changes:
            ds.description = changes["description"]
        if "secret" in changes:
            ds.secret_id = await _secret_id(s, ctx.org_id, ds.kind, changes["secret"])
        await s.flush()
        await audit.log(s, action="datasource.update", org_id=ctx.org_id, user_id=ctx.user.id, target_type="data_source", target_id=ds.id,
                        diff={k: ("changed" if k == "config" else v) for k, v in changes.items()}, ip=ctx.ip)
        return await _out(s, ds)


@router.delete("/datasources/{ds_id}", status_code=204)
async def delete_source(ds_id: UUID, ctx: Admin):
    async with tenant_session(ctx) as s:
        ds = await _get(s, ctx.org_id, ds_id)
        used = (await s.scalars(select(Action.name).where(Action.data_source_id == ds.id))).all()
        if used:
            raise conflict(f"used by actions: {', '.join(used)}; delete those first")
        await s.delete(ds)
        await audit.log(s, action="datasource.delete", org_id=ctx.org_id, user_id=ctx.user.id, target_type="data_source", target_id=ds_id,
                        diff={"name": ds.name}, ip=ctx.ip)


@router.post("/datasources/{ds_id}/test")
async def test_source(ds_id: UUID, ctx: Editor):
    async with tenant_session(ctx) as s:
        ds = await _get(s, ctx.org_id, ds_id)
        sec = await s.get(Secret, ds.secret_id) if ds.secret_id else None
        secret = decrypt_secret(sec.ciphertext) if sec else None
        s.expunge(ds)
    return await test_connection(ds, secret)
