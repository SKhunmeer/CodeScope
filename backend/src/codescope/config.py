"""
Centralized application configuration.

All settings are read from environment variables or a .env file.
No credentials are hardcoded here. Required fields have no default
and will raise a ValidationError on startup if absent.

Production guards (model_validator): debug/SQL echo forbidden,
placeholder secrets rejected, JSON logs enforced.
Secrets are never logged: DSN fields use redacted reprs.
"""

from __future__ import annotations

import ipaddress
from functools import lru_cache

from pydantic import Field, PostgresDsn, RedisDsn, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_PLACEHOLDER_SECRETS = {"changeme", "password", "secret", "change-me", "postgres", "redis"}


def _redact_dsn(url: str) -> str:
    """Replace the password in a DSN with '***' for safe repr/logging."""
    if "://" not in url:
        return "***"
    scheme, rest = url.split("://", 1)
    if "@" not in rest:
        return url
    userinfo, host = rest.rsplit("@", 1)
    if ":" in userinfo:
        user = userinfo.split(":", 1)[0]
        return f"{scheme}://{user}:***@{host}"
    return url


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,  # never echo secrets into validation errors
    )

    # ------------------------------------------------------------------ #
    # Application
    # ------------------------------------------------------------------ #
    app_name: str = "CodeScope"
    app_version: str = "0.1.0"
    environment: str = Field(
        default="development",
        description="One of: development, test, production",
    )
    debug: bool = Field(default=False, description="Enable debug mode. Never True in production.")
    log_level: str = Field(default="INFO", description="Logging level: DEBUG, INFO, WARNING, ERROR")
    log_format: str = Field(
        default="json",
        description="Log output format: 'json' (production) or 'console' (development)",
    )

    # ------------------------------------------------------------------ #
    # API server
    # ------------------------------------------------------------------ #
    api_host: str = Field(default="0.0.0.0", description="Uvicorn bind host")
    api_port: int = Field(default=8000, description="Uvicorn bind port")
    api_workers: int = Field(default=1, description="Uvicorn worker count")
    max_request_body_bytes: int = Field(
        default=1024 * 1024,
        ge=1,
        description="Maximum request body size for API routes other than the GitHub webhook endpoint.",
    )
    trusted_hosts: str = Field(
        default="",
        description=(
            "Comma-separated Host header values accepted by the API (e.g. api.example.com). "
            "Empty disables host checking in development; required in production."
        ),
    )

    # ------------------------------------------------------------------ #
    # Database — PostgreSQL + pgvector
    # ------------------------------------------------------------------ #
    database_url: PostgresDsn = Field(
        ...,
        description=(
            "Async PostgreSQL DSN. Must use asyncpg driver: "
            "postgresql+asyncpg://user:password@host:port/dbname"
        ),
    )
    database_pool_size: int = Field(default=10, ge=1, le=100)
    database_max_overflow: int = Field(default=20, ge=0, le=100)
    database_pool_timeout: int = Field(default=30, ge=1)
    database_echo: bool = Field(
        default=False,
        description="Echo SQL statements. Never True in production.",
    )

    # ------------------------------------------------------------------ #
    # Redis
    # ------------------------------------------------------------------ #
    redis_url: RedisDsn = Field(
        ...,
        description="Redis DSN: redis://host:port/db  or  redis://:password@host:port/db",
    )
    redis_max_connections: int = Field(default=20, ge=1)

    # ------------------------------------------------------------------ #
    # GitHub App (optional until GitHub features are used)
    # ------------------------------------------------------------------ #
    github_app_id: str | None = Field(
        default=None,
        description="GitHub App ID (numeric). Required to mint App JWTs / installation tokens.",
    )
    github_app_private_key: str | None = Field(
        default=None,
        description=(
            "GitHub App RSA private key in PEM form. Supports multiline .env values "
            "(use \\n escapes or quoted multiline). Never log or expose this value."
        ),
    )
    github_api_base_url: str = Field(
        default="https://api.github.com",
        description="GitHub REST API base URL (override only for tests or enterprise mocks).",
    )
    github_api_version: str = Field(
        default="2022-11-28",
        description="GitHub API version header value (X-GitHub-Api-Version).",
    )
    github_webhook_secret: str | None = Field(
        default=None,
        description=(
            "Shared secret used to verify GitHub webhook signatures (HMAC-SHA256). "
            "Required by the webhook endpoint; verification fails closed when unset. "
            "Never log or expose this value."
        ),
    )
    github_webhook_max_body_bytes: int = Field(
        default=5 * 1024 * 1024,
        ge=1,
        description="Maximum accepted GitHub webhook request body size in bytes.",
    )
    # Webhook background worker (Task 3.4). Disabled by default: the worker
    # is a separate process (codescope-webhook-worker) and must be turned
    # on explicitly. All values have safe development defaults.
    webhook_worker_enabled: bool = Field(
        default=False,
        description="Enable the webhook processing worker entry point. The API process never runs it.",
    )
    webhook_worker_poll_interval_seconds: float = Field(
        default=2.0,
        ge=0.1,
        description="Idle polling interval for pending webhook receipts.",
    )
    webhook_worker_batch_size: int = Field(
        default=10,
        ge=1,
        le=100,
        description="Maximum receipts claimed per polling cycle.",
    )
    webhook_worker_concurrency: int = Field(
        default=5,
        ge=1,
        le=50,
        description="Maximum receipts processed at the same time by one worker process.",
    )
    webhook_worker_max_attempts: int = Field(
        default=5,
        ge=1,
        le=100,
        description="Maximum processing attempts per receipt before it is marked failed.",
    )
    webhook_worker_initial_retry_delay_seconds: float = Field(
        default=5.0,
        gt=0,
        description="First retry delay; doubles on each attempt up to the maximum.",
    )
    webhook_worker_max_retry_delay_seconds: float = Field(
        default=300.0,
        gt=0,
        description="Upper cap for exponential retry delays (and provider Retry-After hints).",
    )
    webhook_worker_stale_timeout_seconds: float = Field(
        default=300.0,
        gt=0,
        description="Worker lease length. Processing rows past lease expiry are claimable again.",
    )
    # AI review engine (Task 4). Disabled by default: no provider is
    # configured and no review runs. All values have safe defaults.
    ai_review_enabled: bool = Field(
        default=False,
        description="Enable AI review on pull_request opened/synchronize/reopened events. Default off.",
    )
    ai_provider: str = Field(
        default="none",
        description="AI provider name: 'none' (default), 'openai', or 'anthropic'.",
    )
    ai_model: str = Field(
        default="",
        description="Model name for the configured provider. Empty uses the provider default hint.",
    )
    ai_api_key: str | None = Field(
        default=None,
        description="API key for the AI provider, from the environment only. Never log or expose this value.",
    )
    ai_api_base_url: str | None = Field(
        default=None,
        description="Optional base URL override for the AI provider endpoint (tests/enterprise mocks).",
    )
    ai_timeout_seconds: float = Field(
        default=60.0,
        ge=1.0,
        le=600.0,
        description="Per-request AI provider timeout in seconds.",
    )
    ai_max_retries: int = Field(
        default=2,
        ge=0,
        le=10,
        description="Bounded retries inside the provider client for transient failures.",
    )
    ai_max_diff_chars: int = Field(
        default=120000,
        ge=1000,
        description="Total diff characters budget per review request. Files past the budget are reported skipped.",
    )
    ai_max_files_per_review: int = Field(
        default=50,
        ge=1,
        le=500,
        description="Maximum changed files sent to the provider per review. Rest are reported skipped.",
    )
    ai_max_patch_chars_per_file: int = Field(
        default=20000,
        ge=500,
        description="Per-file patch character cap inside one review request.",
    )
    # GitHub review publishing (Task 5). Disabled by default: DB rows
    # are the intent, publishing runs only in the webhook worker.
    github_review_publishing_enabled: bool = Field(
        default=False,
        description="Enable publishing persisted AI reviews to GitHub. Default off.",
    )
    github_review_max_comments_per_review: int = Field(
        default=100,
        ge=1,
        le=3000,
        description="Max inline comments in one GitHub review; excess findings fall back to the summary.",
    )
    github_review_max_summary_chars: int = Field(
        default=60000,
        ge=1000,
        le=65000,
        description="Max summary body characters (GitHub limit is 65536).",
    )

    # ------------------------------------------------------------------ #
    # RAG: repository indexing and semantic retrieval (Task 11).
    # Disabled by default like AI review. Requires an OpenAI-compatible
    # embeddings endpoint (AI_EMBEDDING_MODEL + API key) plus pgvector.
    # ------------------------------------------------------------------ #
    rag_enabled: bool = Field(
        default=False,
        description="Enable repository indexing and retrieval-augmented AI reviews. Default off.",
    )
    ai_embedding_provider: str = Field(
        default="openai",
        description="Embedding provider name. Only 'openai' (OpenAI-compatible /embeddings) is supported.",
    )
    ai_embedding_model: str = Field(
        default="",
        description="Embedding model name, e.g. text-embedding-3-small. Required when RAG is enabled.",
    )
    ai_embedding_dimensions: int = Field(
        default=1536,
        ge=1,
        description="Embedding vector dimension. The database schema stores vector(1536).",
    )
    ai_embedding_api_key: str | None = Field(
        default=None,
        description="Optional embedding API key; falls back to AI_API_KEY. Never log or expose this value.",
    )
    ai_embedding_base_url: str | None = Field(
        default=None,
        description="Optional OpenAI-compatible embeddings base URL. Defaults to AI_API_BASE_URL for openai or OpenAI.",
    )
    ai_embedding_batch_size: int = Field(
        default=64,
        ge=1,
        le=1000,
        description="Maximum texts sent in one embeddings request.",
    )
    rag_chunk_max_chars: int = Field(
        default=2400,
        ge=200,
        le=50000,
        description="Maximum characters per code chunk.",
    )
    rag_chunk_overlap_chars: int = Field(
        default=200,
        ge=0,
        le=5000,
        description="Character overlap between consecutive chunks of one file.",
    )
    rag_max_file_bytes: int = Field(
        default=200000,
        ge=1000,
        description="Repository files larger than this many bytes are skipped during indexing.",
    )
    rag_max_files_per_repository: int = Field(
        default=2000,
        ge=1,
        le=50000,
        description="Maximum files indexed per repository run.",
    )
    rag_top_k: int = Field(
        default=8,
        ge=1,
        le=50,
        description="Number of repository chunks retrieved per pull request review.",
    )
    rag_min_similarity: float = Field(
        default=0.25,
        ge=0.0,
        le=1.0,
        description="Minimum cosine similarity (1 - cosine distance) for a retrieved chunk.",
    )
    rag_max_context_chars: int = Field(
        default=12000,
        ge=500,
        description="Total character budget for retrieved context injected into a review prompt.",
    )
    rag_index_max_attempts: int = Field(
        default=3,
        ge=1,
        le=20,
        description="Maximum indexing attempts per queued index request before it is marked failed.",
    )

    # ------------------------------------------------------------------ #
    # LangSmith tracing for the AI/RAG pipeline (Task 11). Optional.
    # ------------------------------------------------------------------ #
    langsmith_tracing: bool = Field(
        default=False,
        description="Send AI/RAG review traces to LangSmith. Default off.",
    )
    langsmith_api_key: str | None = Field(
        default=None,
        description="LangSmith API key. Required when LANGSMITH_TRACING=true. Never log or expose this value.",
    )
    langsmith_project: str = Field(
        default="codescope",
        description="LangSmith project name for review traces.",
    )
    langsmith_endpoint: str | None = Field(
        default=None,
        description="Optional LangSmith API endpoint override (defaults to the LangSmith SDK default).",
    )
    ai_input_cost_per_million_usd: float | None = Field(
        default=None,
        ge=0.0,
        description="Optional input token price per 1M tokens for estimated cost reports. Unset = not computed.",
    )
    ai_output_cost_per_million_usd: float | None = Field(
        default=None,
        ge=0.0,
        description="Optional output token price per 1M tokens for estimated cost reports. Unset = not computed.",
    )

    # Dashboard session auth (Task 7). The secret signs session
    # cookies. Unset = login fails closed (503). Never log it.
    dashboard_session_secret: str | None = Field(
        default=None,
        description="HMAC secret for dashboard session cookies. Required to enable login.",
    )
    dashboard_cookie_secure: bool = Field(
        default=False,
        description="Set Secure flag on session cookies. Forced true in production.",
    )
    dashboard_cookie_samesite: str = Field(
        default="lax",
        description="Session/CSRF cookie SameSite value: 'lax', 'strict', or 'none' (cross-site deploys need 'none' with Secure).",
    )
    dashboard_session_ttl_seconds: int = Field(default=7 * 24 * 3600, ge=300, le=30 * 24 * 3600)
    cors_allow_origins: str = Field(
        default="http://localhost:3000",
        description="Comma-separated browser origins allowed to call the API with credentials.",
    )

    # API rate limiting (Task 8). Redis-backed fixed-window counters.
    # Enabled by default. When Redis is unavailable the limiter fails open
    # (requests are allowed) and logs a warning; see docs/task8-audit.md.
    rate_limit_enabled: bool = Field(
        default=True,
        description="Enable Redis-backed rate limiting on sensitive endpoints.",
    )
    rate_limit_trusted_proxies: str = Field(
        default="",
        description=(
            "Comma-separated IPs or CIDRs of reverse proxies trusted to set "
            "X-Forwarded-For. Empty means never trust that header."
        ),
    )
    rate_limit_login_ip_limit: int = Field(default=10, ge=1)
    rate_limit_login_ip_window_seconds: int = Field(default=300, ge=1)
    rate_limit_login_account_limit: int = Field(default=5, ge=1)
    rate_limit_login_account_window_seconds: int = Field(default=900, ge=1)
    rate_limit_register_ip_limit: int = Field(default=5, ge=1)
    rate_limit_register_ip_window_seconds: int = Field(default=600, ge=1)
    rate_limit_register_account_limit: int = Field(default=3, ge=1)
    rate_limit_register_account_window_seconds: int = Field(default=3600, ge=1)
    rate_limit_install_ip_limit: int = Field(default=30, ge=1)
    rate_limit_install_ip_window_seconds: int = Field(default=60, ge=1)
    rate_limit_install_user_limit: int = Field(default=20, ge=1)
    rate_limit_install_user_window_seconds: int = Field(default=60, ge=1)

    # ------------------------------------------------------------------ #
    # Observability — OpenTelemetry
    # ------------------------------------------------------------------ #
    otel_enabled: bool = Field(
        default=True,
        description="Enable OpenTelemetry tracing. Set false to disable entirely.",
    )
    otel_service_name: str = Field(default="codescope", description="OTLP service.name resource attribute")
    otel_exporter_otlp_endpoint: str | None = Field(
        default=None,
        description="OTLP/HTTP endpoint, e.g. http://localhost:4318. None = no exporter (SDK still traces).",
    )
    otel_traces_sampler_arg: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        description="Trace sampling ratio (ParentBased TraceIdRatioBased).",
    )
    metrics_enabled: bool = Field(
        default=True,
        description="Enable Prometheus metrics middleware and /metrics endpoint.",
    )

    # ------------------------------------------------------------------ #
    # Validators
    # ------------------------------------------------------------------ #
    @field_validator("environment")
    @classmethod
    def validate_environment(cls, v: str) -> str:
        allowed = {"development", "test", "production"}
        if v.lower() not in allowed:
            raise ValueError(f"environment must be one of {allowed}")
        return v.lower()

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, v: str) -> str:
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        upper = v.upper()
        if upper not in allowed:
            raise ValueError(f"log_level must be one of {allowed}")
        return upper

    @field_validator("log_format")
    @classmethod
    def validate_log_format(cls, v: str) -> str:
        allowed = {"json", "console"}
        lower = v.lower()
        if lower not in allowed:
            raise ValueError(f"log_format must be one of {allowed}")
        return lower

    @field_validator("github_app_id")
    @classmethod
    def validate_github_app_id(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        s = str(v).strip()
        if not s.isdigit():
            raise ValueError("github_app_id must be a numeric string")
        return s

    @field_validator("github_app_private_key")
    @classmethod
    def validate_github_app_private_key(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        # Allow .env escaped newlines
        pem = v.replace("\\n", "\n").strip()
        if "BEGIN" not in pem or "PRIVATE KEY" not in pem:
            raise ValueError("github_app_private_key must be a PEM private key")
        return pem

    @field_validator("github_api_base_url")
    @classmethod
    def validate_github_api_base_url(cls, v: str) -> str:
        if not v.startswith("http://") and not v.startswith("https://"):
            raise ValueError("github_api_base_url must start with http:// or https://")
        return v.rstrip("/")

    @field_validator("github_webhook_secret")
    @classmethod
    def validate_github_webhook_secret(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = str(v).strip()
        return s or None

    @field_validator("trusted_hosts")
    @classmethod
    def validate_trusted_hosts(cls, v: str) -> str:
        entries = [part.strip().lower() for part in v.split(",") if part.strip()]
        return ",".join(dict.fromkeys(entries))

    @field_validator("ai_embedding_dimensions")
    @classmethod
    def validate_embedding_dimensions(cls, v: int) -> int:
        if v != 1536:
            raise ValueError(
                "ai_embedding_dimensions must be 1536: the code_chunks.embedding column is vector(1536)"
            )
        return v

    @field_validator("ai_embedding_provider")
    @classmethod
    def validate_embedding_provider(cls, v: str) -> str:
        value = v.strip().lower()
        if value != "openai":
            raise ValueError("ai_embedding_provider must be 'openai' (OpenAI-compatible /embeddings)")
        return value

    @field_validator("dashboard_cookie_samesite")
    @classmethod
    def validate_dashboard_cookie_samesite(cls, v: str) -> str:
        value = v.strip().lower()
        if value not in {"lax", "strict", "none"}:
            raise ValueError("dashboard_cookie_samesite must be one of: lax, strict, none")
        return value

    @field_validator("rate_limit_trusted_proxies")
    @classmethod
    def validate_rate_limit_trusted_proxies(cls, v: str) -> str:
        entries = [part.strip() for part in v.split(",") if part.strip()]
        normalized: list[str] = []
        for entry in entries:
            try:
                network = ipaddress.ip_network(entry, strict=False)
            except ValueError as exc:
                raise ValueError(f"invalid trusted proxy entry: {entry!r}") from exc
            normalized.append(str(network))
        return ",".join(dict.fromkeys(normalized))

    @model_validator(mode="after")
    def enforce_production_guards(self) -> "Settings":
        if self.is_production:
            if not self.dashboard_session_secret:
                raise ValueError("DASHBOARD_SESSION_SECRET must be set in production")
            if self.debug:
                raise ValueError("DEBUG must be false in production")
            if self.database_echo:
                raise ValueError("DATABASE_ECHO must be false in production")
            if self.log_format != "json":
                raise ValueError("LOG_FORMAT must be 'json' in production")
            if not self.trusted_hosts:
                raise ValueError("TRUSTED_HOSTS must be set in production")
            if "*" in self.trusted_hosts.split(","):
                raise ValueError("TRUSTED_HOSTS must not allow '*' in production")
            origins = [o.strip() for o in self.cors_allow_origins.split(",") if o.strip()]
            if not origins:
                raise ValueError("CORS_ALLOW_ORIGINS must be set in production")
            for origin in origins:
                lowered = origin.lower()
                if "*" in lowered or "localhost" in lowered or "127.0.0.1" in lowered:
                    raise ValueError("CORS_ALLOW_ORIGINS must list real origins, not '*' or localhost, in production")
            if self.rag_enabled:
                if not self.ai_embedding_model.strip():
                    raise ValueError("AI_EMBEDDING_MODEL must be set when RAG_ENABLED=true")
                if not (self.ai_embedding_api_key or self.ai_api_key):
                    raise ValueError("AI_API_KEY or AI_EMBEDDING_API_KEY must be set when RAG_ENABLED=true")
            if self.langsmith_tracing and not self.langsmith_api_key:
                raise ValueError("LANGSMITH_API_KEY must be set when LANGSMITH_TRACING=true")
            for label, url in (("DATABASE_URL", self.database_url_str), ("REDIS_URL", self.redis_url_str)):
                password = url.split("://", 1)[1].rsplit("@", 1)[0].split(":", 1)[-1] if "@" in url.split("://", 1)[1] else ""
                if password.lower() in _PLACEHOLDER_SECRETS or not password:
                    raise ValueError(f"{label} must contain a real (non-placeholder) password in production")
        return self

    # ------------------------------------------------------------------ #
    # Convenience properties
    # ------------------------------------------------------------------ #
    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def is_test(self) -> bool:
        return self.environment == "test"

    @property
    def database_url_str(self) -> str:
        """Return database URL as plain string for SQLAlchemy."""
        return str(self.database_url)

    @property
    def redis_url_str(self) -> str:
        """Return Redis URL as plain string."""
        return str(self.redis_url)

    @property
    def database_url_redacted(self) -> str:
        return _redact_dsn(self.database_url_str)

    @property
    def redis_url_redacted(self) -> str:
        return _redact_dsn(self.redis_url_str)

    def __repr__(self) -> str:
        # Secret-safe: DSNs and GitHub secrets never printed.
        gh = "set" if self.github_app_id and self.github_app_private_key else "not_set"
        webhook = "set" if self.github_webhook_secret else "not_set"
        ai = "set" if self.ai_api_key else "not_set"
        return (
            f"Settings(app={self.app_name!r}, env={self.environment!r}, "
            f"database={self.database_url_redacted!r}, redis={self.redis_url_redacted!r}, "
            f"github={gh}, webhook={webhook}, ai={ai}, ai_enabled={self.ai_review_enabled}, otel_enabled={self.otel_enabled}, metrics_enabled={self.metrics_enabled})"
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """
    Return the cached application settings singleton.

    Uses lru_cache so the .env file is read only once per process.
    In tests, call get_settings.cache_clear() after overriding env vars.
    """
    return Settings()
