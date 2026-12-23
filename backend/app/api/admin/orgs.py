from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select

from app.config import get_settings
from app.db import session_scope
from app.deps import CurrentUser, OrgContext, client_ip, require, require_super_admin, tenant_session
from app.models import Membership, Organization, User
from app.schemas.common import Page
from app.schemas.orgs import MemberCreate, MemberCreated, MemberOut, MemberUpdate, OrgCreate, OrgOut, OrgUpdate, PasswordReset
from app.errors import AppError
from app.services import audit, orgs, usage

router = APIRouter(prefix="/orgs", tags=["orgs"])

Viewer = Annotated[OrgContext, Depends(require("viewer", source="path"))]
OrgAdmin = Annotated[OrgContext, Depends(require("org_admin", source="path"))]


@router.get("", response_model=Page[OrgOut])
async def list_orgs(user: CurrentUser, page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100)):
    # Super admins see every org; everyone else only orgs they belong to (also enforced by RLS).
    async with session_scope(user_id=user.id, bypass=user.is_super_admin) as s:
        q = select(Organization)
        if not user.is_super_admin:
            q = q.join(Membership, Membership.org_id == Organization.id).where(Membership.user_id == user.id)
        total = await s.scalar(select(func.count()).select_from(q.subquery()))
        rows = (await s.scalars(q.order_by(Organization.name).offset((page - 1) * size).limit(size))).all()
    return Page(items=[OrgOut.model_validate(o) for o in rows], total=total, page=page, size=size)


@router.post("", response_model=OrgOut, status_code=201)
async def create_org(body: OrgCreate, request: Request, user: CurrentUser):
    """Super admins create any org. Other users may create their own (they become its org_admin)
    while self-service sign-up is open."""
    if not user.is_super_admin and not get_settings().signup_enabled:
        raise AppError(403, "forbidden", "Only the platform administrator can create organizations.")
    async with session_scope(user_id=user.id, bypass=True) as s:
        org = await orgs.create_org(s, name=body.name, slug=body.slug, settings=body.settings if user.is_super_admin else {},
                                    actor=user.id, ip=client_ip(request))
        if not user.is_super_admin:
            s.add(Membership(user_id=user.id, org_id=org.id, role="org_admin"))
            await s.flush()
        return OrgOut.model_validate(org)


@router.get("/{org_id}", response_model=OrgOut)
async def get_org(ctx: Viewer):
    async with tenant_session(ctx) as s:
        return OrgOut.model_validate(await s.get(Organization, ctx.org_id))


@router.patch("/{org_id}", response_model=OrgOut)
async def update_org(body: OrgUpdate, ctx: OrgAdmin):
    async with tenant_session(ctx) as s:
        org = await s.get(Organization, ctx.org_id)
        changes = body.model_dump(exclude_unset=True)
        if "settings" in changes and changes["settings"] is not None:
            new = changes["settings"]
            old = dict(org.settings or {})
            if "monthly_token_budget" in new and new["monthly_token_budget"] != old.get("monthly_token_budget") and not ctx.user.is_super_admin:
                raise AppError(403, "forbidden", "only a platform super admin can change the monthly token budget",
                               {"settings.monthly_token_budget": "super admin only"})
            merged = {**old, **new}
            changes["settings"] = {k: v for k, v in merged.items() if v is not None}
        elif "settings" in changes:
            changes.pop("settings")
        for k, v in changes.items():
            setattr(org, k, v)
        await audit.log(s, action="org.update", org_id=ctx.org_id, user_id=ctx.user.id, target_type="organization", target_id=org.id, diff=changes, ip=ctx.ip)
        await s.flush()
        return OrgOut.model_validate(org)


@router.get("/{org_id}/usage")
async def org_usage(ctx: Viewer):
    """This month's LLM token usage against the cost budget."""
    async with tenant_session(ctx) as s:
        return await usage.status(s, ctx.org_id)


@router.get("/{org_id}/members", response_model=list[MemberOut])
async def list_members(ctx: Viewer):
    async with tenant_session(ctx) as s:
        return await orgs.list_members(s, ctx.org_id)


@router.post("/{org_id}/members", response_model=MemberCreated, status_code=201)
async def add_member(body: MemberCreate, ctx: OrgAdmin):
    async with tenant_session(ctx) as s:
        return await orgs.add_member(
            s, org_id=ctx.org_id, email=body.email, full_name=body.full_name, role=body.role, password=body.password, actor=ctx.user.id, ip=ctx.ip
        )


@router.patch("/{org_id}/members/{user_id}", response_model=MemberOut)
async def update_member(user_id: UUID, body: MemberUpdate, ctx: OrgAdmin):
    async with tenant_session(ctx) as s:
        return await orgs.update_member(s, org_id=ctx.org_id, user_id=user_id, role=body.role, actor=ctx.user.id, ip=ctx.ip)


@router.delete("/{org_id}/members/{user_id}", status_code=204)
async def remove_member(user_id: UUID, ctx: OrgAdmin):
    async with tenant_session(ctx) as s:
        await orgs.remove_member(s, org_id=ctx.org_id, user_id=user_id, actor=ctx.user.id, ip=ctx.ip)


@router.post("/{org_id}/members/{user_id}/reset-password", response_model=PasswordReset)
async def reset_password(user_id: UUID, ctx: OrgAdmin):
    async with tenant_session(ctx) as s:
        return PasswordReset(temp_password=await orgs.reset_password(s, org_id=ctx.org_id, user_id=user_id, actor=ctx.user.id, ip=ctx.ip))


@router.post("/{org_id}/members/{user_id}/reset-2fa", status_code=204)
async def reset_totp(user_id: UUID, ctx: OrgAdmin):
    async with tenant_session(ctx) as s:
        await orgs.reset_totp(s, org_id=ctx.org_id, user_id=user_id, actor=ctx.user.id, ip=ctx.ip)
