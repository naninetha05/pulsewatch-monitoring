"""Frozen 2.0 baseline for fresh, v1 and previously auto-created installations."""

import sqlalchemy as sa
from alembic import op

revision = "v2"
down_revision = None


def upgrade():
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "accounts" not in existing:
        op.create_table(
            "accounts",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("role", sa.String(), nullable=False),
            sa.Column("digest", sa.String(), nullable=False),
            sa.Column("factor", sa.String(), nullable=True),
            sa.Column("last_slot", sa.Integer(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("digest"),
            sa.UniqueConstraint("name"),
        )
    if "audit" not in existing:
        op.create_table(
            "audit",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("actor", sa.String(), nullable=False),
            sa.Column("action", sa.String(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    if "channels" not in existing:
        op.create_table(
            "channels",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("encrypted", sa.String(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    if "deliveries" not in existing:
        op.create_table(
            "deliveries",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("monitor_id", sa.Integer(), nullable=False),
            sa.Column("channel", sa.Integer(), nullable=False),
            sa.Column("body", sa.String(), nullable=False),
            sa.Column("due", sa.Float(), nullable=False),
            sa.Column("attempts", sa.Integer(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    if "deliveries" not in existing:
        op.create_index(op.f("ix_deliveries_due"), "deliveries", ["due"], unique=False)
    if "leases" not in existing:
        op.create_table(
            "leases",
            sa.Column("key", sa.String(), nullable=False),
            sa.Column("until", sa.Float(), nullable=False),
            sa.Column("token", sa.String(), nullable=False),
            sa.PrimaryKeyConstraint("key"),
        )
    if "monitors" not in existing:
        op.create_table(
            "monitors",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("target_url", sa.String(length=2048), nullable=False),
            sa.Column("interval_seconds", sa.Integer(), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    if "monitors" not in existing:
        op.create_index(op.f("ix_monitors_name"), "monitors", ["name"], unique=True)
    if "alerts" not in existing:
        op.create_table(
            "alerts",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("monitor_id", sa.Integer(), nullable=False),
            sa.Column("severity", sa.String(length=16), nullable=False),
            sa.Column("message", sa.String(length=500), nullable=False),
            sa.Column("resolved", sa.Boolean(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["monitor_id"], ["monitors.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
    if "alerts" not in existing:
        op.create_index(op.f("ix_alerts_monitor_id"), "alerts", ["monitor_id"], unique=False)
    if "events" not in existing:
        op.create_table(
            "events",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("monitor_id", sa.Integer(), nullable=False),
            sa.Column("kind", sa.String(), nullable=False),
            sa.Column("severity", sa.String(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["monitor_id"], ["monitors.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
    if "events" not in existing:
        op.create_index(op.f("ix_events_monitor_id"), "events", ["monitor_id"], unique=False)
    if "maintenance" not in existing:
        op.create_table(
            "maintenance",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("monitor_id", sa.Integer(), nullable=False),
            sa.Column("start", sa.Float(), nullable=False),
            sa.Column("end", sa.Float(), nullable=False),
            sa.Column("note", sa.String(), nullable=False),
            sa.ForeignKeyConstraint(["monitor_id"], ["monitors.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
    if "metrics" not in existing:
        op.create_table(
            "metrics",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("monitor_id", sa.Integer(), nullable=False),
            sa.Column("latency_ms", sa.Float(), nullable=False),
            sa.Column("status_code", sa.Integer(), nullable=False),
            sa.Column("up", sa.Boolean(), nullable=False),
            sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["monitor_id"], ["monitors.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
    if "metrics" not in existing:
        op.create_index(op.f("ix_metrics_monitor_id"), "metrics", ["monitor_id"], unique=False)
        op.create_index(op.f("ix_metrics_recorded_at"), "metrics", ["recorded_at"], unique=False)


def downgrade():
    raise RuntimeError("Restore a pre-upgrade backup instead of deleting data.")
