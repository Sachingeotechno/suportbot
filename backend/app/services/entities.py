"""Entities + fields: the schema builder (design §4, §5 module 4)."""

from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError, conflict, not_found
from app.models import Action, Bot, Entity, EntityField, Record
from app.services import audit


async def get_entity(s: AsyncSession, org_id: UUID, entity_id: UUID) -> Entity:
    e = await s.scalar(select(Entity).where(Entity.id == entity_id, Entity.org_id == org_id))
    if e is None:
        raise not_found("entity")
    return e


async def get_field(s: AsyncSession, org_id: UUID, field_id: UUID) -> tuple[EntityField, Entity]:
    row = (await s.execute(select(EntityField, Entity).join(Entity, Entity.id == EntityField.entity_id)
                           .where(EntityField.id == field_id, Entity.org_id == org_id))).first()
    if row is None:
        raise not_found("field")
    return row[0], row[1]


async def bot_tz(s: AsyncSession, bot_id: UUID) -> str:
    bot = await s.get(Bot, bot_id)
    return (bot.draft_config or {}).get("timezone") or "Asia/Kolkata"


async def _check_ref(s: AsyncSession, bot_id: UUID, ref_id: UUID | None) -> None:
    if ref_id is None:
        return
    ref = await s.get(Entity, ref_id)
    if ref is None or ref.bot_id != bot_id:
        raise AppError(422, "validation_error", "invalid reference", {"ref_entity_id": "must be an entity of the same bot"})


def _field_row(entity_id: UUID, f: dict, ord_: int) -> EntityField:
    return EntityField(entity_id=entity_id, ord=ord_, **{k: v for k, v in f.items() if k != "ord"})


async def _fix_display(s: AsyncSession, e: Entity) -> None:
    keys = [r for r in (await s.scalars(select(EntityField.key).where(EntityField.entity_id == e.id))).all()]
    if e.display_field and e.display_field not in keys:
        raise AppError(422, "validation_error", "invalid display field", {"display_field": "must be one of the entity's field keys"})
    if not e.display_field:
        first_text = await s.scalar(select(EntityField.key).where(EntityField.entity_id == e.id, EntityField.type == "text").order_by(EntityField.ord).limit(1))
        e.display_field = first_text


async def create_entity(s: AsyncSession, bot: Bot, body: dict, *, actor: UUID, ip: str | None) -> Entity:
    if await s.scalar(select(Entity.id).where(Entity.bot_id == bot.id, Entity.key == body["key"])):
        raise conflict("entity key already in use", {"key": "already in use"})
    fields = body.pop("fields", [])
    if len({f["key"] for f in fields}) != len(fields):
        raise AppError(422, "validation_error", "duplicate field keys", {"fields": "field keys must be unique"})
    e = Entity(org_id=bot.org_id, bot_id=bot.id, **body)
    s.add(e)
    await s.flush()
    for i, f in enumerate(fields):
        await _check_ref(s, bot.id, f.get("ref_entity_id"))
        s.add(_field_row(e.id, f, i))
    await s.flush()
    await _fix_display(s, e)
    await s.flush()
    await s.refresh(e)
    await audit.log(s, action="entity.create", org_id=bot.org_id, user_id=actor, target_type="entity", target_id=e.id,
                    diff={"key": e.key, "fields": [f["key"] for f in fields]}, ip=ip)
    return e


async def update_entity(s: AsyncSession, e: Entity, changes: dict, *, actor: UUID, ip: str | None) -> Entity:
    for k, v in changes.items():
        setattr(e, k, v)
    await s.flush()
    await _fix_display(s, e)
    await audit.log(s, action="entity.update", org_id=e.org_id, user_id=actor, target_type="entity", target_id=e.id, diff=changes, ip=ip)
    await s.flush()
    await s.refresh(e)
    return e


async def delete_entity(s: AsyncSession, e: Entity, *, actor: UUID, ip: str | None) -> None:
    used_by = await s.scalar(select(func.count()).select_from(EntityField).where(EntityField.ref_entity_id == e.id, EntityField.entity_id != e.id))
    if used_by:
        raise conflict("other entities reference this entity; remove those reference fields first")
    actions = (await s.scalars(select(Action.name).where(Action.entity_id == e.id))).all()
    if actions:
        raise conflict(f"actions use this entity: {', '.join(actions)}; delete them first")
    await s.execute(update(EntityField).where(EntityField.entity_id == e.id).values(ref_entity_id=None))
    await s.delete(e)
    await audit.log(s, action="entity.delete", org_id=e.org_id, user_id=actor, target_type="entity", target_id=e.id, diff={"key": e.key}, ip=ip)


async def add_field(s: AsyncSession, e: Entity, f: dict, *, actor: UUID, ip: str | None) -> EntityField:
    if await s.scalar(select(EntityField.id).where(EntityField.entity_id == e.id, EntityField.key == f["key"])):
        raise conflict("field key already in use", {"key": "already in use"})
    await _check_ref(s, e.bot_id, f.get("ref_entity_id"))
    ord_ = ((await s.scalar(select(func.max(EntityField.ord)).where(EntityField.entity_id == e.id))) or -1) + 1
    row = _field_row(e.id, f, ord_)
    s.add(row)
    await s.flush()
    await _fix_display(s, e)
    await s.refresh(row)
    await audit.log(s, action="field.create", org_id=e.org_id, user_id=actor, target_type="entity", target_id=e.id, diff={"key": f["key"], "type": f["type"]}, ip=ip)
    return row


async def update_field(s: AsyncSession, f: EntityField, e: Entity, changes: dict, *, actor: UUID, ip: str | None) -> EntityField:
    if "ref_entity_id" in changes:
        if f.type != "reference":
            changes.pop("ref_entity_id")
        else:
            await _check_ref(s, e.bot_id, changes["ref_entity_id"])
    if "options" in changes and f.type == "enum" and not changes["options"]:
        raise AppError(422, "validation_error", "enum fields need options", {"options": "required for enum"})
    if f.type == "token":
        changes.pop("required", None)
    for k, v in changes.items():
        setattr(f, k, v)
    await s.flush()
    await s.refresh(f)
    await audit.log(s, action="field.update", org_id=e.org_id, user_id=actor, target_type="entity", target_id=e.id, diff={"key": f.key, **changes}, ip=ip)
    return f


async def delete_field(s: AsyncSession, f: EntityField, e: Entity, *, actor: UUID, ip: str | None) -> None:
    """Existing records keep the value in JSONB; it is simply no longer shown or validated."""
    await s.delete(f)
    if e.display_field == f.key:
        e.display_field = None
    await s.flush()
    await _fix_display(s, e)
    await audit.log(s, action="field.delete", org_id=e.org_id, user_id=actor, target_type="entity", target_id=e.id, diff={"key": f.key}, ip=ip)


async def reorder(s: AsyncSession, e: Entity, field_ids: list[UUID], *, actor: UUID, ip: str | None) -> None:
    rows = {f.id: f for f in (await s.scalars(select(EntityField).where(EntityField.entity_id == e.id))).all()}
    if set(field_ids) != set(rows) or len(field_ids) != len(rows):
        raise AppError(422, "validation_error", "field_ids must list every field of the entity exactly once")
    for i, fid in enumerate(field_ids):
        rows[fid].ord = i
    await audit.log(s, action="field.reorder", org_id=e.org_id, user_id=actor, target_type="entity", target_id=e.id, ip=ip)


async def entity_out(s: AsyncSession, e: Entity) -> dict:
    fields = (await s.scalars(select(EntityField).where(EntityField.entity_id == e.id).order_by(EntityField.ord, EntityField.key))).all()
    count = await s.scalar(select(func.count()).select_from(Record).where(Record.entity_id == e.id))
    return {**{c: getattr(e, c) for c in ("id", "bot_id", "key", "label", "description", "display_field", "bot_can_read",
                                          "bot_can_create", "bot_can_update_own", "created_at")},
            "fields": list(fields), "record_count": count}
