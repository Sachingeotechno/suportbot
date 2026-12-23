from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy import select

from app.deps import OrgContext, require, tenant_session
from app.errors import AppError
from app.llm import LLMError
from app.models import KnowledgeSource
from app.rag.retrieve import search
from app.schemas.knowledge import ChunkOut, SearchHit, SearchIn, SourceOut
from app.services import bots, knowledge
from app.services.audit import log as audit_log
from app.services.llm_keys import embedding_provider

router = APIRouter(tags=["knowledge"])
Viewer = Annotated[OrgContext, Depends(require("viewer"))]
Editor = Annotated[OrgContext, Depends(require("editor"))]


@router.get("/bots/{bot_id}/knowledge", response_model=list[SourceOut])
async def list_sources(bot_id: UUID, ctx: Viewer):
    async with tenant_session(ctx) as s:
        await bots.get_bot(s, ctx.org_id, bot_id)
        return (
            await s.scalars(
                select(KnowledgeSource).where(KnowledgeSource.bot_id == bot_id, KnowledgeSource.org_id == ctx.org_id).order_by(KnowledgeSource.created_at.desc())
            )
        ).all()


@router.post("/bots/{bot_id}/knowledge", response_model=SourceOut, status_code=201)
async def create_source(
    bot_id: UUID,
    ctx: Editor,
    kind: Annotated[Literal["file", "url", "qa"], Form()],
    title: Annotated[str | None, Form(max_length=200)] = None,
    file: Annotated[UploadFile | None, File()] = None,
    url: Annotated[str | None, Form(max_length=2000)] = None,
    question: Annotated[str | None, Form(max_length=2000)] = None,
    answer: Annotated[str | None, Form(max_length=5000)] = None,
):
    async with tenant_session(ctx) as s:
        await bots.get_bot(s, ctx.org_id, bot_id)
        return await knowledge.create_source(
            s, org_id=ctx.org_id, bot_id=bot_id, kind=kind, title=title, upload=file, url=url, question=question, answer=answer, actor=ctx.user.id, ip=ctx.ip
        )


@router.get("/knowledge/{source_id}", response_model=SourceOut)
async def get_source(source_id: UUID, ctx: Viewer):
    async with tenant_session(ctx) as s:
        return await knowledge.get_source(s, ctx.org_id, source_id)


@router.delete("/knowledge/{source_id}", status_code=204)
async def delete_source(source_id: UUID, ctx: Editor):
    async with tenant_session(ctx) as s:
        await knowledge.delete_source(s, await knowledge.get_source(s, ctx.org_id, source_id), actor=ctx.user.id, ip=ctx.ip)


@router.post("/knowledge/{source_id}/reindex", response_model=SourceOut)
async def reindex(source_id: UUID, ctx: Editor):
    async with tenant_session(ctx) as s:
        src = await knowledge.get_source(s, ctx.org_id, source_id)
        if src.status in ("queued", "processing"):
            raise AppError(409, "conflict", "this source is already being indexed")
        await knowledge.enqueue_ingest(s, src)
        await audit_log(s, action="knowledge.reindex", org_id=ctx.org_id, user_id=ctx.user.id, target_type="knowledge_source", target_id=src.id, ip=ctx.ip)
        await s.flush()
        await s.refresh(src)
        return src


@router.get("/knowledge/{source_id}/chunks", response_model=list[ChunkOut])
async def chunks(source_id: UUID, ctx: Viewer):
    async with tenant_session(ctx) as s:
        src = await knowledge.get_source(s, ctx.org_id, source_id)
        return await knowledge.list_chunks(s, src.id)


@router.post("/bots/{bot_id}/knowledge/search", response_model=list[SearchHit])
async def test_search(bot_id: UUID, body: SearchIn, ctx: Viewer):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        rag = bot.draft_config["rag"]
        try:
            provider = await embedding_provider(s, ctx.org_id, bot.draft_config)
            hits = await search(s, bot_id=bot.id, query=body.query, provider=provider, top_k=body.top_k or rag["top_k"],
                                min_score=rag["min_score"] if body.min_score is None else body.min_score)
        except LLMError as e:
            raise AppError(502, "llm_error", str(e)) from e
        return [SearchHit(**{k: v for k, v in h.as_debug().items()}) for h in hits]
