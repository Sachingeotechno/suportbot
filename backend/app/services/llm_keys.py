"""Resolve the API key for a provider: the bot's named org secret, else the platform default."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.llm import LLMError, LLMProvider, get_provider, platform_default_key
from app.models import Secret
from app.security import decrypt_secret


async def resolve_key(s: AsyncSession, org_id: UUID, provider: str, secret_name: str | None) -> str | None:
    if provider == "fake":
        return None
    if secret_name:
        sec = await s.scalar(select(Secret).where(Secret.org_id == org_id, Secret.name == secret_name))
        if sec is None:
            raise LLMError(f"secret {secret_name!r} not found in this organization")
        return decrypt_secret(sec.ciphertext)
    key = platform_default_key(provider)
    if not key:
        raise LLMError(f"no API key configured for {provider}: add an llm_api_key secret and select it in the bot settings")
    return key


async def chat_provider(s: AsyncSession, org_id: UUID, config: dict) -> LLMProvider:
    llm = config["llm"]
    key = await resolve_key(s, org_id, llm["provider"], llm.get("api_key_secret"))
    return get_provider(llm["provider"], model=llm["model"], api_key=key)


async def embedding_provider(s: AsyncSession, org_id: UUID, config: dict) -> LLMProvider:
    emb = config["embedding"]
    secret = emb.get("api_key_secret")
    # Reuse the chat key when both use the same provider and no separate key is set.
    if not secret and config["llm"]["provider"] == emb["provider"]:
        secret = config["llm"].get("api_key_secret")
    key = await resolve_key(s, org_id, emb["provider"], secret)
    return get_provider(emb["provider"], model=emb["model"], api_key=key)
