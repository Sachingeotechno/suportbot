"""Request context: current user, current org + role, and the tenant-scoped DB session.

Org selection: routes under /orgs/{org_id}/... take the org from the path; every other
org-scoped route takes it from the `X-Org-Id` header.
"""

from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from app.db import session_scope
from app.errors import AppError, forbidden
from app.models import Membership, Organization, User
from app.security import decode_access_token

ROLE_RANK = {"viewer": 1, "operator": 2, "editor": 3, "org_admin": 4, "super_admin": 5}
ROLES = ("org_admin", "editor", "operator", "viewer")

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class OrgContext:
    user: User
    org_id: UUID
    role: str  # one of ROLES, or 'super_admin' for platform admins without membership
    ip: str | None

    def has(self, min_role: str) -> bool:
        return ROLE_RANK[self.role] >= ROLE_RANK[min_role]


def client_ip(request: Request) -> str | None:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else None


async def current_user(creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> User:
    if creds is None:
        raise AppError(401, "unauthorized", "missing bearer token")
    user_id = decode_access_token(creds.credentials)
    if user_id is None:
        raise AppError(401, "unauthorized", "invalid or expired token")
    async with session_scope(user_id=user_id) as s:
        user = await s.get(User, user_id)
    if user is None or not user.is_active:
        raise AppError(401, "unauthorized", "user not found or inactive")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


async def resolve_org_context(user: User, org_id: UUID, ip: str | None) -> OrgContext:
    if user.is_super_admin:
        async with session_scope(bypass=True) as s:
            if await s.get(Organization, org_id) is None:
                raise AppError(404, "not_found", "organization not found")
        return OrgContext(user=user, org_id=org_id, role="super_admin", ip=ip)
    async with session_scope(user_id=user.id) as s:
        row = (await s.execute(
            select(Membership.role, Organization.status).join(Organization, Organization.id == Membership.org_id)
            .where(Membership.user_id == user.id, Membership.org_id == org_id)
        )).first()
    if row is None:
        # Same answer whether the org exists or not: no tenant enumeration.
        raise forbidden("not a member of this organization")
    role, status = row
    if status == "suspended":
        raise AppError(403, "org_suspended", "This organization has been suspended by the platform administrator.")
    return OrgContext(user=user, org_id=org_id, role=role, ip=ip)


async def org_from_header(
    request: Request, user: CurrentUser, x_org_id: Annotated[UUID | None, Header()] = None
) -> OrgContext:
    if x_org_id is None:
        raise AppError(400, "org_required", "X-Org-Id header is required")
    return await resolve_org_context(user, x_org_id, client_ip(request))


async def org_from_path(request: Request, user: CurrentUser, org_id: UUID) -> OrgContext:
    return await resolve_org_context(user, org_id, client_ip(request))


def require(min_role: str, *, source: str = "header"):
    """Dependency factory: resolve the org context and enforce a minimum role."""
    base = org_from_header if source == "header" else org_from_path

    async def _dep(ctx: Annotated[OrgContext, Depends(base)]) -> OrgContext:
        if not ctx.has(min_role):
            raise forbidden(f"requires role {min_role}")
        return ctx

    return _dep


def require_super_admin(user: CurrentUser) -> User:
    if not user.is_super_admin:
        raise forbidden("super admin only")
    return user


def tenant_session(ctx: OrgContext):
    """Transaction scoped to the context's org (RLS-enforced). Use as `async with`."""
    return session_scope(org_id=ctx.org_id, user_id=ctx.user.id)
