"""Alert rules: plan-change suspension (DD 4.3; FR-SUB-12) and the rules API (DD 4.2; task 3.7).

Nothing is deleted on a downgrade. In creation order, a rule on an instrument outside the
plan's asset classes gets ``plan_assets``, a rule on a custom profile without
``custom_settings`` gets ``plan_custom``, and unpaused rules beyond ``max_alert_rules`` get
``plan_limit`` (the oldest allowed rules stay active). Re-running with higher limits clears
the reasons, so an upgrade restores everything.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection

from tradelens.core.errors import not_found, validation_error
from tradelens.core.limits import Limits
from tradelens.modules.alerts import repository
from tradelens.modules.customization.public import resolve_version
from tradelens.modules.market_data.public import instrument_rows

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


# ---------------------------------------------------------------- rules API (task 3.7)
TEMPLATES = ("setup_confirmed", "enter_ob", "enter_fvg", "mitigation_50", "setup_invalidated",
             "score_threshold")  # fmt: skip
ZONE_TEMPLATES = ("enter_ob", "enter_fvg", "mitigation_50")  # the only ones a profile can watch
HISTORY_PAGE = 100


def _iso(t: datetime | None) -> str | None:
    return None if t is None else t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _uuid(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise not_found("Alert not found") from exc


def _rule_json(row: Mapping[str, Any], delayed: set[str]) -> dict[str, Any]:
    profile = None
    if row["profile_version_id"] is not None:
        profile = {"id": str(row["profile_id"]), "name": row["profile_name"],
                   "version": row["profile_version"]}  # fmt: skip
    return {
        "id": str(row["id"]), "template": row["template"], "instruments": list(row["instruments"]),
        "timeframe": row["timeframe"], "direction": row["direction"],
        "min_score": row["min_score"], "cooldown_minutes": row["cooldown_minutes"],
        "paused": row["paused"], "inactive_reason": row["suspended_reason"],
        "profile_version_id": None if row["profile_version_id"] is None
        else str(row["profile_version_id"]),
        "profile": profile,
        "suspended_instruments": [c for c in row["instruments"] if c in delayed],
        "created_at": _iso(row["created_at"]),
    }  # fmt: skip


def _owned(conn: Connection, user_id: str, rule_id: str) -> dict[str, Any]:
    row = repository.find(conn, user_id, _uuid(rule_id))
    if row is None:
        raise not_found("Alert not found")
    return row


def _instruments(conn: Connection, limits: Limits, codes: Sequence[str]) -> list[str]:
    """Distinct codes in the given order, each known and entitled."""
    classes = {r["code"]: r["asset_class"] for r in instrument_rows(conn)}
    out: list[str] = []
    for code in codes:
        if code not in classes:
            raise validation_error("instruments", "unknown")
        limits.require_asset(classes[code])
        if code not in out:
            out.append(code)
    return out


def _profile(conn: Connection, user_id: str, limits: Limits, version_id: str | None,
             template: str) -> str | None:  # fmt: skip
    if version_id is None:
        return None
    found = resolve_version(conn, user_id, limits, version_id)
    if template not in ZONE_TEMPLATES:
        raise validation_error("profile_version_id", "setup_alerts_use_official_settings")
    return str(found["id"])


def list_rules(conn: Connection, user_id: str, limits: Limits) -> dict[str, Any]:
    """``GET /alerts``."""
    rows = repository.list_rules(conn, user_id)
    out = []
    for row in rows:
        out.append(_rule_json(row, repository.delayed(conn, row["instruments"], row["timeframe"])))
    active = sum(1 for r in rows if not r["paused"] and r["suspended_reason"] is None)
    return {"items": out, "limits": {"max_alert_rules": limits["max_alert_rules"],
                                     "active": active}}  # fmt: skip


def get_rule(conn: Connection, user_id: str, rule_id: str) -> dict[str, Any]:
    """``GET /alerts/{id}``."""
    row = _owned(conn, user_id, rule_id)
    return _rule_json(row, repository.delayed(conn, row["instruments"], row["timeframe"]))


def create_rule(conn: Connection, user_id: str, limits: Limits, fields: Mapping[str, Any]
                ) -> dict[str, Any]:  # fmt: skip
    """``POST /alerts`` (FR-ALERT-01, 02, 07).

    Raises:
        ApiError: 403/422 on ``max_alert_rules`` or a commodity on Free; 400 on an unknown
            instrument or a setup template on a profile; 404 for someone else's profile.
    """
    codes = _instruments(conn, limits, fields["instruments"])
    pv = _profile(conn, user_id, limits, fields.get("profile_version_id"), fields["template"])
    repository.lock_owner(conn, user_id)
    limits.require_room("max_alert_rules", repository.active_count(conn, user_id))
    rid = repository.insert(conn, user_id, {
        "template": fields["template"], "instruments": codes, "timeframe": fields["timeframe"],
        "direction": fields.get("direction"), "min_score": fields["min_score"],
        "profile_version_id": pv, "cooldown_minutes": fields["cooldown_minutes"],
    })  # fmt: skip
    return get_rule(conn, user_id, rid)


def update_rule(conn: Connection, user_id: str, limits: Limits, rule_id: str,
                changes: Mapping[str, Any]) -> dict[str, Any]:  # fmt: skip
    """``PATCH /alerts/{id}``: edit, pause or resume; resuming re-checks the limit."""
    row = _owned(conn, user_id, rule_id)
    rid = str(row["id"])
    cols: dict[str, Any] = {}
    template = changes.get("template", row["template"])
    if "template" in changes:
        cols["template"] = template
    if "instruments" in changes:
        cols["instruments"] = _instruments(conn, limits, changes["instruments"])
    for key in ("timeframe", "direction", "min_score", "cooldown_minutes"):
        if key in changes:
            cols[key] = changes[key]
    if "profile_version_id" in changes or "template" in changes:
        pv = changes.get("profile_version_id", None if row["profile_version_id"] is None
                         else str(row["profile_version_id"]))  # fmt: skip
        cols["profile_version_id"] = _profile(conn, user_id, limits, pv, template)
    if "paused" in changes:
        cols["paused"] = bool(changes["paused"])
        if row["paused"] and not changes["paused"]:
            repository.lock_owner(conn, user_id)
            limits.require_room("max_alert_rules", repository.active_count(conn, user_id, rid))
    repository.update(conn, user_id, rid, cols)
    return get_rule(conn, user_id, rid)


def delete_rule(conn: Connection, user_id: str, rule_id: str) -> None:
    """``DELETE /alerts/{id}`` (history keeps the rule snapshot)."""
    if not repository.delete(conn, user_id, _uuid(rule_id)):
        raise not_found("Alert not found")


def _history_status(row: Mapping[str, Any]) -> str:
    if row["channel"] != "email" or row["status"] != "queued":
        return str(row["status"])
    return {"sent": "sent", "failed": "failed"}.get(row["email_status"] or "", "queued")


def history(conn: Connection, user_id: str, now: datetime, cursor: int | None = None
            ) -> dict[str, Any]:  # fmt: skip
    """``GET /alerts/history``: 90 days, newest first (FR-ALERT-06)."""
    since = now - timedelta(days=DELIVERY_RETENTION_DAYS)
    rows = repository.history(conn, user_id, since, cursor, HISTORY_PAGE + 1)
    more = len(rows) > HISTORY_PAGE
    rows = rows[:HISTORY_PAGE]
    items = []
    for r in rows:
        snap = dict(r["rule_snapshot"] or {})
        items.append({
            "id": r["id"], "sent_at": _iso(r["sent_at"] or r["created_at"]),
            "channel": r["channel"], "status": _history_status(r), "reason": r["reason"],
            "rule": {"id": None if r["rule_id"] is None else str(r["rule_id"]),
                     "template": r["live_template"] or snap.get("template"),
                     "timeframe": snap.get("timeframe", r["timeframe"]),
                     "deleted": r["rule_id"] is None},
            "event": {"type": r["event_kind"], "instrument": r["instrument"],
                      "timeframe": r["timeframe"], "direction": r["direction"],
                      "summary": r["summary"],
                      "setup_id": None if r["setup_id"] is None else str(r["setup_id"]).strip()},
        })  # fmt: skip
    return {"items": items, "retention_days": DELIVERY_RETENTION_DAYS,
            "next_cursor": str(rows[-1]["id"]) if more and rows else None}  # fmt: skip
