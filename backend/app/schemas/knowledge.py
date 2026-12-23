from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORM


class SourceOut(ORM):
    id: UUID
    bot_id: UUID
    kind: str
    title: str
    url: str | None
    mime: str | None
    size_bytes: int | None
    status: str
    error: str | None
    chunk_count: int
    config: dict
    created_at: datetime
    updated_at: datetime


class ChunkOut(BaseModel):
    id: int
    ord: int
    content: str
    metadata: dict


class SearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    top_k: int | None = Field(None, ge=1, le=20)
    min_score: float | None = Field(None, ge=0, le=1)


class SearchHit(BaseModel):
    chunk_id: int
    source: str
    score: float
    vector_score: float | None
    keyword_score: float | None
    content: str
