"""In-app notification endpoints (DD 4.2 notifications; FR-ALERT-03)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import Connection

from tradelens.core.deps import Viewer, get_conn, get_viewer
from tradelens.core.errors import not_found
from tradelens.modules.notifications import service

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])
ViewerDep = Annotated[Viewer, Depends(get_viewer)]
ConnDep = Annotated[Connection, Depends(get_conn, scope="function")]


@router.get("")
def get_notifications(
    viewer: ViewerDep,
    conn: ConnDep,
    unread: Annotated[int, Query(ge=0, le=1)] = 0,
    cursor: Annotated[int | None, Query(ge=1)] = None,
) -> dict[str, Any]:
    """Newest first, unread highlighted by ``read: false``; ``?unread=1`` for unread only."""
    return service.notifications_page(conn, viewer.user_id, unread_only=bool(unread),
                                      before=cursor)  # fmt: skip


@router.post("/read-all")
def post_read_all(viewer: ViewerDep, conn: ConnDep) -> dict[str, int]:
    """Mark every notification read."""
    service.mark_all_read(conn, viewer.user_id)
    return {"unread_count": 0}


@router.post("/{note_id}/read")
def post_read(note_id: int, viewer: ViewerDep, conn: ConnDep) -> dict[str, int]:
    """Mark one notification read."""
    if not service.mark_read(conn, viewer.user_id, note_id):
        raise not_found("Notification not found")
    return {"unread_count": service.unread_count(conn, viewer.user_id)}
