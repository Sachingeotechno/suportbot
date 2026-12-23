from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.api.admin.platform import ActivityRow, activity_rows
from app.db import session_scope
from app.deps import OrgContext, require, tenant_session
from app.models import AuditLog
from app.schemas.common import Page

router = APIRouter(prefix="/audit-logs", tags=["audit"])


@router.get("", response_model=Page[ActivityRow])
async def list_audit_logs(
    ctx: Annotated[OrgContext, Depends(require("org_admin"))],
    action: str | None = None,
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=100),
):
    async with tenant_session(ctx) as s:
        q = select(AuditLog).where(AuditLog.org_id == ctx.org_id)
        if action:
            q = q.where(AuditLog.action.startswith(action))
        total = await s.scalar(select(func.count()).select_from(q.subquery()))
        rows = (await s.scalars(q.order_by(AuditLog.id.desc()).offset((page - 1) * size).limit(size))).all()
    # Names for the actor and target (rows were already limited to this org above, under RLS).
    async with session_scope(user_id=ctx.user.id, bypass=True) as s:
        items = await activity_rows(s, list(rows))
    for i in items:  # an org's admins see "Platform admin", not the super admin's own address
        if i["actor_super"]:
            i["actor_email"], i["actor_name"] = None, "Platform admin"
    return Page(items=items, total=total, page=page, size=size)
