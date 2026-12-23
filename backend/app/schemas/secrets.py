from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORM


class SecretCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    kind: Literal["llm_api_key", "db_password", "webhook_secret", "api_token"]
    value: str = Field(min_length=1, max_length=10_000)


class SecretOut(ORM):  # never carries the value
    id: UUID
    name: str
    kind: str
    created_at: datetime
