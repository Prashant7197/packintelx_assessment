"""Application configuration loaded exclusively from the environment / .env file.

No secret has a usable default: the app refuses to start without a strong JWT secret.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class WorkflowBackend(StrEnum):
    """Which workflow dispatcher implementation to use.

    ``deferred`` keeps analyses in QUEUED state; ``n8n`` triggers the reusable n8n workflow.
    """

    DEFERRED = "deferred"
    N8N = "n8n"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Application -----------------------------------------------------------
    app_name: str = "PackIntel Competitive Analysis API"
    environment: Environment = Environment.LOCAL
    debug: bool = False
    log_level: str = "INFO"
    api_v1_prefix: str = "/api/v1"
    cors_allowed_origins: list[str] = Field(default_factory=list)

    # --- Database --------------------------------------------------------------
    database_url: str = Field(
        ...,
        description="SQLAlchemy async URL, e.g. postgresql+asyncpg://user:pass@host:5432/db",
    )
    database_echo: bool = False
    database_pool_size: int = 5
    database_max_overflow: int = 10

    # --- Auth / JWT ------------------------------------------------------------
    jwt_secret_key: SecretStr = Field(..., description="HMAC secret, min 32 chars")
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = Field(default=60, ge=1, le=24 * 60)
    jwt_issuer: str = "packintel-api"
    jwt_audience: str = "packintel-clients"

    # --- Credential encryption (OAuth tokens at rest) ---------------------------
    credentials_encryption_key: SecretStr | None = Field(
        default=None,
        description=(
            "Fernet key(s) for encrypting third-party tokens at rest. Comma-separated for key "
            "rotation: the first key encrypts, all keys decrypt."
        ),
    )

    # --- Gmail OAuth 2.0 ---------------------------------------------------------
    google_oauth_client_id: str | None = None
    google_oauth_client_secret: SecretStr | None = None
    google_oauth_redirect_uri: str = (
        "http://localhost:8000/api/v1/email-connections/gmail/callback"
    )
    # Browser-facing consent URL vs. server-to-server endpoints (separately configurable so a
    # local mock provider can be used for keyless testing).
    google_oauth_authorize_url: str = "https://accounts.google.com/o/oauth2/v2/auth"
    google_oauth_token_url: str = "https://oauth2.googleapis.com/token"
    google_oauth_revoke_url: str = "https://oauth2.googleapis.com/revoke"
    google_userinfo_url: str = "https://openidconnect.googleapis.com/v1/userinfo"
    gmail_api_base_url: str = "https://gmail.googleapis.com"
    google_http_timeout_seconds: float = Field(default=20.0, gt=0)
    oauth_state_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    # Deliveries stuck in SENDING longer than this are failed (outcome unknown, never SENT).
    email_sending_timeout_seconds: int = Field(default=600, ge=60)

    # --- Workflow --------------------------------------------------------------
    workflow_backend: WorkflowBackend = WorkflowBackend.DEFERRED
    workflow_name: str = "competitive-analysis"
    n8n_webhook_url: str | None = Field(
        default=None, description="Production webhook URL of the competitive-analysis workflow"
    )
    packintel_workflow_secret: SecretStr | None = Field(
        default=None,
        description="Shared HMAC secret for backend<->n8n request signing (min 32 chars)",
    )
    n8n_connect_timeout_seconds: float = Field(default=5.0, gt=0)
    n8n_read_timeout_seconds: float = Field(default=15.0, gt=0)
    n8n_max_attempts: int = Field(default=3, ge=1, le=10)
    n8n_retry_backoff_seconds: float = Field(default=1.0, ge=0)
    callback_signature_tolerance_seconds: int = Field(default=300, ge=30)
    callback_max_body_bytes: int = Field(default=5 * 1024 * 1024, ge=1024)
    # Executions without a callback after this long are marked FAILED (workflow_timeout).
    workflow_timeout_seconds: int = Field(default=900, ge=30)
    watchdog_enabled: bool = True
    watchdog_interval_seconds: int = Field(default=60, ge=5)

    # --- Pagination ------------------------------------------------------------
    default_page_size: int = 20
    max_page_size: int = 100

    @field_validator("jwt_secret_key")
    @classmethod
    def _strong_secret(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("JWT_SECRET_KEY must be at least 32 characters long")
        return value

    @field_validator("jwt_algorithm")
    @classmethod
    def _supported_algorithm(cls, value: str) -> str:
        if value not in {"HS256", "HS384", "HS512"}:
            raise ValueError("JWT_ALGORITHM must be one of HS256, HS384, HS512")
        return value

    @field_validator("packintel_workflow_secret")
    @classmethod
    def _strong_workflow_secret(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and len(value.get_secret_value()) < 32:
            raise ValueError("PACKINTEL_WORKFLOW_SECRET must be at least 32 characters long")
        return value

    @model_validator(mode="after")
    def _n8n_requires_config(self) -> Settings:
        if self.workflow_backend == WorkflowBackend.N8N and (
            not self.n8n_webhook_url or self.packintel_workflow_secret is None
        ):
            raise ValueError(
                "WORKFLOW_BACKEND=n8n requires N8N_WEBHOOK_URL and PACKINTEL_WORKFLOW_SECRET"
            )
        return self

    @model_validator(mode="after")
    def _gmail_requires_config(self) -> Settings:
        if self.google_oauth_client_id and (
            self.google_oauth_client_secret is None or self.credentials_encryption_key is None
        ):
            raise ValueError(
                "GOOGLE_OAUTH_CLIENT_ID requires GOOGLE_OAUTH_CLIENT_SECRET and "
                "CREDENTIALS_ENCRYPTION_KEY"
            )
        return self

    @property
    def gmail_enabled(self) -> bool:
        return bool(self.google_oauth_client_id)

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
