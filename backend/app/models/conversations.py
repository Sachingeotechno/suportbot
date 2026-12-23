from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, SmallInteger, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    org_id: Mapped[UUID]
    bot_id: Mapped[UUID]
    bot_version_id: Mapped[UUID | None]  # NULL = playground (draft config)
    contact_id: Mapped[UUID | None]
    channel: Mapped[str] = mapped_column(Text)
    state: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'"))
    mode: Mapped[str] = mapped_column(Text, server_default="bot")
    assigned_to: Mapped[UUID | None]
    outcome: Mapped[str | None] = mapped_column(Text)  # resolved | booked | handoff
    handoff_reason: Mapped[str | None] = mapped_column(Text)
    handoff_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_message_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    conversation_id: Mapped[UUID] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(Text)  # user | assistant | tool | operator | system
    content: Mapped[str | None] = mapped_column(Text)
    tool_name: Mapped[str | None] = mapped_column(Text)
    tool_args: Mapped[dict | None] = mapped_column(JSONB)
    tool_result: Mapped[dict | None] = mapped_column(JSONB)
    citations: Mapped[list | None] = mapped_column(JSONB)
    tokens_in: Mapped[int | None] = mapped_column(Integer)
    tokens_out: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    feedback: Mapped[int | None] = mapped_column(SmallInteger)
    meta: Mapped[dict | None] = mapped_column(JSONB)  # {buttons, record} shown with the message
    unanswered: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    author_id: Mapped[UUID | None]  # operator who wrote it
    external_id: Mapped[str | None] = mapped_column(Text)  # channel message id (WhatsApp wamid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
