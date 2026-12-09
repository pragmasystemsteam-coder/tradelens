"""Payments history and refunds (DD 4.2, 4.6, 4.7; CD-53 to CD-58; FR-SUB-06, 07, FR-ADM-05-08).

A customer or Support records a request; ``within_policy`` is true only for the first
payment within ``REFUND_WINDOW_DAYS`` (7). Renewals and late requests are still recorded,
flagged. One open request per payment (unique index). An Admin approves (full or partial)
or rejects with a reason. Approval looks up Razorpay's refunds for the payment first, so a
retried approval never pays twice; ``refund.processed`` completes the request.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError

from tradelens.core.errors import ApiError, not_found, validation_error
from tradelens.modules.billing.common import BillingRules, Changes, iso, money, provider_error
from tradelens.modules.billing.ports import GatewayError, PaymentGateway
from tradelens.modules.billing.repository import payments as pay
from tradelens.modules.billing.repository import subscriptions as subs
from tradelens.modules.billing.webhook import end_access_at_period_end, end_access_now
from tradelens.modules.notifications.public import queue_email

REFUNDABLE = ("captured", "partially_refunded")


def within_policy(payment: Mapping[str, Any], rules: BillingRules, now: datetime) -> bool:
    """First payment and no more than the refund window ago (CD-53)."""
    window = timedelta(days=rules.refund_window_days)
    return bool(payment["is_first_payment"]) and now <= payment["paid_at"] + window


def _payment_json(
    row: Mapping[str, Any], rules: BillingRules, now: datetime, open_request: bool
) -> dict[str, Any]:
    remaining = int(row["amount_minor"]) - int(row["refunded_minor"])
    return {
        "id": str(row["id"]),
        "plan_code": row["plan_code"],
        "plan_name": row.get("plan_name"),
        "amount_minor": row["amount_minor"],
        "refunded_minor": row["refunded_minor"],
        "currency": row["currency"],
        "status": row["status"],
        "razorpay_payment_id": row["razorpay_payment_id"],
        "paid_at": iso(row["paid_at"]),
        "is_first_payment": row["is_first_payment"],
        "refund": {
            "within_policy": within_policy(row, rules, now),
            "can_request": row["status"] in REFUNDABLE and remaining > 0 and not open_request,
            "status": row.get("refund_status"),
        },
    }


def list_payments(
    conn: Connection, rules: BillingRules, user_id: str, now: datetime
) -> list[dict[str, Any]]:
    """``GET /billing/payments``: newest first (FR-SUB-06)."""
    return [
        _payment_json(r, rules, now, r["refund_status"] in ("requested", "approved"))
        for r in pay.list_payments(conn, user_id)
    ]


def payment_receipt(
    conn: Connection, rules: BillingRules, user_id: str, payment_id: str, now: datetime
) -> dict[str, Any]:
    """``GET /billing/payments/{id}``: receipt data with the Razorpay reference.

    Someone else's payment answers 404 (NFR-10).
    """
    row = pay.get_payment(conn, payment_id)
    if row is None or str(row["user_id"]) != user_id:
        raise not_found("Payment not found")
    contact = subs.user_contact(conn, user_id) or {}
    out = _payment_json(row, rules, now, pay.open_refund_for(conn, payment_id) is not None)
    out["billed_to"] = {"name": contact.get("name") or "", "email": contact.get("email")}
    out["refunds"] = [
        _request_json(r)
        for r in pay.user_refunds(conn, user_id)
        if str(r["payment_id"]) == payment_id
    ]
    return out


def _request_json(r: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(r["id"]),
        "payment_id": str(r["payment_id"]),
        "status": r["status"],
        "amount_minor": r["amount_minor"],
        "currency": r.get("currency"),
        "reason": r["reason"],
        "within_policy": r["within_policy"],
        "decision_reason": r["decision_reason"],
        "access_outcome": r["access_outcome"],
        "created_at": iso(r["created_at"]),
        "decided_at": iso(r["decided_at"]),
        "completed_at": iso(r["completed_at"]),
    }


def admin_request_json(r: Mapping[str, Any]) -> dict[str, Any]:
    """A refund request as the admin queue and detail show it."""
    return {
        **_request_json(r),
        "customer": {"id": str(r["user_id"]), "email": r["email"]},
        "payment": {
            "razorpay_payment_id": r["razorpay_payment_id"],
            "amount_minor": r["paid_minor"],
            "refunded_minor": r["refunded_minor"],
            "paid_at": iso(r["paid_at"]),
            "is_first_payment": r["is_first_payment"],
            "plan_name": r["plan_name"],
        },
        "requested_by": r["requested_by_email"],
        "decided_by": r["decided_by_email"],
        "razorpay_refund_id": r["razorpay_refund_id"],
    }


def my_refunds(conn: Connection, user_id: str) -> list[dict[str, Any]]:
    """``GET /billing/refund-requests``: my requests with decisions."""
    return [_request_json(r) for r in pay.user_refunds(conn, user_id)]


def not_eligible(message: str) -> ApiError:
    """422 ``refund_not_eligible``."""
    return ApiError(422, "refund_not_eligible", message)


def request_refund(
    conn: Connection,
    rules: BillingRules,
    *,
    payment_id: str,
    reason: str,
    requested_by: str,
    now: datetime,
    owner_id: str | None = None,
    amount_minor: int | None = None,
) -> dict[str, Any]:
    """Record a refund request (customer: ``owner_id`` = themselves; Support: None).

    Raises:
        ApiError: 404 when the payment is not the customer's; 422 ``refund_not_eligible``
            when it is not captured, fully refunded or already has an open request.
    """
    payment = pay.lock_payment(conn, payment_id)
    if payment is None or (owner_id is not None and str(payment["user_id"]) != owner_id):
        raise not_found("Payment not found")
    remaining = int(payment["amount_minor"]) - int(payment["refunded_minor"])
    if payment["status"] not in REFUNDABLE or remaining <= 0:
        raise not_eligible("This payment cannot be refunded")
    if pay.open_refund_for(conn, payment_id) is not None:
        raise not_eligible("A refund request for this payment is already open")
    amount = remaining if amount_minor is None else amount_minor
    if not 1 <= amount <= remaining:
        raise validation_error("amount_minor", f"must be between 1 and {remaining}")
    within = within_policy(payment, rules, now)
    try:
        with conn.begin_nested():
            request_id = pay.insert_refund(
                conn,
                {
                    "user_id": payment["user_id"],
                    "payment_id": payment_id,
                    "amount": amount,
                    "reason": reason,
                    "within": within,
                    "by": requested_by,
                    "now": now,
                },
            )
    except IntegrityError:
        raise not_eligible("A refund request for this payment is already open") from None
    contact = subs.user_contact(conn, str(payment["user_id"]))
    if contact is not None:
        queue_email(
            conn,
            "refund_requested",
            contact["email"],
            {"amount": money(amount, str(payment["currency"])), "reference": request_id[:8]},
            user_id=str(payment["user_id"]),
            dedupe_key=f"refund_requested:{request_id}",
        )
    return {
        "id": request_id,
        "status": "requested",
        "within_policy": within,
        "amount_minor": amount,
        "currency": payment["currency"],
        "customer_id": str(payment["user_id"]),
    }


def _decidable(conn: Connection, request_id: str) -> dict[str, Any]:
    request = pay.lock_refund(conn, request_id)
    if request is None:
        raise not_found("Refund request not found")
    if request["status"] not in ("requested", "failed"):  # a failed refund may be retried
        raise ApiError(409, "conflict", "This refund request was already decided")
    return request


def approve_refund(
    conn: Connection,
    gateway: PaymentGateway,
    changes: Changes,
    *,
    request_id: str,
    actor_id: str,
    amount_minor: int,
    reason: str | None,
    now: datetime,
) -> dict[str, Any]:
    """Admin approval (FR-ADM-07): one Razorpay refund.

    A full refund ends Pro now, a partial one at the period end (CD-55).

    Raises:
        ApiError: 404, 409 ``conflict`` (already decided), 400 bad amount, 502.
    """
    request = _decidable(conn, request_id)
    payment = pay.lock_payment(conn, str(request["payment_id"]))
    assert payment is not None  # noqa: S101 - FK
    remaining = int(payment["amount_minor"]) - int(payment["refunded_minor"])
    if not 1 <= amount_minor <= remaining:
        raise validation_error("amount_minor", f"must be between 1 and {remaining}")
    notes = {"refund_request_id": request_id}
    try:
        made = [
            r
            for r in gateway.list_refunds(str(payment["razorpay_payment_id"]))
            if (r.get("notes") or {}).get("refund_request_id") == request_id
            and r.get("status") != "failed"
        ]
        if made:  # a retry after a crash: record what was actually refunded (review M6)
            refund = made[0]
            amount_minor = int(refund.get("amount") or amount_minor)
        else:
            refund = gateway.create_refund(str(payment["razorpay_payment_id"]), amount_minor, notes)
        full = amount_minor >= remaining
        if full:
            end_access_now(conn, gateway, changes, payment["subscription_id"], now, strict=True)
        else:
            end_access_at_period_end(conn, gateway, payment["subscription_id"], now, strict=True)
    except GatewayError as exc:
        raise provider_error(exc) from None
    pay.update_refund(
        conn,
        request_id,
        status="approved",
        decided_by=actor_id,
        decision_reason=reason,
        decided_at=now,
        amount_minor=amount_minor,
        access_outcome="downgraded_now" if full else "kept_until_period_end",
        razorpay_refund_id=str(refund["id"]),
    )
    contact = subs.user_contact(conn, str(request["user_id"]))
    if contact is not None:
        queue_email(
            conn,
            "refund_approved",
            contact["email"],
            {"amount": money(amount_minor, str(payment["currency"])), "reference": request_id[:8]},
            user_id=str(request["user_id"]),
            dedupe_key=f"refund_approved:{request_id}",
        )
    return {
        "id": request_id,
        "status": "approved",
        "amount_minor": amount_minor,
        "access_outcome": "downgraded_now" if full else "kept_until_period_end",
        "razorpay_refund_id": str(refund["id"]),
        "customer_id": str(request["user_id"]),
    }


def reject_refund(
    conn: Connection, *, request_id: str, actor_id: str, reason: str, now: datetime
) -> dict[str, Any]:
    """Admin rejection with a reason (FR-ADM-08)."""
    request = _decidable(conn, request_id)
    pay.update_refund(
        conn,
        request_id,
        status="rejected",
        decided_by=actor_id,
        decision_reason=reason,
        decided_at=now,
    )
    payment = pay.get_payment(conn, str(request["payment_id"]))
    contact = subs.user_contact(conn, str(request["user_id"]))
    if contact is not None and payment is not None:
        queue_email(
            conn,
            "refund_rejected",
            contact["email"],
            {
                "amount": money(int(request["amount_minor"]), str(payment["currency"])),
                "reference": request_id[:8],
                "reason": reason,
            },
            user_id=str(request["user_id"]),
            dedupe_key=f"refund_rejected:{request_id}",
        )
    return {"id": request_id, "status": "rejected", "customer_id": str(request["user_id"])}


def refund_queue(conn: Connection, status: str | None) -> list[dict[str, Any]]:
    """Admin queue, oldest first (FR-ADM-05)."""
    return [admin_request_json(r) for r in pay.refund_queue(conn, status)]


def refund_detail(conn: Connection, request_id: str) -> dict[str, Any]:
    """One request for the admin detail page."""
    row = pay.refund_view(conn, request_id)
    if row is None:
        raise not_found("Refund request not found")
    return admin_request_json(row)
