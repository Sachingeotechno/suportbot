"""Bots: CRUD, draft -> publish snapshots, versions, rollback (design §4, §10)."""

from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError, conflict, not_found
from app.models import Bot, BotVersion, KnowledgeSource, Organization
from app.schemas.bots import BotConfig
from app.services import audit


def deep_merge(base: dict, patch: dict) -> dict:
    out = dict(base)
    for k, v in patch.items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def validate_config(raw: dict) -> dict:
    try:
        return BotConfig.model_validate(raw).model_dump(mode="json")
    except ValidationError as e:
        fields = {"config." + ".".join(str(p) for p in err["loc"]) if err["loc"] else "config": err["msg"] for err in e.errors()}
        raise AppError(422, "validation_error", "invalid bot config", fields) from e


async def get_bot(s: AsyncSession, org_id: UUID, bot_id: UUID) -> Bot:
    bot = await s.scalar(select(Bot).where(Bot.id == bot_id, Bot.org_id == org_id))
    if bot is None:
        raise not_found("bot")
    return bot


async def _slug_taken(s: AsyncSession, org_id: UUID, slug: str, exclude: UUID | None = None) -> bool:
    q = select(Bot.id).where(Bot.org_id == org_id, Bot.slug == slug)
    if exclude:
        q = q.where(Bot.id != exclude)
    return (await s.scalar(q)) is not None


async def create_bot(s: AsyncSession, *, org_id: UUID, name: str, slug: str, config: dict, actor: UUID, ip: str | None) -> Bot:
    if await _slug_taken(s, org_id, slug):
        raise conflict("slug already in use", {"slug": "already in use"})
    bot = Bot(org_id=org_id, name=name, slug=slug, draft_config=validate_config(config), status="draft")
    s.add(bot)
    await s.flush()
    await s.refresh(bot)
    await audit.log(s, action="bot.create", org_id=org_id, user_id=actor, target_type="bot", target_id=bot.id, diff={"name": name, "slug": slug}, ip=ip)
    return bot


async def update_bot(s: AsyncSession, bot: Bot, *, changes: dict, actor: UUID, ip: str | None) -> tuple[Bot, bool | str]:
    """Returns (bot, embedding_changed). An embedding change forces a re-index of all sources."""
    diff: dict = {}
    embedding_changed = False
    if "slug" in changes and changes["slug"] != bot.slug:
        if await _slug_taken(s, bot.org_id, changes["slug"], exclude=bot.id):
            raise conflict("slug already in use", {"slug": "already in use"})
        diff["slug"], bot.slug = [bot.slug, changes["slug"]], changes["slug"]
    if "name" in changes and changes["name"] != bot.name:
        diff["name"], bot.name = [bot.name, changes["name"]], changes["name"]
    if "status" in changes and changes["status"] != bot.status:
        if changes["status"] == "live" and bot.published_version_id is None:
            raise AppError(400, "not_published", "publish the bot before setting it live")
        diff["status"], bot.status = [bot.status, changes["status"]], changes["status"]
    if changes.get("config"):
        new = validate_config(deep_merge(bot.draft_config, changes["config"]))
        old_emb = (bot.draft_config.get("embedding") or {})
        embedding_changed = (old_emb.get("provider"), old_emb.get("model")) != (new["embedding"]["provider"], new["embedding"]["model"])
        # Chunk settings also require re-chunking.
        old_rag = bot.draft_config.get("rag") or {}
        rechunk = (old_rag.get("chunk_size"), old_rag.get("chunk_overlap")) != (new["rag"]["chunk_size"], new["rag"]["chunk_overlap"])
        embedding_changed = embedding_changed or rechunk
        # A new key does not change the vectors, but sources that failed (e.g. for lack of a key) can now be read.
        if not embedding_changed and old_emb.get("api_key_secret") != new["embedding"].get("api_key_secret"):
            embedding_changed = "failed"
        diff["config"] = {k: new[k] for k in changes["config"] if k in new}
        bot.draft_config = new
    if diff:
        await audit.log(s, action="bot.update", org_id=bot.org_id, user_id=actor, target_type="bot", target_id=bot.id, diff=diff, ip=ip)
    await s.flush()
    await s.refresh(bot)
    return bot, embedding_changed


async def has_ready_knowledge(s: AsyncSession, bot_id) -> bool:
    """Knowledge is live data (like records), not part of a version: the runtime asks this per conversation turn."""
    return (await s.scalar(select(func.count()).select_from(KnowledgeSource)
                           .where(KnowledgeSource.bot_id == bot_id, KnowledgeSource.status == "ready"))) > 0


def with_knowledge(snapshot: dict, ready: bool) -> dict:
    return snapshot if bool(snapshot.get("has_knowledge")) == ready else {**snapshot, "has_knowledge": ready}


async def build_snapshot(s: AsyncSession, bot: Bot, config: dict | None = None) -> dict:
    """The immutable runtime view of a bot: config + entity schemas + actions (records stay live)."""
    from app.models import Action
    from app.services.actions import action_dict
    from app.services.fields import load_entities

    org = await s.get(Organization, bot.org_id)
    has_knowledge = await has_ready_knowledge(s, bot.id)
    return {
        "bot": {"id": str(bot.id), "name": bot.name, "slug": bot.slug},
        "org": {"id": str(org.id), "name": org.name},
        "config": config or bot.draft_config,
        "has_knowledge": has_knowledge,
        "entities": await load_entities(s, bot.id),
        "actions": [action_dict(a) for a in (await s.scalars(select(Action).where(Action.bot_id == bot.id, Action.enabled.is_(True)).order_by(Action.name))).all()],
    }


async def _next_version(s: AsyncSession, bot_id: UUID) -> int:
    return ((await s.scalar(select(func.max(BotVersion.version)).where(BotVersion.bot_id == bot_id))) or 0) + 1


async def publish(s: AsyncSession, bot: Bot, *, actor: UUID, ip: str | None, config: dict | None = None, note: str = "publish") -> BotVersion:
    # Lock the bot row so two publishes cannot take the same version number.
    await s.execute(select(Bot.id).where(Bot.id == bot.id).with_for_update())
    snapshot = await build_snapshot(s, bot, config)
    v = BotVersion(bot_id=bot.id, version=await _next_version(s, bot.id), snapshot=snapshot, published_by=actor)
    s.add(v)
    await s.flush()
    await s.refresh(v)
    bot.published_version_id, bot.status = v.id, "live"
    if config is not None:
        bot.draft_config = config
    await audit.log(s, action=f"bot.{note}", org_id=bot.org_id, user_id=actor, target_type="bot", target_id=bot.id, diff={"version": v.version}, ip=ip)
    await s.flush()
    return v


async def rollback(s: AsyncSession, bot: Bot, version: int, *, actor: UUID, ip: str | None) -> BotVersion:
    """Publish a NEW version whose config is copied from `version`; the draft is reset to it."""
    old = await s.scalar(select(BotVersion).where(BotVersion.bot_id == bot.id, BotVersion.version == version))
    if old is None:
        raise not_found("version")
    return await publish(s, bot, actor=actor, ip=ip, config=validate_config(old.snapshot["config"]), note="rollback")


async def bot_out(s: AsyncSession, bot: Bot) -> dict:
    live = await s.get(BotVersion, bot.published_version_id) if bot.published_version_id else None
    changed = live is None or live.snapshot.get("config") != bot.draft_config
    if not changed:  # entity schemas and actions are part of the published snapshot too
        cur = await build_snapshot(s, bot)
        changed = cur["entities"] != live.snapshot.get("entities", []) or cur["actions"] != live.snapshot.get("actions", [])
    return {
        "id": bot.id, "name": bot.name, "slug": bot.slug, "status": bot.status, "draft_config": bot.draft_config,
        "published_version_id": bot.published_version_id, "published_version": live.version if live else None,
        "has_unpublished_changes": changed,
        "created_at": bot.created_at, "updated_at": bot.updated_at,
    }
