from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Text, func, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

_pk = dict(primary_key=True, server_default=text("gen_random_uuid()"))


class Contact(Base):
    __tablename__ = "contacts"
    id: Mapped[UUID] = mapped_column(**_pk)
    org_id: Mapped[UUID]
    bot_id: Mapped[UUID]
    channel: Mapped[str] = mapped_column(Text)
    external_id: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)
    attributes: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ApiKey(Base):
    __tablename__ = "api_keys"
    id: Mapped[UUID] = mapped_column(**_pk)
    org_id: Mapped[UUID]
    bot_id: Mapped[UUID]
    prefix: Mapped[str] = mapped_column(Text)
    key_hash: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)  # public_widget | server
    allowed_origins: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Channel(Base):
    """An external channel of a bot (design §11 'Later channels'); config holds ids and secret NAMES."""
    __tablename__ = "channels"
    id: Mapped[UUID] = mapped_column(**_pk)
    org_id: Mapped[UUID]
    bot_id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(Text)  # whatsapp
    config: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'"))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class DataSource(Base):
    __tablename__ = "data_sources"
    id: Mapped[UUID] = mapped_column(**_pk)
    org_id: Mapped[UUID]
    bot_id: Mapped[UUID | None]
    name: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)  # postgres | rest
    description: Mapped[str | None] = mapped_column(Text)
    config: Mapped[dict] = mapped_column(JSONB)
    secret_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
