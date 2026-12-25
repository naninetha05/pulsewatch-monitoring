"""Restore recovery routing for unresolved pre-receipt reminders."""

from alembic import op

revision = "reliability_04"
down_revision = "reliability_03"


def upgrade():
    # v2 retained a repeat job but no original receipt timestamp. Zero is
    # a legacy marker, never a fabricated delivery time. Pending opens stay NULL.
    op.execute("""UPDATE deliveries SET sent_at=0
        WHERE kind='reminder' AND incident_id IS NULL AND opened_at IS NULL
        AND sent_at IS NULL AND NOT finished AND NOT failed
        AND EXISTS (SELECT 1 FROM alerts a WHERE a.monitor_id=deliveries.monitor_id AND NOT a.resolved)""")


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup to preserve delivery routing.")
