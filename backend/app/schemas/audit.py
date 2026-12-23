from datetime import datetime
from uuid import UUID

from pydantic import field_serializer

from app.schemas.common import ORM


class AuditOut(ORM):
    id: int
    org_id: UUID | None
    user_id: UUID | None
    action: str
    target_type: str | None
    target_id: str | None
    diff: dict | None
    ip: object | None
    created_at: datetime

    @field_serializer("ip")
    def _ip(self, v):
        return str(v) if v is not None else None
