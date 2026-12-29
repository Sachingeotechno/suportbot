from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.deps import OrgContext, require, tenant_session
from app.models import Bot, BotVersion
from app.schemas.bots import BotCreate, BotOut, BotUpdate, BotVersionOut
from app.schemas.common import Page
from app.schemas.orgs import SLUG
from app.services import audit, bots, knowledge, templates

router = APIRouter(prefix="/bots", tags=["bots"])
Viewer = Annotated[OrgContext, Depends(require("viewer"))]
Editor = Annotated[OrgContext, Depends(require("editor"))]


@router.get("", response_model=Page[BotOut])
async def list_bots(ctx: Viewer, page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=100)):
    async with tenant_session(ctx) as s:
        q = select(Bot).where(Bot.org_id == ctx.org_id)
        total = await s.scalar(select(func.count()).select_from(q.subquery()))
        rows = (await s.scalars(q.order_by(Bot.name).offset((page - 1) * size).limit(size))).all()
        return Page(items=[await bots.bot_out(s, b) for b in rows], total=total, page=page, size=size)


@router.post("", response_model=BotOut, status_code=201)
async def create_bot(body: BotCreate, ctx: Editor):
    async with tenant_session(ctx) as s:
        bot = await bots.create_bot(s, org_id=ctx.org_id, name=body.name, slug=body.slug, config=body.config.model_dump(mode="json"), actor=ctx.user.id, ip=ctx.ip)
        return await bots.bot_out(s, bot)


class FromTemplateIn(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=120)
    slug: str | None = Field(None, min_length=2, max_length=60, pattern=SLUG)
    config: dict | None = None  # partial config merged over the template's (e.g. llm provider / secret)
    sample_data: bool = True


@router.get("/templates")
async def list_templates(ctx: Viewer):
    return templates.list_templates()


@router.post("/from-template/{template_key}", response_model=BotOut, status_code=201)
async def from_template(template_key: str, body: FromTemplateIn, ctx: Editor):
    async with tenant_session(ctx) as s:
        bot = await templates.create_from_template(s, org_id=ctx.org_id, key=template_key, name=body.name, slug=body.slug,
                                                   config=body.config, sample_data=body.sample_data, actor=ctx.user.id, ip=ctx.ip)
        return await bots.bot_out(s, bot)


class ImportIn(BaseModel):
    data: dict = Field(description="A bot export (GET /bots/{id}/export) or template JSON")
    name: str | None = Field(None, min_length=2, max_length=120)
    slug: str | None = Field(None, min_length=2, max_length=60, pattern=SLUG)
    sample_data: bool = True


@router.post("/import", status_code=201)
async def import_bot(body: ImportIn, ctx: Editor):
    async with tenant_session(ctx) as s:
        bot, notes = await templates.import_bot(s, body.data, org_id=ctx.org_id, name=body.name, slug=body.slug,
                                                sample_data=body.sample_data, actor=ctx.user.id, ip=ctx.ip)
        return {"bot": await bots.bot_out(s, bot), "notes": notes}


@router.get("/{bot_id}/export")
async def export_bot(bot_id: UUID, ctx: Editor, records: bool = False):
    """Bot JSON (draft config, entities, actions, Q&A/URL knowledge). records=true adds catalogue
    rows (entities without a token field), without PII fields — org admins only."""
    if records and not ctx.has("org_admin"):
        from app.errors import forbidden

        raise forbidden("exporting records requires org_admin")
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        data = await templates.export_bot(s, bot, include_records=records)
        await audit.log(s, action="bot.export", org_id=ctx.org_id, user_id=ctx.user.id, target_type="bot", target_id=bot.id,
                        diff={"records": records}, ip=ctx.ip)
        return data


@router.get("/{bot_id}", response_model=BotOut)
async def get_bot(bot_id: UUID, ctx: Viewer):
    async with tenant_session(ctx) as s:
        return await bots.bot_out(s, await bots.get_bot(s, ctx.org_id, bot_id))


@router.patch("/{bot_id}", response_model=BotOut)
async def update_bot(bot_id: UUID, body: BotUpdate, ctx: Editor):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        bot, reindex = await bots.update_bot(s, bot, changes=body.model_dump(exclude_unset=True), actor=ctx.user.id, ip=ctx.ip)
        if reindex:
            await knowledge.reindex_bot(s, ctx.org_id, bot.id, only_failed=reindex == "failed")
        return await bots.bot_out(s, bot)


@router.delete("/{bot_id}", status_code=204)
async def delete_bot(bot_id: UUID, ctx: Editor):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        bot.published_version_id = None  # break the bots <-> bot_versions cycle before delete
        await s.flush()
        await s.delete(bot)
        await audit.log(s, action="bot.delete", org_id=ctx.org_id, user_id=ctx.user.id, target_type="bot", target_id=bot_id, diff={"slug": bot.slug}, ip=ctx.ip)


@router.post("/{bot_id}/publish", response_model=BotVersionOut, status_code=201)
async def publish(bot_id: UUID, ctx: Editor):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        v = await bots.publish(s, bot, actor=ctx.user.id, ip=ctx.ip)
        return BotVersionOut(id=v.id, version=v.version, published_by=v.published_by, published_at=v.published_at, is_live=True)


@router.get("/{bot_id}/versions", response_model=list[BotVersionOut])
async def versions(bot_id: UUID, ctx: Viewer):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        rows = (await s.scalars(select(BotVersion).where(BotVersion.bot_id == bot.id).order_by(BotVersion.version.desc()))).all()
        return [BotVersionOut(id=v.id, version=v.version, published_by=v.published_by, published_at=v.published_at, is_live=v.id == bot.published_version_id) for v in rows]


@router.post("/{bot_id}/versions/{version}/rollback", response_model=BotVersionOut, status_code=201)
async def rollback(bot_id: UUID, version: int, ctx: Editor):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        v = await bots.rollback(s, bot, version, actor=ctx.user.id, ip=ctx.ip)
        return BotVersionOut(id=v.id, version=v.version, published_by=v.published_by, published_at=v.published_at, is_live=True)
