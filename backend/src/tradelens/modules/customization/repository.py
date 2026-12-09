"""SQL for custom profiles and their versions (DD 2.6). Every query filters by the owner."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

LOCK_USER = text("SELECT id FROM users WHERE id = :u FOR UPDATE")
COUNT = text("SELECT count(*) FROM user_profiles WHERE user_id = :u AND deleted_at IS NULL")
LIST = text(
    "SELECT p.id, p.name, p.created_at, v.id AS vid, v.version, v.settings, v.settings_hash,"
    " v.created_at AS v_created FROM user_profiles p"
    " JOIN LATERAL (SELECT * FROM profile_versions pv WHERE pv.profile_id = p.id"
    "   ORDER BY pv.version DESC LIMIT 1) v ON true"
    " WHERE p.user_id = :u AND p.deleted_at IS NULL ORDER BY p.created_at, p.id"
)
ONE = text(
    "SELECT id, name, created_at FROM user_profiles WHERE id = :id AND user_id = :u"
    " AND deleted_at IS NULL"
)
LOCK_ONE = text(
    "SELECT id, name FROM user_profiles WHERE id = :id AND user_id = :u AND deleted_at IS NULL"
    " FOR UPDATE"
)
VERSIONS = text(
    "SELECT v.id, v.version, v.settings, v.settings_hash, v.created_at,"
    " (SELECT count(*) FROM alert_rules r WHERE r.profile_version_id = v.id) AS linked_alerts"
    " FROM profile_versions v WHERE v.profile_id = :p ORDER BY v.version DESC"
)
INSERT_PROFILE = text("INSERT INTO user_profiles (user_id, name) VALUES (:u, :name) RETURNING id")
INSERT_VERSION = text(
    "INSERT INTO profile_versions (profile_id, version, settings, settings_hash)"
    " VALUES (:p, :v, CAST(:s AS jsonb), :h) RETURNING id, created_at"
)
VERSION_OF_USER = text(
    "SELECT v.id, v.version, v.settings, v.settings_hash, p.id AS profile_id, p.name"
    " FROM profile_versions v JOIN user_profiles p ON p.id = v.profile_id"
    " WHERE v.id = :id AND p.user_id = :u"
)
VERSION = text("SELECT settings FROM profile_versions WHERE id = :id")
MOVE = text(
    "UPDATE alert_rules SET profile_version_id = :to WHERE user_id = :u"
    " AND profile_version_id = :from"
)
IN_USE = text(
    "SELECT count(*) FROM alert_rules r JOIN profile_versions v ON v.id = r.profile_version_id"
    " WHERE v.profile_id = :p"
)
SOFT_DELETE = text("UPDATE user_profiles SET deleted_at = now() WHERE id = :id AND user_id = :u")


class DuplicateNameError(Exception):
    """A live profile with this name already exists for the user."""


def lock_owner(conn: Connection, user_id: str) -> None:
    """Serialise profile creation per user (count checks)."""
    conn.execute(LOCK_USER, {"u": user_id})


def count(conn: Connection, user_id: str) -> int:
    """Live profiles of the user."""
    return int(conn.execute(COUNT, {"u": user_id}).scalar_one())


def list_profiles(conn: Connection, user_id: str) -> list[dict[str, Any]]:
    """Live profiles with their latest version, oldest first."""
    return [dict(r) for r in conn.execute(LIST, {"u": user_id}).mappings()]


def find(conn: Connection, user_id: str, profile_id: str, *, lock: bool = False
         ) -> dict[str, Any] | None:  # fmt: skip
    """One live profile of the user, or None (also for someone else's)."""
    row = conn.execute(LOCK_ONE if lock else ONE, {"id": profile_id, "u": user_id})
    found = row.mappings().first()
    return None if found is None else dict(found)


def versions(conn: Connection, profile_id: str) -> list[dict[str, Any]]:
    """Every version of a profile, newest first, with the number of alerts pinned to it."""
    return [dict(r) for r in conn.execute(VERSIONS, {"p": profile_id}).mappings()]


def insert_profile(conn: Connection, user_id: str, name: str) -> str:
    """A new profile row; raises :class:`DuplicateNameError` on a live duplicate name."""
    try:
        with conn.begin_nested():
            return str(conn.execute(INSERT_PROFILE, {"u": user_id, "name": name}).scalar_one())
    except IntegrityError as exc:
        raise DuplicateNameError(name) from exc


def insert_version(conn: Connection, profile_id: str, version: int,
                   settings: dict[str, Any], settings_hash: str) -> dict[str, Any]:  # fmt: skip
    """Append version ``version`` (rows never change afterwards)."""
    row = conn.execute(
        INSERT_VERSION,
        {"p": profile_id, "v": version, "s": json.dumps(settings), "h": settings_hash},
    )
    got = row.mappings().one()
    return {"id": str(got["id"]), "created_at": got["created_at"]}


def version_of_user(conn: Connection, user_id: str, version_id: str) -> dict[str, Any] | None:
    """A profile version the user owns (deleted profiles included: pinned alerts), or None."""
    row = conn.execute(VERSION_OF_USER, {"id": version_id, "u": user_id}).mappings().first()
    return None if row is None else dict(row)


def move_alerts(conn: Connection, user_id: str, from_id: str, to_id: str) -> int:
    """Re-pin the user's alert rules from one version to another; returns rows moved."""
    return conn.execute(MOVE, {"u": user_id, "from": from_id, "to": to_id}).rowcount


def alerts_using(conn: Connection, profile_id: str) -> int:
    """Alert rules pinned to any version of the profile."""
    return int(conn.execute(IN_USE, {"p": profile_id}).scalar_one())


def soft_delete(conn: Connection, user_id: str, profile_id: str) -> None:
    """Hide the profile (versions stay; the unique name index covers live profiles only)."""
    conn.execute(SOFT_DELETE, {"id": profile_id, "u": user_id})


def version_settings(conn: Connection, version_id: str) -> dict[str, Any] | None:
    """Stored user settings of one profile version (worker use, no owner check)."""
    row = conn.execute(VERSION, {"id": version_id}).scalar_one_or_none()
    return None if row is None else dict(row)
