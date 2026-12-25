"""Preserve existing accounting and flag maintenance at ingestion from now on."""

import sqlalchemy as sa
from alembic import op

revision = "reliability_03"
down_revision = "reliability_02"


def upgrade():
    op.add_column("metrics", sa.Column("maintenance", sa.Boolean, nullable=False, server_default=sa.false()))


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup to preserve maintenance accounting.")
