"""Add monitor organization and confirmed status subscriptions."""

import sqlalchemy as sa
from alembic import op

revision = "operations_08"
down_revision = "trust_07"


def upgrade():
    op.add_column("monitors", sa.Column("group_name", sa.String()))
    op.add_column("monitors", sa.Column("tags", sa.JSON()))
    op.create_table(
        "subscribers",
        sa.Column("key", sa.String(), primary_key=True),
        sa.Column("page", sa.String(), nullable=False),
        sa.Column("encrypted", sa.String(), nullable=False),
        sa.Column("cursor", sa.Integer(), nullable=False),
    )


def downgrade():
    op.drop_table("subscribers")
    op.drop_column("monitors", "tags")
    op.drop_column("monitors", "group_name")
