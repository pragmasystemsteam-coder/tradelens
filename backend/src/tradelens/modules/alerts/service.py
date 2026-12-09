"""What a plan change does to alert rules (DD 4.3; FR-SUB-12, review focus 3).

Nothing is deleted on a downgrade. In creation order, a rule on an instrument outside the
plan's asset classes gets ``plan_assets``, a rule on a custom profile without
``custom_settings`` gets ``plan_custom``, and unpaused rules beyond ``max_alert_rules`` get
``plan_limit`` (the oldest allowed rules stay active). Re-running with higher limits clears
the reasons, so an upgrade restores everything.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection

from tradelens.core.limits import Limits
from tradelens.modules.alerts import repository

DELIVERY_RETENTION_DAYS = 90


def suspension_reasons(rules: Sequence[Mapping[str, Any]], limits: Limits) -> list[str | None]:
    """The ``suspended_reason`` each rule should have under ``limits`` (same order)."""
    allowed = set(limits.asset_classes)
    limit = limits["max_alert_rules"]
    active = 0
    out: list[str | None] = []
    for rule in rules:
        reason: str | None = None
        if set(rule["asset_classes"] or ()) - allowed:
            reason = "plan_assets"
        elif rule["profile_version_id"] is not None and not limits["custom_settings"]:
            reason = "plan_custom"
        elif not rule["paused"]:
            if limit is not None and active >= limit:
                reason = "plan_limit"
            else:
                active += 1
        out.append(reason)
    return out


def apply_limits(conn: Connection, user_id: str, limits: Limits) -> int:
    """Suspend or restore a user's rules for their current limits; returns rows changed."""
    rules = repository.lock_rules(conn, user_id)
    wanted = suspension_reasons(rules, limits)
    changes = [
        (str(r["id"]), w) for r, w in zip(rules, wanted, strict=True) if r["suspended_reason"] != w
    ]
    repository.set_reasons(conn, changes)
    return len(changes)


def purge_old_deliveries(conn: Connection, now: datetime) -> int:
    """Daily retention: alert deliveries older than 90 days (DD 2.7)."""
    return repository.purge_deliveries(conn, now - timedelta(days=DELIVERY_RETENTION_DAYS))
