"""Alert rule and history endpoints (DD 4.2; FR-ALERT-01..08; task 3.7).

``POST /api/v1/dev/fake-close`` (E2E-5) exists only when ``APP_ENV=development``: it stores
a synthetic confirmed setup at the current time and runs the same alert evaluation the worker
runs after a close, so an alert can be seen end to end without live data.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from redis.exceptions import RedisError
from sqlalchemy import Connection

from tradelens.core.config import AppConfig
from tradelens.core.deps import Viewer, get_clock, get_config, get_conn, get_redis, get_viewer
from tradelens.core.errors import not_found
from tradelens.core.keys import user_channel
from tradelens.modules.alerts import service
from tradelens.modules.alerts.delivery import Fired, evaluate_close, notification_data
from tradelens.modules.analysis.public import insert_demo_setup
from tradelens.modules.notifications.public import recent_outbox

router = APIRouter(prefix="/api/v1/alerts", tags=["alerts"])
ViewerDep = Annotated[Viewer, Depends(get_viewer)]
ConnDep = Annotated[Connection, Depends(get_conn, scope="function")]
ClockDep = Annotated[Callable[[], datetime], Depends(get_clock)]
Template = Literal["setup_confirmed", "enter_ob", "enter_fvg", "mitigation_50",
                   "setup_invalidated", "score_threshold"]  # fmt: skip
Timeframe = Literal["15m", "1h", "4h"]
Direction = Literal["bull", "bear"]
Code = Annotated[str, Field(min_length=1, max_length=20)]


class RuleIn(BaseModel):
    """A new rule (DD 4.2 ``POST /alerts``)."""

    model_config = ConfigDict(extra="forbid")
    template: Template
    instruments: list[Code] = Field(min_length=1, max_length=11)
    timeframe: Timeframe
    direction: Direction | None = None
    min_score: int = Field(default=60, ge=0, le=100)
    profile_version_id: str | None = Field(default=None, max_length=64)
    cooldown_minutes: int = Field(default=15, ge=0, le=1440)


class RulePatch(BaseModel):
    """Any subset of the rule fields, plus ``paused``."""

    model_config = ConfigDict(extra="forbid")
    template: Template | None = None
    instruments: list[Code] | None = Field(default=None, min_length=1, max_length=11)
    timeframe: Timeframe | None = None
    direction: Direction | None = None
    min_score: int | None = Field(default=None, ge=0, le=100)
    profile_version_id: str | None = Field(default=None, max_length=64)
    cooldown_minutes: int | None = Field(default=None, ge=0, le=1440)
    paused: bool | None = None


NULLABLE = ("direction", "profile_version_id")


@router.get("")
def get_rules(viewer: ViewerDep, conn: ConnDep) -> dict[str, Any]:
    """Rules with data-delayed instruments, inactive reasons and limits."""
    return service.list_rules(conn, viewer.user_id, viewer.limits)


@router.post("", status_code=201)
def post_rule(body: RuleIn, viewer: ViewerDep, conn: ConnDep) -> dict[str, Any]:
    """Create a rule (``max_alert_rules``, ``asset_classes``)."""
    return service.create_rule(conn, viewer.user_id, viewer.limits, body.model_dump())


@router.get("/history")
def get_history(viewer: ViewerDep, conn: ConnDep, clock: ClockDep,
                cursor: Annotated[int | None, Query(ge=1)] = None) -> dict[str, Any]:  # fmt: skip
    """Alerts of the last 90 days, newest first."""
    return service.history(conn, viewer.user_id, clock(), cursor)


@router.get("/{rule_id}")
def get_rule(rule_id: str, viewer: ViewerDep, conn: ConnDep) -> dict[str, Any]:
    """One rule."""
    return service.get_rule(conn, viewer.user_id, rule_id)


@router.patch("/{rule_id}")
def patch_rule(rule_id: str, body: RulePatch, viewer: ViewerDep, conn: ConnDep
               ) -> dict[str, Any]:  # fmt: skip
    """Edit, pause or resume (resuming re-checks the limit)."""
    changes = {k: v for k, v in body.model_dump().items()
               if k in body.model_fields_set and (v is not None or k in NULLABLE)}  # fmt: skip
    return service.update_rule(conn, viewer.user_id, viewer.limits, rule_id, changes)


@router.delete("/{rule_id}", status_code=204)
def delete_rule(rule_id: str, viewer: ViewerDep, conn: ConnDep) -> Response:
    """Delete a rule; its history stays."""
    service.delete_rule(conn, viewer.user_id, rule_id)
    return Response(status_code=204)


# ---------------------------------------------------------------- development only (E2E-5)
dev_router = APIRouter(prefix="/api/v1/dev", tags=["dev"])
DEVELOPMENT = "development"


class FakeCloseIn(BaseModel):
    """A synthetic setup to store at the current time."""

    model_config = ConfigDict(extra="forbid")
    instrument: Code = "EUR_USD"
    timeframe: Timeframe = "1h"
    direction: Direction = "bull"
    score: int = Field(default=75, ge=0, le=100)


def publish_fired(redis: Any, fired: list[Fired]) -> None:  # noqa: ANN401 - redis.Redis
    """``notification`` SSE messages for alerts delivered in the app (after the commit)."""
    for f in fired:
        msg = {"event": "notification", "data": notification_data(f)}
        with contextlib.suppress(RedisError, OSError):
            redis.publish(user_channel(f.user_id), json.dumps(msg))


@dev_router.post("/fake-close")
def post_fake_close(body: FakeCloseIn, tasks: BackgroundTasks, viewer: ViewerDep,
                    conn: ConnDep, clock: ClockDep,
                    cfg: Annotated[AppConfig, Depends(get_config)],
                    redis: Annotated[Any, Depends(get_redis)]) -> dict[str, Any]:  # noqa: ANN401  # fmt: skip
    """Store a confirmed setup now and evaluate alerts as a close would (development only)."""
    if cfg.app_env != DEVELOPMENT:
        raise not_found()
    now = clock()
    setup_id = insert_demo_setup(conn, body.instrument, body.timeframe, body.direction,
                                 body.score, now)  # fmt: skip
    fired = evaluate_close(conn, body.instrument, [(body.timeframe, now)], now,
                           app_url=cfg.app_url)  # fmt: skip
    tasks.add_task(publish_fired, redis, fired)  # runs after the transaction committed
    return {"setup_id": setup_id, "delivered": len(fired)}


@dev_router.get("/outbox")
def get_dev_outbox(viewer: ViewerDep, conn: ConnDep,
                   cfg: Annotated[AppConfig, Depends(get_config)]) -> dict[str, Any]:  # fmt: skip
    """The signed-in user's latest queued e-mails (development only; no mailbox needed)."""
    if cfg.app_env != DEVELOPMENT:
        raise not_found()
    return {"items": recent_outbox(conn, viewer.user_id)}
