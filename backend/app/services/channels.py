"""API keys and widget settings (design §5 module 12, §11)."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import not_found
from app.models import ApiKey, Bot
from app.schemas.channels import WidgetSettings
from app.security import new_api_key, sha256_hex
from app.services import audit


def widget_settings(bot: Bot) -> dict:
    return WidgetSettings.model_validate(bot.widget or {}).model_dump()


async def create_key(s: AsyncSession, bot: Bot, *, kind: str, allowed_origins: list[str], actor: UUID, ip: str | None) -> tuple[ApiKey, str]:
    raw = new_api_key(kind)
    k = ApiKey(org_id=bot.org_id, bot_id=bot.id, prefix=raw[:12], key_hash=sha256_hex(raw), kind=kind,
               allowed_origins=allowed_origins if kind == "public_widget" else None)
    s.add(k)
    await s.flush()
    await s.refresh(k)
    await audit.log(s, action="api_key.create", org_id=bot.org_id, user_id=actor, target_type="api_key", target_id=k.id,
                    diff={"kind": kind, "prefix": k.prefix, "allowed_origins": allowed_origins}, ip=ip)
    return k, raw


async def get_key(s: AsyncSession, org_id: UUID, key_id: UUID) -> ApiKey:
    k = await s.scalar(select(ApiKey).where(ApiKey.id == key_id, ApiKey.org_id == org_id))
    if k is None:
        raise not_found("API key")
    return k


async def revoke(s: AsyncSession, k: ApiKey, *, actor: UUID, ip: str | None) -> None:
    if k.revoked_at is None:
        k.revoked_at = datetime.now(UTC)
        await audit.log(s, action="api_key.revoke", org_id=k.org_id, user_id=actor, target_type="api_key", target_id=k.id,
                        diff={"prefix": k.prefix}, ip=ip)
