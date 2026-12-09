"""SQL for alert rules and deliveries (DD 2.6, 4.2, 4.3). Every user query filters by owner."""

from __future__ import annotations

import json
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

_RULE_COLS = (
    "r.id, r.template, r.instruments, r.timeframe, r.direction, r.min_score, r.cooldown_minutes,"
    " r.paused, r.suspended_reason, r.profile_version_id, r.watermark_time, r.created_at,"
    " v.version AS profile_version, p.id AS profile_id, p.name AS profile_name"
)
_RULE_FROM = (
    " FROM alert_rules r LEFT JOIN profile_versions v ON v.id = r.profile_version_id"
    " LEFT JOIN user_profiles p ON p.id = v.profile_id"
)
LIST = text(f"SELECT {_RULE_COLS}{_RULE_FROM} WHERE r.user_id = :u ORDER BY r.created_at, r.id")
ONE = text(f"SELECT {_RULE_COLS}{_RULE_FROM} WHERE r.id = :id AND r.user_id = :u")
LOCK_USER = text("SELECT id FROM users WHERE id = :u FOR UPDATE")
ACTIVE_COUNT = text(
    "SELECT count(*) FROM alert_rules WHERE user_id = :u AND NOT paused"
    " AND suspended_reason IS NULL AND id IS DISTINCT FROM CAST(:skip AS uuid)"
)
INSERT = text(
    "INSERT INTO alert_rules (user_id, template, instruments, timeframe, direction, min_score,"
    " profile_version_id, cooldown_minutes) VALUES (:u, :template, :instruments, :timeframe,"
    " :direction, :min_score, :profile_version_id, :cooldown_minutes) RETURNING id"
)
DELETE = text("DELETE FROM alert_rules WHERE id = :id AND user_id = :u RETURNING id")
DELAYED = text(
    "SELECT DISTINCT instrument FROM series_status WHERE status = 'delayed'"
    " AND instrument = ANY(:codes) AND timeframe IN ('5m', :tf)"
)
SERIES_DELAYED = text(
    "SELECT EXISTS (SELECT 1 FROM series_status WHERE instrument = :i AND status = 'delayed'"
    " AND timeframe IN ('5m', :tf))"
)
HISTORY = text(
    "SELECT d.id, d.rule_id, d.rule_snapshot, d.instrument, d.timeframe, d.direction,"
    " d.setup_id, d.event_kind, d.channel, d.status, d.reason, d.summary, d.created_at,"
    " d.sent_at, r.template AS live_template, o.status AS email_status"
    " FROM alert_deliveries d LEFT JOIN alert_rules r ON r.id = d.rule_id"
    " LEFT JOIN email_outbox o ON o.id = d.email_outbox_id"
    " WHERE d.user_id = :u AND d.created_at >= :since"
    " AND (CAST(:before AS bigint) IS NULL OR d.id < :before)"
    " ORDER BY d.created_at DESC, d.id DESC LIMIT :limit"
)
# ---------------------------------------------------------------- evaluation
ACTIVE_RULES = text(
    "SELECT r.id, r.user_id, r.template, r.instruments, r.timeframe, r.direction, r.min_score,"
    " r.cooldown_minutes, r.profile_version_id, r.watermark_time, u.email"
    " FROM alert_rules r JOIN users u ON u.id = r.user_id"
    " WHERE NOT r.paused AND r.suspended_reason IS NULL AND r.timeframe = ANY(:tfs)"
    " AND :i = ANY(r.instruments) AND (r.profile_version_id IS NULL) = :official"
    " ORDER BY r.created_at, r.id"
)
NEW_SETUPS = text(
    "SELECT id, direction, combined, confirm_time AS at FROM setups WHERE instrument = :i"
    " AND timeframe = :tf AND settings_hash = :h AND confirm_time > :start AND confirm_time <= :end"
)
REVISIONS = text(
    "SELECT r.setup_id, r.rev, r.combined, r.status, r.effective_time AS at, s.direction,"
    " prev.combined AS prev_combined FROM setup_revisions r JOIN setups s ON s.id = r.setup_id"
    " LEFT JOIN setup_revisions prev ON prev.setup_id = r.setup_id AND prev.rev = r.rev - 1"
    " WHERE s.instrument = :i AND s.timeframe = :tf AND s.settings_hash = :h"
    " AND r.effective_time > :start AND r.effective_time <= :end ORDER BY r.effective_time, r.rev"
)
ZONE_TRANSITIONS = text(
    "SELECT z.id, z.kind, z.direction, z.low, z.high, t.state, t.candle_time AS at,"
    " best.id AS setup_id, best.combined AS score"
    " FROM zone_transitions t JOIN zones z ON z.id = t.zone_id"
    " LEFT JOIN LATERAL (SELECT s.id, s.combined FROM setups s"
    "   WHERE (s.ob_zone_id = z.id OR s.fvg_zone_id = z.id)"
    "   AND (s.status = 'confirmed' OR s.status_time >= t.candle_time)"
    "   ORDER BY s.combined DESC, s.id LIMIT 1) best ON true"
    " WHERE z.instrument = :i AND z.timeframe = :tf AND z.settings_hash = :h"
    " AND t.state IN ('touched', 'mitigated_50') AND t.candle_time > :start"
    " AND t.candle_time <= :end ORDER BY t.candle_time, z.id"
)
IN_COOLDOWN = text(
    "SELECT EXISTS (SELECT 1 FROM alert_deliveries WHERE rule_id = :r AND instrument = :i"
    " AND status <> 'suppressed' AND created_at > :since)"
)
INSERT_DELIVERY = text(
    "INSERT INTO alert_deliveries (rule_id, rule_snapshot, user_id, instrument, timeframe,"
    " direction, setup_id, event_kind, event_ref, channel, status, reason, summary,"
    " email_outbox_id, created_at, sent_at) VALUES (:rule_id, CAST(:snap AS jsonb), :user_id,"
    " :instrument, :timeframe, :direction, :setup_id, :event_kind, :event_ref, :channel,"
    " :status, :reason, :summary, :outbox, :at, :sent_at)"
    " ON CONFLICT (rule_id, event_ref, channel) DO NOTHING RETURNING id"
)
SET_OUTBOX = text("UPDATE alert_deliveries SET email_outbox_id = :o WHERE id = :id")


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


def list_rules(conn: Connection, user_id: str) -> list[dict[str, Any]]:
    """The user's rules, oldest first, with their profile name and version."""
    return [dict(r) for r in conn.execute(LIST, {"u": user_id}).mappings()]


def find(conn: Connection, user_id: str, rule_id: str) -> dict[str, Any] | None:
    """One of the user's rules, or None (also for someone else's)."""
    row = conn.execute(ONE, {"id": rule_id, "u": user_id}).mappings().first()
    return None if row is None else dict(row)


def lock_owner(conn: Connection, user_id: str) -> None:
    """Serialise limit checks per user."""
    conn.execute(LOCK_USER, {"u": user_id})


def active_count(conn: Connection, user_id: str, skip: str | None = None) -> int:
    """Unpaused, unsuspended rules (optionally not counting ``skip``)."""
    return int(conn.execute(ACTIVE_COUNT, {"u": user_id, "skip": skip}).scalar_one())


def insert(conn: Connection, user_id: str, fields: dict[str, Any]) -> str:
    """A new rule; returns its ID."""
    return str(conn.execute(INSERT, {"u": user_id, **fields}).scalar_one())


def update(conn: Connection, user_id: str, rule_id: str, fields: dict[str, Any]) -> None:
    """Set the given columns (names come from the service's fixed list, never from input)."""
    if not fields:
        return
    sets = ", ".join(f"{k} = :{k}" for k in fields)
    conn.execute(text(f"UPDATE alert_rules SET {sets} WHERE id = :id AND user_id = :u"),  # noqa: S608
                 {"id": rule_id, "u": user_id, **fields})  # fmt: skip


def delete(conn: Connection, user_id: str, rule_id: str) -> bool:
    """Delete a rule (its deliveries keep a snapshot); False when not the user's."""
    return conn.execute(DELETE, {"id": rule_id, "u": user_id}).first() is not None


def delayed(conn: Connection, codes: Sequence[str], timeframe: str) -> set[str]:
    """Instruments among ``codes`` whose 5m or ``timeframe`` series is delayed."""
    rows = conn.execute(DELAYED, {"codes": list(codes), "tf": timeframe}).scalars()
    return set(rows)


def series_delayed(conn: Connection, instrument: str, timeframe: str) -> bool:
    """Whether the instrument's 5m or ``timeframe`` series is delayed."""
    return bool(conn.execute(SERIES_DELAYED, {"i": instrument, "tf": timeframe}).scalar_one())


def history(conn: Connection, user_id: str, since: datetime, before: int | None, limit: int
            ) -> list[dict[str, Any]]:  # fmt: skip
    """Deliveries of the last 90 days, newest first."""
    rows = conn.execute(HISTORY, {"u": user_id, "since": since, "before": before,
                                  "limit": limit})  # fmt: skip
    return [dict(r) for r in rows.mappings()]


def active_rules(conn: Connection, instrument: str, timeframes: Sequence[str], *,
                 official: bool) -> list[dict[str, Any]]:  # fmt: skip
    """Active rules on ``instrument`` for the timeframes stepped (official or profile)."""
    rows = conn.execute(ACTIVE_RULES, {"i": instrument, "tfs": list(timeframes),
                                       "official": official})  # fmt: skip
    return [dict(r) for r in rows.mappings()]


def facts(conn: Connection, instrument: str, timeframe: str, settings_hash: str,
          start: datetime, end: datetime) -> dict[str, list[dict[str, Any]]]:  # fmt: skip
    """What the close stored for one series in ``(start, end]``."""
    args = {"i": instrument, "tf": timeframe, "h": settings_hash, "start": start, "end": end}
    return {
        "setups": [dict(r) for r in conn.execute(NEW_SETUPS, args).mappings()],
        "revisions": [dict(r) for r in conn.execute(REVISIONS, args).mappings()],
        "zones": [dict(r) for r in conn.execute(ZONE_TRANSITIONS, args).mappings()],
    }


def in_cooldown(conn: Connection, rule_id: str, instrument: str, since: datetime) -> bool:
    """Whether the rule sent (not suppressed) an alert for the instrument after ``since``."""
    return bool(conn.execute(IN_COOLDOWN, {"r": rule_id, "i": instrument,
                                           "since": since}).scalar_one())  # fmt: skip


def insert_delivery(conn: Connection, row: dict[str, Any]) -> int | None:
    """One delivery row; None when this event was already handled for the rule and channel."""
    got = conn.execute(INSERT_DELIVERY, {**row, "snap": json.dumps(row["snap"])}).first()
    return None if got is None else int(got[0])


def set_outbox(conn: Connection, delivery_id: int, outbox_id: int) -> None:
    """Link an e-mail delivery to its outbox row."""
    conn.execute(SET_OUTBOX, {"id": delivery_id, "o": outbox_id})
