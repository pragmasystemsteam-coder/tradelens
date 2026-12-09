"""Plans, checkout, founder slots, plan changes and cancellation (DD 4.2 Billing, 4.6; task 3.3).

Prices come only from ``plan_prices``; the browser sends a plan code and a billing country,
never an amount (FR-SUB-02). Checkout creates a Razorpay subscription and a ``created`` row;
only the webhook makes it ``active`` (FR-SUB-03). A price without a Razorpay plan ID (USD
before International Payments is enabled) is listed with ``checkout_available: false`` and
refused at checkout with 409 ``checkout_unavailable``; nothing breaks on a missing ID.
Plan codes are never compared with literals: the founder plan is the one with a
``founder_slots`` row, monthly and annual come from the price interval.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection

from tradelens.core.errors import ApiError, not_found, validation_error
from tradelens.core.limits import with_defaults
from tradelens.modules.billing.common import (
    BillingRules,
    Changes,
    iso,
    log,
    provider_error,
)
from tradelens.modules.billing.ports import GatewayError, PaymentGateway
from tradelens.modules.billing.repository import subscriptions as subs
from tradelens.modules.billing.service import _grants

INTERVAL_RANK = {"month": 1, "year": 2}
# Razorpay needs a cycle count; these are its maxima-friendly "until cancelled" values.
TOTAL_COUNT = {"month": 120, "year": 10}
MAX_MANUAL_DAYS = timedelta(days=400)  # a manual grant cannot run for years
ASSET_WORDS = {"forex": "forex", "metal": "metals", "energy": "energy"}


def _offer(price: Mapping[str, Any]) -> dict[str, Any] | None:
    if not price["is_founder"]:
        return None
    return {
        "code": price["plan_code"],
        "cap": price["founder_cap"],
        "slots_left": max(0, int(price["founder_cap"]) - int(price["founder_used"])),
    }


def highlights(limits: Mapping[str, Any]) -> list[str]:
    """Plain-language lines for a plan card, built from its limit keys (no plan codes)."""
    lim = with_defaults(limits)
    classes = [ASSET_WORDS.get(c, c) for c in lim["asset_classes"]]
    words = classes[0] if len(classes) == 1 else ", ".join(classes[:-1]) + " and " + classes[-1]
    out = [f"Setups on {words}".replace("Setups on forex", "Forex setups", 1)]
    history = lim["chart_history_candles"]
    out.append(
        "Unlimited chart history" if history is None else f"{history:,} candles of chart history"
    )
    if lim["mtf_detail"] == "full":
        out.append("Higher-timeframe zones and confluence detail")
    out.append(f"{lim['max_watchlists']} watchlist" + ("s" if lim["max_watchlists"] != 1 else ""))
    out.append(f"{lim['max_alert_rules']} alert rules")
    if lim["custom_settings"]:
        out.append(f"Custom settings ({lim['max_profiles']} profiles)")
    return out


def list_plans(conn: Connection, currency: str) -> list[dict[str, Any]]:
    """``GET /plans``: free plans and every active public price in ``currency`` (DD 4.2).

    Razorpay plan IDs are never exposed; ``checkout_available`` says whether one exists
    (and, for the founder plan, whether a slot is left).
    """
    items = [
        {
            "code": p["code"],
            "name": p["name"],
            "interval": None,
            "amount_minor": 0,
            "currency": currency,
            "highlights": highlights(p["limits"]),
            "entitlements": with_defaults(p["limits"]),
            "offer": None,
            "renews_into": None,
            "checkout_available": False,
        }
        for p in subs.fetch_free_plans(conn)
    ]
    prices = subs.fetch_prices(conn, currency)
    by_code = {p["plan_code"]: p for p in prices}
    for p in prices:
        offer = _offer(p)
        renew = by_code.get(p["renews_into"]) if p["renews_into"] else None
        items.append(
            {
                "code": p["plan_code"],
                "name": p["name"],
                "interval": p["interval"],
                "amount_minor": p["amount_minor"],
                "currency": p["currency"],
                "highlights": highlights(p["limits"]),
                "entitlements": with_defaults(p["limits"]),
                "offer": offer,
                "renews_into": None
                if renew is None
                else {"code": renew["plan_code"], "amount_minor": renew["amount_minor"]},
                "checkout_available": bool(p["razorpay_plan_id"])
                and (offer is None or offer["slots_left"] > 0),
            }
        )
    return items


def claim_founder_slot(
    conn: Connection, plan_code: str, user_id: str, sub_id: str | None, now: datetime, minutes: int
) -> str | None:
    """Reserve one founder slot for ``minutes`` (DD 2.2, 4.6); None when sold out.

    ``UPDATE ... SET used = used + 1 WHERE used < cap`` is atomic, so 150 concurrent claims
    with a cap of 100 make exactly 100 reservations. The counter and the claim row are in one
    savepoint: if the claim insert fails, the counter goes back too.
    """
    with conn.begin_nested():
        if not subs.claim_slot(conn, plan_code):
            return None
        return subs.insert_claim(
            conn, plan_code, user_id, sub_id, now + timedelta(minutes=minutes), now
        )


def offer_full() -> ApiError:
    """409 ``offer_full``."""
    return ApiError(409, "offer_full", "The founder offer is sold out")


def _abandon(
    conn: Connection, gateway: PaymentGateway, row: Mapping[str, Any], now: datetime
) -> None:
    """End an earlier unpaid checkout so a new one can start (one ``created`` row per user)."""
    subs.update_subscription(conn, str(row["id"]), now, status="expired", ended_at=now)
    claim = subs.claim_for_subscription(conn, str(row["id"]))
    if claim is not None and claim["status"] == "reserved":
        subs.release_claim(conn, str(claim["id"]), now)
    if row["razorpay_subscription_id"]:
        try:
            gateway.cancel_subscription(str(row["razorpay_subscription_id"]), at_cycle_end=False)
        except GatewayError as exc:  # unpaid and replaced; it lapses on Razorpay's side
            log.info("could not cancel the abandoned checkout: %s", exc)


def _reusable(
    conn: Connection, row: Mapping[str, Any], plan_code: str, currency: str, now: datetime
) -> bool:
    if (row["plan_code"], row["currency"]) != (plan_code, currency):
        return False
    if not row["razorpay_subscription_id"]:
        return False
    claim = subs.claim_for_subscription(conn, str(row["id"]))
    if claim is None:
        return True
    return bool(claim["status"] == "reserved" and claim["reserved_until"] > now)


def checkout(
    conn: Connection,
    gateway: PaymentGateway,
    rules: BillingRules,
    user_id: str,
    plan_code: str,
    billing_country: str,
    now: datetime,
) -> dict[str, Any]:
    """``POST /billing/checkout``: a Razorpay subscription for the browser's Checkout popup.

    A second checkout for the same plan while the first is unpaid returns the same Razorpay
    subscription (double click, reload). The user row is locked, so two concurrent checkouts
    of one user run one after the other.

    Raises:
        ApiError: 400 unknown plan; 409 ``already_subscribed``, ``offer_full``,
            ``checkout_unavailable``; 502 ``provider_error``.
    """
    if not subs.lock_user(conn, user_id):
        raise not_found("Account not found")
    current = subs.fetch_current(conn, user_id)
    if _grants(current, now) == "paid":
        raise ApiError(
            409,
            "already_subscribed",
            "You already have a paid plan; change it from your subscription page",
        )
    currency = subs.currency_for(conn, billing_country)
    price = subs.fetch_price(conn, plan_code, currency)
    if price is None or not price["is_paid"]:
        raise validation_error("plan_code", "unknown_plan")
    if not price["razorpay_plan_id"]:
        raise ApiError(
            409,
            "checkout_unavailable",
            f"Online payment in {currency} is coming soon",
            {"currency": currency},
        )
    existing = subs.fetch_created(conn, user_id)
    if existing is not None:
        if _reusable(conn, existing, plan_code, currency, now):
            return _checkout_answer(conn, gateway, existing, price)
        _abandon(conn, gateway, existing, now)
    claim_id = None
    if price["is_founder"]:
        held = subs.user_claim(conn, plan_code, user_id)
        if held is not None:
            raise ApiError(409, "offer_used", "The founder offer can be used once per customer")
        claim_id = claim_founder_slot(
            conn, plan_code, user_id, None, now, rules.reservation_minutes
        )
        if claim_id is None:
            raise offer_full()
    sub_id = subs.insert_checkout(conn, user_id, plan_code, currency, now)
    if claim_id is not None:
        subs.attach_claim(conn, claim_id, sub_id)
    notes = {"user_id": user_id, "subscription_id": sub_id, "plan_code": plan_code}
    try:
        made = gateway.create_subscription(
            str(price["razorpay_plan_id"]), TOTAL_COUNT[price["interval"]], notes
        )
    except GatewayError as exc:
        raise provider_error(exc) from None
    subs.update_subscription(conn, sub_id, now, razorpay_subscription_id=str(made["id"]))
    row = subs.lock_by_id(conn, sub_id)
    assert row is not None  # noqa: S101 - inserted above in this transaction
    return _checkout_answer(conn, gateway, row, price)


def _checkout_answer(
    conn: Connection, gateway: PaymentGateway, row: Mapping[str, Any], price: Mapping[str, Any]
) -> dict[str, Any]:
    claim = subs.claim_for_subscription(conn, str(row["id"]))
    return {
        "subscription_id": str(row["id"]),
        "razorpay_subscription_id": row["razorpay_subscription_id"],
        "key_id": gateway.key_id,
        "plan_code": row["plan_code"],
        "plan_name": price["name"],
        "currency": row["currency"],
        "amount_minor": price["amount_minor"],
        "interval": price["interval"],
        "reserved_until": None if claim is None else iso(claim["reserved_until"]),
    }


def _live_razorpay(conn: Connection, user_id: str, now: datetime) -> dict[str, Any]:
    row = subs.fetch_current(conn, user_id)
    if (
        row is None
        or row["source"] != "razorpay"
        or row["status"] not in ("active", "grace")
        or not row["razorpay_subscription_id"]
        or _grants(row, now) != "paid"
    ):
        raise not_found("No paid subscription to change")
    locked = subs.lock_by_id(conn, str(row["id"]))
    if locked is None or locked["status"] not in ("active", "grace"):  # a webhook moved it
        raise not_found("No paid subscription to change")
    return locked


def change_plan(
    conn: Connection,
    gateway: PaymentGateway,
    changes: Changes,
    user_id: str,
    plan_code: str,
    now: datetime,
) -> dict[str, Any]:
    """``POST /billing/change-plan`` (DD 4.2, 4.6).

    A longer billing period (monthly to annual) takes effect now; a shorter one (annual to
    monthly) at the end of the period through ``pending_plan_code``. The founder price is
    only sold through checkout. The currency never changes during a subscription.
    """
    sub = _live_razorpay(conn, user_id, now)
    if sub["cancel_at_period_end"]:
        raise ApiError(409, "conflict", "Your plan is set to end; it can no longer be changed")
    target = subs.fetch_price(conn, plan_code, str(sub["currency"]))
    current = subs.fetch_price(conn, str(sub["plan_code"]), str(sub["currency"]))
    if target is None or not target["is_paid"]:
        raise validation_error("plan_code", "unknown_plan")
    if target["is_founder"]:
        raise ApiError(409, "conflict", "The founder offer is only available at checkout")
    if not target["razorpay_plan_id"]:
        raise ApiError(409, "checkout_unavailable", "This plan cannot be bought online yet")
    if plan_code == sub["plan_code"] or plan_code == sub["pending_plan_code"]:
        raise ApiError(409, "conflict", "You are already on or switching to this plan")
    old_rank = INTERVAL_RANK[current["interval"]] if current else 0
    new_rank = INTERVAL_RANK[target["interval"]]
    if new_rank == old_rank:
        raise ApiError(409, "conflict", "Both plans have the same billing period")
    now_change = new_rank > old_rank
    try:
        gateway.update_subscription(
            str(sub["razorpay_subscription_id"]),
            str(target["razorpay_plan_id"]),
            at_cycle_end=not now_change,
        )
    except GatewayError as exc:
        raise provider_error(exc) from None
    if now_change:
        subs.update_subscription(
            conn,
            str(sub["id"]),
            now,
            plan_code=plan_code,
            pending_plan_code=None,
            pending_effective_at=None,
        )
        changes.add(user_id)
    else:
        subs.update_subscription(
            conn,
            str(sub["id"]),
            now,
            pending_plan_code=plan_code,
            pending_effective_at=sub["current_period_end"] or now,
        )
    return {
        "effective": "now" if now_change else "period_end",
        "plan_code": plan_code if now_change else sub["plan_code"],
        "pending_plan_code": None if now_change else plan_code,
        "pending_effective_at": None if now_change else iso(sub["current_period_end"] or now),
    }


def cancel(
    conn: Connection, gateway: PaymentGateway, user_id: str, now: datetime
) -> dict[str, Any]:
    """``POST /billing/cancel``: cancel at period end; Pro stays until then (FR-SUB-04)."""
    sub = _live_razorpay(conn, user_id, now)
    if not sub["cancel_at_period_end"]:
        try:
            gateway.cancel_subscription(str(sub["razorpay_subscription_id"]), at_cycle_end=True)
        except GatewayError as exc:
            raise provider_error(exc) from None
        subs.update_subscription(
            conn,
            str(sub["id"]),
            now,
            cancel_at_period_end=True,
            pending_plan_code=None,
            pending_effective_at=None,
        )
    return {"cancel_at_period_end": True, "current_period_end": iso(sub["current_period_end"])}


def subscription_view(
    conn: Connection, user_id: str, plan: Mapping[str, Any], now: datetime
) -> dict[str, Any]:
    """``GET /billing/subscription``: the effective plan and the newest live subscription."""
    row = subs.fetch_current(conn, user_id)
    created = subs.fetch_created(conn, user_id)
    out: dict[str, Any] = {
        "plan": dict(plan),
        "subscription": None,
        "checkout_open": created is not None,
    }
    if row is None:
        return out
    price = (
        subs.fetch_price(conn, str(row["plan_code"]), str(row["currency"]))
        if row["currency"]
        else None
    )
    names = subs.plans_by_code(conn, [c for c in (row["plan_code"], row["pending_plan_code"]) if c])
    out["subscription"] = {
        "id": str(row["id"]),
        "status": row["status"],
        "source": row["source"],
        "plan_code": row["plan_code"],
        "plan_name": names.get(row["plan_code"]),
        "currency": row["currency"],
        "interval": None if price is None else price["interval"],
        "amount_minor": None if price is None else price["amount_minor"],
        "is_founder": bool(price and price["is_founder"]),
        "trial_ends_at": iso(row["trial_ends_at"]),
        "current_period_end": iso(row["current_period_end"]),
        "cancel_at_period_end": row["cancel_at_period_end"],
        "grace_until": iso(row["grace_until"]),
        "pending_plan_code": row["pending_plan_code"],
        "pending_plan_name": names.get(row["pending_plan_code"] or ""),
        "pending_effective_at": iso(row["pending_effective_at"]),
        "grants_access": _grants(row, now) is not None,
    }
    return out


def manual_plan_change(
    conn: Connection,
    gateway: PaymentGateway,
    changes: Changes,
    *,
    user_id: str,
    plan_code: str,
    period_end: datetime | None,
    cancel_razorpay: bool,
    now: datetime,
) -> dict[str, Any]:
    """Admin plan change (FR-ADM-04, DD 4.6).

    Ends every open subscription and, for a paid plan, starts a ``manual`` one. A live
    Razorpay subscription needs ``cancel_razorpay``.

    Raises:
        ApiError: 404 unknown user; 400 unknown plan or a past ``period_end``; 409
            ``subscription_active`` without ``cancel_razorpay``; 502 ``provider_error``.
    """
    if not subs.lock_user(conn, user_id):
        raise not_found("Customer not found")
    names = subs.plans_by_code(conn, [plan_code])
    if plan_code not in names:
        raise validation_error("plan_code", "unknown_plan")
    if period_end is not None and not now < period_end <= now + MAX_MANUAL_DAYS:
        raise validation_error("period_end", "must be within the next 400 days")
    current = subs.fetch_current(conn, user_id)
    live_rzp = (
        current is not None
        and current["source"] == "razorpay"
        and current["razorpay_subscription_id"]
        and _grants(current, now) == "paid"
    )
    if live_rzp and not cancel_razorpay:
        raise ApiError(
            409,
            "subscription_active",
            "This customer pays through Razorpay;"
            " tick 'Cancel the Razorpay subscription' to change the plan",
        )
    ended = subs.end_live(conn, user_id, now)
    for row in ended:
        if row["razorpay_subscription_id"] and row["status"] in (
            "active",
            "grace",
            "cancelled",
            "created",
        ):
            try:
                gateway.cancel_subscription(
                    str(row["razorpay_subscription_id"]), at_cycle_end=False
                )
            except GatewayError as exc:
                if row["status"] in ("active", "grace"):  # only a live one must be cancelled
                    raise provider_error(exc) from None
    paid = subs.fetch_free_plans(conn)
    is_free = any(p["code"] == plan_code for p in paid)
    sub_id = None if is_free else subs.insert_manual(conn, user_id, plan_code, period_end, now)
    changes.add(user_id)
    return {
        "customer_id": user_id,
        "plan_code": plan_code,
        "plan_name": names[plan_code],
        "subscription_id": sub_id,
        "ended": [str(r["id"]) for r in ended],
        "period_end": iso(period_end),
    }


def subscription_history(conn: Connection, user_id: str) -> list[dict[str, Any]]:
    """Every subscription of a customer for the admin detail page (no Razorpay secrets)."""
    return [
        {
            "id": str(r["id"]),
            "plan_code": r["plan_code"],
            "source": r["source"],
            "status": r["status"],
            "currency": r["currency"],
            "trial_ends_at": iso(r["trial_ends_at"]),
            "current_period_end": iso(r["current_period_end"]),
            "cancel_at_period_end": r["cancel_at_period_end"],
            "grace_until": iso(r["grace_until"]),
            "pending_plan_code": r["pending_plan_code"],
            "razorpay_subscription_id": r["razorpay_subscription_id"],
            "created_at": iso(r["created_at"]),
            "ended_at": iso(r["ended_at"]),
        }
        for r in subs.subscription_history(conn, user_id)
    ]


def admin_plans(conn: Connection) -> list[dict[str, Any]]:
    """Plans, prices per currency and founder slots used (admin Plans screen, read-only)."""
    slots = {s["plan_code"]: s for s in subs.founder_slots(conn)}
    plans: dict[str, dict[str, Any]] = {}
    for r in subs.plan_price_rows(conn):
        plan = plans.setdefault(
            r["code"],
            {
                "code": r["code"],
                "name": r["name"],
                "is_paid": r["is_paid"],
                "is_default": r["is_default"],
                "active": r["active"],
                "prices": [],
                "founder": None
                if r["code"] not in slots
                else {"cap": slots[r["code"]]["cap"], "used": slots[r["code"]]["used"]},
            },
        )
        if r["currency"]:
            plan["prices"].append(
                {
                    "currency": r["currency"],
                    "amount_minor": r["amount_minor"],
                    "interval": r["interval"],
                    "checkout_available": r["checkout_available"],
                }
            )
    return list(plans.values())
