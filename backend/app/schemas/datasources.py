"""External data sources (design §5 module 8, §10 'Data sources')."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

NAME = r"^[a-z][a-z0-9_]{1,40}$"


class PostgresConfig(BaseModel):
    model_config = {"extra": "forbid"}
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(5432, ge=1, le=65535)
    database: str = Field(min_length=1, max_length=100)
    user: str = Field(min_length=1, max_length=100)
    sslmode: Literal["disable", "prefer", "require", "verify-ca", "verify-full"] = "prefer"


class RestConfig(BaseModel):
    model_config = {"extra": "forbid"}
    base_url: str = Field(min_length=8, max_length=500)
    headers: dict[str, str] = Field(default_factory=dict, max_length=10)
    auth: Literal["bearer", "header", "none"] = "bearer"
    auth_header: str | None = Field(None, max_length=60)
    test_url: str | None = Field(None, max_length=500)

    @field_validator("base_url", "test_url")
    @classmethod
    def _http(cls, v):
        if v is not None and not v.startswith(("http://", "https://")):
            raise ValueError("must start with http:// or https://")
        return v


def validate_config(kind: str, config: dict) -> dict:
    model = PostgresConfig if kind == "postgres" else RestConfig
    return model.model_validate(config).model_dump(mode="json", exclude_none=True)


class DataSourceCreate(BaseModel):
    name: str = Field(pattern=NAME)
    kind: Literal["postgres", "rest"]
    description: str | None = Field(None, max_length=500)
    config: dict
    secret: str | None = Field(None, description="Name of a db_password (postgres) or api_token (rest) secret")

    @model_validator(mode="after")
    def _cfg(self):
        try:
            self.config = validate_config(self.kind, self.config)
        except ValidationError as e:
            raise ValueError("; ".join(f"config.{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors())) from None
        return self


class DataSourceUpdate(BaseModel):
    description: str | None = Field(None, max_length=500)
    config: dict | None = None
    secret: str | None = None


class DataSourceOut(BaseModel):
    id: UUID
    bot_id: UUID | None
    name: str
    kind: str
    description: str | None
    config: dict
    secret: str | None
    created_at: datetime
