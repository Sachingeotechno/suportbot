"""Platform user directory for super admins: every user, their organizations, roles and activity."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update

from app.db import session_scope
from app.deps import client_ip, require_super_admin
from app.errors import AppError, not_found
from app.models import AuditLog, Bot, Membership, Organization, RefreshToken, User
from app.api.admin.platform import ActivityRow, activity_rows
from app.schemas.common import Email, Page
from app.security import generate_temp_password, hash_password

router = APIRouter(prefix="/users", tags=["users"])
Super = Annotated[User, Depends(require_super_admin)]


class UserOrg(BaseModel):
    org_id: UUID
    org_name: str
    org_slug: str
    role: str
    bots: int


class UserRow(BaseModel):
    id: UUID
    email: str
    full_name: str | None
    is_active: bool
    is_super_admin: bool
    totp_enabled: bool
    created_at: datetime
    last_login_at: datetime | None
    signed_up_self: bool
    orgs: list[UserOrg]


class UserDetail(UserRow):
    activity: list[ActivityRow]


class UserPatch(BaseModel):
    is_active: bool | None = None
    full_name: str | None = Field(None, min_length=1, max_length=100)
    email: Email | None = None


class TempPassword(BaseModel):
    temp_password: str


async def _rows(s, users: list[User]) -> list[dict]:
    ids = [u.id for u in users]
    if not ids:
        return []
    bot_counts = select(Bot.org_id, func.count().label("n")).group_by(Bot.org_id).subquery()
    orgs = (await s.execute(
        select(Membership.user_id, Membership.role, Organization.id, Organization.name, Organization.slug, func.coalesce(bot_counts.c.n, 0))
        .join(Organization, Organization.id == Membership.org_id)
        .outerjoin(bot_counts, bot_counts.c.org_id == Organization.id)
        .where(Membership.user_id.in_(ids)).order_by(Organization.name)
    )).all()
    logins = dict((await s.execute(
        select(AuditLog.user_id, func.max(AuditLog.created_at)).where(AuditLog.user_id.in_(ids), AuditLog.action == "auth.login")
        .group_by(AuditLog.user_id)
    )).all())
    self_signed = set(await s.scalars(select(AuditLog.user_id).where(AuditLog.user_id.in_(ids), AuditLog.action == "auth.signup")))
    by_user: dict = {}
    for uid, role, oid, name, slug, n in orgs:
        by_user.setdefault(uid, []).append({"org_id": oid, "org_name": name, "org_slug": slug, "role": role, "bots": n})
    return [{"id": u.id, "email": u.email, "full_name": u.full_name, "is_active": u.is_active, "is_super_admin": u.is_super_admin,
             "totp_enabled": u.totp_enabled, "created_at": u.created_at, "last_login_at": logins.get(u.id),
             "signed_up_self": u.id in self_signed, "orgs": by_user.get(u.id, [])} for u in users]


@router.get("", response_model=Page[UserRow])
async def list_users(user: Super, q: str | None = Query(None, max_length=120),
                     page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=100)):
    async with session_scope(user_id=user.id, bypass=True) as s:
        query = select(User)
        if q:
            like = f"%{q.strip()}%"
            in_org = select(Membership.user_id).join(Organization, Organization.id == Membership.org_id).where(Organization.name.ilike(like))
            query = query.where(or_(User.email.ilike(like), User.full_name.ilike(like), User.id.in_(in_org)))
        total = await s.scalar(select(func.count()).select_from(query.subquery()))
        users = (await s.scalars(query.order_by(User.created_at.desc()).offset((page - 1) * size).limit(size))).all()
        return Page(items=await _rows(s, list(users)), total=total, page=page, size=size)


@router.get("/{user_id}", response_model=UserDetail)
async def get_user(user_id: UUID, user: Super):
    async with session_scope(user_id=user.id, bypass=True) as s:
        u = await s.get(User, user_id)
        if u is None:
            raise not_found("user")
        row = (await _rows(s, [u]))[0]
        acts = (await s.scalars(select(AuditLog).where(AuditLog.user_id == user_id).order_by(AuditLog.id.desc()).limit(25))).all()
        return {**row, "activity": await activity_rows(s, list(acts))}


@router.patch("/{user_id}", response_model=UserRow)
async def update_user(user_id: UUID, body: UserPatch, user: Super, request: Request):
    """Block or unblock a user (blocking signs them out everywhere), or correct their name or email (decision 90)."""
    from app.services import audit
    from app.services.auth import email_taken

    ip = client_ip(request)
    async with session_scope(user_id=user.id, bypass=True) as s:
        u = await s.get(User, user_id)
        if u is None:
            raise not_found("user")
        if body.is_active is not None and u.is_active != body.is_active:
            if u.is_super_admin:
                raise AppError(403, "forbidden", "a super admin cannot be blocked here")
            u.is_active = body.is_active
            if not body.is_active:
                await s.execute(update(RefreshToken).where(RefreshToken.user_id == u.id, RefreshToken.revoked_at.is_(None))
                                .values(revoked_at=datetime.now(UTC)))
            await audit.log(s, action="user.unblock" if body.is_active else "user.block", org_id=None, user_id=user.id,
                            target_type="user", target_id=u.id, diff={"is_active": body.is_active}, ip=ip)
        diff: dict = {}
        if body.full_name is not None and body.full_name.strip() != (u.full_name or ""):
            diff["full_name"] = [u.full_name, body.full_name.strip()]
            u.full_name = body.full_name.strip()
        if body.email is not None and body.email.lower() != u.email:
            if await email_taken(s, body.email, u.id):
                raise AppError(409, "conflict", "another account already uses this email", {"email": "already in use"})
            diff["email"] = [u.email, body.email.lower()]
            u.email = body.email.lower()
        if diff:
            await audit.log(s, action="user.update", org_id=None, user_id=user.id, target_type="user", target_id=u.id, diff=diff, ip=ip)
        await s.flush()
        return (await _rows(s, [u]))[0]


@router.post("/{user_id}/reset-password", response_model=TempPassword)
async def reset_user_password(user_id: UUID, user: Super, request: Request):
    """New temporary password for any user (shown once); signs them out everywhere. Not for super admins."""
    from app.services import audit

    async with session_scope(user_id=user.id, bypass=True) as s:
        u = await s.get(User, user_id)
        if u is None:
            raise not_found("user")
        if u.is_super_admin:
            raise AppError(403, "forbidden", "a super admin changes their own password under My account")
        temp = generate_temp_password()
        u.password_hash = hash_password(temp)
        await s.execute(update(RefreshToken).where(RefreshToken.user_id == u.id, RefreshToken.revoked_at.is_(None))
                        .values(revoked_at=datetime.now(UTC)))
        await audit.log(s, action="user.password_reset", org_id=None, user_id=user.id, target_type="user", target_id=u.id,
                        ip=client_ip(request))
        return TempPassword(temp_password=temp)
