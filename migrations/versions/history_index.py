"""Use the per-monitor time index for expiry to avoid redundant index writes."""

import sqlalchemy as sa
from alembic import op

revision = "reliability_02"
down_revision = "reliability_01"


def upgrade():
    if any(i["name"] == "ix_metrics_recorded_at" for i in sa.inspect(op.get_bind()).get_indexes("metrics")):
        op.drop_index("ix_metrics_recorded_at", table_name="metrics")


def downgrade():
    op.create_index("ix_metrics_recorded_at", "metrics", ["recorded_at"])
