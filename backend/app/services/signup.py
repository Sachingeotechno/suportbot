"""Self-service sign-up: one transaction creates the user, their organization (user = org_admin)
and a first bot (blank or from a template pack), then signs them in."""

import re
import secrets
from uuid import UUID

from sqlalchemy import select

from app.db import session_scope, set_context
from app.errors import AppError
from app.models import Bot, Membership, Organization, User
from app.security import hash_password
from app.services import audit, bots, templates
from app.services.auth import _issue


def slugify(text: str, fallback: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:50].strip("-")
    return s if len(s) >= 2 else fallback


async def _free_org_slug(s, base: str) -> str:
    slug = base
    while await s.scalar(select(Organization.id).where(Organization.slug == slug)):
        slug = f"{base[:44]}-{secrets.token_hex(2)}"
    return slug


async def signup(*, email: str, password: str, full_name: str, org_name: str, bot_name: str,
                 template: str | None, ip: str | None) -> tuple[User, str, str, UUID, UUID]:
    email = email.lower()
    if template:
        templates.load_template(template)  # 404 for an unknown key, before anything is written
    async with session_scope(bypass=True) as s:
        if await s.scalar(select(User.id).where(User.email == email)):
            raise AppError(409, "email_taken", "An account with this email already exists. Log in instead.",
                           {"email": "This email is already registered."})
        user = User(email=email, full_name=full_name, password_hash=hash_password(password))
        org = Organization(name=org_name, slug=await _free_org_slug(s, slugify(org_name, "org")), settings={})
        s.add_all([user, org])
        await s.flush()
        s.add(Membership(user_id=user.id, org_id=org.id, role="org_admin"))
        await s.flush()
        await audit.log(s, action="auth.signup", org_id=org.id, user_id=user.id, target_type="organization", target_id=org.id,
                        diff={"email": email, "org": org.name, "slug": org.slug, "template": template}, ip=ip)
        await audit.log(s, action="org.create", org_id=org.id, user_id=user.id, target_type="organization", target_id=org.id,
                        diff={"name": org.name, "slug": org.slug, "via": "sign-up"}, ip=ip)
        # The bot is written under the new org's RLS context, like any other org write.
        await set_context(s, org_id=org.id, user_id=user.id)
        bot_slug = slugify(bot_name, "bot")
        if template:
            bot: Bot = await templates.create_from_template(s, org_id=org.id, key=template, name=bot_name, slug=bot_slug,
                                                            config=None, sample_data=True, actor=user.id, ip=ip)
        else:
            bot = await bots.create_bot(s, org_id=org.id, name=bot_name, slug=bot_slug, config={}, actor=user.id, ip=ip)
        await set_context(s, user_id=user.id, bypass=True)
        access, refresh = await _issue(s, user)
        await audit.log(s, action="auth.login", org_id=None, user_id=user.id, ip=ip)
        await s.refresh(user)
        return user, access, refresh, org.id, bot.id
