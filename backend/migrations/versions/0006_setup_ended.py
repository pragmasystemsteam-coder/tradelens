"""Ended setups: ``target_reached`` and ``aged_out`` (client report issue 3; Day 9).

A setup has played out when price reached its opposing level before coming back to the zone,
and it is too old to act on 12 hours (15m), 2 days (1H) or 7 days (4H) after it confirmed.
Both leave the ranked scanner (which lists ``confirmed`` only) and show under "Recently
ended". ``setups_ended`` serves that list.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-23
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

STATUSES = "('confirmed','invalidated','expired','target_reached','aged_out')"
REASONS = ("('created','ltf_confirmation','zone_invalidated','zone_expired','target_reached',"
           "'aged_out')")  # fmt: skip
OLD_STATUSES = "('confirmed','invalidated','expired')"
OLD_REASONS = "('created','ltf_confirmation','zone_invalidated','zone_expired')"

UPGRADE = [
    "ALTER TABLE setups DROP CONSTRAINT setups_status_check",
    f"ALTER TABLE setups ADD CONSTRAINT setups_status_check CHECK (status IN {STATUSES})",
    "ALTER TABLE setup_revisions DROP CONSTRAINT setup_revisions_status_check",
    "ALTER TABLE setup_revisions ADD CONSTRAINT setup_revisions_status_check"
    f" CHECK (status IN {STATUSES})",
    "ALTER TABLE setup_revisions DROP CONSTRAINT setup_revisions_reason_check",
    "ALTER TABLE setup_revisions ADD CONSTRAINT setup_revisions_reason_check"
    f" CHECK (reason IN {REASONS})",
    "CREATE INDEX setups_ended ON setups (settings_hash, status_time DESC, id)"
    " WHERE status IN ('target_reached','aged_out')",
]

DOWNGRADE = [
    "DROP INDEX IF EXISTS setups_ended",
    "ALTER TABLE setup_revisions DROP CONSTRAINT setup_revisions_reason_check",
    "ALTER TABLE setup_revisions ADD CONSTRAINT setup_revisions_reason_check"
    f" CHECK (reason IN {OLD_REASONS}) NOT VALID",
    "ALTER TABLE setup_revisions DROP CONSTRAINT setup_revisions_status_check",
    "ALTER TABLE setup_revisions ADD CONSTRAINT setup_revisions_status_check"
    f" CHECK (status IN {OLD_STATUSES}) NOT VALID",
    "ALTER TABLE setups DROP CONSTRAINT setups_status_check",
    f"ALTER TABLE setups ADD CONSTRAINT setups_status_check CHECK (status IN {OLD_STATUSES})"
    " NOT VALID",
]


def upgrade() -> None:
    """Allow the two ended statuses and index them."""
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    """Back to the three statuses (rows already ended stay; the checks are NOT VALID)."""
    for statement in DOWNGRADE:
        op.execute(statement)
