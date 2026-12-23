from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog

# Keys whose values must never reach the audit log.
_REDACT = {"password", "password_hash", "value", "ciphertext", "token", "refresh_token", "temp_password"}


def _clean(diff: dict | None) -> dict | None:
    if diff is None:
        return None
    return {k: ("***" if k in _REDACT else (_clean(v) if isinstance(v, dict) else v)) for k, v in diff.items()}


async def log(
    s: AsyncSession,
    *,
    action: str,
    org_id: UUID | None,
    user_id: UUID | None,
    target_type: str | None = None,
    target_id: object | None = None,
    diff: dict | None = None,
    ip: str | None = None,
) -> None:
    s.add(
        AuditLog(
            org_id=org_id,
            user_id=user_id,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            diff=_clean(diff),
            ip=ip,
        )
    )
