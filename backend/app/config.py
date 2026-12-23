from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "dev"
    database_url: str = "postgresql+asyncpg://localhost/supportbot"
    # NullPool is used in tests so connections never outlive an event loop.
    db_null_pool: bool = False

    jwt_secret: str = "change-me-in-production-please-32b"
    jwt_access_minutes: int = 15
    jwt_refresh_days: int = 7

    # Fernet key (urlsafe base64, 32 bytes). Generate with:
    #   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    app_master_key: str = ""

    login_rate_limit_per_minute: int = 5
    # Self-service sign-up: anyone can create an account, an organization and a first bot.
    signup_enabled: bool = True
    signup_rate_limit_per_hour: int = 5  # per IP address
    cors_origins: list[str] = ["http://localhost:5173"]
    # Origins of the platform itself (full-page chat /c/{slug}); always allowed for widget keys.
    public_origins: list[str] = ["http://localhost:8080"]
    # Public https address of this server (e.g. a tunnel). Twilio signs the exact URL it calls; if unset, the
    # forwarded scheme/host headers are used.
    public_base_url: str | None = None
    chat_session_hours: int = 24
    chat_messages_per_minute: int = 20
    chat_sessions_per_minute: int = 10

    # Knowledge uploads (design §8). Docker mounts /data/uploads.
    upload_dir: str = "./data/uploads"
    max_upload_mb: int = 20

    # LLM. Keys normally come from per-org secrets; these optional platform defaults
    # are used only when a bot has no key secret configured.
    llm_timeout_s: float = 30.0
    gemini_api_key: str | None = None
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    # The offline "fake" provider (deterministic, no network) for tests and demos.
    allow_fake_llm: bool = True

    # Phase 5 operations.
    sms_provider: str = "console"  # only the logging provider exists so far (DECISIONS 50)
    whatsapp_graph_url: str = "https://graph.facebook.com/v21.0"
    # External data sources may not point at private/loopback addresses unless this is set
    # (on a shared VM a private address would reach the platform's own services).
    datasource_allow_private: bool = False
    datasource_timeout_s: float = 5.0
    live_stream_seconds: int = 50  # SSE streams end after this; clients reconnect

    # Phase 6 hardening.
    log_format: str = "json"   # json (one object per line) | text
    log_level: str = "INFO"
    metrics_token: str | None = None  # when set, GET /metrics needs "Authorization: Bearer <token>"
    default_monthly_token_budget: int | None = None  # tokens per org per month; None = unlimited
    retention_default_days: int | None = None  # conversations kept this long when an org sets nothing
    retention_hour_utc: int = 21  # nightly housekeeping (21:00 UTC = 02:30 IST)
    webhook_max_attempts: int = 5
    totp_issuer: str = "SupportBot"

    # Optional bootstrap of the first platform super admin at startup.
    superadmin_email: str | None = None
    superadmin_password: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
