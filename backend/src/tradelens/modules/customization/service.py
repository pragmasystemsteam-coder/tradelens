"""Presets and custom profiles (DD 4.2 presets and custom profiles; FR-CUST-01..08).

A profile is a name plus immutable versions. Each version stores the full user-settable
snapshot (the eight keys of the engine's ``ALLOWED_VALUES``) and its settings hash under
the active rule version. Saving merges the submitted keys over the latest version (version 1:
over the chosen preset) and appends a new version; old versions never change (a trigger
forbids updates), so an alert pinned to version 1 keeps version 1 (FR-CUST-05). Only listed
values are accepted and no field carries score weights (FR-CUST-02, FR-CUST-08). The scanner
never reads a profile (FR-CUST-04).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection

from tradelens.core.errors import ApiError, not_found, validation_error
from tradelens.core.limits import Limits
from tradelens.modules.analysis.public import (
    ALLOWED_VALUES,
    OfficialRule,
    Settings,
    SettingsError,
    list_presets,
    official_rule,
)
from tradelens.modules.customization import repository

BASIC_KEYS = ("internal_pivot", "external_pivot", "displacement", "counter_trend")


def _iso(t: datetime | None) -> str | None:
    return None if t is None else t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _uuid(value: str, what: str) -> str:
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise not_found(f"{what} not found") from exc


def schema() -> dict[str, dict[str, Any]]:
    """Allowed values per user-settable key and whether it is Basic or Advanced (FR-CUST-07)."""
    return {key: {"allowed": list(values), "mode": "basic" if key in BASIC_KEYS else "advanced"}
            for key, values in ALLOWED_VALUES.items()}  # fmt: skip


def presets(conn: Connection) -> dict[str, Any]:
    """``GET /presets``."""
    rule = official_rule(conn)
    items = [{"code": p["code"], "name": p["name"], "settings": p["settings"]}
             for p in list_presets(conn, rule)]  # fmt: skip
    return {"rule_version": rule.version, "presets": items, "schema": schema()}


def _snapshot(rule: OfficialRule, base: dict[str, Any], changes: dict[str, Any]
              ) -> tuple[dict[str, Any], str]:  # fmt: skip
    """Merge ``changes`` over ``base``; validate against the lists; return it and its hash.

    Raises:
        ApiError: 400 ``validation_error`` naming ``settings.<key>`` for an unknown key or a
            value outside its list (weights and rule constants are unknown keys).
    """
    for key, value in changes.items():
        if key not in ALLOWED_VALUES:
            raise validation_error(f"settings.{key}", "unknown")
        allowed = ALLOWED_VALUES[key]
        if not any(value is a or (type(value) is type(a) and value == a) for a in allowed):
            raise validation_error(f"settings.{key}", "not_allowed")
    merged = {**{k: base.get(k) for k in ALLOWED_VALUES}, **changes}
    constants = rule.settings.to_json()["constants"]
    try:
        cfg = Settings.from_json({"user": merged, "constants": constants})
    except SettingsError as exc:  # a base missing a key; never for listed values
        raise validation_error("settings", "invalid") from exc
    return cfg.user_json(), cfg.hash(rule.version)


def _version_json(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "version": row["version"],
        "settings": dict(row["settings"]),
        "settings_hash": row["settings_hash"],
        "created_at": _iso(row["created_at"]),
        **({"linked_alerts": int(row["linked_alerts"])} if "linked_alerts" in row else {}),
    }


def list_profiles(conn: Connection, user_id: str, limits: Limits) -> dict[str, Any]:
    """``GET /profiles``."""
    limits.require_flag("custom_settings")
    rows = repository.list_profiles(conn, user_id)
    items = [{"id": str(r["id"]), "name": r["name"], "created_at": _iso(r["created_at"]),
              "latest_version": {"id": str(r["vid"]), "version": r["version"],
                                 "settings": dict(r["settings"]),
                                 "settings_hash": r["settings_hash"],
                                 "created_at": _iso(r["v_created"])}}
             for r in rows]  # fmt: skip
    return {"items": items, "limits": {"max_profiles": limits["max_profiles"], "used": len(rows)}}


def create(conn: Connection, user_id: str, limits: Limits, name: str, base_preset: str,
           changes: dict[str, Any]) -> dict[str, Any]:  # fmt: skip
    """``POST /profiles``: version 1 from a preset plus ``changes``.

    Raises:
        ApiError: 403/422 on plan limits; 400 on an unknown preset or value; 409 duplicate.
    """
    limits.require_flag("custom_settings")
    rule = official_rule(conn)
    preset = next((p for p in list_presets(conn, rule) if p["code"] == base_preset), None)
    if preset is None:
        raise validation_error("base_preset", "unknown")
    settings, h = _snapshot(rule, preset["settings"], changes)
    repository.lock_owner(conn, user_id)
    limits.require_room("max_profiles", repository.count(conn, user_id))
    try:
        pid = repository.insert_profile(conn, user_id, name)
    except repository.DuplicateNameError as exc:
        raise ApiError(409, "conflict", f"You already have a profile named {name!r}") from exc
    row = repository.insert_version(conn, pid, 1, settings, h)
    return {"id": row["id"], "profile_id": pid, "name": name, "version": 1,
            "settings": settings, "settings_hash": h, "linked_alerts": 0,
            "created_at": _iso(row["created_at"])}  # fmt: skip


def _owned(conn: Connection, user_id: str, profile_id: str, *, lock: bool = False
           ) -> dict[str, Any]:  # fmt: skip
    found = repository.find(conn, user_id, _uuid(profile_id, "Profile"), lock=lock)
    if found is None:
        raise not_found("Profile not found")
    return found


def detail(conn: Connection, user_id: str, limits: Limits, profile_id: str) -> dict[str, Any]:
    """``GET /profiles/{id}``: every version, newest first, with linked alerts."""
    limits.require_flag("custom_settings")
    prof = _owned(conn, user_id, profile_id)
    return {
        "id": str(prof["id"]),
        "name": prof["name"],
        "created_at": _iso(prof["created_at"]),
        "versions": [_version_json(v) for v in repository.versions(conn, str(prof["id"]))],
    }


def add_version(conn: Connection, user_id: str, limits: Limits, profile_id: str,
                changes: dict[str, Any]) -> dict[str, Any]:  # fmt: skip
    """``POST /profiles/{id}/versions``: ``changes`` merged over the latest version."""
    limits.require_flag("custom_settings")
    prof = _owned(conn, user_id, profile_id, lock=True)
    pid = str(prof["id"])
    latest = repository.versions(conn, pid)[0]
    settings, h = _snapshot(official_rule(conn), dict(latest["settings"]), changes)
    n = int(latest["version"]) + 1
    row = repository.insert_version(conn, pid, n, settings, h)
    return {"id": row["id"], "profile_id": pid, "name": prof["name"], "version": n,
            "settings": settings, "settings_hash": h,
            "linked_alerts": int(latest["linked_alerts"]),
            "created_at": _iso(row["created_at"])}  # fmt: skip


def move_alerts(conn: Connection, user_id: str, limits: Limits, profile_id: str,
                to_version: int, from_version: int) -> dict[str, int]:  # fmt: skip
    """``POST /profiles/{id}/versions/{n}/move-alerts`` (optional after a save, CD-34)."""
    limits.require_flag("custom_settings")
    prof = _owned(conn, user_id, profile_id, lock=True)
    by_n = {int(v["version"]): str(v["id"]) for v in repository.versions(conn, str(prof["id"]))}
    if to_version not in by_n or from_version not in by_n:
        raise not_found("Profile version not found")
    if to_version == from_version:
        return {"moved": 0}
    return {"moved": repository.move_alerts(conn, user_id, by_n[from_version], by_n[to_version])}


def delete(conn: Connection, user_id: str, profile_id: str) -> None:
    """``DELETE /profiles/{id}`` (soft). Raises 409 ``profile_in_use`` while alerts use it."""
    prof = _owned(conn, user_id, profile_id, lock=True)
    if repository.alerts_using(conn, str(prof["id"])):
        raise ApiError(409, "profile_in_use", "Alerts still use this profile: move or delete "
                       "them first")  # fmt: skip
    repository.soft_delete(conn, user_id, str(prof["id"]))


def resolve_version(conn: Connection, user_id: str, limits: Limits, version_id: str
                    ) -> dict[str, Any]:  # fmt: skip
    """A profile version the user owns, for charts, watchlists and alerts.

    Returns:
        ``{id, version, settings (user json), settings_hash, profile_id, name}``.

    Raises:
        ApiError: 403 ``plan_required`` without ``custom_settings``; 404 when not the user's.
    """
    limits.require_flag("custom_settings")
    row = repository.version_of_user(conn, user_id, _uuid(version_id, "Profile"))
    if row is None:
        raise not_found("Profile not found")
    return {"id": str(row["id"]), "version": int(row["version"]),
            "settings": dict(row["settings"]), "settings_hash": row["settings_hash"],
            "profile_id": str(row["profile_id"]), "name": row["name"]}  # fmt: skip


def settings_for(conn: Connection, user_settings: dict[str, Any]) -> Settings:
    """Engine settings for a stored snapshot under the active rule version's constants."""
    constants = official_rule(conn).settings.to_json()["constants"]
    return Settings.from_json({"user": dict(user_settings), "constants": constants})


def version_engine_settings(conn: Connection, version_id: str) -> Settings | None:
    """Engine settings of a profile version for the worker's alert pass (no owner check)."""
    stored = repository.version_settings(conn, version_id)
    return None if stored is None else settings_for(conn, stored)
