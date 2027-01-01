from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AlertRule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    confirmations: int | None = Field(default=None, ge=1, le=10)
    recovery: int | None = Field(default=None, ge=1, le=10)
    retry_seconds: int | None = Field(default=None, ge=10, le=20)
    window_seconds: int = Field(default=3600, ge=10, le=86400)
    episodes: int | None = Field(default=None, ge=2, le=100)
    group: str | None = Field(default=None, min_length=1, max_length=80)


class StatusPage(BaseModel):
    domain: str | None = Field(default=None, max_length=253, pattern=r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")
    model_config = ConfigDict(extra="forbid", strict=True)
    brand: str = Field(min_length=1, max_length=80)
    ids: list[int] = Field(min_length=1, max_length=500)


class Settings(BaseSettings):
    backup_dir: str = ""
    public_pages: dict[str, StatusPage] = Field(default_factory=dict, max_length=32)

    @field_validator("public_pages")
    @classmethod
    def validate_pages(cls, pages: dict[str, StatusPage]) -> dict[str, StatusPage]:
        import re

        hosts = [p.domain for p in pages.values() if p.domain]
        if len(hosts) != len(set(hosts)):
            raise ValueError("Duplicate status domain")

        for slug, page in pages.items():
            if not re.fullmatch("[a-z0-9][a-z0-9-]{0,47}", slug) or min(page.ids) < 1:
                raise ValueError("Invalid status page slug or monitor ID")
        return pages

    alert_rules: dict[str, AlertRule] = Field(default_factory=dict)
    model_config = SettingsConfigDict(
        env_prefix="PULSEWATCH_", env_file=".env", env_ignore_empty=True, extra="ignore", hide_input_in_errors=True
    )
    database_url: str = "sqlite:///./pulsewatch.db"

    @field_validator("database_url")
    @classmethod
    def postgres_driver(cls, url: str) -> str:
        if url.startswith(("postgres://", "postgresql://")):
            return "postgresql+psycopg://" + url.split("://", 1)[1]
        return url

    min_key_length: int = Field(default=0, ge=0)
    api_key: str | None = None
    encryption_key: str | None = None
    alert_latency_ms: float = Field(default=1000, gt=0, allow_inf_nan=False)
    confirmations: int = Field(default=2, ge=1, le=10)

    @model_validator(mode="after")
    def check_window(self):
        if self.encryption_key:
            from cryptography.fernet import Fernet

            try:
                Fernet(self.encryption_key.encode())
            except ValueError:
                raise ValueError("Invalid PULSEWATCH_ENCRYPTION_KEY. Use the original Fernet key.") from None
        if self.api_key and (not self.api_key.strip() or len(self.api_key.strip()) < self.min_key_length):
            raise ValueError("Bootstrap credential too short")
        if self.api_key and self.api_key == self.encryption_key:
            raise ValueError("Keep API and encryption secrets separate")
        if self.failure_threshold > self.failure_window:
            raise ValueError("failure_threshold must be <= failure_window")
        return self

    recovery_confirmations: int = Field(default=1, ge=1, le=10)
    failure_window: int = Field(default=5, ge=2, le=100)
    failure_threshold: int = Field(default=0, ge=0, le=100)
    require_https: bool = False
    require_worker: bool = False
    worker_timeout: int = Field(default=60, ge=5)
    audit_retention_days: int = Field(default=100, ge=1)
    shared_limits: bool = False
    public_cache_seconds: int = Field(default=10, ge=0, le=60)
    maintenance_max_days: int = Field(default=7, ge=1, le=365)
    retention_days: int = Field(default=100, ge=1)
    concurrency: int = Field(default=8, ge=1, le=64)
    brand: str = "PulseWatch"
    subscription_channel: str = ""
    public_ids: list[int] = []
    ai_url: str | None = None
    metrics_token: str | None = Field(default=None, min_length=24)
    worker_alert_url: str | None = None
    watchdog_url: str | None = None
    allow_private_notify: bool = False

    @field_validator("ai_url", "watchdog_url", "worker_alert_url")
    @classmethod
    def https_only(cls, url: str | None) -> str | None:
        from urllib.parse import urlsplit

        if url is not None:
            parsed = urlsplit(url)
            if (
                not url.lower().startswith("https://")
                or not parsed.hostname
                or parsed.username is not None
                or "#" in url
                or "\\" in url
                or any(c.isspace() for c in url)
                or parsed.port == 0
            ):
                raise ValueError("Use HTTPS without credentials or fragments")
        return url

    ai_model: str = "local"
    ai_token: str | None = None
    rate_limit: int = Field(default=120, ge=1)

    delivery_max_attempts: int = Field(default=50, ge=1, le=50)
    public_rate_limit: int = Field(default=60, ge=1)
    failed_auth_limit: int = Field(default=20, ge=1)
    session_minutes: int = Field(default=30, ge=1, le=60)


def load():
    import json
    import os

    path = os.getenv("PULSEWATCH_CONFIG")
    if not path:
        return Settings()
    try:
        from pathlib import Path

        import yaml  # type: ignore[import-untyped]

        data = yaml.safe_load(Path(path).read_text(encoding="utf8"))
        if data.pop("version") != 1 or set(data) - {"settings", "policy", "channels", "monitors"}:
            raise ValueError()
        values = data.get("settings", {})
        if set(values) - Settings.model_fields.keys():
            raise ValueError()
        for name, value in values.items():
            os.environ.setdefault("PULSEWATCH_" + name.upper(), value if isinstance(value, str) else json.dumps(value))
        if "policy" in data:
            os.environ.setdefault("PULSEWATCH_POLICY_JSON", json.dumps(data["policy"]))
        return Settings()
    except Exception:
        raise ValueError("Invalid PULSEWATCH_CONFIG") from None


settings = load()
