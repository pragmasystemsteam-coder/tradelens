"""Checkout, founder offer, plan changes and the Razorpay webhook (DD 4.2, 4.5, 4.6, 7.5;
tasks 3.3 and 3.4). Payloads are fabricated and signed with a test secret; Razorpay is the
in-memory fake, so nothing here touches the network."""

import json
import threading
from datetime import timedelta

import pytest
from api_support import NOW, client, new_user, sign_in
from billing_support import (
    WEBHOOK_SECRET,
    billing_app,
    event,
    idem,
    payment_entity,
    payment_row,
    post_event,
    rzp_plan_id,
    signed,
    sub_entity,
    sub_row,
    subscribe,
)
from plans_util import plan_code
from sqlalchemy import text

from tradelens.modules.alerts.public import apply_limits
from tradelens.modules.billing.public import (
    BillingRules,
    Changes,
    EventContext,
    entitlements,
    event_id_for,
    expire_due,
    receive,
    release_lapsed_reservations,
    start_trial,
    trial_ending_mails,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def api(db):
    return billing_app(db)


def checkout(c, seed="pro_monthly", country="IN", headers=None, **extra):
    body = {"plan_code": plan_code(seed), "billing_country": country, **extra}
    return c.post("/api/v1/billing/checkout", headers=headers or idem(), json=body)


def me_plan(c):
    r = c.get("/api/v1/me")
    assert r.status_code == 200, r.text
    return r.json()["plan"]["code"]


def scalar(db, sql, **params):
    with db.begin() as conn:
        return conn.execute(text(sql), params).scalar()


@pytest.fixture
def founder_reset(db):
    """Founder slots at 0 used before and after a test (tests share the module database)."""
    code = plan_code("pro_annual_founder")
    with db.begin() as conn:
        conn.execute(
            text("UPDATE founder_slots SET used = 0, cap = 100 WHERE plan_code = :p"), {"p": code}
        )
    yield code
    with db.begin() as conn:
        conn.execute(
            text("UPDATE founder_slots SET used = 0, cap = 100 WHERE plan_code = :p"), {"p": code}
        )


# ---------------------------------------------------------------- plans (GET /plans)


def test_plans_list_prices_and_never_razorpay_ids(db, api):
    app, _, _, _ = api
    inr = client(app).get("/api/v1/plans?country=IN").json()
    usd = client(app).get("/api/v1/plans", headers={"CF-IPCountry": "US"}).json()
    assert (inr["currency"], usd["currency"]) == ("INR", "USD")
    by_code = {p["code"]: p for p in inr["items"]}
    assert by_code[plan_code("pro_monthly")]["amount_minor"] == 99900
    assert by_code[plan_code("pro_annual_founder")]["offer"]["slots_left"] >= 0
    assert by_code[plan_code("pro_annual_founder")]["renews_into"]["code"] == plan_code(
        "pro_annual"
    )
    assert all(p["checkout_available"] for p in inr["items"] if p["amount_minor"])
    # USD has no Razorpay plan IDs until International Payments: listed, not purchasable
    assert not any(p["checkout_available"] for p in usd["items"])
    assert "plan_" not in json.dumps(inr) + json.dumps(usd)  # no Razorpay plan ID leaks


# ---------------------------------------------------------------- checkout (task 3.3)


def test_price_only_from_plan_prices(db, api):
    """FR-SUB-02: the browser sends no price; unknown and free plans are refused."""
    app, _, _, gateway = api
    email, _ = new_user(db)
    c = sign_in(app, email)
    assert checkout(c, amount_minor=1).status_code == 400  # extra field refused
    bad = c.post(
        "/api/v1/billing/checkout",
        headers=idem(),
        json={"plan_code": "no_such_plan", "billing_country": "IN"},
    )
    assert bad.status_code == 400
    assert checkout(c, "free").status_code == 400
    r = checkout(c)
    assert r.status_code == 201, r.text
    assert r.json()["amount_minor"] == 99900 and r.json()["currency"] == "INR"
    ((_name, args),) = [call for call in gateway.calls if call[0] == "create_subscription"]
    assert args["plan_id"] == rzp_plan_id(db, "pro_monthly")
    assert r.json()["key_id"] == gateway.key_id
    assert (
        scalar(
            db,
            "SELECT status FROM subscriptions WHERE razorpay_subscription_id = :r",
            r=r.json()["razorpay_subscription_id"],
        )
        == "created"
    )
    assert me_plan(c) == plan_code("free")  # only the webhook activates (FR-SUB-03)


def test_currency_from_billing_country(db, api):
    """IN -> INR; US -> USD, which says "coming soon" until a USD plan ID exists."""
    app, _, _, gateway = api
    email, _ = new_user(db)
    c = sign_in(app, email)
    us = checkout(c, country="US")
    assert us.status_code == 409 and us.json()["error"]["code"] == "checkout_unavailable"
    assert "USD" in us.json()["error"]["message"]
    assert not gateway.calls  # nothing was created at Razorpay
    with db.begin() as conn:
        conn.execute(
            text(
                "UPDATE plan_prices SET razorpay_plan_id = 'plan_usdtest01'"
                " WHERE plan_code = :p AND currency = 'USD'"
            ),
            {"p": plan_code("pro_monthly")},
        )
    try:
        r = checkout(c, country="US")
        assert r.status_code == 201, r.text
        assert (r.json()["currency"], r.json()["amount_minor"]) == ("USD", 1999)
        assert gateway.calls[-1][1]["plan_id"] == "plan_usdtest01"
        inr = checkout(sign_in(app, new_user(db)[0]), country="IN")
        assert inr.json()["currency"] == "INR"
    finally:
        with db.begin() as conn:
            conn.execute(
                text(
                    "UPDATE plan_prices SET razorpay_plan_id = NULL"
                    " WHERE plan_code = :p AND currency = 'USD'"
                ),
                {"p": plan_code("pro_monthly")},
            )


def test_checkout_already_subscribed_409(db, api):
    app, _, _, _ = api
    email, _ = new_user(db, plan="pro_monthly")
    r = checkout(sign_in(app, email))
    assert r.status_code == 409 and r.json()["error"]["code"] == "already_subscribed"


def test_double_checkout_reuses_created_row(db, api):
    """Double click: one created row and one Razorpay subscription (DD 7.5)."""
    app, _, _, gateway = api
    email, uid = new_user(db)
    c = sign_in(app, email)
    a, b = checkout(c), checkout(c)
    assert a.status_code == b.status_code == 201
    assert a.json()["razorpay_subscription_id"] == b.json()["razorpay_subscription_id"]
    assert gateway.names().count("create_subscription") == 1
    assert scalar(db, "SELECT count(*) FROM subscriptions WHERE user_id = :u", u=uid) == 1


def test_idempotency_key_required_replayed_and_conflicting(db, api):
    app, _, _, gateway = api
    c = sign_in(app, new_user(db)[0])
    missing = c.post(
        "/api/v1/billing/checkout",
        json={"plan_code": plan_code("pro_monthly"), "billing_country": "IN"},
    )
    assert missing.status_code == 400
    assert missing.json()["error"]["code"] == "idempotency_key_required"
    key = idem()
    first, again = checkout(c, headers=key), checkout(c, headers=key)
    assert first.json() == again.json() and again.status_code == 201
    other = checkout(c, "pro_annual", headers=key)
    assert other.status_code == 422 and other.json()["error"]["code"] == "idempotency_conflict"
    assert gateway.names().count("create_subscription") == 1


def test_provider_error_changes_nothing(db, api):
    app, _, _, gateway = api
    email, uid = new_user(db)
    gateway.fail = True
    r = checkout(sign_in(app, email))
    assert r.status_code == 502 and r.json()["error"]["code"] == "provider_error"
    assert scalar(db, "SELECT count(*) FROM subscriptions WHERE user_id = :u", u=uid) == 0


def test_founder_reservation_30_min(db, api, founder_reset):
    """A founder checkout holds a slot for 30 minutes; the sweeper then gives it back and
    cancels the unpaid Razorpay subscription."""
    app, _clock, _, gateway = api
    email, uid = new_user(db)
    r = checkout(sign_in(app, email), "pro_annual_founder")
    assert r.status_code == 201, r.text
    assert r.json()["reserved_until"] == "2026-11-16T12:30:00Z"
    assert scalar(db, "SELECT used FROM founder_slots WHERE plan_code = :p", p=founder_reset) == 1
    with db.begin() as conn:
        assert release_lapsed_reservations(conn, gateway, NOW + timedelta(minutes=29)) == 0
    with db.begin() as conn:
        assert release_lapsed_reservations(conn, gateway, NOW + timedelta(minutes=31)) == 1
    assert scalar(db, "SELECT used FROM founder_slots WHERE plan_code = :p", p=founder_reset) == 0
    assert scalar(db, "SELECT status FROM founder_claims WHERE user_id = :u", u=uid) == "released"
    assert gateway.calls[-1] == (
        "cancel_subscription",
        {"subscription_id": r.json()["razorpay_subscription_id"], "at_cycle_end": False},
    )


def test_101st_annual_normal_price(db, api, founder_reset):
    """FR-SUB-09: after sell-out the founder plan is 409 offer_full; Pro annual still sells."""
    app, _, _, _ = api
    with db.begin() as conn:
        conn.execute(
            text("UPDATE founder_slots SET used = cap WHERE plan_code = :p"), {"p": founder_reset}
        )
    c = sign_in(app, new_user(db)[0])
    full = checkout(c, "pro_annual_founder")
    assert full.status_code == 409 and full.json()["error"]["code"] == "offer_full"
    plans = {p["code"]: p for p in client(app).get("/api/v1/plans?country=IN").json()["items"]}
    assert plans[founder_reset]["offer"]["slots_left"] == 0
    assert plans[founder_reset]["checkout_available"] is False
    r = checkout(c, "pro_annual")
    assert r.status_code == 201 and r.json()["amount_minor"] == 999900


def test_monthly_to_annual_now(db, api):
    app, _, _redis, gateway = api
    email, _ = new_user(db)
    c, rzp, _ = subscribe(app, db, email)
    assert me_plan(c) == plan_code("pro_monthly")
    r = c.post(
        "/api/v1/billing/change-plan", headers=idem(), json={"plan_code": plan_code("pro_annual")}
    )
    assert r.status_code == 200, r.text
    assert r.json()["effective"] == "now"
    assert gateway.calls[-1] == (
        "update_subscription",
        {"subscription_id": rzp, "plan_id": rzp_plan_id(db, "pro_annual"), "at_cycle_end": False},
    )
    assert sub_row(db, rzp)["plan_code"] == plan_code("pro_annual")
    assert me_plan(c) == plan_code("pro_annual")


def test_annual_to_monthly_at_period_end(db, api):
    app, _, _, gateway = api
    email, _uid = new_user(db)
    c, rzp, _ = subscribe(app, db, email, "pro_annual")
    r = c.post(
        "/api/v1/billing/change-plan", headers=idem(), json={"plan_code": plan_code("pro_monthly")}
    )
    assert r.status_code == 200 and r.json()["effective"] == "period_end"
    assert gateway.calls[-1][1]["at_cycle_end"] is True
    row = sub_row(db, rzp)
    assert row["plan_code"] == plan_code("pro_annual")
    assert row["pending_plan_code"] == plan_code("pro_monthly")
    assert row["pending_effective_at"] == row["current_period_end"]
    view = c.get("/api/v1/billing/subscription").json()["subscription"]
    assert view["pending_plan_code"] == plan_code("pro_monthly")
    with db.begin() as conn:  # the expiry job applies it at the period end
        expire_due(conn, BillingRules(), Changes(), row["current_period_end"])
    row = sub_row(db, rzp)
    assert (row["plan_code"], row["pending_plan_code"]) == (plan_code("pro_monthly"), None)


def test_cancel_at_period_end_keeps_pro_until_then(db, api):
    app, clock, _, gateway = api
    email, _ = new_user(db)
    c, rzp, _ = subscribe(app, db, email)
    r = c.post("/api/v1/billing/cancel")
    assert r.status_code == 200 and r.json()["cancel_at_period_end"] is True
    assert gateway.calls[-1] == (
        "cancel_subscription",
        {"subscription_id": rzp, "at_cycle_end": True},
    )
    assert me_plan(c) == plan_code("pro_monthly")
    end = sub_row(db, rzp)["current_period_end"]
    ent = sub_entity(rzp, rzp_plan_id(db, "pro_monthly"), end=end, status="cancelled")
    assert post_event(app, event("subscription.cancelled", subscription=ent)).status_code == 200
    assert sub_row(db, rzp)["status"] == "cancelled" and me_plan(c) == plan_code("pro_monthly")
    with db.begin() as conn:
        expire_due(conn, BillingRules(), Changes(), end)
    clock.now = end + timedelta(minutes=1)
    assert sub_row(db, rzp)["status"] == "expired"
    assert me_plan(sign_in(app, email)) == plan_code("free")


def test_no_paid_subscription_to_change_or_cancel(db, api):
    app, _, _, _ = api
    c = sign_in(app, new_user(db)[0])
    assert c.post("/api/v1/billing/cancel").status_code == 404
    r = c.post(
        "/api/v1/billing/change-plan", headers=idem(), json={"plan_code": plan_code("pro_annual")}
    )
    assert r.status_code == 404


# ---------------------------------------------------------------- webhook (task 3.4)


def test_bad_signature_400_nothing_stored(db, api):
    app, _, _, _ = api
    before = scalar(db, "SELECT count(*) FROM billing_events")
    r = post_event(
        app, event("subscription.activated", subscription={"id": "sub_x"}), secret="wrong-secret"
    )
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_signature"
    unsigned = client(app).post("/api/v1/webhooks/razorpay", content=b"{}")
    assert unsigned.status_code == 400
    assert scalar(db, "SELECT count(*) FROM billing_events") == before


def test_activated_while_trialing_ends_trial_first(db, api):
    """subscription.activated: active, trial ended in the same transaction, Pro shown."""
    app, _, _redis, _ = api
    email, uid = new_user(db)
    with db.begin() as conn:
        assert start_trial(conn, uid, email, NOW)
    c, rzp, _ = subscribe(app, db, email)
    statuses = scalar(
        db,
        "SELECT string_agg(source || ':' || status, ',' ORDER BY source)"
        " FROM subscriptions WHERE user_id = :u",
        u=uid,
    )
    assert statuses == "razorpay:active,trial:expired"
    assert me_plan(c) == plan_code("pro_monthly")
    assert sub_row(db, rzp)["current_period_end"] == NOW + timedelta(days=30)


def test_plan_changed_event_after_webhook(db, api):
    """After the commit: the cached entitlements are dropped and plan.changed is published."""
    app, _, redis, _ = api
    email, uid = new_user(db)
    c = sign_in(app, email)
    c.get("/api/v1/me")  # fills ent:{uid}
    r = checkout(c)
    rzp = r.json()["razorpay_subscription_id"]
    redis.set(f"ent:{uid}", "stale")
    ent = sub_entity(rzp, rzp_plan_id(db, "pro_monthly"))
    assert post_event(app, event("subscription.activated", subscription=ent)).status_code == 200
    assert redis.get(f"ent:{uid}") is None
    assert (f"user:{uid}", json.dumps({"event": "plan.changed", "data": {}})) in redis.published


def test_duplicate_event_noop(db, api):
    """FR-SUB-03: the same event twice answers 200 and changes nothing the second time."""
    app, _, _, _ = api
    email, uid = new_user(db)
    _, rzp, pay_id = subscribe(app, db, email)
    entity = sub_entity(
        rzp,
        rzp_plan_id(db, "pro_monthly"),
        start=NOW + timedelta(days=30),
        end=NOW + timedelta(days=60),
        paid_count=2,
    )
    renewal = event(
        "subscription.charged", subscription=entity, payment=payment_entity(99900, sub_id=rzp)
    )
    a = post_event(app, renewal, event_id="evt_dup_0000001")
    b = post_event(app, renewal, event_id="evt_dup_0000001")
    assert a.status_code == b.status_code == 200
    assert scalar(db, "SELECT count(*) FROM payments WHERE user_id = :u", u=uid) == 2
    # the same payment in a second event ID is merged by its Razorpay ID
    assert post_event(app, renewal).status_code == 200
    assert scalar(db, "SELECT count(*) FROM payments WHERE user_id = :u", u=uid) == 2
    assert payment_row(db, pay_id)["is_first_payment"] is True


def test_concurrent_same_event_applied_once(db, api):
    """Two deliveries of one refund.processed at once add the refund once (FOR UPDATE)."""
    app, _, _, gateway = api
    email, _ = new_user(db)
    _, _rzp, pay_id = subscribe(app, db, email)
    body = event(
        "refund.processed",
        refund={"id": "rfnd_conc0001", "payment_id": pay_id, "amount": 1000, "notes": {}},
    )
    ctx = EventContext(gateway, BillingRules(), NOW)
    barrier, results = threading.Barrier(2), []

    def deliver():
        barrier.wait()
        with db.begin() as conn:
            results.append(receive(conn, ctx, Changes(), "evt_concurrent01", body))

    threads = [threading.Thread(target=deliver) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == [True, True]
    assert payment_row(db, pay_id)["refunded_minor"] == 1000


def test_charged_before_activated_final_state(db, api):
    """Out of order: charged first, then activated, ends active with one payment."""
    app, _, _, _ = api
    email, _uid = new_user(db)
    c = sign_in(app, email)
    rzp = checkout(c).json()["razorpay_subscription_id"]
    ent = sub_entity(rzp, rzp_plan_id(db, "pro_monthly"))
    pay = payment_entity(99900, sub_id=rzp)
    assert (
        post_event(app, event("subscription.charged", subscription=ent, payment=pay)).status_code
        == 200
    )
    assert post_event(app, event("subscription.activated", subscription=ent)).status_code == 200
    row = sub_row(db, rzp)
    assert row["status"] == "active" and row["current_period_end"] == NOW + timedelta(days=30)
    assert payment_row(db, pay["id"])["status"] == "captured"
    assert payment_row(db, pay["id"])["is_first_payment"] is True
    assert me_plan(c) == plan_code("pro_monthly")


def test_renewal_failed_payment_grace_then_expiry(db, api):
    """FR-SUB-04: renewal moves the period; a failed one gives 3 days of grace, then Free."""
    app, clock, _, gateway = api
    email, uid = new_user(db)
    _c, rzp, _ = subscribe(app, db, email)
    plan_id = rzp_plan_id(db, "pro_monthly")
    renew = sub_entity(
        rzp, plan_id, start=NOW + timedelta(days=30), end=NOW + timedelta(days=60), paid_count=2
    )
    pay = payment_entity(99900, sub_id=rzp, at=NOW + timedelta(days=30))
    post_event(app, event("subscription.charged", subscription=renew, payment=pay))
    assert sub_row(db, rzp)["current_period_end"] == NOW + timedelta(days=60)
    assert payment_row(db, pay["id"])["is_first_payment"] is False
    clock.now = NOW + timedelta(days=60)
    failed = payment_entity(99900, sub_id=rzp, status="failed", at=clock.now)
    assert post_event(app, event("payment.failed", payment=failed)).status_code == 200
    row = sub_row(db, rzp)
    assert row["status"] == "grace" and row["grace_until"] == clock.now + timedelta(days=3)
    assert me_plan(sign_in(app, email)) == plan_code("pro_monthly")  # Pro during grace
    assert (
        scalar(
            db,
            "SELECT count(*) FROM email_outbox WHERE user_id = :u AND kind = 'payment_failed'",
            u=uid,
        )
        == 1
    )
    halted = event("subscription.halted", subscription=sub_entity(rzp, plan_id, status="halted"))
    post_event(app, halted)
    assert sub_row(db, rzp)["status"] == "grace"  # grace not over yet
    with db.begin() as conn:
        counts = expire_due(conn, BillingRules(), Changes(), clock.now + timedelta(days=3))
    assert counts["grace"] == 1 and sub_row(db, rzp)["status"] == "expired"
    clock.now += timedelta(days=3, minutes=1)
    assert me_plan(sign_in(app, email)) == plan_code("free")
    assert (
        scalar(
            db,
            "SELECT count(*) FROM email_outbox WHERE user_id = :u AND kind = 'subscription_ended'",
            u=uid,
        )
        == 1
    )
    # a late charge cannot bring an expired subscription back; it is refunded (review H2)
    late_pay = payment_entity(99900, sub_id=rzp)
    post_event(app, event("subscription.charged", subscription=renew, payment=late_pay))
    assert sub_row(db, rzp)["status"] == "refunded"
    assert me_plan(sign_in(app, email)) == plan_code("free")
    assert any(n == "create_refund" and a["payment_id"] == late_pay["id"] for n, a in gateway.calls)


def test_founder_renewal_moves_to_pro_annual(db, api, founder_reset):
    """Founder price for the first year only: activation schedules pro_annual at cycle end."""
    app, _, _, gateway = api
    email, _ = new_user(db)
    _c, rzp, _ = subscribe(app, db, email, "pro_annual_founder")
    assert (
        scalar(
            db,
            "SELECT status FROM founder_claims WHERE subscription_id ="
            " (SELECT id FROM subscriptions WHERE razorpay_subscription_id = :r)",
            r=rzp,
        )
        == "confirmed"
    )
    assert (
        "update_subscription",
        {"subscription_id": rzp, "plan_id": rzp_plan_id(db, "pro_annual"), "at_cycle_end": True},
    ) in gateway.calls
    row = sub_row(db, rzp)
    assert row["pending_plan_code"] == plan_code("pro_annual")
    year = NOW + timedelta(days=365)
    renewed = sub_entity(
        rzp, rzp_plan_id(db, "pro_annual"), start=year, end=year + timedelta(days=365), paid_count=2
    )
    post_event(
        app,
        event(
            "subscription.charged",
            subscription=renewed,
            payment=payment_entity(999900, sub_id=rzp, at=year),
        ),
    )
    row = sub_row(db, rzp)
    assert (row["plan_code"], row["pending_plan_code"]) == (plan_code("pro_annual"), None)
    assert scalar(db, "SELECT used FROM founder_slots WHERE plan_code = :p", p=founder_reset) == 1


@pytest.mark.parametrize("order", ["refund_first", "cancel_first"])
def test_refund_then_cancel_event_keeps_refunded(db, api, order):
    """FR-ADM-08: refund.processed and subscription.cancelled in either order: refunded, Free."""
    app, _, _, _ = api
    email, _ = new_user(db)
    c, rzp, pay_id = subscribe(app, db, email)
    refund = event(
        "refund.processed",
        refund={"id": f"rfnd_{order[:6]}01", "payment_id": pay_id, "amount": 99900, "notes": {}},
    )
    cancelled = event(
        "subscription.cancelled",
        subscription=sub_entity(rzp, rzp_plan_id(db, "pro_monthly"), status="cancelled"),
    )
    events = [refund, cancelled] if order == "refund_first" else [cancelled, refund]
    for body in events:
        assert post_event(app, body).status_code == 200
    assert sub_row(db, rzp)["status"] == "refunded"
    assert payment_row(db, pay_id)["status"] == "refunded"
    assert me_plan(c) == plan_code("free")


def _rules(db, uid, instruments):
    with db.begin() as conn:
        for i, inst in enumerate(instruments):
            conn.execute(
                text(
                    "INSERT INTO alert_rules (user_id, template, instruments, timeframe, created_at)"
                    " VALUES (:u, 'setup_confirmed', :i, '1h', :t)"
                ),
                {"u": uid, "i": [inst], "t": NOW - timedelta(minutes=10 - i)},
            )


def _reasons(db, uid):
    with db.begin() as conn:
        rows = conn.execute(
            text(
                "SELECT instruments[1] AS i, suspended_reason FROM alert_rules"
                " WHERE user_id = :u ORDER BY created_at"
            ),
            {"u": uid},
        )
        return [(r.i, r.suspended_reason) for r in rows]


def test_downgrade_suspends_not_deletes(db, api):
    """Review focus 3: falling to Free suspends commodity and over-limit rules; none deleted."""
    app, _, _, _ = api
    email, uid = new_user(db)
    c, _rzp, pay_id = subscribe(app, db, email)
    _rules(db, uid, ["EUR_USD", "XAU_USD", "GBP_USD", "USD_JPY", "AUD_USD"])
    full = event(
        "refund.processed",
        refund={"id": "rfnd_down0001", "payment_id": pay_id, "amount": 99900, "notes": {}},
    )
    assert post_event(app, full).status_code == 200
    assert _reasons(db, uid) == [
        ("EUR_USD", None),
        ("XAU_USD", "plan_assets"),
        ("GBP_USD", None),
        ("USD_JPY", None),
        ("AUD_USD", "plan_limit"),
    ]
    assert me_plan(c) == plan_code("free")


def test_upgrade_restores_suspended(db, api):
    app, _, _, _ = api
    email, uid = new_user(db)
    _rules(db, uid, ["EUR_USD", "XAU_USD", "GBP_USD", "USD_JPY", "AUD_USD"])
    with db.begin() as conn:  # on Free: suspended as above
        apply_limits(conn, uid, entitlements(conn, uid, NOW))
    assert ("XAU_USD", "plan_assets") in _reasons(db, uid)
    subscribe(app, db, email)
    assert all(reason is None for _, reason in _reasons(db, uid))


def test_pay_after_reservation_released(db, api, founder_reset):
    """Review focus 4: a payment after the reservation lapsed re-claims a free slot; when
    sold out the subscription is cancelled and refunded and admins are told; never 101."""
    app, _clock, _, gateway = api
    # (a) a slot is free again: the payment re-claims it
    email, uid = new_user(db)
    c = sign_in(app, email)
    rzp = checkout(c, "pro_annual_founder").json()["razorpay_subscription_id"]
    with db.begin() as conn:
        release_lapsed_reservations(conn, gateway, NOW + timedelta(minutes=31))
    assert scalar(db, "SELECT used FROM founder_slots WHERE plan_code = :p", p=founder_reset) == 0
    ent = sub_entity(rzp, rzp_plan_id(db, "pro_annual_founder"), end=NOW + timedelta(days=365))
    post_event(app, event("subscription.activated", subscription=ent))
    assert sub_row(db, rzp)["status"] == "active"
    assert scalar(db, "SELECT used FROM founder_slots WHERE plan_code = :p", p=founder_reset) == 1
    assert (
        scalar(
            db,
            "SELECT status FROM founder_claims WHERE user_id = :u AND status <> 'released'",
            u=uid,
        )
        == "confirmed"
    )
    # (b) sold out meanwhile: cancelled and refunded, the counter never passes the cap
    email2, _uid2 = new_user(db)
    rzp2 = checkout(sign_in(app, email2), "pro_annual_founder").json()["razorpay_subscription_id"]
    with db.begin() as conn:
        release_lapsed_reservations(conn, gateway, NOW + timedelta(minutes=31))
        conn.execute(
            text("UPDATE founder_slots SET used = cap WHERE plan_code = :p"), {"p": founder_reset}
        )
    ent2 = sub_entity(rzp2, rzp_plan_id(db, "pro_annual_founder"), end=NOW + timedelta(days=365))
    pay = payment_entity(799900, sub_id=rzp2)
    post_event(app, event("subscription.activated", subscription=ent2))
    post_event(app, event("subscription.charged", subscription=ent2, payment=pay))
    assert sub_row(db, rzp2)["status"] == "refunded"
    assert (
        "cancel_subscription",
        {"subscription_id": rzp2, "at_cycle_end": False},
    ) in gateway.calls
    refunds = [a for n, a in gateway.calls if n == "create_refund" and a["payment_id"] == pay["id"]]
    assert len(refunds) == 1 and refunds[0]["amount_minor"] == 799900
    assert scalar(db, "SELECT used <= cap FROM founder_slots WHERE plan_code = :p", p=founder_reset)
    assert scalar(db, "SELECT count(*) FROM app_errors WHERE level = 'critical'") >= 1
    assert me_plan(sign_in(app, email2)) == plan_code("free")


def test_unknown_event_type_stored_and_processed(db, api):
    app, _, _, _ = api
    body = event("invoice.paid")
    assert post_event(app, body).status_code == 200
    eid = event_id_for(signed(body)[0])
    assert scalar(
        db,
        "SELECT processed_at IS NOT NULL FROM billing_events WHERE razorpay_event_id = :e",
        e=eid,
    )


def test_processing_failure_stored_and_500(db, api, monkeypatch):
    """A throw keeps the event with its error and answers 500 so Razorpay retries."""
    app, _, _, _ = api
    from tradelens.modules.billing import webhook

    def boom(*_args):
        raise RuntimeError("simulated failure")

    monkeypatch.setitem(webhook.HANDLERS, "subscription.updated", boom)
    email, _ = new_user(db)
    _, rzp, _ = subscribe(app, db, email)
    body = event("subscription.updated", subscription=sub_entity(rzp, "plan_x"))
    r = post_event(app, body, event_id="evt_fails_000001")
    assert r.status_code == 500
    with db.begin() as conn:
        row = conn.execute(
            text("SELECT processed_at, error FROM billing_events WHERE razorpay_event_id = :e"),
            {"e": event_id_for(signed(body)[0])},
        ).one()
    assert row.processed_at is None and "simulated failure" in row.error
    monkeypatch.undo()
    assert post_event(app, body, event_id="evt_fails_000001").status_code == 200


# ---------------------------------------------------------------- expiry and trial mails


def test_trial_end_moves_to_free(db, api):
    _app, _, _, _ = api
    email, uid = new_user(db)
    with db.begin() as conn:
        start_trial(conn, uid, email, NOW)
    with db.begin() as conn:
        counts = expire_due(conn, BillingRules(), Changes(), NOW + timedelta(days=15))
    assert counts["trial"] >= 1
    assert scalar(db, "SELECT status FROM subscriptions WHERE user_id = :u", u=uid) == "expired"


def test_trial_ending_email_once(db, api):
    _, _, _, _ = api
    email, uid = new_user(db)
    with db.begin() as conn:
        start_trial(conn, uid, email, NOW)
    for minutes in (0, 5, 10):
        with db.begin() as conn:
            trial_ending_mails(conn, BillingRules(), NOW + timedelta(days=12, minutes=minutes))
    assert (
        scalar(
            db,
            "SELECT count(*) FROM email_outbox WHERE user_id = :u AND kind = 'trial_ending'",
            u=uid,
        )
        == 1
    )
    with db.begin() as conn:  # not before the 3-day window
        trial_ending_mails(conn, BillingRules(), NOW)


def test_webhook_secret_is_never_stored_or_returned(db, api):
    app, _, _, _ = api
    r = post_event(app, event("invoice.paid"))
    assert WEBHOOK_SECRET not in r.text
    assert (
        scalar(
            db,
            "SELECT count(*) FROM billing_events WHERE payload::text LIKE :s",
            s=f"%{WEBHOOK_SECRET}%",
        )
        == 0
    )


def test_replayed_body_with_new_event_id_is_a_duplicate(db, api):
    """Security review: the event-id header is not signed; the signed body decides identity."""
    app, _, _, _ = api
    email, uid = new_user(db)
    _, rzp, _ = subscribe(app, db, email)
    failed = event("payment.failed", payment=payment_entity(99900, sub_id=rzp, status="failed"))
    assert post_event(app, failed, event_id="evt_original_0001").status_code == 200
    assert post_event(app, failed, event_id="evt_replayed_0002").status_code == 200
    assert scalar(db, "SELECT count(*) FROM email_outbox WHERE user_id = :u"
                  " AND kind = 'payment_failed'", u=uid) == 1  # fmt: skip
    assert scalar(db, "SELECT count(*) FROM billing_events WHERE type = 'payment.failed'"
                  " AND payload->'payload'->'payment'->'entity'->>'subscription_id' = :r",
                  r=rzp) == 1  # fmt: skip
