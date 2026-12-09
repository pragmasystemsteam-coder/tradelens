"""Billing endpoints (DD 4.2 Billing, 4.5; tasks 3.3, 3.4, 3.6).

``Idempotency-Key`` is required on checkout, change-plan and refund requests. Plan changes
are announced (cache dropped, ``plan.changed`` published) by a background task, which runs
after the transaction committed. The webhook trusts only its signature: no session, no
CSRF, and it is the only path that activates a subscription (FR-SUB-03).
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection

from tradelens.core.config import AppConfig
from tradelens.core.deps import (
    ApplyLimits,
    Viewer,
    get_clock,
    get_config,
    get_conn,
    get_gateway,
    get_limits_hook,
    get_redis,
    get_viewer,
)
from tradelens.core.errors import ApiError, not_found
from tradelens.core.idempotency import remember, replay, require_key
from tradelens.modules.billing.public import (
    Changes,
    EventContext,
    PaymentGateway,
    announce,
    billing_rules,
    cancel,
    change_plan,
    checkout,
    currency_for,
    event_id_for,
    list_payments,
    list_plans,
    my_refunds,
    payment_receipt,
    receive,
    request_refund,
    settle,
    subscription_view,
    webhook_signature_ok,
)

router = APIRouter(prefix="/api/v1", tags=["billing"])
log = logging.getLogger("tradelens.modules.billing.router")
MAX_WEBHOOK_BYTES = 256 * 1024
CURRENCIES = ("INR", "USD")

RedisClient = Any  # redis.Redis


Conn = Annotated[Connection, Depends(get_conn, scope="function")]
Redis = Annotated[Any, Depends(get_redis)]
Config = Annotated[AppConfig, Depends(get_config)]
Clock = Annotated[Callable[[], datetime], Depends(get_clock)]
Gateway = Annotated[PaymentGateway, Depends(get_gateway)]
Hook = Annotated[ApplyLimits | None, Depends(get_limits_hook)]
User = Annotated[Viewer, Depends(get_viewer)]
IdemKey = Annotated[str | None, Header(alias="Idempotency-Key")]


def _settle(
    conn: Connection,
    changes: Changes,
    hook: ApplyLimits | None,
    now: datetime,
    tasks: BackgroundTasks,
    redis: RedisClient,
) -> None:
    """Settle plan changes in the transaction; announce them after the commit."""
    users = settle(conn, changes, hook, now)
    if users:
        tasks.add_task(announce, redis, users)


class CheckoutIn(BaseModel):
    """``POST /billing/checkout``: a plan and a billing country, never a price (FR-SUB-02)."""

    model_config = ConfigDict(extra="forbid")
    plan_code: str = Field(min_length=1, max_length=64)
    billing_country: str = Field(min_length=2, max_length=2, pattern=r"^[A-Za-z]{2}$")


class PlanIn(BaseModel):
    """``POST /billing/change-plan``."""

    model_config = ConfigDict(extra="forbid")
    plan_code: str = Field(min_length=1, max_length=64)


class RefundIn(BaseModel):
    """``POST /billing/refund-requests`` (reason 10 to 1,000 characters)."""

    model_config = ConfigDict(extra="forbid")
    payment_id: uuid.UUID
    reason: str = Field(min_length=10, max_length=1000)


@router.get("/plans")
def get_plans(
    request: Request, conn: Conn,
    currency: Annotated[str | None, Query(pattern=r"^[A-Z]{3}$")] = None,
    country: Annotated[str | None, Query(pattern=r"^[A-Za-z]{2}$")] = None,
) -> dict[str, Any]:  # fmt: skip
    """Active plans with prices in one currency (public; DD 4.2).

    The currency is ``?currency=``, else the one of ``?country=``, else of ``CF-IPCountry``
    (IN -> INR, others -> USD). Razorpay plan IDs never leave the server.
    """
    if currency is not None and currency not in CURRENCIES:
        raise ApiError(400, "validation_error", "Invalid request",
                       {"errors": [{"field": "currency", "issue": "unsupported"}]})  # fmt: skip
    chosen = currency or currency_for(conn, country or request.headers.get("cf-ipcountry"))
    return {"currency": chosen, "items": list_plans(conn, chosen)}


@router.get("/billing/subscription")
def get_subscription(viewer: User, conn: Conn, clock: Clock) -> dict[str, Any]:
    """Status, plan, currency, trial and period dates, pending change, grace (DD 4.2)."""
    plan = {"code": viewer.limits.plan_code, "name": viewer.limits.plan_name}
    return subscription_view(conn, viewer.user_id, plan, clock())


@router.post("/billing/checkout", status_code=201)
def post_checkout(body: CheckoutIn, response: Response, viewer: User, conn: Conn, redis: Redis,
                  cfg: Config, clock: Clock, gateway: Gateway,
                  idempotency_key: IdemKey = None) -> Any:  # noqa: ANN401  # fmt: skip
    """A Razorpay subscription for Checkout; a founder slot is reserved first (DD 4.6)."""
    key = require_key(idempotency_key)
    data = body.model_dump()
    if (prior := replay(redis, viewer.user_id, key, data)) is not None:
        response.status_code = prior.status
        return prior.body
    result = checkout(conn, gateway, billing_rules(cfg), viewer.user_id, body.plan_code,
                      body.billing_country.upper(), clock())  # fmt: skip
    remember(redis, viewer.user_id, key, data, 201, result)
    return result


@router.post("/billing/change-plan")
def post_change_plan(body: PlanIn, response: Response, tasks: BackgroundTasks, viewer: User,
                     conn: Conn, redis: Redis, clock: Clock, gateway: Gateway, hook: Hook,
                     idempotency_key: IdemKey = None) -> Any:  # noqa: ANN401  # fmt: skip
    """Monthly -> annual now; annual -> monthly at period end (DD 4.2)."""
    key = require_key(idempotency_key)
    data = body.model_dump()
    if (prior := replay(redis, viewer.user_id, key, data)) is not None:
        response.status_code = prior.status
        return prior.body
    now, changes = clock(), Changes()
    result = change_plan(conn, gateway, changes, viewer.user_id, body.plan_code, now)
    _settle(conn, changes, hook, now, tasks, redis)
    remember(redis, viewer.user_id, key, data, 200, result)
    return result


@router.post("/billing/cancel")
def post_cancel(viewer: User, conn: Conn, clock: Clock, gateway: Gateway) -> dict[str, Any]:
    """Cancel at period end; Pro stays until ``current_period_end`` (FR-SUB-04)."""
    return cancel(conn, gateway, viewer.user_id, clock())


@router.get("/billing/payments")
def get_payments(viewer: User, conn: Conn, cfg: Config, clock: Clock) -> dict[str, Any]:
    """Payments history, newest first (FR-SUB-06)."""
    return {"items": list_payments(conn, billing_rules(cfg), viewer.user_id, clock())}


@router.get("/billing/payments/{payment_id}")
def get_payment(payment_id: str, viewer: User, conn: Conn, cfg: Config,
                clock: Clock) -> dict[str, Any]:  # fmt: skip
    """Receipt data with the Razorpay reference; someone else's payment is 404."""
    try:
        pid = str(uuid.UUID(payment_id))
    except ValueError:
        raise not_found("Payment not found") from None
    return payment_receipt(conn, billing_rules(cfg), viewer.user_id, pid, clock())


@router.post("/billing/refund-requests", status_code=201)
def post_refund_request(body: RefundIn, response: Response, viewer: User, conn: Conn,
                        redis: Redis, cfg: Config, clock: Clock,
                        idempotency_key: IdemKey = None) -> Any:  # noqa: ANN401  # fmt: skip
    """Ask for a refund with a reason (FR-SUB-07); flagged when outside the 7-day policy."""
    key = require_key(idempotency_key)
    data = body.model_dump(mode="json")
    if (prior := replay(redis, viewer.user_id, key, data)) is not None:
        response.status_code = prior.status
        return prior.body
    result = request_refund(conn, billing_rules(cfg), payment_id=str(body.payment_id),
                            reason=body.reason.strip(), requested_by=viewer.user_id,
                            now=clock(), owner_id=viewer.user_id)  # fmt: skip
    result.pop("customer_id", None)
    remember(redis, viewer.user_id, key, data, 201, result)
    return result


@router.get("/billing/refund-requests")
def get_refund_requests(viewer: User, conn: Conn) -> dict[str, Any]:
    """My refund requests with decisions."""
    return {"items": my_refunds(conn, viewer.user_id)}


async def raw_body(request: Request) -> bytes:
    """The exact bytes Razorpay signed (read before any JSON parsing)."""
    body = await request.body()
    if len(body) > MAX_WEBHOOK_BYTES:
        raise ApiError(413, "payload_too_large", "Webhook body too large")
    return body


@router.post("/webhooks/razorpay", include_in_schema=False)
def post_razorpay_webhook(
    request: Request, tasks: BackgroundTasks, body: Annotated[bytes, Depends(raw_body)],
    conn: Conn, redis: Redis, cfg: Config, clock: Clock, gateway: Gateway, hook: Hook,
) -> Any:  # noqa: ANN401  # fmt: skip
    """Razorpay events (DD 4.5).

    400 on a bad signature (nothing stored), 200 when processed or already processed, 500
    when processing failed (the error is stored and Razorpay retries).
    """
    if not webhook_signature_ok(cfg.razorpay_webhook_secret, body,
                                request.headers.get("x-razorpay-signature")):  # fmt: skip
        raise ApiError(400, "invalid_signature", "Webhook signature is not valid")
    try:
        payload = json.loads(body)
    except ValueError:
        raise ApiError(400, "validation_error", "Webhook body is not JSON") from None
    if not isinstance(payload, dict):
        raise ApiError(400, "validation_error", "Webhook body is not an object")
    now, changes = clock(), Changes()
    event_id = event_id_for(body)
    ok = receive(conn, EventContext(gateway, billing_rules(cfg), now), changes, event_id, payload)
    if not ok:
        return JSONResponse({"status": "error"}, status_code=500)
    _settle(conn, changes, hook, now, tasks, redis)
    return {"status": "ok"}
