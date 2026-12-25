"""Repair delivery references and add shared counters."""

import sqlalchemy as sa
from alembic import op

revision = "shared_05"
down_revision = "reliability_04"


def upgrade():
    op.create_table(
        "request_counters",
        sa.Column("bucket", sa.String(), primary_key=True),
        sa.Column("minute", sa.Integer(), primary_key=True),
        sa.Column("hits", sa.BigInteger(), nullable=False),
    )
    with op.batch_alter_table("deliveries") as b:
        for col in ("channel", "monitor_id"):
            b.alter_column(col, existing_type=sa.Integer(), nullable=True)
        b.add_column(sa.Column("original_channel", sa.Integer()))
        b.add_column(sa.Column("original_monitor", sa.Integer()))
    for col, table, original in [
        ("monitor_id", "monitors", "original_monitor"),
        ("channel", "channels", "original_channel"),
    ]:
        op.execute(
            f"UPDATE deliveries SET {original}={col}, {col}=NULL, failed=true, "
            f"last_error='MissingChannelOrMonitor' WHERE {col} NOT IN (SELECT id FROM {table})"
        )
    with op.batch_alter_table("deliveries") as b:
        b.create_foreign_key("fk_delivery_monitor", "monitors", ["monitor_id"], ["id"], ondelete="SET NULL")
        b.create_foreign_key("fk_delivery_channel", "channels", ["channel"], ["id"], ondelete="SET NULL")
    if "ix_deliveries_due" not in {i["name"] for i in sa.inspect(op.get_bind()).get_indexes("deliveries")}:
        op.create_index("ix_deliveries_due", "deliveries", ["due"])


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup to preserve orphaned references")
