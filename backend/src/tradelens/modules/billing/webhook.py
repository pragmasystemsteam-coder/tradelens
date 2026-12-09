"""Razorpay webhook handling (DD 4.5; FR-SUB-03, FR-SUB-04, FR-ADM-08; task 3.4).

The signature is checked on the raw body before anything is stored. Each event is stored
once in ``billing_events`` and processed under ``SELECT ... FOR UPDATE``, so a duplicate or
concurrent delivery changes nothing. Processing runs in a savepoint: when it fails, the
error is kept on the event row and the API answers 500 so Razorpay retries.

States only move forward: created -> active <-> grace -> cancelled -> expired, and
``refunded`` / ``expired`` are never left. Payments are keyed by their Razorpay ID, so
``subscription.charged`` before ``subscription.activated`` ends in the same state.
"""

from __future__ import annotations

import hashlib
import hmac
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection

from tradelens.modules.billing.common import (
    TERMINAL,
    BillingRules,
    Changes,
    entity,
    from_epoch,
    log,
    money,
)
from tradelens.modules.billing.ports import GatewayError, PaymentGateway
from tradelens.modules.billing.repository import payments as pay
from tradelens.modules.billing.repository import subscriptions as subs
from tradelens.modules.notifications.public import queue_email

Row = dict[str, Any]
E = Mapping[str, Any]


def webhook_signature_ok(secret: str, body: bytes, signature: str | None) -> bool:
    """``X-Razorpay-Signature`` = hex HMAC-SHA256 of the raw body (constant-time compare)."""
    if not secret or not signature or not signature.isascii():
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


def event_id_for(body: bytes) -> str:
    """The event's identity: SHA-256 of the signed body.

    ``X-Razorpay-Event-Id`` is not covered by the signature, so a captured body replayed with
    a new header would otherwise count as a new event. Razorpay retries send the same body,
    and two different events never share one (IDs and ``created_at`` differ).
    """
    return "sha256:" + hashlib.sha256(body).hexdigest()


@dataclass(frozen=True, slots=True)
class EventContext:
    """What processing an event needs besides the connection."""

    gateway: PaymentGateway
    rules: BillingRules
    now: datetime


def receive(
    conn: Connection, ctx: EventContext, changes: Changes, event_id: str, payload: Mapping[str, Any]
) -> bool:
    """Store and process one verified event; False when processing failed (answer 500).

    Returns:
        True when the event is processed now or was processed before.
    """
    kind = str(payload.get("event", "unknown"))[:80]
    pay.insert_event(conn, event_id, kind, payload, ctx.now)
    row = pay.lock_event(conn, event_id)
    if row is None or row["processed_at"] is not None:
        return True
    local = Changes()
    try:
        with conn.begin_nested():
            dispatch(conn, ctx, local, kind, payload)
    except Exception as exc:  # noqa: BLE001 - stored on the event; Razorpay retries
        log.exception("webhook %s (%s) failed", event_id, kind)
        pay.event_error(conn, event_id, f"{type(exc).__name__}: {exc}")
        return False
    pay.event_done(conn, event_id, ctx.now)
    changes.merge(local)
    return True


def dispatch(
    conn: Connection, ctx: EventContext, changes: Changes, kind: str, payload: Mapping[str, Any]
) -> None:
    """Apply one event type; unknown types are only stored (DD 4.5 "anything else")."""
    if kind.startswith("refund."):
        _refund_event(conn, ctx, changes, kind, entity(payload, "refund"))
        return
    sub_entity = entity(payload, "subscription")
    payment = entity(payload, "payment")
    sub_id = sub_entity.get("id") or payment.get("subscription_id")
    if not sub_id:
        return
    sub = subs.lock_by_razorpay_id(conn, str(sub_id))
    if sub is None:
        log.info("webhook %s for an unknown subscription", kind)
        return
    handler = HANDLERS.get(kind)
    if handler is not None:
        handler(conn, ctx, changes, sub, sub_entity, payment)


# ---------------------------------------------------------------- subscription events
def _refresh_plan(conn: Connection, sub: Row, sub_entity: E, fields: dict[str, Any]) -> None:
    """Plan, currency and period from the entity; clears a pending change once applied."""
    found = subs.plan_for_razorpay(conn, str(sub_entity.get("plan_id", "")))
    if found is not None:
        fields["plan_code"] = found["plan_code"]
        fields["currency"] = found["currency"]
        if sub["pending_plan_code"] == found["plan_code"]:
            fields["pending_plan_code"] = None
            fields["pending_effective_at"] = None
    end = from_epoch(sub_entity.get("current_end"))
    if end is not None:
        fields["current_period_end"] = end


def _founder_ok(conn: Connection, ctx: EventContext, sub: Row, plan_code: str) -> bool:
    """Confirm the founder claim; a lapsed one must re-claim a free slot (review focus 4)."""
    price = subs.fetch_price(conn, plan_code, str(sub["currency"]))
    if price is None or not price["is_founder"]:
        return True
    claim = subs.claim_for_subscription(conn, str(sub["id"]))
    if claim is not None and claim["status"] == "confirmed":
        return True
    if claim is not None and claim["status"] == "reserved":
        subs.confirm_claim(conn, str(claim["id"]), ctx.now)
        return True
    if subs.user_claim(conn, plan_code, str(sub["user_id"])) is None:
        with conn.begin_nested():
            if subs.claim_slot(conn, plan_code):
                subs.insert_confirmed_claim(
                    conn, plan_code, str(sub["user_id"]), str(sub["id"]), ctx.now
                )
                return True
    return False


def _refund_orphan(
    conn: Connection,
    ctx: EventContext,
    changes: Changes,
    sub: Row,
    payment: Mapping[str, Any],
    reason: str,
    message: str,
) -> None:
    """Refund a payment that buys nothing, end the row and tell the admins.

    Founder sold out, another live plan or an ended checkout: cancel at Razorpay, refund the
    capture once (looked up by ``reason`` first).

    Never raises for Razorpay's sake on the cancel, so the event is not retried forever.
    """
    if (
        sub["status"] in ("created", "active", "grace", "expired")
        and sub["razorpay_subscription_id"]
    ):
        try:
            ctx.gateway.cancel_subscription(
                str(sub["razorpay_subscription_id"]), at_cycle_end=False
            )
        except GatewayError as exc:
            log.warning("cancel of an orphan subscription failed: %s", exc)
    refunded = False
    pid = payment.get("id")
    amount = int(payment.get("amount") or 0)
    if pid and amount > 0 and payment.get("status") == "captured":
        done = [
            r
            for r in ctx.gateway.list_refunds(str(pid))
            if (r.get("notes") or {}).get("reason") == reason and r.get("status") != "failed"
        ]
        if not done:
            ctx.gateway.create_refund(
                str(pid), amount, {"reason": reason, "subscription_id": str(sub["id"])}
            )
        refunded = True
    subs.update_subscription(
        conn,
        str(sub["id"]),
        ctx.now,
        status="refunded" if refunded else "expired",
        current_period_end=ctx.now,
        ended_at=ctx.now,
    )
    pay.record_app_error(
        conn, "critical", message, {"subscription_id": str(sub["id"]), "refunded": refunded}
    )
    changes.add(sub["user_id"])


def _other_live_plan(conn: Connection, sub: Row) -> bool:
    """Whether the user already has another active or grace subscription (review H3)."""
    current = subs.fetch_current(conn, str(sub["user_id"]))
    return (
        current is not None
        and str(current["id"]) != str(sub["id"])
        and current["status"] in ("active", "grace")
    )


def _activate(
    conn: Connection, ctx: EventContext, changes: Changes, sub: Row, sub_entity: E, payment: E
) -> bool:
    """``created`` -> ``active`` (also when ``charged`` arrives first). False: stopped."""
    fields: dict[str, Any] = {}
    _refresh_plan(conn, sub, sub_entity, fields)
    plan_code = str(fields.get("plan_code", sub["plan_code"]))
    if _other_live_plan(conn, sub):
        _refund_orphan(
            conn,
            ctx,
            changes,
            sub,
            payment,
            "already_subscribed",
            "Payment while another plan was live: subscription cancelled and refunded",
        )
        return False
    if not _founder_ok(conn, ctx, {**sub, **fields}, plan_code):
        _refund_orphan(
            conn,
            ctx,
            changes,
            sub,
            payment,
            "founder_sold_out",
            "Founder payment after sell-out: subscription cancelled and refunded",
        )
        return False
    subs.expire_trials(conn, str(sub["user_id"]), ctx.now)  # one live row per user
    fields.update(status="active", grace_until=None)
    price = subs.fetch_price(conn, plan_code, str(fields.get("currency", sub["currency"])))
    renew_code = price["renews_into"] if price else None
    if renew_code:  # founder price: first year only, then the plan it renews into (DD 4.6)
        renew = subs.fetch_price(conn, str(renew_code), str(price["currency"]))  # type: ignore[index]
        if renew is not None and renew["razorpay_plan_id"]:
            try:  # a refused schedule must not block the paid activation (review M4)
                ctx.gateway.update_subscription(
                    str(sub["razorpay_subscription_id"]),
                    str(renew["razorpay_plan_id"]),
                    at_cycle_end=True,
                )
                fields["pending_plan_code"] = renew_code
                fields["pending_effective_at"] = fields.get("current_period_end") or ctx.now
            except GatewayError as exc:
                pay.record_app_error(
                    conn,
                    "error",
                    "Founder renewal schedule failed: set it in Razorpay by hand",
                    {"subscription_id": str(sub["id"]), "error": str(exc)[:200]},
                )
        else:
            log.warning("founder renewal plan %s has no Razorpay plan ID", renew_code)
    subs.update_subscription(conn, str(sub["id"]), ctx.now, **fields)
    changes.add(sub["user_id"])
    return True


def on_activated(
    conn: Connection, ctx: EventContext, changes: Changes, sub: Row, sub_entity: E, payment: E
) -> None:
    """``subscription.activated``."""
    if sub["status"] == "created":
        _activate(conn, ctx, changes, sub, sub_entity, payment)
    elif sub["status"] in ("active", "grace"):
        fields: dict[str, Any] = {}
        _refresh_plan(conn, sub, sub_entity, fields)
        subs.update_subscription(conn, str(sub["id"]), ctx.now, **fields)


def on_charged(
    conn: Connection, ctx: EventContext, changes: Changes, sub: Row, sub_entity: E, payment: E
) -> None:
    """``subscription.charged``: record the capture; active again, period moves, grace ends."""
    if sub["status"] == "expired":
        # Nothing to buy any more (founder sold out, checkout ended, plan replaced, grace over):
        # the customer must not pay for no access (review H2).
        _record_payment(conn, sub, sub_entity, payment, "captured")
        _refund_orphan(
            conn,
            ctx,
            changes,
            sub,
            payment,
            "ended_subscription",
            "Charge on an ended subscription: cancelled and refunded",
        )
        return
    if sub["status"] == "created" and not _activate(conn, ctx, changes, sub, sub_entity, payment):
        _record_payment(conn, sub, sub_entity, payment, "captured")
        return
    _record_payment(conn, sub, sub_entity, payment, "captured")
    if sub["status"] in ("created", "active", "grace"):
        fields: dict[str, Any] = {"status": "active", "grace_until": None}
        _refresh_plan(conn, sub, sub_entity, fields)
        subs.update_subscription(conn, str(sub["id"]), ctx.now, **fields)
        changes.add(sub["user_id"])


def _record_payment(
    conn: Connection, sub: Row, sub_entity: E, payment: Mapping[str, Any], status: str
) -> None:
    if not payment.get("id"):
        return
    paid_count = sub_entity.get("paid_count")
    found = subs.plan_for_razorpay(conn, str(sub_entity.get("plan_id", "")))
    pay.upsert_payment(
        conn,
        {
            "user_id": sub["user_id"],
            "sub_id": sub["id"],
            "plan_code": found["plan_code"] if found else sub["plan_code"],
            "amount": int(payment.get("amount") or 0),
            "currency": str(payment.get("currency") or sub["currency"] or "INR")[:3],
            "rzp_id": str(payment["id"]),
            "status": status,
            "first": status == "captured" and paid_count == 1,
            "paid_at": from_epoch(payment.get("created_at"))
            or from_epoch(sub_entity.get("current_start")),
        },
    )


def on_updated(
    conn: Connection, ctx: EventContext, changes: Changes, sub: Row, sub_entity: E, payment: E
) -> None:
    """``subscription.updated``: refresh plan, currency and period."""
    if sub["status"] in TERMINAL or sub["status"] == "created":
        return
    fields: dict[str, Any] = {}
    _refresh_plan(conn, sub, sub_entity, fields)
    if fields:
        subs.update_subscription(conn, str(sub["id"]), ctx.now, **fields)
        changes.add(sub["user_id"])


def on_payment_failed(
    conn: Connection, ctx: EventContext, changes: Changes, sub: Row, sub_entity: E, payment: E
) -> None:
    """``payment.failed`` / ``subscription.pending``: 3 days of grace from ``active``."""
    _record_payment(conn, sub, sub_entity, payment, "failed")
    if sub["status"] != "active":
        return
    until = ctx.now + timedelta(days=ctx.rules.grace_days)
    subs.update_subscription(conn, str(sub["id"]), ctx.now, status="grace", grace_until=until)
    changes.add(sub["user_id"])
    contact = subs.user_contact(conn, str(sub["user_id"]))
    if contact is not None:
        queue_email(
            conn,
            "payment_failed",
            contact["email"],
            {
                "grace_until": until.strftime("%d %b %Y"),
                "link": f"{ctx.rules.app_url}/account/subscription",
            },
            user_id=str(sub["user_id"]),
            dedupe_key=f"payment_failed:{sub['id']}:{sub['current_period_end']}",
        )


def on_halted(
    conn: Connection, ctx: EventContext, changes: Changes, sub: Row, sub_entity: E, payment: E
) -> None:
    """``subscription.halted``: expired once grace has passed (the expiry job also does it)."""
    if sub["status"] == "active":
        on_payment_failed(conn, ctx, changes, sub, sub_entity, payment)
        return
    grace = sub["grace_until"]
    if sub["status"] == "grace" and grace is not None and ctx.now >= grace:
        subs.update_subscription(conn, str(sub["id"]), ctx.now, status="expired", ended_at=ctx.now)
        changes.add(sub["user_id"])


def on_cancelled(
    conn: Connection, ctx: EventContext, changes: Changes, sub: Row, sub_entity: E, payment: E
) -> None:
    """``subscription.cancelled`` / ``completed``: access until the period end, never longer."""
    if sub["status"] in TERMINAL or sub["status"] == "cancelled":
        return
    if sub["status"] == "created":
        subs.update_subscription(conn, str(sub["id"]), ctx.now, status="expired", ended_at=ctx.now)
        return
    ends = [e for e in (from_epoch(sub_entity.get("current_end")), sub["current_period_end"]) if e]
    period_end = min(ends) if ends else ctx.now
    subs.update_subscription(
        conn,
        str(sub["id"]),
        ctx.now,
        status="cancelled",
        cancel_at_period_end=True,
        current_period_end=period_end,
        pending_plan_code=None,
        pending_effective_at=None,
    )
    changes.add(sub["user_id"])


HANDLERS = {
    "subscription.activated": on_activated,
    "subscription.charged": on_charged,
    "subscription.updated": on_updated,
    "subscription.pending": on_payment_failed,
    "payment.failed": on_payment_failed,
    "subscription.halted": on_halted,
    "subscription.cancelled": on_cancelled,
    "subscription.completed": on_cancelled,
}


# ---------------------------------------------------------------- refund events
def _uuid(value: object) -> str | None:
    """A UUID string from a note, or None (a malformed value never reaches SQL)."""
    try:
        return str(uuid.UUID(str(value))) if value else None
    except ValueError:
        return None


def _cancel_at_razorpay(
    gateway: PaymentGateway, sub: Row, *, at_cycle_end: bool, strict: bool
) -> None:
    """Cancel a live Razorpay subscription; outside ``strict`` a refusal is only logged.

    Webhook processing is not strict: the refund already happened at Razorpay, and a failing
    cancel there must not make Razorpay retry the event forever.
    """
    if not sub["razorpay_subscription_id"] or sub["status"] not in ("active", "grace"):
        return
    try:
        gateway.cancel_subscription(str(sub["razorpay_subscription_id"]), at_cycle_end=at_cycle_end)
    except GatewayError as exc:
        if strict:
            raise
        log.warning("could not cancel subscription %s at Razorpay: %s", sub["id"], exc)


def end_access_now(
    conn: Connection,
    gateway: PaymentGateway,
    changes: Changes,
    sub_id: object,
    now: datetime,
    *,
    strict: bool = False,
) -> None:
    """Full refund: cancel at Razorpay now and put the user on Free at once (CD-55)."""
    if sub_id is None:
        return
    sub = subs.lock_by_id(conn, str(sub_id))
    if sub is None or sub["status"] == "refunded":
        return
    _cancel_at_razorpay(gateway, sub, at_cycle_end=False, strict=strict)
    subs.update_subscription(conn, str(sub["id"]), now, status="refunded",
                             current_period_end=now, grace_until=None, ended_at=now,
                             cancel_at_period_end=True, pending_plan_code=None,
                             pending_effective_at=None)  # fmt: skip
    changes.add(sub["user_id"])


def end_access_at_period_end(
    conn: Connection,
    gateway: PaymentGateway,
    sub_id: object,
    now: datetime,
    *,
    strict: bool = False,
) -> None:
    """Partial refund: access stays until the period end, then Free (CD-55)."""
    if sub_id is None:
        return
    sub = subs.lock_by_id(conn, str(sub_id))
    if sub is None or sub["status"] not in ("active", "grace") or sub["cancel_at_period_end"]:
        return
    _cancel_at_razorpay(gateway, sub, at_cycle_end=True, strict=strict)
    subs.update_subscription(conn, str(sub["id"]), now, cancel_at_period_end=True,
                             pending_plan_code=None, pending_effective_at=None)  # fmt: skip


def _refund_event(
    conn: Connection, ctx: EventContext, changes: Changes, kind: str, refund: Mapping[str, Any]
) -> None:
    if not refund.get("id"):
        return
    request_id = _uuid((refund.get("notes") or {}).get("refund_request_id"))
    request = None if request_id is None else pay.lock_refund(conn, request_id)
    if request is None:
        request = pay.lock_refund_by_razorpay(conn, str(refund["id"]))
    if kind == "refund.failed":
        if request is not None and request["status"] == "approved":
            pay.update_refund(conn, str(request["id"]), status="failed")
        return
    if kind != "refund.processed":
        return
    if request is not None and request["status"] == "completed":
        return
    payment = pay.lock_payment_by_razorpay(conn, str(refund.get("payment_id", "")))
    if payment is None:  # the charge is not recorded yet: fail so Razorpay retries (review M8)
        raise LookupError("refund for a payment that is not recorded yet")
    totals = pay.add_refunded(conn, str(payment["id"]), int(refund.get("amount") or 0))
    if totals["status"] == "refunded":
        end_access_now(conn, ctx.gateway, changes, payment["subscription_id"], ctx.now)
    else:
        end_access_at_period_end(conn, ctx.gateway, payment["subscription_id"], ctx.now)
    if request is None:
        return
    pay.update_refund(
        conn,
        str(request["id"]),
        status="completed",
        completed_at=ctx.now,
        razorpay_refund_id=str(refund["id"]),
    )
    contact = subs.user_contact(conn, str(request["user_id"]))
    if contact is not None:
        queue_email(
            conn,
            "refund_completed",
            contact["email"],
            {
                "amount": money(int(refund.get("amount") or 0), str(payment["currency"])),
                "reference": str(refund["id"]),
            },
            user_id=str(request["user_id"]),
            dedupe_key=f"refund_completed:{request['id']}",
        )


__all__ = [
    "EventContext",
    "GatewayError",
    "end_access_at_period_end",
    "end_access_now",
    "event_id_for",
    "receive",
    "webhook_signature_ok",
]
