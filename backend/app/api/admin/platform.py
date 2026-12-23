"""Platform console for super admins: overview numbers, every organization and bot (with suspend,
pause and delete), and the platform-wide activity log with who did what, where and when."""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy import String, cast, delete, func, or_, select

from app.db import session_scope
from app.deps import client_ip, require_super_admin
from app.errors import AppError, not_found
from app.models import AuditLog, Bot, Conversation, Membership, Organization, UsageMonthly, User
from app.schemas.common import Page
from app.services import audit

router = APIRouter(prefix="/platform", tags=["platform"])
Super = Annotated[User, Depends(require_super_admin)]


def _since(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)


# ---- overview ------------------------------------------------------------------------
@router.get("/stats")
async def stats(user: Super):
    async with session_scope(user_id=user.id, bypass=True) as s:
        def count(model, *where):
            return s.scalar(select(func.count()).select_from(model).where(*where))

        return {
            "users": await count(User),
            "blocked_users": await count(User, User.is_active.is_(False)),
            "orgs": await count(Organization),
            "suspended_orgs": await count(Organization, Organization.status == "suspended"),
            "bots": await count(Bot),
            "live_bots": await count(Bot, Bot.status == "live"),
            "signups_7d": await count(AuditLog, AuditLog.action == "auth.signup", AuditLog.created_at >= _since(7)),
            "logins_24h": await count(AuditLog, AuditLog.action == "auth.login", AuditLog.created_at >= _since(1)),
            "failed_logins_24h": await count(AuditLog, AuditLog.action == "auth.login_failed", AuditLog.created_at >= _since(1)),
            "conversations_30d": await count(Conversation, Conversation.last_message_at >= _since(30)),
        }


# ---- organizations ---------------------------------------------------------------------
class PlatformOrg(BaseModel):
    id: UUID
    name: str
    slug: str
    status: str
    created_at: datetime
    members: int
    owners: list[str]
    bots: int
    live_bots: int
    conversations_30d: int
    tokens_month: int


class OrgPatch(BaseModel):
    status: Literal["active", "suspended"]


async def _org_rows(s, orgs: list[Organization]) -> list[dict]:
    ids = [o.id for o in orgs]
    if not ids:
        return []
    members = dict((await s.execute(select(Membership.org_id, func.count()).where(Membership.org_id.in_(ids)).group_by(Membership.org_id))).all())
    owners: dict = {}
    for oid, email in await s.execute(select(Membership.org_id, User.email).join(User, User.id == Membership.user_id)
                                      .where(Membership.org_id.in_(ids), Membership.role == "org_admin").order_by(User.email)):
        owners.setdefault(oid, []).append(email)
    bots = {oid: (n, live) for oid, n, live in await s.execute(
        select(Bot.org_id, func.count(), func.count().filter(Bot.status == "live")).where(Bot.org_id.in_(ids)).group_by(Bot.org_id))}
    convs = dict((await s.execute(select(Conversation.org_id, func.count()).where(Conversation.org_id.in_(ids), Conversation.last_message_at >= _since(30))
                                  .group_by(Conversation.org_id))).all())
    month = date.today().replace(day=1)
    tokens = dict((await s.execute(select(UsageMonthly.org_id, UsageMonthly.tokens_in + UsageMonthly.tokens_out)
                                   .where(UsageMonthly.org_id.in_(ids), UsageMonthly.month == month))).all())
    return [{"id": o.id, "name": o.name, "slug": o.slug, "status": o.status, "created_at": o.created_at,
             "members": members.get(o.id, 0), "owners": owners.get(o.id, []), "bots": bots.get(o.id, (0, 0))[0],
             "live_bots": bots.get(o.id, (0, 0))[1], "conversations_30d": convs.get(o.id, 0), "tokens_month": int(tokens.get(o.id, 0))}
            for o in orgs]


@router.get("/orgs", response_model=Page[PlatformOrg])
async def list_orgs(user: Super, q: str | None = Query(None, max_length=120), status: Literal["active", "suspended"] | None = None,
                    page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=100)):
    async with session_scope(user_id=user.id, bypass=True) as s:
        query = select(Organization)
        if q:
            like = f"%{q.strip()}%"
            owner = select(Membership.org_id).join(User, User.id == Membership.user_id).where(User.email.ilike(like))
            query = query.where(or_(Organization.name.ilike(like), Organization.slug.ilike(like), Organization.id.in_(owner)))
        if status:
            query = query.where(Organization.status == status)
        total = await s.scalar(select(func.count()).select_from(query.subquery()))
        orgs = (await s.scalars(query.order_by(Organization.created_at.desc()).offset((page - 1) * size).limit(size))).all()
        return Page(items=await _org_rows(s, list(orgs)), total=total, page=page, size=size)


@router.patch("/orgs/{org_id}", response_model=PlatformOrg)
async def set_org_status(org_id: UUID, body: OrgPatch, user: Super, request: Request):
    """Suspend: members lose access and the org's bots stop answering on every channel. Resume undoes it."""
    async with session_scope(user_id=user.id, bypass=True) as s:
        org = await s.get(Organization, org_id)
        if org is None:
            raise not_found("organization")
        if org.status != body.status:
            old, org.status = org.status, body.status
            await audit.log(s, action="org.suspend" if body.status == "suspended" else "org.resume", org_id=org.id, user_id=user.id,
                            target_type="organization", target_id=org.id, diff={"name": org.name, "status": [old, body.status]}, ip=client_ip(request))
        await s.flush()
        return (await _org_rows(s, [org]))[0]


@router.delete("/orgs/{org_id}", status_code=204)
async def delete_org(org_id: UUID, user: Super, request: Request, confirm: str = Query(..., description="the org's slug, typed to confirm")):
    """Permanently delete an organization and everything in it (bots, data, conversations). Users stay."""
    async with session_scope(user_id=user.id, bypass=True) as s:
        org = await s.get(Organization, org_id)
        if org is None:
            raise not_found("organization")
        if confirm != org.slug:
            raise AppError(400, "confirm_mismatch", "Type the organization's slug to confirm.", {"confirm": "does not match"})
        bots = (await s.scalars(select(Bot.name).where(Bot.org_id == org.id))).all()
        # Kept after the org is gone: audit_logs has no foreign key to organizations.
        await audit.log(s, action="org.delete", org_id=org.id, user_id=user.id, target_type="organization", target_id=org.id,
                        diff={"name": org.name, "slug": org.slug, "bots": list(bots)}, ip=client_ip(request))
        await s.execute(delete(Organization).where(Organization.id == org.id))


# ---- bots --------------------------------------------------------------------------------
class PlatformBot(BaseModel):
    id: UUID
    name: str
    slug: str
    status: str
    published: bool
    org_id: UUID
    org_name: str
    org_status: str
    created_at: datetime
    updated_at: datetime
    conversations_30d: int
    last_conversation_at: datetime | None


class BotPatch(BaseModel):
    status: Literal["live", "paused"]


async def _bot_rows(s, rows) -> list[dict]:
    ids = [b.id for b, *_ in rows]
    if not ids:
        return []
    conv = {bid: (n, last) for bid, n, last in await s.execute(
        select(Conversation.bot_id, func.count().filter(Conversation.last_message_at >= _since(30)), func.max(Conversation.last_message_at))
        .where(Conversation.bot_id.in_(ids)).group_by(Conversation.bot_id))}
    return [{"id": b.id, "name": b.name, "slug": b.slug, "status": b.status, "published": b.published_version_id is not None,
             "org_id": b.org_id, "org_name": oname, "org_status": ostatus, "created_at": b.created_at, "updated_at": b.updated_at,
             "conversations_30d": conv.get(b.id, (0, None))[0], "last_conversation_at": conv.get(b.id, (0, None))[1]}
            for b, oname, ostatus in rows]


def _bot_query():
    return select(Bot, Organization.name, Organization.status).join(Organization, Organization.id == Bot.org_id)


@router.get("/bots", response_model=Page[PlatformBot])
async def list_bots(user: Super, q: str | None = Query(None, max_length=120), status: Literal["draft", "live", "paused"] | None = None,
                    org_id: UUID | None = None, page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=100)):
    async with session_scope(user_id=user.id, bypass=True) as s:
        query = _bot_query()
        if q:
            like = f"%{q.strip()}%"
            query = query.where(or_(Bot.name.ilike(like), Bot.slug.ilike(like), Organization.name.ilike(like)))
        if status:
            query = query.where(Bot.status == status)
        if org_id:
            query = query.where(Bot.org_id == org_id)
        total = await s.scalar(select(func.count()).select_from(query.subquery()))
        rows = (await s.execute(query.order_by(Bot.created_at.desc()).offset((page - 1) * size).limit(size))).all()
        return Page(items=await _bot_rows(s, rows), total=total, page=page, size=size)


@router.patch("/bots/{bot_id}", response_model=PlatformBot)
async def set_bot_status(bot_id: UUID, body: BotPatch, user: Super, request: Request):
    """Pause a bot (it stops answering) or set it live again."""
    async with session_scope(user_id=user.id, bypass=True) as s:
        bot = await s.get(Bot, bot_id)
        if bot is None:
            raise not_found("bot")
        if body.status == "live" and bot.published_version_id is None:
            raise AppError(400, "not_published", "This bot has never been published, so it cannot go live.")
        if bot.status != body.status:
            old, bot.status = bot.status, body.status
            await audit.log(s, action="bot.pause" if body.status == "paused" else "bot.resume", org_id=bot.org_id, user_id=user.id,
                            target_type="bot", target_id=bot.id, diff={"name": bot.name, "status": [old, body.status], "by": "platform admin"},
                            ip=client_ip(request))
        await s.flush()
        return (await _bot_rows(s, (await s.execute(_bot_query().where(Bot.id == bot.id))).all()))[0]


# ---- activity log ------------------------------------------------------------------------
class ActivityRow(BaseModel):
    id: int
    created_at: datetime
    action: str
    user_id: UUID | None
    actor_email: str | None
    actor_name: str | None
    actor_super: bool = False
    org_id: UUID | None
    org_name: str | None
    target_type: str | None
    target_id: str | None
    target_label: str | None
    diff: dict | None
    ip: str | None


async def activity_rows(s, logs: list[AuditLog]) -> list[dict]:
    """Audit rows with names instead of bare ids: actor, organization and target."""
    user_ids = {a.user_id for a in logs if a.user_id} | {UUID(a.target_id) for a in logs if a.target_type == "user" and _is_uuid(a.target_id)}
    org_ids = {a.org_id for a in logs if a.org_id}
    bot_ids = {UUID(a.target_id) for a in logs if a.target_type == "bot" and _is_uuid(a.target_id)}
    users = {u.id: u for u in (await s.scalars(select(User).where(User.id.in_(user_ids)))).all()} if user_ids else {}
    orgs = dict((await s.execute(select(Organization.id, Organization.name).where(Organization.id.in_(org_ids)))).all()) if org_ids else {}
    bots = dict((await s.execute(select(Bot.id, Bot.name).where(Bot.id.in_(bot_ids)))).all()) if bot_ids else {}
    out = []
    for a in logs:
        actor = users.get(a.user_id)
        diff = a.diff or {}
        label = None
        if a.target_type == "user" and _is_uuid(a.target_id):
            t = users.get(UUID(a.target_id))
            label = t.email if t else diff.get("email")
        elif a.target_type == "bot" and _is_uuid(a.target_id):
            label = bots.get(UUID(a.target_id)) or diff.get("name")
        elif a.target_type == "organization":
            label = orgs.get(a.org_id) or diff.get("name") or diff.get("org")
        elif a.target_type:
            label = diff.get("name") or diff.get("title")
        out.append({"id": a.id, "created_at": a.created_at, "action": a.action, "user_id": a.user_id,
                    "actor_email": actor.email if actor else (diff.get("email") if a.action == "auth.login_failed" else None),
                    "actor_name": actor.full_name if actor else None, "actor_super": bool(actor and actor.is_super_admin), "org_id": a.org_id,
                    "org_name": orgs.get(a.org_id) or (diff.get("name") if a.action == "org.delete" else None),
                    "target_type": a.target_type, "target_id": a.target_id, "target_label": label, "diff": a.diff,
                    "ip": str(a.ip) if a.ip else None})
    return out


def _is_uuid(v: str | None) -> bool:
    try:
        UUID(str(v))
        return True
    except ValueError:
        return False


@router.get("/activity", response_model=Page[ActivityRow])
async def activity(user: Super, q: str | None = Query(None, max_length=120), category: str | None = Query(None, max_length=40),
                   user_id: UUID | None = None, org_id: UUID | None = None, failed: bool = False,
                   days: int | None = Query(None, ge=1, le=3650), page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=100)):
    """Every audited event on the platform, newest first. `category` is an action prefix (auth, org, bot, member, user, …)."""
    async with session_scope(user_id=user.id, bypass=True) as s:
        query = select(AuditLog)
        if category:
            query = query.where(AuditLog.action.startswith(category.rstrip(".") + "."))
        if failed:
            query = query.where(or_(AuditLog.action.like("%failed%"), AuditLog.action.like("%reuse_detected%")))
        if user_id:
            query = query.where(AuditLog.user_id == user_id)
        if org_id:
            query = query.where(AuditLog.org_id == org_id)
        if days:
            query = query.where(AuditLog.created_at >= _since(days))
        if q:
            like = f"%{q.strip()}%"
            by_user = select(User.id).where(or_(User.email.ilike(like), User.full_name.ilike(like)))
            by_org = select(Organization.id).where(Organization.name.ilike(like))
            query = query.where(or_(AuditLog.action.ilike(like), AuditLog.user_id.in_(by_user), AuditLog.org_id.in_(by_org),
                                    cast(AuditLog.diff, String).ilike(like), cast(AuditLog.ip, String).ilike(like)))
        total = await s.scalar(select(func.count()).select_from(query.subquery()))
        logs = (await s.scalars(query.order_by(AuditLog.id.desc()).offset((page - 1) * size).limit(size))).all()
        return Page(items=await activity_rows(s, list(logs)), total=total, page=page, size=size)
