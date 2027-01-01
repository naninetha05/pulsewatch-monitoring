from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, HttpUrl


def as_utc(date: datetime) -> datetime:
    return date.astimezone(timezone.utc) if date.tzinfo else date.replace(tzinfo=timezone.utc)


Timestamp = Annotated[datetime, AfterValidator(as_utc)]


class MonitorOptions(BaseModel):
    group_name: str | None = Field(default=None, max_length=60)
    tags: list[Annotated[str, Field(min_length=1, max_length=40)]] | None = Field(default=None, max_length=20)
    probe_kind: Literal["http", "tcp", "dns", "tls", "domain", "heartbeat", "icmp", "docker", "websocket"] | None = None
    slow_ms: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    grace_seconds: int | None = Field(default=None, ge=0, le=2678400)


class MonitorCreate(MonitorOptions):
    name: str = Field(min_length=1, max_length=120)
    target_url: HttpUrl
    interval_seconds: int = Field(default=60, ge=10, le=2678400)
    enabled: bool = True


class MonitorUpdate(MonitorOptions):
    target_url: HttpUrl | None = None
    interval_seconds: int | None = Field(default=None, ge=10, le=2678400)
    enabled: bool | None = None


class MonitorOut(MonitorOptions):
    approval: bool | None = None
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    target_url: str
    interval_seconds: int
    enabled: bool
    created_at: Timestamp


class MetricIn(BaseModel):
    latency_ms: float = Field(ge=0, le=600000, allow_inf_nan=False)
    check_kind: str = Field(default="http", max_length=32)
    outcome: Literal["up", "down", "warning", "unknown"] = "unknown"
    reason: str = Field(default="", max_length=360)
    attempts: int = Field(default=1, ge=1, le=100)
    total_ms: float | None = Field(default=None, ge=0, le=3600000, allow_inf_nan=False)
    status_code: Literal[0] | Annotated[int, Field(ge=100, le=599)]


class MetricOut(MetricIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    monitor_id: int
    latency_ms: float
    status_code: int
    up: bool
    recorded_at: Timestamp
    maintenance: bool


class AlertOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    monitor_id: int
    severity: str
    message: str
    resolved: bool
    created_at: Timestamp


class Service(BaseModel):
    id: int
    name: str
    state: str
    latest: MetricOut | None


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    monitor_id: int
    kind: str
    severity: str
    created_at: Timestamp
