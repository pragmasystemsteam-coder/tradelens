"""Preset and custom profile endpoints (DD 4.2; FR-CUST-01..08; task 3.7)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection

from tradelens.core.deps import Viewer, get_conn, get_viewer
from tradelens.modules.customization import service

router = APIRouter(prefix="/api/v1", tags=["customization"])
ViewerDep = Annotated[Viewer, Depends(get_viewer)]
ConnDep = Annotated[Connection, Depends(get_conn, scope="function")]
SettingsField = Annotated[dict[str, Any], Field(max_length=16)]


class ProfileIn(BaseModel):
    """``{name, base_preset, settings}`` (no weights: unknown fields are refused)."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=60, pattern=r"\S")
    base_preset: str = Field(max_length=20)
    settings: SettingsField = Field(default_factory=dict)


class VersionIn(BaseModel):
    """``{settings}`` merged over the latest version."""

    model_config = ConfigDict(extra="forbid")
    settings: SettingsField = Field(default_factory=dict)


class MoveIn(BaseModel):
    """``{from_version}``."""

    model_config = ConfigDict(extra="forbid")
    from_version: int = Field(ge=1)


@router.get("/presets")
def get_presets(viewer: ViewerDep, conn: ConnDep) -> dict[str, Any]:
    """Presets of the active rule version and the allowed values (every plan)."""
    return service.presets(conn)


@router.get("/profiles")
def get_profiles(viewer: ViewerDep, conn: ConnDep) -> dict[str, Any]:
    """The user's profiles with their latest version and limits."""
    return service.list_profiles(conn, viewer.user_id, viewer.limits)


@router.post("/profiles", status_code=201)
def post_profile(body: ProfileIn, viewer: ViewerDep, conn: ConnDep) -> dict[str, Any]:
    """Create a profile (version 1)."""
    return service.create(conn, viewer.user_id, viewer.limits, body.name.strip(),
                          body.base_preset, body.settings)  # fmt: skip


@router.get("/profiles/{profile_id}")
def get_profile(profile_id: str, viewer: ViewerDep, conn: ConnDep) -> dict[str, Any]:
    """Every version with its linked alerts."""
    return service.detail(conn, viewer.user_id, viewer.limits, profile_id)


@router.post("/profiles/{profile_id}/versions", status_code=201)
def post_version(profile_id: str, body: VersionIn, viewer: ViewerDep, conn: ConnDep
                 ) -> dict[str, Any]:  # fmt: skip
    """Save a new version."""
    return service.add_version(conn, viewer.user_id, viewer.limits, profile_id, body.settings)


@router.post("/profiles/{profile_id}/versions/{version}/move-alerts")
def post_move_alerts(profile_id: str, version: int, body: MoveIn, viewer: ViewerDep,
                     conn: ConnDep) -> dict[str, int]:  # fmt: skip
    """Move the alerts pinned to ``from_version`` onto ``version``."""
    return service.move_alerts(conn, viewer.user_id, viewer.limits, profile_id, version,
                               body.from_version)  # fmt: skip


@router.delete("/profiles/{profile_id}", status_code=204)
def delete_profile(profile_id: str, viewer: ViewerDep, conn: ConnDep) -> Response:
    """Soft-delete a profile no alert uses."""
    service.delete(conn, viewer.user_id, profile_id)
    return Response(status_code=204)
