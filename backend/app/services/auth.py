from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update

from app.config import get_settings
from app.db import session_scope
from app.errors import AppError
from app.models import Membership, Organization, RefreshToken, User
from app.security import create_access_token, decrypt_secret, encrypt_secret, hash_password, new_refresh_token, sha256_hex, verify_password
from app.services import audit, totp

# Constant-cost dummy hash so unknown emails take as long as wrong passwords.
_DUMMY_HASH = hash_password("dummy-password-for-timing")


async def _issue(s, user: User) -> tuple[str, str]:
    raw = new_refresh_token()
    s.add(
        RefreshToken(
            user_id=user.id,
            token_hash=sha256_hex(raw),
            expires_at=datetime.now(UTC) + timedelta(days=get_settings().jwt_refresh_days),
        )
    )
    return create_access_token(user.id), raw


async def login(email: str, password: str, ip: str | None, totp_code: str | None = None) -> tuple[User, str, str]:
    failed: AppError | None = None
    async with session_scope(bypass=True) as s:
        user = await s.scalar(select(User).where(User.email == email.lower()))
        ok = verify_password(password, user.password_hash if user else _DUMMY_HASH)
        if not user or not ok:
            await audit.log(s, action="auth.login_failed", org_id=None, user_id=user.id if user else None,
                            diff={"email": email.lower(), "reason": "unknown email" if not user else "wrong password"}, ip=ip)
            failed = AppError(401, "invalid_credentials", "Wrong email or password.")
        elif not user.is_active:
            # The password was right, so saying why is safe and saves a support call.
            await audit.log(s, action="auth.login_failed", org_id=None, user_id=user.id, diff={"email": email.lower(), "reason": "account blocked"}, ip=ip)
            failed = AppError(403, "account_blocked", "This account has been blocked. Contact the platform administrator.")
        elif user.totp_enabled:
            # Password was right; now the second factor. Only reveal that 2FA is needed after it.
            if not totp_code:
                raise AppError(401, "totp_required", "enter the 6-digit code from your authenticator app", {"totp_code": "required"})
            step = totp.verify(decrypt_secret(user.totp_secret), totp_code, last_step=user.totp_last_step)
            if step is None:
                await audit.log(s, action="auth.totp_failed", org_id=None, user_id=user.id, ip=ip)
                failed = AppError(401, "invalid_totp", "that code is not valid; wait for a new one", {"totp_code": "invalid"})
            else:
                user.totp_last_step = step
    if failed:
        raise failed  # after the block, so the failed-attempt audit row is committed
    async with session_scope(bypass=True) as s:
        user = await s.get(User, user.id)
        access, refresh = await _issue(s, user)
        await audit.log(s, action="auth.login", org_id=None, user_id=user.id, ip=ip)
        return user, access, refresh


async def refresh(raw: str) -> tuple[User, str, str]:
    """Rotate a refresh token. Re-use of a revoked token revokes the whole family."""
    now = datetime.now(UTC)
    reused = False
    async with session_scope(bypass=True) as s:
        rt = await s.scalar(select(RefreshToken).where(RefreshToken.token_hash == sha256_hex(raw)).with_for_update())
        if rt is None or rt.expires_at <= now:
            raise AppError(401, "invalid_refresh", "invalid or expired refresh token")
        if rt.revoked_at is not None:
            await s.execute(
                update(RefreshToken).where(RefreshToken.user_id == rt.user_id, RefreshToken.revoked_at.is_(None)).values(revoked_at=now)
            )
            await audit.log(s, action="auth.refresh_reuse_detected", org_id=None, user_id=rt.user_id)
            reused = True  # commit the revocation (leave the block normally), then reject
        else:
            user = await s.get(User, rt.user_id)
            if user is None or not user.is_active:
                raise AppError(401, "invalid_refresh", "user inactive")
            rt.revoked_at = now
            access, new_raw = await _issue(s, user)
    if reused:
        raise AppError(401, "invalid_refresh", "refresh token already used")
    return user, access, new_raw


async def logout(raw: str) -> None:
    async with session_scope(bypass=True) as s:
        await s.execute(
            update(RefreshToken)
            .where(RefreshToken.token_hash == sha256_hex(raw), RefreshToken.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )


async def memberships_of(user_id: UUID) -> list[dict]:
    async with session_scope(user_id=user_id) as s:
        rows = await s.execute(
            select(Membership.org_id, Membership.role, Organization.name, Organization.slug, Organization.status)
            .join(Organization, Organization.id == Membership.org_id)
            .where(Membership.user_id == user_id)
            .order_by(Organization.name)
        )
        return [{"org_id": r.org_id, "role": r.role, "org_name": r.name, "org_slug": r.slug, "org_status": r.status} for r in rows]


async def change_password(user_id: UUID, current: str, new: str, ip: str | None) -> None:
    # Platform-level write (user row + org-less audit entry), keyed strictly by user_id.
    async with session_scope(user_id=user_id, bypass=True) as s:
        user = await s.get(User, user_id)
        if not verify_password(current, user.password_hash):
            raise AppError(400, "invalid_password", "current password is wrong", {"current_password": "wrong password"})
        user.password_hash = hash_password(new)
        await s.execute(
            update(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)).values(revoked_at=datetime.now(UTC))
        )
        await audit.log(s, action="auth.password_changed", org_id=None, user_id=user_id, ip=ip)


async def email_taken(s, email: str, exclude: UUID) -> bool:
    return bool(await s.scalar(select(User.id).where(User.email == email.lower(), User.id != exclude)))


async def update_profile(user_id: UUID, *, full_name: str | None, email: str | None, current_password: str | None,
                         ip: str | None) -> User:
    """A user edits their own name or email (decision 90). A new email needs the current password."""
    async with session_scope(user_id=user_id, bypass=True) as s:
        user = await s.get(User, user_id)
        diff: dict = {}
        if full_name is not None and full_name.strip() != (user.full_name or ""):
            diff["full_name"] = [user.full_name, full_name.strip()]
            user.full_name = full_name.strip()
        if email is not None and email.lower() != user.email:
            if not current_password or not verify_password(current_password, user.password_hash):
                raise AppError(400, "invalid_password", "enter your current password to change your email",
                               {"current_password": "wrong password" if current_password else "required to change the email"})
            if await email_taken(s, email, user.id):
                raise AppError(409, "conflict", "another account already uses this email", {"email": "already in use"})
            diff["email"] = [user.email, email.lower()]
            user.email = email.lower()
        if diff:
            await audit.log(s, action="auth.profile_changed", org_id=None, user_id=user_id, target_type="user", target_id=user_id,
                            diff=diff, ip=ip)
        await s.flush()
        await s.refresh(user)
        s.expunge(user)
        return user


async def ensure_super_admin(email: str, password: str) -> bool:
    """Create the platform super admin if none exists. Returns True if created."""
    async with session_scope(bypass=True) as s:
        if await s.scalar(select(User.id).where(User.is_super_admin.is_(True)).limit(1)):
            return False
        s.add(User(email=email.lower(), password_hash=hash_password(password), full_name="Super Admin", is_super_admin=True))
        return True


# ---- TOTP 2FA (optional, per user) ------------------------------------------------
async def totp_setup(user_id: UUID, ip: str | None) -> dict:
    async with session_scope(bypass=True) as s:
        user = await s.get(User, user_id)
        if user.totp_enabled:
            raise AppError(409, "conflict", "two-factor login is already on; turn it off first to change the device")
        secret = totp.new_secret()
        user.totp_secret, user.totp_last_step = encrypt_secret(secret), None
        await audit.log(s, action="auth.totp_setup", org_id=None, user_id=user.id, ip=ip)
        return {"secret": secret, "otpauth_uri": totp.otpauth_uri(secret, user.email, get_settings().totp_issuer)}


async def totp_enable(user_id: UUID, code: str, ip: str | None) -> None:
    async with session_scope(bypass=True) as s:
        user = await s.get(User, user_id)
        if user.totp_enabled:
            raise AppError(409, "conflict", "two-factor login is already on")
        if not user.totp_secret:
            raise AppError(409, "conflict", "start the setup first")
        step = totp.verify(decrypt_secret(user.totp_secret), code)
        if step is None:
            raise AppError(422, "validation_error", "that code is not valid; check the device time and try the next code", {"code": "invalid"})
        user.totp_enabled, user.totp_last_step = True, step
        await audit.log(s, action="auth.totp_enabled", org_id=None, user_id=user.id, ip=ip)


async def totp_disable(user_id: UUID, password: str, code: str, ip: str | None) -> None:
    async with session_scope(bypass=True) as s:
        user = await s.get(User, user_id)
        if not user.totp_enabled:
            return
        if not verify_password(password, user.password_hash):
            raise AppError(422, "validation_error", "wrong password", {"password": "invalid"})
        if totp.verify(decrypt_secret(user.totp_secret), code, last_step=user.totp_last_step) is None:
            raise AppError(422, "validation_error", "that code is not valid", {"code": "invalid"})
        user.totp_enabled, user.totp_secret, user.totp_last_step = False, None, None
        await audit.log(s, action="auth.totp_disabled", org_id=None, user_id=user.id, ip=ip)
