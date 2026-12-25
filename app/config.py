from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PULSEWATCH_", env_file=".env", env_ignore_empty=True, extra="ignore")
    database_url: str = "sqlite:///./pulsewatch.db"

    @field_validator("database_url")
    @classmethod
    def postgres_driver(cls, url: str) -> str:
        if url.startswith(("postgres://", "postgresql://")):
            return "postgresql+psycopg://" + url.split("://", 1)[1]
        return url

    api_key: str | None = None
    encryption_key: str | None = None
    alert_latency_ms: float = Field(default=1000, gt=0, allow_inf_nan=False)
    confirmations: int = Field(default=2, ge=1, le=10)

    @model_validator(mode="after")
    def check_window(self):
        if self.failure_threshold > self.failure_window:
            raise ValueError("failure_threshold must be <= failure_window")
        return self

    recovery_confirmations: int = Field(default=1, ge=1, le=10)
    failure_window: int = Field(default=5, ge=2, le=100)
    failure_threshold: int = Field(default=0, ge=0, le=100)
    require_worker: bool = False
    worker_timeout: int = Field(default=60, ge=5)
    audit_retention_days: int = Field(default=100, ge=1)
    shared_limits: bool = False
    public_cache_seconds: int = Field(default=10, ge=0, le=60)
    maintenance_max_days: int = Field(default=7, ge=1, le=365)
    retention_days: int = Field(default=100, ge=1)
    concurrency: int = Field(default=8, ge=1, le=64)
    brand: str = "PulseWatch"
    public_ids: list[int] = []
    ai_url: str | None = None
    ai_model: str = "local"
    ai_token: str | None = None
    rate_limit: int = Field(default=120, ge=1)

    delivery_max_attempts: int = Field(default=5, ge=1, le=50)
    public_rate_limit: int = Field(default=60, ge=1)
    failed_auth_limit: int = Field(default=20, ge=1)
    session_minutes: int = Field(default=30, ge=1, le=60)


settings = Settings()
