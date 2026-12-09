"""Audit log writer and admin read models (DD 4.7; FR-ADM-03, FR-ADM-09)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection

from tradelens.modules.admin import repository

ACTIONS = ("admin.login", "admin.logout", "refund.record", "refund.approve", "refund.reject",
           "plan.change", "rules.create", "rules.activate")  # fmt: skip


def audit(conn: Connection, actor_id: str, action: str, target_type: str, target_id: str, *,
          reason: str | None = None, details: Mapping[str, Any] | None = None,
          customer_id: str | None = None, at: datetime | None = None) -> int:  # fmt: skip
    """Append an audit entry for a staff action (insert-only table, FR-ADM-09).

    Raises:
        ValueError: On an action outside the documented list.
    """
    if action not in ACTIONS:
        raise ValueError(f"unknown audit action {action!r}")
    return repository.insert_audit(
        conn,
        {
            "actor": actor_id,
            "customer": customer_id,
            "action": action,
            "target_type": target_type,
            "target_id": target_id,
            "reason": reason,
            "details": dict(details or {}),
            "at": at or datetime.now(UTC),
        },
    )


def _iso(t: datetime | None) -> str | None:
    return None if t is None else t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def audit_page(conn: Connection, *, actor: str | None = None, action: str | None = None,
               target: str | None = None, since: datetime | None = None,
               until: datetime | None = None, cursor: int | None = None,
               limit: int = 50) -> dict[str, Any]:  # fmt: skip
    """``GET /audit-log``: newest first with an opaque cursor (DD 4.1 pagination)."""
    rows = repository.list_audit(
        conn,
        actor=actor,
        action=action,
        target=target,
        since=since,
        until=until,
        before=cursor,
        limit=limit + 1,
    )
    more = len(rows) > limit
    rows = rows[:limit]
    items = [
        {
            "id": r["id"],
            "actor": r["actor_email"],
            "action": r["action"],
            "target_type": r["target_type"],
            "target_id": r["target_id"],
            "customer": None
            if r["customer_id"] is None
            else {"id": str(r["customer_id"]), "email": r["customer_email"]},
            "reason": r["reason"],
            "details": r["details"],
            "at": _iso(r["at"]),
        }
        for r in rows
    ]
    return {"items": items, "next_cursor": str(rows[-1]["id"]) if more and rows else None}
