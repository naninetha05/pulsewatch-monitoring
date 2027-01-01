from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    event,
)
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Monitor(Base):
    __tablename__ = "monitors"
    group_name: Mapped[str | None]
    tags: Mapped[list[str] | None] = mapped_column(JSON)
    probe_kind: Mapped[str | None]
    slow_ms: Mapped[float | None]
    heartbeat_digest: Mapped[str | None]
    grace_seconds: Mapped[int | None]
    decision: Mapped[str | None]
    approval: Mapped[bool | None]

    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    target_url: Mapped[str] = mapped_column(String(2048))
    interval_seconds: Mapped[int] = mapped_column(Integer, default=60)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    metrics: Mapped[list["Metric"]] = relationship(back_populates="monitor", cascade="all, delete-orphan")
    alerts: Mapped[list["Alert"]] = relationship(back_populates="monitor", cascade="all, delete-orphan")


class Metric(Base):
    __tablename__ = "metrics"
    __table_args__ = (
        CheckConstraint("latency_ms >= 0 AND latency_ms <= 600000", name="ck_metric_latency"),
        Index("ix_metric_monitor_latest", "monitor_id", "id"),
        Index("ix_metric_monitor_time", "monitor_id", "recorded_at", "id"),
    )
    maintenance: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    check_kind: Mapped[str] = mapped_column(default="http", server_default="http")
    outcome: Mapped[str] = mapped_column(default="unknown", server_default="unknown")
    reason: Mapped[str] = mapped_column(default="", server_default="")
    attempts: Mapped[int] = mapped_column(default=1, server_default="1")
    total_ms: Mapped[float | None]

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    monitor_id: Mapped[int] = mapped_column(ForeignKey("monitors.id", ondelete="CASCADE"))
    latency_ms: Mapped[float] = mapped_column(Float)
    status_code: Mapped[int] = mapped_column(Integer)
    up: Mapped[bool] = mapped_column(Boolean)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    monitor: Mapped[Monitor] = relationship(back_populates="metrics")


class Alert(Base):
    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    monitor_id: Mapped[int] = mapped_column(ForeignKey("monitors.id", ondelete="CASCADE"), index=True)
    severity: Mapped[str] = mapped_column(String(16))
    message: Mapped[str] = mapped_column(String(500))
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    monitor: Mapped[Monitor] = relationship(back_populates="alerts")


class Account(Base):
    __tablename__ = "accounts"
    expires_at: Mapped[float | None]
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)
    role: Mapped[str]
    digest: Mapped[str] = mapped_column(unique=True)
    factor: Mapped[str | None]
    last_slot: Mapped[int] = mapped_column(default=0)


class Audit(Base):
    __tablename__ = "audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str]
    action: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Lease(Base):
    __tablename__ = "leases"
    key: Mapped[str] = mapped_column(primary_key=True)
    until: Mapped[float]
    token: Mapped[str]


class Event(Base):
    explanation: Mapped[str | None]
    incident_id: Mapped[int | None]
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    monitor_id: Mapped[int] = mapped_column(ForeignKey("monitors.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str]
    severity: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Delivery(Base):
    timeline: Mapped[list[dict] | None] = mapped_column(JSON)
    __tablename__ = "deliveries"
    retry_started: Mapped[float | None]
    deferred: Mapped[bool | None]
    delivery_key: Mapped[str | None]

    kind: Mapped[str] = mapped_column(default="", server_default="")
    severity: Mapped[str] = mapped_column(default="", server_default="")
    incident_id: Mapped[int | None]
    last_error: Mapped[str] = mapped_column(default="", server_default="")
    sent_at: Mapped[float | None]
    finished: Mapped[bool] = mapped_column(default=False, server_default="0")
    opened_at: Mapped[float | None]
    failed: Mapped[bool] = mapped_column(default=False, server_default="0")
    id: Mapped[int] = mapped_column(primary_key=True)
    monitor_id: Mapped[int | None] = mapped_column(ForeignKey("monitors.id", ondelete="SET NULL"))
    channel: Mapped[int | None] = mapped_column(ForeignKey("channels.id", ondelete="SET NULL"))
    original_channel: Mapped[int | None]
    original_monitor: Mapped[int | None]
    body: Mapped[str]
    due: Mapped[float] = mapped_column(index=True)
    attempts: Mapped[int] = mapped_column(default=0)


class Subscriber(Base):
    __tablename__ = "subscribers"
    key: Mapped[str] = mapped_column(primary_key=True)
    page: Mapped[str]
    encrypted: Mapped[str]
    cursor: Mapped[int]


class Channel(Base):
    __tablename__ = "channels"
    key: Mapped[str | None]
    id: Mapped[int] = mapped_column(primary_key=True)
    encrypted: Mapped[str]


class Maintenance(Base):
    __tablename__ = "maintenance"
    __table_args__ = (Index("ix_maintenance_active", "monitor_id", "start", "end"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    monitor_id: Mapped[int] = mapped_column(ForeignKey("monitors.id", ondelete="CASCADE"))
    start: Mapped[float]
    end: Mapped[float]
    note: Mapped[str]


class LoginSession(Base):
    __tablename__ = "login_sessions"
    id: Mapped[str] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[float]


class WorkerState(Base):
    __tablename__ = "worker_states"
    __table_args__ = (Index("ix_worker_seen", "last_seen"),)
    lag_seconds: Mapped[float | None]

    id: Mapped[str] = mapped_column(primary_key=True)
    last_seen: Mapped[float]
    version: Mapped[str]
    delivery_failures: Mapped[int] = mapped_column(default=0, server_default="0")


class Hourly(Base):
    __tablename__ = "metric_hours"
    monitor_id: Mapped[int] = mapped_column(ForeignKey("monitors.id", ondelete="CASCADE"), primary_key=True)
    hour: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    samples: Mapped[int]
    successful: Mapped[int]
    latency_sum: Mapped[float]


class QuarantinedMetric(Base):
    __tablename__ = "quarantined_metrics"
    original_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    monitor_id: Mapped[int]
    latency_text: Mapped[str]
    status_code: Mapped[int]
    up: Mapped[bool]
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RequestCounter(Base):
    __tablename__ = "request_counters"
    bucket: Mapped[str] = mapped_column(primary_key=True)
    minute: Mapped[int] = mapped_column(primary_key=True)
    hits: Mapped[int] = mapped_column(BigInteger)


# Keep independent monitor writes off a single shared row. The revision
# commits or rolls back with its samples, events and maintenance edits.
@event.listens_for(Session, "after_flush")
def refresh_status(session, context):
    monitors = {
        row.id if isinstance(row, Monitor) else row.monitor_id
        for rows in (session.new, session.dirty, session.deleted)
        for row in rows
        if isinstance(row, (Metric, Monitor, Event, Maintenance, Alert))
    }
    for mid in sorted(monitors):
        bump_status(session, f"status:{mid}")


def bump_status(session, bucket="status"):
    from sqlalchemy import text

    session.execute(
        text("""INSERT INTO request_counters(bucket,minute,hits) VALUES (:bucket,-1,1)
        ON CONFLICT(bucket,minute) DO UPDATE SET hits=request_counters.hits+1"""),
        {"bucket": bucket},
    )
