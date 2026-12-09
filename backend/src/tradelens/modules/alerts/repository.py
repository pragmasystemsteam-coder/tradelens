"""SQL for alert rules and deliveries used by plan changes and retention (DD 2.6, 4.3)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

SELECT_RULES = text(
    "SELECT r.id, r.paused, r.suspended_reason, r.profile_version_id,"
    " ARRAY(SELECT DISTINCT i.asset_class FROM instruments i WHERE i.code = ANY(r.instruments))"
    "   AS asset_classes"
    " FROM alert_rules r WHERE r.user_id = :user_id ORDER BY r.created_at, r.id FOR UPDATE OF r"
)
SET_REASON = text("UPDATE alert_rules SET suspended_reason = :reason WHERE id = :id")
PURGE_DELIVERIES = text("DELETE FROM alert_deliveries WHERE created_at < :before")


def lock_rules(conn: Connection, user_id: str) -> list[dict[str, Any]]:
    """A user's rules, oldest first, with the asset classes of their instruments (locked)."""
    rows = conn.execute(SELECT_RULES, {"user_id": user_id}).mappings()
    return [dict(r) for r in rows]


def set_reasons(conn: Connection, changes: Sequence[tuple[str, str | None]]) -> None:
    """Write ``(rule_id, suspended_reason)`` pairs."""
    if changes:
        conn.execute(SET_REASON, [{"id": rid, "reason": reason} for rid, reason in changes])


def purge_deliveries(conn: Connection, before: datetime) -> int:
    """Delete alert deliveries created before ``before``."""
    return conn.execute(PURGE_DELIVERIES, {"before": before}).rowcount
