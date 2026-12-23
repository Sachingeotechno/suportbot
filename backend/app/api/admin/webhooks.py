"""Webhook delivery log (notify steps with a URL): list per bot, resend."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.deps import OrgContext, require, tenant_session
from app.errors import not_found
from app.models import Job, WebhookDelivery
from app.schemas.common import Page
from app.services import audit, bots

router = APIRouter(tags=["webhooks"])
Editor = Annotated[OrgContext, Depends(require("editor"))]


def _out(d: WebhookDelivery) -> dict:
    return {"id": str(d.id), "bot_id": str(d.bot_id) if d.bot_id else None, "action_name": d.action_name, "event": d.event, "url": d.url,
            "status": d.status, "attempts": d.attempts, "response_code": d.response_code, "last_error": d.last_error,
            "created_at": d.created_at, "delivered_at": d.delivered_at, "body": d.body}


@router.get("/bots/{bot_id}/webhook-deliveries", response_model=Page[dict])
async def list_deliveries(bot_id: UUID, ctx: Editor, status: str | None = None,
                          page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100)):
    async with tenant_session(ctx) as s:
        await bots.get_bot(s, ctx.org_id, bot_id)
        conds = [WebhookDelivery.org_id == ctx.org_id, WebhookDelivery.bot_id == bot_id]
        if status:
            conds.append(WebhookDelivery.status == status)
        total = await s.scalar(select(func.count()).select_from(WebhookDelivery).where(*conds)) or 0
        rows = (await s.scalars(select(WebhookDelivery).where(*conds).order_by(WebhookDelivery.created_at.desc())
                                .offset((page - 1) * size).limit(size))).all()
        return Page(items=[_out(d) for d in rows], total=total, page=page, size=size)


@router.post("/webhook-deliveries/{delivery_id}/retry", status_code=202)
async def retry(delivery_id: UUID, ctx: Editor):
    """Send again (same delivery id, so the receiver can de-duplicate)."""
    async with tenant_session(ctx) as s:
        d = await s.scalar(select(WebhookDelivery).where(WebhookDelivery.id == delivery_id, WebhookDelivery.org_id == ctx.org_id))
        if d is None:
            raise not_found("delivery")
        d.status, d.attempts, d.last_error = "pending", 0, None
        s.add(Job(kind="notify_webhook", payload={"org_id": str(ctx.org_id), "delivery_id": str(d.id)}))
        await audit.log(s, action="webhook.retry", org_id=ctx.org_id, user_id=ctx.user.id, target_type="webhook_delivery",
                        target_id=d.id, ip=ctx.ip)
        return _out(d)
