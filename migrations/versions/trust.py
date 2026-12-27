"""Add optional monitoring settings without rewriting historical checks."""

import sqlalchemy as sa
from alembic import op

revision = "trust_07"
down_revision = "latest_06"


def upgrade():
    op.add_column("monitors", sa.Column("probe_kind", sa.String(), nullable=True))
    op.add_column("monitors", sa.Column("slow_ms", sa.Float(), nullable=True))
    op.add_column("monitors", sa.Column("heartbeat_digest", sa.String(), nullable=True))
    op.add_column("monitors", sa.Column("grace_seconds", sa.Integer(), nullable=True))
    op.add_column("monitors", sa.Column("decision", sa.String(), nullable=True))
    op.add_column("monitors", sa.Column("approval", sa.Boolean(), nullable=True))
    op.add_column("worker_states", sa.Column("lag_seconds", sa.Float(), nullable=True))
    op.add_column("deliveries", sa.Column("retry_started", sa.Float(), nullable=True))
    op.add_column("deliveries", sa.Column("deferred", sa.Boolean(), nullable=True))
    op.add_column("deliveries", sa.Column("delivery_key", sa.String(), nullable=True))
    op.create_index("ix_worker_seen", "worker_states", ["last_seen"])
    op.create_index("ix_maintenance_active", "maintenance", ["monitor_id", "start", "end"])


def downgrade():
    op.drop_index("ix_worker_seen", table_name="worker_states")
    op.drop_index("ix_maintenance_active", table_name="maintenance")
    op.drop_column("monitors", "probe_kind")
    op.drop_column("monitors", "slow_ms")
    op.drop_column("monitors", "heartbeat_digest")
    op.drop_column("monitors", "grace_seconds")
    op.drop_column("monitors", "decision")
    op.drop_column("monitors", "approval")
    op.drop_column("worker_states", "lag_seconds")
    op.drop_column("deliveries", "retry_started")
    op.drop_column("deliveries", "deferred")
    op.drop_column("deliveries", "delivery_key")
