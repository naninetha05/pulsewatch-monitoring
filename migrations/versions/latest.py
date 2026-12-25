"""Index latest sample and streak lookups by monitor and insertion order."""

import sqlalchemy as sa
from alembic import op

revision = "latest_06"
down_revision = "shared_05"


def upgrade():
    op.create_index("ix_metric_monitor_latest", "metrics", ["monitor_id", "id"])
    if any(i["name"] == "ix_metrics_monitor_id" for i in sa.inspect(op.get_bind()).get_indexes("metrics")):
        op.drop_index("ix_metrics_monitor_id", table_name="metrics")


def downgrade():
    op.create_index("ix_metrics_monitor_id", "metrics", ["monitor_id"])
    op.drop_index("ix_metric_monitor_latest", table_name="metrics")
