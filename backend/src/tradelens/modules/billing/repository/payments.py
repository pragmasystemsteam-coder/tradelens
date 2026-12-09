"""SQL for payments, webhook events and refund requests (DD 2.3, 4.5, 4.6)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

Row = dict[str, Any]

PAYMENT_COLUMNS = (
    "p.id, p.user_id, p.subscription_id, p.plan_code, p.amount_minor, p.refunded_minor,"
    " p.currency, p.razorpay_payment_id, p.status, p.is_first_payment, p.paid_at"
)
# A payment row is keyed by its Razorpay ID, so events may arrive in any order (DD 4.5).
# A failed attempt never overwrites a capture, and refund state is never undone here.
UPSERT_PAYMENT = text(
    "INSERT INTO payments (user_id, subscription_id, plan_code, amount_minor, currency,"
    " razorpay_payment_id, status, is_first_payment, paid_at) VALUES (:user_id, :sub_id,"
    " :plan_code, :amount, :currency, :rzp_id, :status, :first, :paid_at)"
    " ON CONFLICT (razorpay_payment_id) DO UPDATE SET"
    " status = CASE WHEN payments.status IN ('refunded', 'partially_refunded')"
    "   THEN payments.status WHEN payments.status = 'captured' THEN 'captured'"
    "   ELSE EXCLUDED.status END,"
    " is_first_payment = payments.is_first_payment OR EXCLUDED.is_first_payment,"
    " subscription_id = COALESCE(payments.subscription_id, EXCLUDED.subscription_id)"
    " RETURNING id"
)
SELECT_PAYMENTS = text(
    f"SELECT {PAYMENT_COLUMNS}, pl.name AS plan_name,"  # noqa: S608
    " (SELECT r.status FROM refund_requests r WHERE r.payment_id = p.id"
    "  ORDER BY r.created_at DESC LIMIT 1) AS refund_status"
    " FROM payments p LEFT JOIN plans pl ON pl.code = p.plan_code"
    " WHERE p.user_id = :user_id ORDER BY p.paid_at DESC, p.id LIMIT :limit"
)
SELECT_PAYMENT = text(
    f"SELECT {PAYMENT_COLUMNS}, pl.name AS plan_name FROM payments p"  # noqa: S608
    " LEFT JOIN plans pl ON pl.code = p.plan_code WHERE p.id = :id"
)
LOCK_PAYMENT = text(f"SELECT {PAYMENT_COLUMNS} FROM payments p WHERE p.id = :id FOR UPDATE")  # noqa: S608
LOCK_PAYMENT_BY_RZP = text(
    f"SELECT {PAYMENT_COLUMNS} FROM payments p WHERE p.razorpay_payment_id = :id FOR UPDATE"  # noqa: S608
)
LATEST_CAPTURE = text(
    f"SELECT {PAYMENT_COLUMNS} FROM payments p WHERE p.subscription_id = :sub_id"  # noqa: S608
    " AND p.status = 'captured' ORDER BY p.paid_at DESC LIMIT 1"
)
ADD_REFUNDED = text(
    "UPDATE payments SET refunded_minor = LEAST(amount_minor, refunded_minor + :amount),"
    " status = CASE WHEN LEAST(amount_minor, refunded_minor + :amount) >= amount_minor"
    "   THEN 'refunded' ELSE 'partially_refunded' END WHERE id = :id"
    " RETURNING refunded_minor, amount_minor, status"
)
# ---------------------------------------------------------------- webhook events
INSERT_EVENT = text(
    "INSERT INTO billing_events (razorpay_event_id, type, payload, received_at)"
    " VALUES (:id, :type, CAST(:payload AS jsonb), :now) ON CONFLICT DO NOTHING"
)
LOCK_EVENT = text(
    "SELECT razorpay_event_id, processed_at FROM billing_events"
    " WHERE razorpay_event_id = :id FOR UPDATE"
)
EVENT_DONE = text(
    "UPDATE billing_events SET processed_at = :now, error = NULL WHERE razorpay_event_id = :id"
)
EVENT_ERROR = text("UPDATE billing_events SET error = :error WHERE razorpay_event_id = :id")
SELECT_FAILED_EVENTS = text(
    "SELECT razorpay_event_id, type, received_at, error FROM billing_events"
    " WHERE error IS NOT NULL AND processed_at IS NULL ORDER BY received_at DESC LIMIT :limit"
)
# ---------------------------------------------------------------- refund requests
REFUND_COLUMNS = (
    "r.id, r.user_id, r.payment_id, r.amount_minor, r.reason, r.status, r.within_policy,"
    " r.requested_by, r.decided_by, r.decision_reason, r.access_outcome, r.razorpay_refund_id,"
    " r.created_at, r.decided_at, r.completed_at"
)
INSERT_REFUND = text(
    "INSERT INTO refund_requests (user_id, payment_id, amount_minor, reason, within_policy,"
    " requested_by, created_at) VALUES (:user_id, :payment_id, :amount, :reason, :within,"
    " :by, :now) RETURNING id"
)
SELECT_OPEN_REFUND = text(
    "SELECT id FROM refund_requests WHERE payment_id = :payment_id"
    " AND status IN ('requested', 'approved') LIMIT 1"
)
LOCK_REFUND = text(f"SELECT {REFUND_COLUMNS} FROM refund_requests r WHERE r.id = :id FOR UPDATE")  # noqa: S608
LOCK_REFUND_BY_RZP = text(
    f"SELECT {REFUND_COLUMNS} FROM refund_requests r"  # noqa: S608
    " WHERE r.razorpay_refund_id = :id FOR UPDATE"
)
REFUND_VIEW = (
    f"SELECT {REFUND_COLUMNS}, p.razorpay_payment_id, p.currency, p.amount_minor AS paid_minor,"  # noqa: S608
    " p.refunded_minor, p.paid_at, p.is_first_payment, pl.name AS plan_name, u.email,"
    " rb.email AS requested_by_email, db.email AS decided_by_email"
    " FROM refund_requests r JOIN payments p ON p.id = r.payment_id"
    " LEFT JOIN plans pl ON pl.code = p.plan_code JOIN users u ON u.id = r.user_id"
    " LEFT JOIN users rb ON rb.id = r.requested_by LEFT JOIN users db ON db.id = r.decided_by"
)
SELECT_USER_REFUNDS = text(
    REFUND_VIEW + " WHERE r.user_id = :user_id ORDER BY r.created_at DESC LIMIT :limit"
)
SELECT_REFUND_VIEW = text(REFUND_VIEW + " WHERE r.id = :id")
SELECT_QUEUE = text(
    REFUND_VIEW + " WHERE (CAST(:status AS text) IS NULL OR r.status = :status)"
    " ORDER BY r.created_at, r.id LIMIT :limit"
)


def _one(conn: Connection, stmt: Any, params: Mapping[str, Any]) -> Row | None:  # noqa: ANN401
    row = conn.execute(stmt, dict(params)).mappings().first()
    return None if row is None else dict(row)


def _all(conn: Connection, stmt: Any, params: Mapping[str, Any]) -> list[Row]:  # noqa: ANN401
    return [dict(r) for r in conn.execute(stmt, dict(params)).mappings()]


def upsert_payment(conn: Connection, row: Mapping[str, Any]) -> str:
    """Insert or merge a payment by ``razorpay_payment_id``; returns our ID."""
    return str(conn.execute(UPSERT_PAYMENT, dict(row)).scalar())


def list_payments(conn: Connection, user_id: str, limit: int = 100) -> list[Row]:
    """A user's payments, newest first, with the latest refund request status."""
    return _all(conn, SELECT_PAYMENTS, {"user_id": user_id, "limit": limit})


def get_payment(conn: Connection, payment_id: str) -> Row | None:
    """One payment with its plan name (ownership is checked by the caller)."""
    return _one(conn, SELECT_PAYMENT, {"id": payment_id})


def lock_payment(conn: Connection, payment_id: str) -> Row | None:
    """One payment, locked."""
    return _one(conn, LOCK_PAYMENT, {"id": payment_id})


def lock_payment_by_razorpay(conn: Connection, razorpay_payment_id: str) -> Row | None:
    """A payment by its Razorpay ID, locked."""
    return _one(conn, LOCK_PAYMENT_BY_RZP, {"id": razorpay_payment_id})


def latest_capture(conn: Connection, sub_id: str) -> Row | None:
    """The newest captured payment of a subscription."""
    return _one(conn, LATEST_CAPTURE, {"sub_id": sub_id})


def add_refunded(conn: Connection, payment_id: str, amount_minor: int) -> Row:
    """Add a processed refund to the payment; returns the new totals and status."""
    row = conn.execute(ADD_REFUNDED, {"id": payment_id, "amount": amount_minor}).mappings().one()
    return dict(row)


def insert_event(
    conn: Connection, event_id: str, kind: str, payload: Mapping[str, Any], now: datetime
) -> None:
    """Store a webhook event once (a second delivery waits for the first, then does nothing)."""
    conn.execute(
        INSERT_EVENT, {"id": event_id, "type": kind, "payload": json.dumps(payload), "now": now}
    )


def lock_event(conn: Connection, event_id: str) -> Row | None:
    """The event row, locked for processing (two deliveries never both apply, DD 4.5)."""
    return _one(conn, LOCK_EVENT, {"id": event_id})


def event_done(conn: Connection, event_id: str, now: datetime) -> None:
    """Mark the event processed."""
    conn.execute(EVENT_DONE, {"id": event_id, "now": now})


def event_error(conn: Connection, event_id: str, error: str) -> None:
    """Store why processing failed (Razorpay retries; admins see it)."""
    conn.execute(EVENT_ERROR, {"id": event_id, "error": error[:500]})


def failed_events(conn: Connection, limit: int = 50) -> list[Row]:
    """Webhook events whose processing failed and has not succeeded since."""
    return _all(conn, SELECT_FAILED_EVENTS, {"limit": limit})


def record_app_error(
    conn: Connection, level: str, message: str, details: Mapping[str, Any]
) -> None:
    """An ``app_errors`` row for System status and the admin alert e-mail (DD 2.7)."""
    conn.execute(
        text(
            "INSERT INTO app_errors (service, level, message, details) VALUES"
            " ('api', :level, :message, CAST(:details AS jsonb))"
        ),
        {"level": level, "message": message, "details": json.dumps(dict(details))},
    )


def insert_refund(conn: Connection, row: Mapping[str, Any]) -> str:
    """A ``requested`` refund request (one open per payment, unique index)."""
    return str(conn.execute(INSERT_REFUND, dict(row)).scalar())


def open_refund_for(conn: Connection, payment_id: str) -> str | None:
    """ID of a requested or approved request on this payment."""
    found = conn.execute(SELECT_OPEN_REFUND, {"payment_id": payment_id}).scalar()
    return None if found is None else str(found)


def lock_refund(conn: Connection, request_id: str) -> Row | None:
    """A refund request, locked."""
    return _one(conn, LOCK_REFUND, {"id": request_id})


def lock_refund_by_razorpay(conn: Connection, refund_id: str) -> Row | None:
    """A refund request by its Razorpay refund ID, locked."""
    return _one(conn, LOCK_REFUND_BY_RZP, {"id": refund_id})


def update_refund(conn: Connection, request_id: str, **fields: Any) -> None:  # noqa: ANN401
    """Set refund request columns (whitelisted)."""
    allowed = {
        "status",
        "decided_by",
        "decision_reason",
        "access_outcome",
        "razorpay_refund_id",
        "decided_at",
        "completed_at",
        "amount_minor",
    }
    bad = sorted(set(fields) - allowed)
    if bad:
        raise ValueError(f"not updatable: {bad}")
    sets = ", ".join(f"{name} = :{name}" for name in fields)
    conn.execute(
        text(f"UPDATE refund_requests SET {sets} WHERE id = :id"),  # noqa: S608
        {**fields, "id": request_id},
    )


def user_refunds(conn: Connection, user_id: str, limit: int = 100) -> list[Row]:
    """A customer's refund requests, newest first."""
    return _all(conn, SELECT_USER_REFUNDS, {"user_id": user_id, "limit": limit})


def refund_view(conn: Connection, request_id: str) -> Row | None:
    """A refund request with payment, plan and people (admin detail)."""
    return _one(conn, SELECT_REFUND_VIEW, {"id": request_id})


def refund_queue(conn: Connection, status: str | None, limit: int = 200) -> list[Row]:
    """Refund requests, oldest first, optionally of one status (FR-ADM-05)."""
    return _all(conn, SELECT_QUEUE, {"status": status, "limit": limit})
