"""Analytics (design §10): summary, timeseries, top questions, unanswered (→ Q&A)."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.deps import OrgContext, require, tenant_session
from app.schemas.common import Page
from app.services import analytics, bots

router = APIRouter(tags=["analytics"])
Viewer = Annotated[OrgContext, Depends(require("viewer"))]
Editor = Annotated[OrgContext, Depends(require("editor"))]
From = Annotated[date | None, Query(alias="from")]
To = Annotated[date | None, Query(alias="to")]


class AnswerIn(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    answer: str = Field(min_length=1, max_length=5000)


@router.get("/bots/{bot_id}/analytics/summary")
async def summary(bot_id: UUID, ctx: Viewer, date_from: From = None, date_to: To = None):
    async with tenant_session(ctx) as s:
        return await analytics.summary(s, await bots.get_bot(s, ctx.org_id, bot_id), date_from, date_to)


@router.get("/bots/{bot_id}/analytics/timeseries")
async def timeseries(bot_id: UUID, ctx: Viewer, date_from: From = None, date_to: To = None):
    async with tenant_session(ctx) as s:
        return await analytics.timeseries(s, await bots.get_bot(s, ctx.org_id, bot_id), date_from, date_to)


@router.get("/bots/{bot_id}/analytics/top-questions")
async def top_questions(bot_id: UUID, ctx: Viewer, date_from: From = None, date_to: To = None, limit: int = Query(10, ge=1, le=50)):
    async with tenant_session(ctx) as s:
        return await analytics.top_questions(s, await bots.get_bot(s, ctx.org_id, bot_id), date_from, date_to, limit)


@router.get("/bots/{bot_id}/analytics/unanswered", response_model=Page[dict])
async def unanswered(bot_id: UUID, ctx: Viewer, page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100)):
    async with tenant_session(ctx) as s:
        items, total = await analytics.unanswered(s, await bots.get_bot(s, ctx.org_id, bot_id), page=page, size=size)
    return Page(items=items, total=total, page=page, size=size)


@router.post("/bots/{bot_id}/analytics/unanswered/{message_id}/answer", status_code=201)
async def answer(bot_id: UUID, message_id: int, body: AnswerIn, ctx: Editor):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        src = await analytics.answer_unanswered(s, bot, message_id, question=body.question.strip(), answer=body.answer.strip(),
                                                actor=ctx.user.id, ip=ctx.ip)
        return {"source_id": str(src.id), "status": src.status}


@router.post("/bots/{bot_id}/analytics/unanswered/{message_id}/dismiss", status_code=204)
async def dismiss(bot_id: UUID, message_id: int, ctx: Editor):
    async with tenant_session(ctx) as s:
        await analytics.dismiss_unanswered(s, await bots.get_bot(s, ctx.org_id, bot_id), message_id)
