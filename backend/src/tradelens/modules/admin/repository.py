"""SQL for the admin audit log (DD 2.7; insert-only by trigger and grants)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

INSERT_AUDIT = text(
    "INSERT INTO admin_audit_log (actor_id, customer_id, action, target_type, target_id, reason,"
    " details, at) VALUES (:actor, :customer, :action, :target_type, :target_id, :reason,"
    " CAST(:details AS jsonb), :at) RETURNING id"
)
SELECT_AUDIT = text(
    "SELECT a.id, a.actor_id, actor.email AS actor_email, a.customer_id, c.email AS customer_email,"
    " a.action, a.target_type, a.target_id, a.reason, a.details, a.at FROM admin_audit_log a"
    " JOIN users actor ON actor.id = a.actor_id LEFT JOIN users c ON c.id = a.customer_id"
    " WHERE (CAST(:actor AS text) IS NULL OR actor.email = CAST(:actor AS text))"
    " AND (CAST(:action AS text) IS NULL OR a.action = CAST(:action AS text))"
    " AND (CAST(:target AS text) IS NULL OR a.target_id = CAST(:target AS text)"
    "      OR CAST(a.customer_id AS text) = CAST(:target AS text))"
    " AND (CAST(:since AS timestamptz) IS NULL OR a.at >= CAST(:since AS timestamptz))"
    " AND (CAST(:until AS timestamptz) IS NULL OR a.at < CAST(:until AS timestamptz))"
    " AND (CAST(:before AS bigint) IS NULL OR a.id < CAST(:before AS bigint))"
    " ORDER BY a.id DESC LIMIT :limit"
)


def insert_audit(conn: Connection, row: Mapping[str, Any]) -> int:
    """Append one audit entry; returns its ID."""
    params = {**row, "details": json.dumps(dict(row.get("details") or {}), default=str)}
    return int(conn.execute(INSERT_AUDIT, params).scalar_one())


def list_audit(conn: Connection, *, actor: str | None, action: str | None, target: str | None,
               since: datetime | None, until: datetime | None, before: int | None,
               limit: int) -> list[dict[str, Any]]:  # fmt: skip
    """Audit entries, newest first, filtered."""
    params = {"actor": actor, "action": action, "target": target, "since": since,
              "until": until, "before": before, "limit": limit}  # fmt: skip
    return [dict(r) for r in conn.execute(SELECT_AUDIT, params).mappings()]
