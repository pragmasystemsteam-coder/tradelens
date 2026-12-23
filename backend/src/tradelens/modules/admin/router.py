"""Admin endpoints ``/api/admin/v1`` (DD 4.7; tasks 3.5a and 3.6).

Support may read customers, plans and refunds and record refund requests; only Admin
changes plans and decides refunds (403 ``forbidden`` for Support, FR-ADM-02). Every change
writes the audit log in the same transaction (FR-ADM-09). Money-moving posts need an
``Idempotency-Key`` (DD 4.1).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Header,
    Path,
    Query,
    Request,
    Response,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection

from tradelens.core.config import AppConfig
from tradelens.core.deps import (
    ApplyLimits,
    Staff,
    get_access_email,
    get_clock,
    get_config,
    get_conn,
    get_gateway,
    get_limits_hook,
    get_redis,
    get_staff,
)
from tradelens.core.errors import ApiError, not_authenticated, not_found, validation_error
from tradelens.core.idempotency import remember, replay, require_key
from tradelens.core.rate_limit import enforce
from tradelens.core.security import client_ip, csrf_token, origin_of, origin_ok
from tradelens.core.totp import code_ok, decrypt_secret
from tradelens.modules.accounts.public import (
    logout,
    search_users,
    staff_login,
    user_card,
)
from tradelens.modules.admin.public import audit, audit_page
from tradelens.modules.analysis.public import (
    create_rule_version,
    list_rule_versions,
    request_activation,
    rule_version_detail,
)
from tradelens.modules.billing.public import (
    Changes,
    PaymentGateway,
    admin_plans,
    announce,
    approve_refund,
    billing_rules,
    entitlements,
    list_payments,
    manual_plan_change,
    my_refunds,
    refund_detail,
    refund_queue,
    reject_refund,
    request_refund,
    settle,
    subscription_history,
)
from tradelens.modules.market_data.public import data_health, gap_history

router = APIRouter(prefix="/api/admin/v1", tags=["admin"])
ADMIN_COOKIE = "__Host-tl_admin"
ADMIN_CSRF_COOKIE = "__Host-tl_admin_csrf"
HOUR_SECONDS = 3600
MIN_SEARCH = 3
TOTP_REPLAY_SECONDS = 120
RedisClient = Any  # redis.Redis

Conn = Annotated[Connection, Depends(get_conn, scope="function")]
Redis = Annotated[Any, Depends(get_redis)]
Config = Annotated[AppConfig, Depends(get_config)]
Clock = Annotated[Callable[[], datetime], Depends(get_clock)]
Hook = Annotated[ApplyLimits | None, Depends(get_limits_hook)]
Gateway = Annotated[PaymentGateway, Depends(get_gateway)]
IdemKey = Annotated[str | None, Header(alias="Idempotency-Key")]
AnyStaff = Annotated[Staff, Depends(get_staff)]


def _settle(
    conn: Connection,
    changes: Changes,
    hook: ApplyLimits | None,
    now: datetime,
    tasks: BackgroundTasks,
    redis: RedisClient,
) -> None:
    users = settle(conn, changes, hook, now)
    if users:
        tasks.add_task(announce, redis, users)


def admin_only(staff: AnyStaff) -> Staff:
    """403 ``forbidden`` unless the staff user is an Admin (FR-ADM-02)."""
    if staff.role != "admin":
        raise ApiError(403, "forbidden", "Only an Admin can do this")
    return staff


AdminStaff = Annotated[Staff, Depends(admin_only)]


def _uuid(value: str, what: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise not_found(f"{what} not found") from None


# ---------------------------------------------------------------- sign-in
class LoginIn(BaseModel):
    """``POST /auth/login``: email, password and the 6-digit code."""

    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)
    totp_code: str = Field(min_length=6, max_length=8)


@router.post("/auth/login")
def post_login(body: LoginIn, request: Request, response: Response, conn: Conn, redis: Redis,
               cfg: Config, clock: Clock,
               access: Annotated[Callable[[Any], str | None], Depends(get_access_email)],
               ) -> dict[str, Any]:  # fmt: skip
    """Staff sign-in (behind Cloudflare Access in production); audited ``admin.login``."""
    if not origin_ok(request.headers.get("origin"), (origin_of(cfg.admin_url),)):
        raise ApiError(403, "origin_mismatch", "Request origin not allowed")
    access_email = access(request)
    ip = client_ip(request.headers.get("x-forwarded-for"),
                   request.client.host if request.client else None)  # fmt: skip
    email = body.email.strip()
    enforce(redis, f"admin-login:ip:{ip}", cfg.rate_login_ip)
    enforce(redis, f"admin-login:acct:{email.lower()}", cfg.rate_login_account)
    if access_email is not None and access_email.lower() != email.lower():
        raise not_authenticated()
    now = clock()

    def check(encrypted: str, code: str) -> bool:
        secret = decrypt_secret(cfg.totp_encryption_key, encrypted)
        if secret is None or not code_ok(secret, code, now):
            return False
        # A code works once: a seen or phished code cannot be replayed in its 90 s window.
        used = f"totp-used:{email.lower()}:{code.replace(' ', '')}"
        return bool(redis.set(used, "1", nx=True, ex=TOTP_REPLAY_SECONDS))

    result = staff_login(conn, cfg.session_secret, cfg.admin_session_hours, email,
                         body.password, body.totp_code, check, now,
                         request.headers.get("user-agent"))  # fmt: skip
    age = cfg.admin_session_hours * HOUR_SECONDS
    response.set_cookie(ADMIN_COOKIE, result.token, max_age=age, path="/", secure=True,
                        httponly=True, samesite="strict")  # fmt: skip
    csrf = csrf_token(cfg.csrf_secret, result.session_id)
    response.set_cookie(ADMIN_CSRF_COOKIE, csrf, max_age=age, path="/", secure=True,
                        httponly=False, samesite="strict")  # fmt: skip
    uid = str(result.user["id"])
    audit(
        conn,
        uid,
        "admin.login",
        "user",
        uid,
        at=now,
        details={"ip": ip, "user_agent": (request.headers.get("user-agent") or "")[:200]},
    )
    return {"user": {"id": uid, "email": str(result.user["email"]),
                     "role": result.user["role"]}}  # fmt: skip


@router.post("/auth/logout", status_code=204)
def post_logout(staff: AnyStaff, response: Response, conn: Conn, clock: Clock) -> None:
    """End the admin session."""
    logout(conn, staff.session_id, clock())
    audit(conn, staff.user_id, "admin.logout", "user", staff.user_id, at=clock())
    response.delete_cookie(ADMIN_COOKIE, path="/", secure=True, httponly=True)
    response.delete_cookie(ADMIN_CSRF_COOKIE, path="/", secure=True)


@router.get("/me")
def get_me(staff: AnyStaff) -> dict[str, Any]:
    """The signed-in staff user."""
    return {"user": {"id": staff.user_id, "email": staff.email, "role": staff.role}}


# ---------------------------------------------------------------- customers (FR-ADM-03, 04)
def _card(row: dict[str, Any]) -> dict[str, Any]:
    return {"id": str(row["id"]), "email": row["email"], "name": row["name"],
            "role": row["role"], "billing_country": row["billing_country"],
            "created_at": row["created_at"].strftime("%Y-%m-%dT%H:%M:%SZ"),
            "verified": row["email_verified_at"] is not None}  # fmt: skip


@router.get("/customers")
def get_customers(staff: AnyStaff, conn: Conn, clock: Clock,
                  email: Annotated[str, Query(min_length=MIN_SEARCH, max_length=254)],
                  ) -> dict[str, Any]:  # fmt: skip
    """Search by e-mail (3 characters or more), each with its current plan (Day 9)."""
    now = clock()
    items = []
    for r in search_users(conn, email.strip()):
        limits = entitlements(conn, str(r["id"]), now)
        items.append({**_card(r), "plan": {"code": limits.plan_code, "name": limits.plan_name}})
    return {"items": items}


ACTIVITY_ROWS = 20


@router.get("/customers/{customer_id}")
def get_customer(customer_id: str, staff: AnyStaff, conn: Conn, cfg: Config,
                 clock: Clock) -> dict[str, Any]:  # fmt: skip
    """Plan, trial, status, currency, payments, refund history and staff activity."""
    cid = _uuid(customer_id, "Customer")
    row = user_card(conn, cid)
    if row is None:
        raise not_found("Customer not found")
    now = clock()
    limits = entitlements(conn, cid, now)
    return {"customer": _card(row), "plan": {"code": limits.plan_code, "name": limits.plan_name},
            "subscriptions": subscription_history(conn, cid),
            "payments": list_payments(conn, billing_rules(cfg), cid, now),
            "refunds": my_refunds(conn, cid),
            # The audit log is Admin-only (FR-ADM-02): Support sees no activity here.
            "activity": audit_page(conn, target=cid, limit=ACTIVITY_ROWS)["items"]
            if staff.role == "admin" else None}  # fmt: skip


class PlanChangeIn(BaseModel):
    """``POST /customers/{id}/plan`` (FR-ADM-04)."""

    model_config = ConfigDict(extra="forbid")
    plan_code: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=3, max_length=500)
    period_end: datetime | None = None
    cancel_razorpay: bool = False


def _idem(redis: Any, staff: Staff, key: str | None, body: dict[str, Any],  # noqa: ANN401
          response: Response, scope: str) -> tuple[str, Any]:  # fmt: skip
    k = require_key(key)
    prior = replay(redis, f"staff:{staff.user_id}:{scope}", k, body)
    if prior is not None:
        response.status_code = prior.status
    return k, prior


@router.post("/customers/{customer_id}/plan")
def post_customer_plan(customer_id: str, body: PlanChangeIn, response: Response,
                       tasks: BackgroundTasks, staff: AdminStaff, conn: Conn, redis: Redis,
                       clock: Clock, gateway: Gateway, hook: Hook,
                       idempotency_key: IdemKey = None) -> Any:  # noqa: ANN401  # fmt: skip
    """Manual plan change with a required reason; audited ``plan.change``."""
    cid = _uuid(customer_id, "Customer")
    data = body.model_dump(mode="json")
    scope = f"plan:{cid}"  # the key is scoped to the target in the path (review M7)
    key, prior = _idem(redis, staff, idempotency_key, data, response, scope)
    if prior is not None:
        return prior.body
    now, changes = clock(), Changes()
    result = manual_plan_change(
        conn,
        gateway,
        changes,
        user_id=cid,
        plan_code=body.plan_code,
        period_end=body.period_end,
        cancel_razorpay=body.cancel_razorpay,
        now=now,
    )
    audit(conn, staff.user_id, "plan.change", "user", cid, customer_id=cid,
          reason=body.reason.strip(), at=now,
          details={"plan_code": body.plan_code, "ended": result["ended"],
                   "cancel_razorpay": body.cancel_razorpay,
                   "period_end": result["period_end"]})  # fmt: skip
    _settle(conn, changes, hook, now, tasks, redis)
    remember(redis, f"staff:{staff.user_id}:{scope}", key, data, 200, result)
    return result


@router.get("/plans")
def get_plans(staff: AnyStaff, conn: Conn) -> dict[str, Any]:
    """Plans, prices per currency and founder slots used (read-only)."""
    return {"items": admin_plans(conn)}


# ---------------------------------------------------------------- refunds (FR-ADM-05..08)
@router.get("/refunds")
def get_refunds(staff: AnyStaff, conn: Conn,
                status: Annotated[Literal["requested", "approved", "rejected", "completed",
                                          "failed"] | None, Query()] = None,
                ) -> dict[str, Any]:  # fmt: skip
    """The queue, oldest first, with ``within_policy``."""
    return {"items": refund_queue(conn, status)}


@router.get("/refunds/{request_id}")
def get_refund(request_id: str, staff: AnyStaff, conn: Conn) -> dict[str, Any]:
    """One refund request."""
    return refund_detail(conn, _uuid(request_id, "Refund request"))


class RecordIn(BaseModel):
    """``POST /refunds``: Support records a request for a customer (FR-ADM-06)."""

    model_config = ConfigDict(extra="forbid")
    payment_id: uuid.UUID
    reason: str = Field(min_length=10, max_length=1000)
    amount_minor: int | None = Field(default=None, ge=1)


@router.post("/refunds", status_code=201)
def post_refund(body: RecordIn, response: Response, staff: AnyStaff, conn: Conn, redis: Redis,
                cfg: Config, clock: Clock,
                idempotency_key: IdemKey = None) -> Any:  # noqa: ANN401  # fmt: skip
    """Record a refund request (partial amount allowed); audited ``refund.record``."""
    data = body.model_dump(mode="json")
    scope = "record"
    key, prior = _idem(redis, staff, idempotency_key, data, response, scope)
    if prior is not None:
        return prior.body
    now = clock()
    result = request_refund(
        conn,
        billing_rules(cfg),
        payment_id=str(body.payment_id),
        reason=body.reason.strip(),
        requested_by=staff.user_id,
        now=now,
        amount_minor=body.amount_minor,
    )
    audit(conn, staff.user_id, "refund.record", "refund_request", result["id"],
          customer_id=result["customer_id"], reason=body.reason.strip(), at=now,
          details={"amount_minor": result["amount_minor"],
                   "within_policy": result["within_policy"]})  # fmt: skip
    remember(redis, f"staff:{staff.user_id}:{scope}", key, data, 201, result)
    return result


class ApproveIn(BaseModel):
    """``POST /refunds/{id}/approve``: full or partial (FR-ADM-07)."""

    model_config = ConfigDict(extra="forbid")
    amount_minor: int = Field(ge=1)
    reason: str | None = Field(default=None, max_length=500)


class RejectIn(BaseModel):
    """``POST /refunds/{id}/reject``: a reason is required (FR-ADM-08)."""

    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=3, max_length=500)


@router.post("/refunds/{request_id}/approve")
def post_approve(request_id: str, body: ApproveIn, response: Response, tasks: BackgroundTasks,
                 staff: AdminStaff, conn: Conn, redis: Redis, clock: Clock, gateway: Gateway,
                 hook: Hook, idempotency_key: IdemKey = None) -> Any:  # noqa: ANN401  # fmt: skip
    """Approve: one Razorpay refund (test mode locally); audited ``refund.approve``."""
    rid = _uuid(request_id, "Refund request")
    data = body.model_dump(mode="json")
    scope = f"approve:{rid}"
    key, prior = _idem(redis, staff, idempotency_key, data, response, scope)
    if prior is not None:
        return prior.body
    now, changes = clock(), Changes()
    result = approve_refund(
        conn,
        gateway,
        changes,
        request_id=rid,
        actor_id=staff.user_id,
        amount_minor=body.amount_minor,
        reason=body.reason,
        now=now,
    )
    audit(conn, staff.user_id, "refund.approve", "refund_request", rid,
          customer_id=result["customer_id"], reason=body.reason, at=now,
          details={"amount_minor": body.amount_minor,
                   "access_outcome": result["access_outcome"],
                   "razorpay_refund_id": result["razorpay_refund_id"]})  # fmt: skip
    _settle(conn, changes, hook, now, tasks, redis)
    remember(redis, f"staff:{staff.user_id}:{scope}", key, data, 200, result)
    return result


@router.post("/refunds/{request_id}/reject")
def post_reject(request_id: str, body: RejectIn, response: Response, staff: AdminStaff,
                conn: Conn, redis: Redis, clock: Clock,
                idempotency_key: IdemKey = None) -> Any:  # noqa: ANN401  # fmt: skip
    """Reject with a reason; audited ``refund.reject``."""
    rid = _uuid(request_id, "Refund request")
    data = body.model_dump(mode="json")
    scope = f"reject:{rid}"
    key, prior = _idem(redis, staff, idempotency_key, data, response, scope)
    if prior is not None:
        return prior.body
    now = clock()
    result = reject_refund(
        conn, request_id=rid, actor_id=staff.user_id, reason=body.reason.strip(), now=now
    )
    audit(
        conn,
        staff.user_id,
        "refund.reject",
        "refund_request",
        rid,
        customer_id=result["customer_id"],
        reason=body.reason.strip(),
        at=now,
    )
    remember(redis, f"staff:{staff.user_id}:{scope}", key, data, 200, result)
    return result


# ---------------------------------------------------------------- audit log (FR-ADM-09)
@router.get("/audit-log")
def get_audit_log(staff: AdminStaff, conn: Conn,
                  actor: Annotated[str | None, Query(max_length=254)] = None,
                  action: Annotated[str | None, Query(max_length=64)] = None,
                  target: Annotated[str | None, Query(max_length=64)] = None,
                  since: datetime | None = None, until: datetime | None = None,
                  cursor: Annotated[str | None, Query(max_length=20)] = None,
                  limit: Annotated[int, Query(ge=1, le=200)] = 50) -> dict[str, Any]:  # fmt: skip
    """Filter by actor e-mail, action, target or customer ID and dates; read-only."""
    before = None
    if cursor is not None:
        if not cursor.isdigit():
            raise validation_error("cursor", "invalid")
        before = int(cursor)
    return audit_page(
        conn,
        actor=actor,
        action=action,
        target=target,
        since=since,
        until=until,
        cursor=before,
        limit=limit,
    )


# ---------------------------------------------------------------- official rules (FR-ADM-10)
@router.get("/rule-versions")
def get_rule_versions(staff: AdminStaff, conn: Conn) -> dict[str, Any]:
    """Every rule version, newest first, with its latest activation request."""
    return {"items": list_rule_versions(conn)}


@router.get("/rule-versions/{version}")
def get_rule_version(version: Annotated[str, Path(max_length=16)], staff: AdminStaff,
                     conn: Conn) -> dict[str, Any]:  # fmt: skip
    """Settings, weights, the four presets and activation history of one version."""
    return rule_version_detail(conn, version)


SettingValue = str | int | None


class RuleVersionIn(BaseModel):
    """``POST /rule-versions``: a new version made from the active one with changes."""

    model_config = ConfigDict(extra="forbid")
    version: str = Field(min_length=2, max_length=16)
    note: str = Field(min_length=1, max_length=500)
    user: dict[str, SettingValue] | None = Field(default=None, max_length=20)
    weights: dict[str, Any] | None = Field(default=None, max_length=20)
    presets: dict[str, dict[str, SettingValue]] | None = Field(default=None, max_length=4)


@router.post("/rule-versions", status_code=201)
def post_rule_version(body: RuleVersionIn, staff: AdminStaff, conn: Conn,
                      clock: Clock) -> dict[str, Any]:  # fmt: skip
    """Create (not activate) a version; checked like ``config/rules``; audited ``rules.create``."""
    made = create_rule_version(conn, staff.user_id, version=body.version, note=body.note.strip(),
                               user=body.user, weights=body.weights,
                               presets=body.presets)  # fmt: skip
    audit(conn, staff.user_id, "rules.create", "rule_version", body.version,
          reason=body.note.strip(), at=clock(),
          details={"settings_hash": made["settings_hash"], "user": body.user or {},
                   "weights": body.weights or {}, "presets": body.presets or {}})  # fmt: skip
    return made


class ActivateIn(BaseModel):
    """``POST /rule-versions/{v}/activate``: a reason is required."""

    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=3, max_length=500)


@router.post("/rule-versions/{version}/activate", status_code=202)
def post_activate(version: Annotated[str, Path(max_length=16)], body: ActivateIn,
                  staff: AdminStaff, conn: Conn, clock: Clock) -> dict[str, Any]:  # fmt: skip
    """Ask the worker to warm the new hash, then switch at the next close (``rules.activate``)."""
    now = clock()
    result = request_activation(conn, version, staff.user_id, body.reason.strip(), now)
    audit(conn, staff.user_id, "rules.activate", "rule_version", version,
          reason=body.reason.strip(), at=now, details={"activation_id": result["id"]})  # fmt: skip
    return result


# ---------------------------------------------------------------- data health (FR-ADM-11)
@router.get("/data-health")
def get_data_health(staff: AnyStaff, conn: Conn, clock: Clock) -> dict[str, Any]:
    """The 11 x 5 series grid: status, last candle, delay and open gaps."""
    return data_health(conn, clock())


@router.get("/data-health/{instrument}/{timeframe}")
def get_data_health_series(instrument: Annotated[str, Path(max_length=16)],
                           timeframe: Annotated[str, Path(max_length=4)], staff: AnyStaff,
                           conn: Conn) -> dict[str, Any]:  # fmt: skip
    """One series with its gap history, newest first."""
    return gap_history(conn, instrument, timeframe)
