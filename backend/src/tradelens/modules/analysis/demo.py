"""A synthetic confirmed setup for the development-only fake close (E2E-5; DD 7.7).

Only ``POST /api/v1/dev/fake-close`` calls this, and that route exists only when
``APP_ENV=development``. The rows look like engine output under the official settings, placed
around the instrument's last close so the chart can show them.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta

from sqlalchemy import Connection, text

from tradelens.modules.analysis.chart import official_rule

PROFILE = {"15m": "scalping", "1h": "intraday", "4h": "swing"}
FACTORS = [
    {"code": "break", "score": "Q", "points": 25, "max": 25, "reason": "strong"},
    {"code": "sweep", "score": "Q", "points": 20, "max": 20, "reason": "sweep_found"},
    {"code": "fvg", "score": "Q", "points": 0, "max": 20, "reason": "none"},
    {"code": "ob_fresh", "score": "Q", "points": 15, "max": 15, "reason": "ob_fresh"},
    {"code": "room", "score": "Q", "points": 8, "max": 15, "reason": "room_ge1"},
    {"code": "spread_session", "score": "Q", "points": 5, "max": 5, "reason": "ok"},
    {"code": "htf_trend", "score": "C", "points": 40, "max": 40, "reason": "agree_all"},
    {"code": "htf_zone", "score": "C", "points": 0, "max": 30, "reason": "none"},
    {"code": "ltf_confirm", "score": "C", "points": 0, "max": 30, "reason": "pending"},
]
META = text("SELECT asset_class, price_scale FROM instruments WHERE code = :i")
LAST = text(
    "SELECT c FROM candles WHERE instrument = :i AND timeframe = :tf ORDER BY open_time DESC"
    " LIMIT 1"
)


def insert_demo_setup(conn: Connection, instrument: str, timeframe: str, direction: str,
                      score: int, now: datetime) -> str:  # fmt: skip
    """Store a break event, an OB zone and a confirmed setup confirmed at ``now``.

    Returns:
        The setup ID.

    Raises:
        LookupError: On an unknown instrument.
    """
    meta = conn.execute(META, {"i": instrument}).mappings().first()
    if meta is None:
        raise LookupError(instrument)
    rule = official_rule(conn)
    last = conn.execute(LAST, {"i": instrument, "tf": timeframe}).scalar()
    price = int(last) if last is not None else 10 ** int(meta["price_scale"])
    step = max(price // 2000, 1)
    sign = 1 if direction == "bull" else -1
    low, high = sorted((price - sign * 4 * step, price - sign * 2 * step))
    ev, zone, sid = uuid.uuid4().hex, uuid.uuid4().hex, uuid.uuid4().hex
    args = {"i": instrument, "tf": timeframe, "h": rule.settings_hash, "v": rule.version,
            "d": direction, "t": now, "o": now - timedelta(hours=3)}  # fmt: skip
    conn.execute(text(
        "INSERT INTO market_events (id, instrument, timeframe, settings_hash, rule_version, type,"
        " structure, direction, level, origin_time, confirm_time) VALUES (:id, :i, :tf, :h, :v,"
        " 'bos', 'internal', :d, :lvl, :o, :t)"), {**args, "id": ev, "lvl": price})  # fmt: skip
    conn.execute(text(
        "INSERT INTO zones (id, kind, instrument, timeframe, settings_hash, rule_version,"
        " direction, low, high, origin_time, confirm_time, state, state_time) VALUES (:id, 'ob',"
        " :i, :tf, :h, :v, :d, :lo, :hi, :o, :t, 'confirmed', :t)"),
        {**args, "id": zone, "lo": low, "hi": high})  # fmt: skip
    factors = json.dumps(FACTORS)
    conn.execute(text(
        "INSERT INTO setups (id, instrument, asset_class, timeframe, profile, settings_hash,"
        " rule_version, scoring_version, direction, break_event_id, break_type, patterns,"
        " sessions, spread, q, c, combined, counter_trend, factors, explanation, ob_zone_id,"
        " invalidation, opposing_level, status, status_time, origin_time, confirm_time)"
        " VALUES (:id, :i, :a, :tf, :p, :h, :v, 's1.0', :d, :ev, 'bos', ARRAY['bos','sweep','ob'],"
        " '{}', 0, :s, :s, :s, false, CAST(:f AS jsonb), :ex, :z, :inv, NULL, 'confirmed', :t,"
        " :o, :t)"),
        {**args, "id": sid, "a": meta["asset_class"], "p": PROFILE[timeframe], "ev": ev,
         "s": score, "f": factors, "z": zone, "inv": low if direction == "bull" else high,
         "ex": "Development fake close: a synthetic setup for testing alerts."})  # fmt: skip
    conn.execute(text(
        "INSERT INTO setup_revisions (setup_id, rev, q, c, combined, status, factors, reason,"
        " effective_time) VALUES (:id, 1, :s, :s, :s, 'confirmed', CAST(:f AS jsonb), 'created',"
        " :t)"), {"id": sid, "s": score, "f": factors, "t": now})  # fmt: skip
    return sid
