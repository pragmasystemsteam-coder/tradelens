"""Official rule versions for the admin app and the worker's switch (DD 4.7; task 3.5b; FR-ADM-10).

An Admin creates a version from the active one (changed settings, weights or presets, checked
exactly like ``config/rules`` files, DD 6.3) and asks to activate it with a reason. The worker
then warms the new settings hash from stored candles (:func:`warm_instrument`: engine output
and series state, never setups) and switches ``is_active`` at the next candle close
(:func:`switch_active`). Released versions are never edited (FR-SMC-11).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from tradelens.core.errors import ApiError, not_found, validation_error
from tradelens.modules.analysis.process import AnalysisStore, CandleSource, CloseProcessor
from tradelens.modules.analysis.service import (
    PRESET_CODES,
    RuleConfigError,
    _rule_rows,
    _settings,
    load_active_rule,
)
from tradelens.modules.analysis.setups import scorer_for
from tradelens_engine.settings import Settings

VERSION_RE = re.compile(r"^r\d{1,3}\.\d{1,3}$")

LIST = text(
    "SELECT v.version, v.note, v.settings_hash, v.weights->>'scoring_version' AS scoring_version,"
    " v.created_at, v.is_active, u.email AS created_by,"
    " a.id AS a_id, a.status AS a_status, a.reason AS a_reason, a.requested_at AS a_requested_at,"
    " a.warmed_at AS a_warmed_at, a.activated_at AS a_activated_at, a.error AS a_error"
    " FROM rule_versions v LEFT JOIN users u ON u.id = v.created_by"
    " LEFT JOIN LATERAL (SELECT * FROM rule_activations r WHERE r.version = v.version"
    " ORDER BY r.id DESC LIMIT 1) a ON true ORDER BY v.created_at DESC, v.version DESC"
)
ONE = text(
    "SELECT v.version, v.note, v.settings, v.settings_hash, v.weights, v.created_at,"
    " v.is_active, u.email AS created_by FROM rule_versions v"
    " LEFT JOIN users u ON u.id = v.created_by WHERE v.version = :v"
)
PRESETS = text(
    "SELECT code, name, settings, settings_hash, sort_order FROM presets"
    " WHERE rule_version = :v ORDER BY sort_order, code"
)
ACTIVATIONS = text(
    "SELECT a.id, a.status, a.reason, a.requested_at, a.warmed_at, a.activated_at, a.error,"
    " u.email AS requested_by FROM rule_activations a LEFT JOIN users u ON u.id = a.requested_by"
    " WHERE a.version = :v ORDER BY a.id DESC"
)
INSERT_VERSION = text(
    "INSERT INTO rule_versions (version, settings, settings_hash, weights, note, created_by)"
    " VALUES (:version, CAST(:settings AS jsonb), :settings_hash, CAST(:weights AS jsonb),"
    " :note, :created_by)"
)
INSERT_PRESET = text(
    "INSERT INTO presets (rule_version, code, name, settings, settings_hash, sort_order)"
    " VALUES (:rule_version, :code, :name, CAST(:settings AS jsonb), :settings_hash, :sort_order)"
)
INSERT_ACTIVATION = text(
    "INSERT INTO rule_activations (version, reason, requested_by, requested_at)"
    " VALUES (:v, :reason, :by, :at) RETURNING id, status, requested_at"
)
OPEN_ACTIVATION = text(
    "SELECT id, version, status, warmed_at FROM rule_activations"
    " WHERE status IN ('pending', 'warmed') ORDER BY id LIMIT 1 FOR UPDATE"
)
MARK_WARMED = text(
    "UPDATE rule_activations SET status = 'warmed', warmed_at = :t WHERE id = :id"
    " AND status = 'pending'"
)
MARK_FAILED = text(
    "UPDATE rule_activations SET status = 'failed', error = :e WHERE id = :id"
    " AND status IN ('pending', 'warmed')"
)
DEACTIVATE = text("UPDATE rule_versions SET is_active = false WHERE is_active")
ACTIVATE = text("UPDATE rule_versions SET is_active = true WHERE version = :v")
MARK_DONE = text("UPDATE rule_activations SET status = 'done', activated_at = :t WHERE id = :id")
FLOOR = text(
    "SELECT a.warmed_at FROM rule_activations a JOIN rule_versions v ON v.version = a.version"
    " WHERE v.is_active AND a.status = 'done' ORDER BY a.id DESC LIMIT 1"
)


def _activation(row: Mapping[str, Any]) -> dict[str, Any] | None:
    if row["a_id"] is None:
        return None
    return {"id": row["a_id"], "status": row["a_status"], "reason": row["a_reason"],
            "requested_at": row["a_requested_at"], "warmed_at": row["a_warmed_at"],
            "activated_at": row["a_activated_at"], "error": row["a_error"]}  # fmt: skip


def list_rule_versions(conn: Connection) -> list[dict[str, Any]]:
    """Every rule version, newest first, with its latest activation request."""
    return [{"version": r["version"], "note": r["note"], "settings_hash": r["settings_hash"],
             "scoring_version": r["scoring_version"], "created_at": r["created_at"],
             "created_by": r["created_by"], "is_active": r["is_active"],
             "activation": _activation(dict(r))}
            for r in conn.execute(LIST).mappings()]  # fmt: skip


def rule_version_detail(conn: Connection, version: str) -> dict[str, Any]:
    """Settings (user and constants), weights, the four presets and activation history.

    Raises:
        ApiError: 404 for an unknown version.
    """
    row = conn.execute(ONE, {"v": version}).mappings().first()
    if row is None:
        raise not_found("Rule version not found")
    settings = dict(row["settings"])
    return {
        "version": row["version"], "note": row["note"], "is_active": row["is_active"],
        "settings_hash": row["settings_hash"], "created_at": row["created_at"],
        "created_by": row["created_by"], "user": settings["user"],
        "constants": settings["constants"], "weights": dict(row["weights"]),
        "presets": [{"code": p["code"], "name": p["name"], "settings": dict(p["settings"]),
                     "settings_hash": p["settings_hash"], "sort_order": p["sort_order"]}
                    for p in conn.execute(PRESETS, {"v": version}).mappings()],
        "activations": [dict(a) for a in conn.execute(ACTIVATIONS, {"v": version}).mappings()],
    }  # fmt: skip


def _merged(base: Mapping[str, Any], changes: Mapping[str, Any] | None, field: str
            ) -> dict[str, Any]:  # fmt: skip
    if set(changes or {}) - set(base):
        raise validation_error(field, "unknown")
    return {**base, **(changes or {})}


def _check(version: str, user: Mapping[str, Any], constants: Mapping[str, Any], field: str
           ) -> Settings:  # fmt: skip
    try:
        return _settings(version, user, constants)
    except RuleConfigError:
        raise validation_error(field, "not_allowed") from None


def create_rule_version(
    conn: Connection, staff_id: str, *, version: str, note: str,
    user: Mapping[str, Any] | None = None, weights: Mapping[str, Any] | None = None,
    presets: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:  # fmt: skip
    """Create a version from the active one with the given changes (not active).

    ``user`` changes the official settings (the default preset follows them); ``weights``
    changes top-level weight keys; ``presets`` maps a preset code to its setting changes.

    Raises:
        ApiError: 400 on a bad version name or values outside the allowed lists (field
            ``user``, ``presets`` or ``weights``); 409 when the version exists.
    """
    if not VERSION_RE.match(version):
        raise validation_error("version", "format")
    current = rule_version_detail(conn, load_active_rule(conn).version)
    constants = current["constants"]
    official = _check(version, _merged(current["user"], user, "user"), constants, "user")
    if set(presets or {}) - (PRESET_CODES - {"default"}):
        raise validation_error("presets", "unknown")
    preset_docs = []
    for p in current["presets"]:
        settings = (official.user_json() if p["code"] == "default" else
                    _merged(p["settings"], (presets or {}).get(p["code"]), "presets"))  # fmt: skip
        _check(version, settings, constants, "presets")
        preset_docs.append({"code": p["code"], "name": p["name"], "sort_order": p["sort_order"],
                            "user": settings})  # fmt: skip
    old_weights = {k: v for k, v in current["weights"].items() if k != "scoring_version"}
    doc = {"version": version, "scoring_version": current["weights"]["scoring_version"],
           "note": note, "user": official.user_json(), "constants": constants,
           "weights": _merged(old_weights, weights, "weights"), "presets": preset_docs}  # fmt: skip
    try:
        rule_row, preset_rows = _rule_rows(doc)
        scorer_for(rule_row["weights"], official.counter_trend, {})
    except (RuleConfigError, ValueError, KeyError, TypeError):
        raise validation_error("weights", "not_allowed") from None
    try:
        with conn.begin_nested():
            conn.execute(INSERT_VERSION, {
                **rule_row, "settings": json.dumps(rule_row["settings"]),
                "weights": json.dumps(rule_row["weights"]), "created_by": staff_id})  # fmt: skip
            conn.execute(INSERT_PRESET, [{**p, "settings": json.dumps(p["settings"])}
                                         for p in preset_rows])  # fmt: skip
    except IntegrityError:
        raise ApiError(409, "version_exists", "That rule version already exists") from None
    return rule_version_detail(conn, version)


def request_activation(conn: Connection, version: str, staff_id: str, reason: str,
                       now: datetime) -> dict[str, Any]:  # fmt: skip
    """Ask the worker to warm and switch to ``version`` (one open request at a time).

    Raises:
        ApiError: 404 unknown version; 409 ``already_active`` or ``activation_open``.
    """
    row = conn.execute(ONE, {"v": version}).mappings().first()
    if row is None:
        raise not_found("Rule version not found")
    if row["is_active"]:
        raise ApiError(409, "already_active", "That rule version is already active")
    try:
        with conn.begin_nested():
            got = conn.execute(INSERT_ACTIVATION, {"v": version, "reason": reason, "by": staff_id,
                                                   "at": now}).mappings().one()  # fmt: skip
    except IntegrityError:
        raise ApiError(409, "activation_open",
                       "Another activation is still warming up") from None  # fmt: skip
    return {"id": got["id"], "version": version, "status": got["status"],
            "requested_at": got["requested_at"]}  # fmt: skip


# ---------------------------------------------------------------- worker side
def open_activation(conn: Connection) -> dict[str, Any] | None:
    """The pending or warmed activation (row locked for this transaction), or None."""
    row = conn.execute(OPEN_ACTIVATION).mappings().first()
    return None if row is None else dict(row)


def rule_settings(conn: Connection, version: str) -> Settings:
    """Official settings stored for ``version``."""
    row = conn.execute(ONE, {"v": version}).mappings().one()
    return Settings.from_json(dict(row["settings"]))


def warm_instrument(candles: CandleSource, store: AnalysisStore, cfg: Settings, version: str,
                    instrument: str, now: datetime) -> bool:  # fmt: skip
    """Step every stored candle of ``instrument`` under ``cfg`` without scoring setups.

    Returns:
        True when the new hash has a state for the instrument (or the instrument has no
        candles yet); False when its series is not ``ok`` (try again at the next close).
    """
    proc = CloseProcessor(cfg, version)  # no scorer: engine output and state only
    proc.process(candles, store, instrument, now)
    if store.load_state(instrument, "5m", proc.settings_hash) is not None:
        return True
    return candles.get_status(instrument, "5m") is None


def mark_warmed(conn: Connection, activation_id: int, now: datetime) -> None:
    """Warm-up finished: switch at the next close."""
    conn.execute(MARK_WARMED, {"id": activation_id, "t": now})


def mark_failed(conn: Connection, activation_id: int, error: str) -> None:
    """Warm-up failed: the active version stays; the Admin may ask again."""
    conn.execute(MARK_FAILED, {"id": activation_id, "e": error[:500]})


def switch_active(conn: Connection, activation_id: int, version: str, now: datetime) -> None:
    """Make ``version`` the only active rule version and close the request."""
    conn.execute(DEACTIVATE)
    conn.execute(ACTIVATE, {"v": version})
    conn.execute(MARK_DONE, {"id": activation_id, "t": now})


def alert_floor(conn: Connection) -> datetime | None:
    """When the active version's warm-up ran: events at or before it are warm-up history."""
    value = conn.execute(FLOOR).scalar_one_or_none()
    return value if isinstance(value, datetime) else None
