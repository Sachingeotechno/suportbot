from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import session_scope
from app.errors import AppError, conflict, not_found
from app.models import Membership, Organization, User
from app.security import generate_temp_password, hash_password
from app.services import audit


async def org_active(org_id: UUID) -> bool:
    """False when a super admin has suspended the org: its bots stop answering on every channel."""
    async with session_scope(bypass=True) as s:
        return (await s.scalar(select(Organization.status).where(Organization.id == org_id))) == "active"


async def create_org(s: AsyncSession, *, name: str, slug: str, settings: dict, actor: UUID, ip: str | None) -> Organization:
    if await s.scalar(select(Organization.id).where(Organization.slug == slug)):
        raise conflict("slug already in use", {"slug": "already in use"})
    org = Organization(name=name, slug=slug, settings=settings)
    s.add(org)
    await s.flush()
    await s.refresh(org)
    await audit.log(s, action="org.create", org_id=org.id, user_id=actor, target_type="organization", target_id=org.id, diff={"name": name, "slug": slug}, ip=ip)
    return org


def _member_row(user: User, role: str) -> dict:
    return {"user_id": user.id, "email": user.email, "full_name": user.full_name, "role": role, "is_active": user.is_active}


async def list_members(s: AsyncSession, org_id: UUID) -> list[dict]:
    rows = await s.execute(
        select(User, Membership.role).join(Membership, Membership.user_id == User.id).where(Membership.org_id == org_id).order_by(User.email)
    )
    return [_member_row(u, r) for u, r in rows]


async def add_member(
    s: AsyncSession, *, org_id: UUID, email: str, full_name: str | None, role: str, password: str | None, actor: UUID, ip: str | None
) -> dict:
    email = email.lower()
    temp_password = None
    user = await s.scalar(select(User).where(User.email == email))
    if user is None:
        if password is None:
            temp_password = password = generate_temp_password()
        user = User(email=email, full_name=full_name, password_hash=hash_password(password))
        s.add(user)
        await s.flush()
    elif await s.get(Membership, (user.id, org_id)):
        raise conflict("user is already a member", {"email": "already a member"})
    s.add(Membership(user_id=user.id, org_id=org_id, role=role))
    try:
        await s.flush()
    except IntegrityError as e:
        raise conflict("could not add member") from e
    await audit.log(s, action="member.add", org_id=org_id, user_id=actor, target_type="user", target_id=user.id, diff={"email": email, "role": role}, ip=ip)
    return {**_member_row(user, role), "temp_password": temp_password}


async def _admin_count(s: AsyncSession, org_id: UUID) -> int:
    return await s.scalar(select(func.count()).select_from(Membership).where(Membership.org_id == org_id, Membership.role == "org_admin"))


async def update_member(s: AsyncSession, *, org_id: UUID, user_id: UUID, role: str, actor: UUID, ip: str | None) -> dict:
    m = await s.get(Membership, (user_id, org_id))
    if m is None:
        raise not_found("member")
    if m.role == "org_admin" and role != "org_admin" and await _admin_count(s, org_id) <= 1:
        raise AppError(400, "last_admin", "an organization needs at least one org_admin")
    old = m.role
    m.role = role
    user = await s.get(User, user_id)
    await audit.log(s, action="member.role_change", org_id=org_id, user_id=actor, target_type="user", target_id=user_id, diff={"role": [old, role]}, ip=ip)
    return _member_row(user, role)


async def remove_member(s: AsyncSession, *, org_id: UUID, user_id: UUID, actor: UUID, ip: str | None) -> None:
    m = await s.get(Membership, (user_id, org_id))
    if m is None:
        raise not_found("member")
    if m.role == "org_admin" and await _admin_count(s, org_id) <= 1:
        raise AppError(400, "last_admin", "an organization needs at least one org_admin")
    await s.delete(m)
    await audit.log(s, action="member.remove", org_id=org_id, user_id=actor, target_type="user", target_id=user_id, ip=ip)


async def reset_password(s: AsyncSession, *, org_id: UUID, user_id: UUID, actor: UUID, ip: str | None) -> str:
    if await s.get(Membership, (user_id, org_id)) is None:
        raise not_found("member")
    user = await s.get(User, user_id)
    if user.is_super_admin:
        raise AppError(403, "forbidden", "cannot reset a super admin's password")
    temp = generate_temp_password()
    user.password_hash = hash_password(temp)
    await audit.log(s, action="member.password_reset", org_id=org_id, user_id=actor, target_type="user", target_id=user_id, ip=ip)
    return temp


async def reset_totp(s: AsyncSession, *, org_id: UUID, user_id: UUID, actor: UUID, ip: str | None) -> None:
    """For a member who lost their authenticator device."""
    if await s.get(Membership, (user_id, org_id)) is None:
        raise not_found("member")
    user = await s.get(User, user_id)
    if user.is_super_admin:
        raise AppError(403, "forbidden", "cannot reset a super admin's two-factor login")
    user.totp_enabled, user.totp_secret, user.totp_last_step = False, None, None
    await audit.log(s, action="member.totp_reset", org_id=org_id, user_id=actor, target_type="user", target_id=user_id, ip=ip)
