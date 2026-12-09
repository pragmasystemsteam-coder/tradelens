"""Rule activations: an Admin's request to switch the official rule version (DD 4.7; task 3.5b).

``POST /rule-versions/{v}/activate`` inserts a ``pending`` row. The worker warms the new
settings hash (engine output and series state from stored candles; never setups, never
alerts) and marks it ``warmed``; at the next candle close it flips ``rule_versions.is_active``
and marks it ``done`` (FR-ADM-10). At most one activation is open at a time.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-09
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

UPGRADE = [
    """CREATE TABLE rule_activations (
  id           bigserial PRIMARY KEY,
  version      text NOT NULL REFERENCES rule_versions(version),
  reason       text NOT NULL CHECK (length(btrim(reason)) >= 3),
  requested_by uuid NOT NULL REFERENCES users(id),
  requested_at timestamptz NOT NULL DEFAULT now(),
  status       text NOT NULL DEFAULT 'pending'
               CHECK (status IN ('pending','warmed','done','failed')),
  warmed_at    timestamptz,
  activated_at timestamptz,
  error        text
)""",
    "CREATE UNIQUE INDEX rule_activations_one_open ON rule_activations ((true))"
    " WHERE status IN ('pending','warmed')",
    "CREATE INDEX rule_activations_version ON rule_activations (version, requested_at DESC)",
]

DOWNGRADE = ["DROP TABLE IF EXISTS rule_activations"]


def upgrade() -> None:
    """Create ``rule_activations``."""
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    """Drop ``rule_activations``."""
    for statement in DOWNGRADE:
        op.execute(statement)
