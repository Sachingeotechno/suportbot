from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

_pk = dict(primary_key=True, server_default=text("gen_random_uuid()"))


class Entity(Base):
    __tablename__ = "entities"
    id: Mapped[UUID] = mapped_column(**_pk)
    org_id: Mapped[UUID]
    bot_id: Mapped[UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(Text)
    label: Mapped[dict] = mapped_column(JSONB)
    description: Mapped[str | None] = mapped_column(Text)
    display_field: Mapped[str | None] = mapped_column(Text)
    bot_can_read: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    bot_can_create: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    bot_can_update_own: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EntityField(Base):
    __tablename__ = "entity_fields"
    id: Mapped[UUID] = mapped_column(**_pk)
    entity_id: Mapped[UUID] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(Text)
    label: Mapped[dict] = mapped_column(JSONB)
    type: Mapped[str] = mapped_column(Text)
    required: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    ask_prompt: Mapped[dict | None] = mapped_column(JSONB)
    validation: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'"))
    options: Mapped[list | None] = mapped_column(JSONB)
    ref_entity_id: Mapped[UUID | None] = mapped_column(ForeignKey("entities.id"))
    default_value: Mapped[object | None] = mapped_column(JSONB)
    pii: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    visible_to_bot: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    ord: Mapped[int] = mapped_column(Integer, server_default="0")


class Record(Base):
    __tablename__ = "records"
    id: Mapped[UUID] = mapped_column(**_pk)
    org_id: Mapped[UUID]
    bot_id: Mapped[UUID]
    entity_id: Mapped[UUID] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"))
    data: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str | None] = mapped_column(Text)
    ref_code: Mapped[str | None] = mapped_column(Text)
    created_via: Mapped[str] = mapped_column(Text, server_default="admin")
    conversation_id: Mapped[UUID | None]
    contact_id: Mapped[UUID | None]
    idempotency_key: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class Action(Base):
    __tablename__ = "actions"
    id: Mapped[UUID] = mapped_column(**_pk)
    org_id: Mapped[UUID]
    bot_id: Mapped[UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    entity_id: Mapped[UUID | None] = mapped_column(ForeignKey("entities.id"))
    data_source_id: Mapped[UUID | None]
    config: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'"))
    requires_confirmation: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
