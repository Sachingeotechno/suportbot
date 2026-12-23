import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings

_ph = PasswordHasher()


# ---- passwords -------------------------------------------------------------
def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def generate_temp_password() -> str:
    return secrets.token_urlsafe(12)


# ---- JWT access tokens -----------------------------------------------------
def create_access_token(user_id: UUID) -> str:
    s = get_settings()
    now = datetime.now(UTC)
    payload = {"sub": str(user_id), "type": "access", "iat": now, "exp": now + timedelta(minutes=s.jwt_access_minutes)}
    return jwt.encode(payload, s.jwt_secret, algorithm="HS256")


def decode_access_token(token: str) -> UUID | None:
    try:
        payload = jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    if payload.get("type") != "access":
        return None
    try:
        return UUID(payload["sub"])
    except (KeyError, ValueError):
        return None


# ---- opaque tokens (refresh tokens, API keys) ------------------------------
def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_refresh_token() -> str:
    return "rt_" + secrets.token_urlsafe(32)


# ---- Fernet secrets --------------------------------------------------------
def _fernet() -> Fernet:
    key = get_settings().app_master_key
    if not key:
        raise RuntimeError("APP_MASTER_KEY is not set")
    return Fernet(key.encode())


def encrypt_secret(plaintext: str) -> bytes:
    return _fernet().encrypt(plaintext.encode())


def decrypt_secret(ciphertext: bytes) -> str:
    try:
        return _fernet().decrypt(bytes(ciphertext)).decode()
    except InvalidToken as e:
        raise RuntimeError("cannot decrypt secret: wrong APP_MASTER_KEY") from e


# ---- PII masking -----------------------------------------------------------
def mask_phone(phone: str) -> str:
    digits = "".join(c for c in phone if c.isdigit())
    if len(digits) < 4:
        return "x" * len(digits)
    return digits[:2] + "x" * (len(digits) - 4) + digits[-2:]


# ---- chat sessions (public widget) ----------------------------------------
def create_session_token(conversation_id: UUID, bot_id: UUID) -> str:
    """Signed, stateless session id for the public chat API (design §3: 'signed session id')."""
    s = get_settings()
    now = datetime.now(UTC)
    payload = {"sub": str(conversation_id), "bot": str(bot_id), "type": "chat", "iat": now, "exp": now + timedelta(hours=s.chat_session_hours)}
    return "st_" + jwt.encode(payload, s.jwt_secret, algorithm="HS256")


def decode_session_token(token: str) -> tuple[UUID, UUID] | None:
    if not token or not token.startswith("st_"):
        return None
    try:
        p = jwt.decode(token[3:], get_settings().jwt_secret, algorithms=["HS256"])
        if p.get("type") != "chat":
            return None
        return UUID(p["sub"]), UUID(p["bot"])
    except (jwt.PyJWTError, KeyError, ValueError):
        return None


def new_api_key(kind: str) -> str:
    return ("pk_live_" if kind == "public_widget" else "sk_live_") + secrets.token_urlsafe(24)
