"""Freeze the monitoring contracts independently of future ORM changes."""

import sqlalchemy as sa
from alembic import op

revision = "reliability_01"
down_revision = "v2"


def upgrade():
    db = op.get_bind()
    sqlite = db.dialect.name == "sqlite"
    if sqlite:
        with op.batch_alter_table("monitors", recreate="always", table_kwargs={"sqlite_autoincrement": True}) as batch:
            batch.alter_column("id", existing_type=sa.Integer(), nullable=False)
    op.create_table(
        "quarantined_metrics",
        sa.Column("original_id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("monitor_id", sa.Integer, nullable=False),
        sa.Column("latency_text", sa.String, nullable=False),
        sa.Column("status_code", sa.Integer, nullable=False),
        sa.Column("up", sa.Boolean, nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
    )
    # Preserve the complete v2 sample in a separate archive, including the original numeric text.
    invalid = "latency_ms NOT BETWEEN 0 AND 600000"
    op.execute(
        "INSERT INTO quarantined_metrics SELECT id,monitor_id,"
        "CAST(latency_ms AS TEXT),status_code,up,recorded_at FROM metrics WHERE "
        + invalid
    )
    op.execute("DELETE FROM metrics WHERE " + invalid)
    with op.batch_alter_table("metrics") as batch:
        for field, value in [("check_kind", "http"), ("reason", ""), ("outcome", "unknown")]:
            batch.add_column(sa.Column(field, sa.String, nullable=False, server_default=value))
        batch.add_column(sa.Column("attempts", sa.Integer, nullable=False, server_default="1"))
        batch.add_column(sa.Column("total_ms", sa.Float))
        batch.create_check_constraint("ck_metric_latency", "latency_ms >= 0 AND latency_ms <= 600000")
        batch.create_index("ix_metric_monitor_time", ["monitor_id", "recorded_at", "id"])
    op.add_column("accounts", sa.Column("expires_at", sa.Float))
    op.create_table(
        "login_sessions",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column(
            "account_id", sa.Integer, sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True
        ),
        sa.Column("expires_at", sa.Float, nullable=False),
    )
    op.create_table(
        "worker_states",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("last_seen", sa.Float, nullable=False),
        sa.Column("version", sa.String, nullable=False),
        sa.Column("delivery_failures", sa.Integer, nullable=False, server_default="0"),
    )
    op.add_column("deliveries", sa.Column("finished", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("deliveries", sa.Column("opened_at", sa.Float))
    op.add_column("channels", sa.Column("key", sa.String))
    for name in ("kind", "severity", "last_error"):
        op.add_column("deliveries", sa.Column(name, sa.String, nullable=False, server_default=""))
    op.add_column("deliveries", sa.Column("incident_id", sa.Integer))
    op.add_column("deliveries", sa.Column("sent_at", sa.Float))
    op.add_column("deliveries", sa.Column("failed", sa.Boolean, nullable=False, server_default=sa.false()))
    op.execute("""UPDATE deliveries SET kind=CASE WHEN body LIKE 'Closed %' THEN 'closed'
        WHEN body LIKE 'Reminder %' THEN 'reminder' ELSE 'opened' END,
        severity=CASE WHEN body LIKE '%[critical]%' THEN 'critical' ELSE 'warning' END""")
    op.create_table(
        "metric_hours",
        sa.Column("monitor_id", sa.Integer, sa.ForeignKey("monitors.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("hour", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("samples", sa.Integer, nullable=False),
        sa.Column("successful", sa.Integer, nullable=False),
        sa.Column("latency_sum", sa.Float, nullable=False),
    )
    hour = "strftime('%Y-%m-%d %H:00:00.000000', recorded_at)" if sqlite else "date_trunc('hour',recorded_at,'UTC')"
    op.execute(f"""INSERT INTO metric_hours SELECT monitor_id,{hour},COUNT(*),
        SUM(CASE WHEN up THEN 1 ELSE 0 END),SUM(latency_ms) FROM metrics GROUP BY monitor_id,2""")


def downgrade():
    raise RuntimeError("Restore the validated pre-upgrade backup to preserve history.")
