"""Billing jobs the worker runs (DD 4.5, 4.6; task 3.4).

* every minute: release founder reservations past ``reserved_until`` (the slot goes back)
  and cancel their unpaid Razorpay subscription;
* every 5 minutes: trial end, grace end, period end and pending plan changes, stale unpaid
  checkouts, and the ``trial_ending`` e-mail 3 days before a trial ends (once).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import Connection

from tradelens.modules.billing.common import BillingRules, Changes, log
from tradelens.modules.billing.ports import GatewayError, PaymentGateway
from tradelens.modules.billing.repository import subscriptions as subs
from tradelens.modules.notifications.public import queue_email

TRIAL_WARNING_DAYS = 3
STALE_CHECKOUT_HOURS = 24


def release_lapsed_reservations(conn: Connection, gateway: PaymentGateway, now: datetime) -> int:
    """Release reservations past their 30 minutes; returns how many were released.

    The ``created`` row stays: if the customer still pays (the cancel raced the payment),
    the webhook re-claims a free slot or cancels and refunds (review focus 4).
    """
    released = 0
    for claim in subs.lapsed_claims(conn, now):
        if not subs.release_claim(conn, str(claim["id"]), now):
            continue
        released += 1
        if claim["sub_status"] == "created" and claim["razorpay_subscription_id"]:
            try:
                gateway.cancel_subscription(
                    str(claim["razorpay_subscription_id"]), at_cycle_end=False
                )
            except GatewayError as exc:
                log.warning("could not cancel lapsed founder checkout: %s", exc)
    return released


def _ended_mail(conn: Connection, rules: BillingRules, row: dict[str, object]) -> None:
    contact = subs.user_contact(conn, str(row["user_id"]))
    if contact is None:
        return
    queue_email(
        conn,
        "subscription_ended",
        contact["email"],
        {"plan": subs.plan_name(conn, str(row["plan_code"])), "link": f"{rules.app_url}/upgrade"},
        user_id=str(row["user_id"]),
        dedupe_key=f"subscription_ended:{row['id']}",
    )


def _cancel_quietly(gateway: PaymentGateway | None, rzp_id: object) -> None:
    """Best effort: stop Razorpay charging a subscription that has ended here (review H2)."""
    if gateway is None or not rzp_id:
        return
    try:
        gateway.cancel_subscription(str(rzp_id), at_cycle_end=False)
    except GatewayError as exc:
        log.warning("could not cancel an ended subscription at Razorpay: %s", exc)


def expire_due(
    conn: Connection,
    rules: BillingRules,
    changes: Changes,
    now: datetime,
    gateway: PaymentGateway | None = None,
) -> dict[str, int]:
    """Move every subscription whose date has passed; returns counts per kind.

    With ``gateway``, subscriptions that end here (grace over, stale checkouts) are also
    cancelled at Razorpay, so a late retry cannot charge a customer who has no access.
    """
    counts = {"trial": 0, "grace": 0, "cancelled": 0, "ended": 0, "pending": 0, "stale": 0}
    for kind in ("trial", "grace", "cancelled", "ended"):
        for row in subs.due(conn, kind, now):
            subs.update_subscription(conn, str(row["id"]), now, status="expired", ended_at=now)
            changes.add(row["user_id"])
            counts[kind] += 1
            if kind == "grace":
                _cancel_quietly(gateway, row.get("razorpay_subscription_id"))
            if kind != "trial":
                _ended_mail(conn, rules, row)
    for row in subs.due(conn, "pending", now):
        subs.update_subscription(
            conn,
            str(row["id"]),
            now,
            plan_code=row["pending_plan_code"],
            pending_plan_code=None,
            pending_effective_at=None,
        )
        changes.add(row["user_id"])
        counts["pending"] += 1
    for row in subs.stale_checkouts(conn, now - timedelta(hours=STALE_CHECKOUT_HOURS)):
        subs.update_subscription(conn, str(row["id"]), now, status="expired", ended_at=now)
        _cancel_quietly(gateway, row["razorpay_subscription_id"])
        counts["stale"] += 1
    return counts


def trial_ending_mails(conn: Connection, rules: BillingRules, now: datetime) -> int:
    """``trial_ending`` once per trial, 3 days before it ends (dedupe key per subscription)."""
    sent = 0
    for row in subs.trials_ending(conn, now, now + timedelta(days=TRIAL_WARNING_DAYS)):
        queue_email(
            conn,
            "trial_ending",
            row["email"],
            {
                "trial_ends": row["trial_ends_at"].strftime("%d %b %Y"),
                "link": f"{rules.app_url}/upgrade",
            },
            user_id=str(row["user_id"]),
            dedupe_key=f"trial_ending:{row['id']}",
        )
        sent += 1
    return sent
