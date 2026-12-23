from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import ORM, Email

Role = Literal["org_admin", "editor", "operator", "viewer"]
SLUG = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"


class OrgSettings(BaseModel):
    """Known keys are validated; other keys (branding, locale…) pass through."""
    model_config = {"extra": "allow"}
    timezone: str | None = Field(None, max_length=60)
    retention_days: int | None = Field(None, ge=7, le=3650, description="Delete conversations this many days after their last message")
    monthly_token_budget: int | None = Field(None, ge=0, le=10_000_000_000, description="LLM tokens per calendar month; 0/None = platform default")


def _settings(v: dict | None) -> dict | None:
    if v is None:
        return v
    known = OrgSettings.model_validate(v).model_dump(exclude_unset=True)
    return {**v, **known}


class OrgCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str = Field(min_length=2, max_length=60, pattern=SLUG)
    settings: dict = Field(default_factory=dict)

    _check = field_validator("settings")(classmethod(lambda cls, v: _settings(v)))


class OrgUpdate(BaseModel):
    """`settings` is merged into the stored settings; a key set to null is removed."""
    name: str | None = Field(default=None, min_length=2, max_length=120)
    settings: dict | None = None

    _check = field_validator("settings")(classmethod(lambda cls, v: _settings(v)))


class OrgOut(ORM):
    id: UUID
    name: str
    slug: str
    settings: dict
    status: str = "active"
    created_at: datetime


class MemberCreate(BaseModel):
    email: Email
    full_name: str | None = Field(default=None, max_length=120)
    role: Role
    password: str | None = Field(default=None, min_length=8, max_length=200)


class MemberUpdate(BaseModel):
    role: Role


class MemberOut(BaseModel):
    user_id: UUID
    email: str
    full_name: str | None
    role: str
    is_active: bool


class MemberCreated(MemberOut):
    temp_password: str | None = None  # shown once when a new user was created without a password


class PasswordReset(BaseModel):
    temp_password: str
