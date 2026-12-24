"""Widget settings, API keys and the public chat API (design §10, §11)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import ORM

ORIGIN = r"^https?://[A-Za-z0-9.\-]+(:\d{1,5})?$"


def clean_origins(v: list[str]) -> list[str]:
    import re

    out = []
    for o in v:
        o = o.strip().rstrip("/")
        if not re.match(ORIGIN, o):
            raise ValueError(f"{o!r} is not an origin like https://www.example.org")
        out.append(o.lower())
    return out


class WidgetSettings(BaseModel):
    title: str | None = Field(None, max_length=60, description="Header title (default: bot name)")
    subtitle: str | None = Field(None, max_length=80)
    primary_color: str = Field("#4f46e5", pattern=r"^#[0-9a-fA-F]{6}$")
    position: Literal["right", "left"] = "right"
    launcher_text: str = Field("Chat with us", max_length=30)
    show_launcher_text: bool = True
    open_on_load: bool = False


class ApiKeyCreate(BaseModel):
    kind: Literal["public_widget", "server"] = "public_widget"
    allowed_origins: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("allowed_origins")
    @classmethod
    def _origins(cls, v):
        return clean_origins(v)


class ApiKeyUpdate(BaseModel):
    allowed_origins: list[str] = Field(max_length=20)

    @field_validator("allowed_origins")
    @classmethod
    def _origins(cls, v):
        return clean_origins(v)


class ApiKeyOut(ORM):
    id: UUID
    bot_id: UUID
    prefix: str
    kind: str
    allowed_origins: list[str] | None
    revoked_at: datetime | None
    created_at: datetime


class ApiKeyCreated(ApiKeyOut):
    key: str  # shown once


class SessionIn(BaseModel):
    visitor_id: str = Field(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_\-]+$")
    lang: Literal["en", "hi"] | None = None
    metadata: dict = Field(default_factory=dict)

    @field_validator("metadata")
    @classmethod
    def _small(cls, v):
        import json

        if len(json.dumps(v)) > 2000:
            raise ValueError("metadata is limited to 2 KB")
        return v


class MessageIn(BaseModel):
    session_token: str = Field(min_length=10, max_length=2000)
    text: str = Field(min_length=1, max_length=2000)
    payload: str | None = Field(None, max_length=100)
    lang: Literal["en", "hi"] | None = None


class FeedbackIn(BaseModel):
    session_token: str = Field(min_length=10, max_length=2000)
    value: Literal[-1, 0, 1]


class WhatsAppIn(BaseModel):
    phone_number_id: str = Field(min_length=5, max_length=40, pattern=r"^\d+$")
    access_token_secret: str = Field(min_length=1, max_length=100, description="Name of an api_token secret")
    app_secret_secret: str = Field(min_length=1, max_length=100, description="Name of a webhook_secret (Meta app secret)")
    enabled: bool = True


class WhatsAppOut(BaseModel):
    configured: bool
    phone_number_id: str | None = None
    access_token_secret: str | None = None
    app_secret_secret: str | None = None
    verify_token: str | None = None
    enabled: bool = False
    webhook_path: str = "/api/v1/webhooks/whatsapp"


class PhoneIn(BaseModel):
    """A phone number on Twilio (decision 74), Plivo (78) or Smartping (81). Tokens are secrets; only their NAMES are stored here."""
    provider: Literal["twilio", "plivo", "smartping"] = "twilio"
    account_sid: str | None = Field(None, pattern=r"^AC[0-9a-fA-F]{32}$", description="Twilio Account SID")
    auth_id: str | None = Field(None, pattern=r"^[A-Za-z0-9]{10,40}$", description="Plivo Auth ID")
    auth_token_secret: str | None = Field(None, min_length=1, max_length=100,
                                          description="Name of an api_token secret: Twilio/Plivo auth token, or the Smartping x-api-token (outbound calls)")
    phone_number: str = Field(pattern=r"^\+[1-9]\d{7,14}$", description="The number in +E.164 form, e.g. +14155550123")
    sms_after_booking: bool = True
    public_url: str | None = Field(None, max_length=200, pattern=r"^https://[^/\s]+/?$",
                                   description="This server's public https address (e.g. an ngrok tunnel)")
    # Smartping
    api_base_url: str | None = Field(None, max_length=200, pattern=r"^https://[^\s]+$", description="Smartping API host for outbound calls")
    transfer_type: Literal["none", "queue", "external_number"] = "none"
    transfer_queue_id: str | None = Field(None, max_length=100, pattern=r"^[A-Za-z0-9-]+$")
    transfer_number: str | None = Field(None, pattern=r"^\+?\d{6,15}$")
    rotate_stream_key: bool = False
    enabled: bool = True


WEBHOOKS = {"twilio": "/api/v1/webhooks/twilio/voice", "plivo": "/api/v1/webhooks/plivo/voice", "smartping": "/api/v1/smartping/stream/"}


class PhoneOut(BaseModel):
    configured: bool
    provider: str = "twilio"
    account_sid: str | None = None
    auth_id: str | None = None
    auth_token_secret: str | None = None
    phone_number: str | None = None
    sms_after_booking: bool = True
    public_url: str | None = None
    api_base_url: str | None = None
    transfer_type: str = "none"
    transfer_queue_id: str | None = None
    transfer_number: str | None = None
    stream_key: str | None = None
    enabled: bool = False
    webhook_path: str = WEBHOOKS["twilio"]


class OutboundCallIn(BaseModel):
    phone_number: str = Field(pattern=r"^\+?\d{10,15}$", description="Customer's number; 10 digits are taken as Indian")
    name: str | None = Field(None, max_length=100)
    purpose: str | None = Field(None, max_length=300, description="Why the bot is calling; it says this after the greeting")
