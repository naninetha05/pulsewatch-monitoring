"""Private incident causes and bounded notification history."""

import sqlalchemy as sa
from alembic import op

revision = "explain_09"
down_revision = "operations_08"


def upgrade():
    op.add_column("events", sa.Column("explanation", sa.String(), nullable=True))
    op.add_column("events", sa.Column("incident_id", sa.Integer(), nullable=True))
    op.add_column("deliveries", sa.Column("timeline", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("deliveries", "timeline")
    op.drop_column("events", "incident_id")
    op.drop_column("events", "explanation")
