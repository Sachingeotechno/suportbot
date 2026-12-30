"""Bot configuration (design §4 "Bot config also holds") and bot API schemas."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import ORM
from app.schemas.orgs import SLUG

Lang = Literal["en", "hi", "auto"]


class LLMSettings(BaseModel):
    provider: Literal["gemini", "openai", "anthropic", "fake"] = "gemini"
    model: str = Field("gemini-2.5-flash", min_length=1, max_length=100)
    temperature: float = Field(0.2, ge=0, le=2)
    max_tokens: int = Field(1024, ge=64, le=8192)
    api_key_secret: str | None = Field(None, description="Name of an llm_api_key secret in this org")


class EmbeddingSettings(BaseModel):
    provider: Literal["gemini", "openai", "fake"] = "gemini"
    model: str = Field("gemini-embedding-001", min_length=1, max_length=100)
    api_key_secret: str | None = None


class RagSettings(BaseModel):
    top_k: int = Field(5, ge=1, le=20)
    min_score: float = Field(0.35, ge=0, le=1)
    chunk_size: int = Field(500, ge=100, le=2000)
    chunk_overlap: int = Field(80, ge=0, le=500)


class HandoffSettings(BaseModel):
    enabled: bool = False
    business_hours: str | None = Field(None, max_length=200)
    contact: str | None = Field(None, max_length=200, description="Shown when the bot cannot help")


class VoiceSettings(BaseModel):
    """Real-time voice calls through Gemini Live (decision 72)."""
    enabled: bool = False
    model: str = Field("gemini-4-live", min_length=1, max_length=100, description="Gemini Live model with native audio")
    voice_name: str | None = Field(None, max_length=60, description="Preset voice, e.g. Kore; empty = model default")
    max_minutes: int = Field(5, ge=1, le=15, description="A call ends after this many minutes")
    api_key_secret: str | None = Field(None, description="Gemini key secret; empty = the chat key when the chat model is Gemini")
    greeting: str | None = Field(None, max_length=300, description="Exact first sentence on a call; empty = a short greeting")
    end_call: bool = Field(False, description="The bot may end the call itself once the caller's request is done")
    caller_number: Literal["confirm", "use"] = Field("confirm", description="Phone calls: confirm the calling number, or use it without asking")
    silence_seconds: int | None = Field(None, ge=5, le=60, description="If the caller says nothing this long, the bot asks again; "
                                        "a second silence ends the call (needs end_call). Empty = wait")


class QuickReply(BaseModel):
    label: str = Field(min_length=1, max_length=40)
    text: str | None = Field(None, max_length=200, description="Message sent when tapped (default: label)")


class BotConfig(BaseModel):
    persona: str = Field("", max_length=2000)
    avatar_url: str | None = Field(None, max_length=500)
    system_prompt: str = Field("", max_length=20_000)
    greeting: dict[str, str] = Field(default_factory=lambda: {"en": "Hello! How can I help you today?"})
    quick_replies: list[QuickReply] = Field(default_factory=list, max_length=8)
    fallback_message: str = Field("Sorry, I'm having trouble right now. Please try again in a moment.", max_length=500)
    languages: list[Lang] = Field(default_factory=lambda: ["en", "hi"], min_length=1)
    tone: str = Field("friendly and concise", max_length=200)
    disclaimer: str = Field("", max_length=1000)
    timezone: str = Field("Asia/Kolkata", max_length=60)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    embedding: EmbeddingSettings = Field(default_factory=EmbeddingSettings)
    rag: RagSettings = Field(default_factory=RagSettings)
    handoff: HandoffSettings = Field(default_factory=HandoffSettings)
    voice: VoiceSettings = Field(default_factory=VoiceSettings)

    @model_validator(mode="after")
    def _check(self):
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as e:
            raise ValueError(f"unknown timezone {self.timezone!r}") from e
        if self.rag.chunk_overlap >= self.rag.chunk_size:
            raise ValueError("rag.chunk_overlap must be smaller than rag.chunk_size")
        return self


class BotCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str = Field(min_length=2, max_length=60, pattern=SLUG)
    config: BotConfig = Field(default_factory=BotConfig)


class BotUpdate(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=120)
    slug: str | None = Field(None, min_length=2, max_length=60, pattern=SLUG)
    status: Literal["draft", "live", "paused"] | None = None
    # Partial config: deep-merged into the draft, then the whole result is validated.
    config: dict | None = None


class BotOut(ORM):
    id: UUID
    name: str
    slug: str
    status: str
    draft_config: dict
    published_version_id: UUID | None
    published_version: int | None = None
    has_unpublished_changes: bool = False
    created_at: datetime
    updated_at: datetime


class BotVersionOut(ORM):
    id: UUID
    version: int
    published_by: UUID | None
    published_at: datetime
    is_live: bool = False
