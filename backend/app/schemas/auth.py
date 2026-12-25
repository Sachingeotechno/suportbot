from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORM, Email


class LoginIn(BaseModel):
    email: Email
    password: str = Field(min_length=1, max_length=200)
    totp_code: str | None = Field(None, max_length=12, description="6-digit authenticator code, when 2FA is on")


class TotpCodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=12)


class TotpDisableIn(BaseModel):
    password: str = Field(min_length=1, max_length=200)
    code: str = Field(min_length=6, max_length=12)


class TotpSetupOut(BaseModel):
    secret: str
    otpauth_uri: str


class RefreshIn(BaseModel):
    refresh_token: str


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=200)


class ProfileIn(BaseModel):
    """Edit your own name or email. Changing the email needs your current password."""
    full_name: str | None = Field(None, min_length=1, max_length=100)
    email: Email | None = None
    current_password: str | None = None


class UserOut(ORM):
    id: UUID
    email: str
    full_name: str | None
    is_super_admin: bool
    is_active: bool
    totp_enabled: bool = False


class MembershipOut(BaseModel):
    org_id: UUID
    org_name: str
    org_slug: str
    role: str
    org_status: str = "active"


class MeOut(BaseModel):
    user: UserOut
    memberships: list[MembershipOut]


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: UserOut


class SignupIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: Email
    password: str = Field(min_length=8, max_length=200)
    org_name: str = Field(min_length=2, max_length=120)
    bot_name: str = Field(min_length=2, max_length=120)
    template: str | None = Field(None, max_length=60, description="Template pack key; empty = blank bot")


class SignupOut(TokenPair):
    org_id: UUID
    bot_id: UUID


class SignupOptions(BaseModel):
    enabled: bool
    templates: list[dict]
