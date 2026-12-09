"""Findings of the Day 7 code review, each pinned by a test (fabricated payloads, fake Razorpay)."""

import uuid
from datetime import timedelta

import pytest
from api_support import NOW, new_user, sign_in
from billing_support import (
    billing_app,
    event,
    idem,
    payment_entity,
    post_event,
    rzp_plan_id,
    sub_entity,
    sub_row,
    subscribe,
)
from plans_util import plan_code
from sqlalchemy import text

from tradelens.modules.billing.public import (
    BillingRules,
    Changes,
    GatewayError,
    approve_refund,
    expire_due,
    manual_plan_change,
)

pytestmark = pytest.mark.integration
REASON = "The scanner does not cover my broker's instruments."


@pytest.fixture
def api(db):
    return billing_app(db)


def scalar(db, sql, **params):
    with db.begin() as conn:
        return conn.execute(text(sql), params).scalar()


def me_plan(app, email):
    return sign_in(app, email).get("/api/v1/me").json()["plan"]["code"]


def checkout_id(app, email, seed="pro_monthly"):
    r = sign_in(app, email).post(
        "/api/v1/billing/checkout",
        headers=idem(),
        json={"plan_code": plan_code(seed), "billing_country": "IN"},
    )
    assert r.status_code == 201, r.text
    return r.json()["razorpay_subscription_id"]


def test_manual_plan_with_period_end_expires(db, api):
    """H1: a manual grant until a date ends at that date."""
    _app, _, _, gateway = api
    _email, uid = new_user(db)
    with db.begin() as conn:
        manual_plan_change(
            conn,
            gateway,
            Changes(),
            user_id=uid,
            plan_code=plan_code("pro_annual"),
            period_end=NOW + timedelta(days=10),
            cancel_razorpay=False,
            now=NOW,
        )
    with db.begin() as conn:
        assert expire_due(conn, BillingRules(), Changes(), NOW + timedelta(days=10))["ended"] == 1
    assert (
        scalar(
            db, "SELECT status FROM subscriptions WHERE user_id = :u AND source = 'manual'", u=uid
        )
        == "expired"
    )


def test_cancel_at_period_end_expires_without_the_webhook(db, api):
    """H1: a scheduled cancellation ends a day after the period even if no webhook arrives."""
    app, _, _, _ = api
    email, _ = new_user(db)
    c, rzp, _ = subscribe(app, db, email)
    assert c.post("/api/v1/billing/cancel").status_code == 200
    end = sub_row(db, rzp)["current_period_end"]
    with db.begin() as conn:
        expire_due(conn, BillingRules(), Changes(), end + timedelta(hours=1))
    assert sub_row(db, rzp)["status"] == "active"  # Razorpay's own cancel may still arrive
    with db.begin() as conn:
        expire_due(conn, BillingRules(), Changes(), end + timedelta(days=1, minutes=1))
    assert sub_row(db, rzp)["status"] == "expired"


def test_charge_on_expired_row_is_refunded(db, api):
    """H2: a payment that lands on an expired checkout is refunded and reported."""
    app, _, _, gateway = api
    email, _ = new_user(db)
    rzp = checkout_id(app, email)
    with db.begin() as conn:
        counts = expire_due(conn, BillingRules(), Changes(), NOW + timedelta(hours=25), gateway)
    assert counts["stale"] >= 1
    assert ("cancel_subscription", {"subscription_id": rzp, "at_cycle_end": False}) in gateway.calls
    pay = payment_entity(99900, sub_id=rzp)
    ent = sub_entity(rzp, rzp_plan_id(db, "pro_monthly"))
    assert (
        post_event(app, event("subscription.charged", subscription=ent, payment=pay)).status_code
        == 200
    )
    refunds = [a for n, a in gateway.calls if n == "create_refund" and a["payment_id"] == pay["id"]]
    assert len(refunds) == 1 and refunds[0]["amount_minor"] == 99900
    assert sub_row(db, rzp)["status"] == "refunded"
    assert me_plan(app, email) == plan_code("free")


def test_grace_expiry_cancels_at_razorpay(db, api):
    """H2: after grace the Razorpay subscription is cancelled so no late retry charges."""
    app, _, _, gateway = api
    email, _ = new_user(db)
    _, rzp, _ = subscribe(app, db, email)
    failed = payment_entity(99900, sub_id=rzp, status="failed")
    post_event(app, event("payment.failed", payment=failed))
    with db.begin() as conn:
        expire_due(conn, BillingRules(), Changes(), NOW + timedelta(days=4), gateway)
    assert ("cancel_subscription", {"subscription_id": rzp, "at_cycle_end": False}) in gateway.calls


def test_activation_blocked_by_another_live_plan_refunds_not_retries(db, api):
    """H3: a live manual plan appeared after checkout: refund and stop, never a 500 loop."""
    app, _, _, gateway = api
    email, uid = new_user(db)
    rzp = checkout_id(app, email)
    with db.begin() as conn:
        manual_plan_change(
            conn,
            gateway,
            Changes(),
            user_id=uid,
            plan_code=plan_code("pro_annual"),
            period_end=None,
            cancel_razorpay=False,
            now=NOW,
        )
    # manual_plan_change ended the created row; reopen it to model a payment racing the change
    with db.begin() as conn:
        conn.execute(
            text(
                "UPDATE subscriptions SET status = 'created', ended_at = NULL"
                " WHERE razorpay_subscription_id = :r"
            ),
            {"r": rzp},
        )
    ent = sub_entity(rzp, rzp_plan_id(db, "pro_monthly"))
    pay = payment_entity(99900, sub_id=rzp)
    r = post_event(app, event("subscription.charged", subscription=ent, payment=pay))
    assert r.status_code == 200
    assert sub_row(db, rzp)["status"] == "refunded"
    assert any(n == "create_refund" and a["payment_id"] == pay["id"] for n, a in gateway.calls)
    assert me_plan(app, email) == plan_code("pro_annual")


def test_founder_renewal_schedule_failure_still_activates(db, api, monkeypatch):
    """M4: Razorpay refusing the renewal schedule must not block the paid activation."""
    app, _, _, gateway = api
    with db.begin() as conn:
        conn.execute(text("UPDATE founder_slots SET used = 0"))
    email, _ = new_user(db)

    def refuse(*_a, **_k):
        raise GatewayError("not allowed yet")

    monkeypatch.setattr(gateway, "update_subscription", refuse)
    rzp = checkout_id(app, email, "pro_annual_founder")
    ent = sub_entity(rzp, rzp_plan_id(db, "pro_annual_founder"), end=NOW + timedelta(days=365))
    assert post_event(app, event("subscription.activated", subscription=ent)).status_code == 200
    assert sub_row(db, rzp)["status"] == "active"
    assert scalar(db, "SELECT count(*) FROM app_errors WHERE message LIKE 'Founder renewal%'") >= 1


def _request(app, db, email):
    c, rzp, pay_id = subscribe(app, db, email)
    pid = c.get("/api/v1/billing/payments").json()["items"][0]["id"]
    rid = c.post(
        "/api/v1/billing/refund-requests",
        headers=idem(),
        json={"payment_id": pid, "reason": REASON},
    ).json()["id"]
    return c, rzp, pay_id, rid


def _admin(db):
    _email, uid = new_user(db)
    with db.begin() as conn:
        conn.execute(text("UPDATE users SET role = 'admin' WHERE id = :u"), {"u": uid})
    return uid


def test_failed_refund_can_be_approved_again(db, api):
    """M5: after refund.failed the request can be approved again; the failed refund is not reused."""
    app, _, _, gateway = api
    email, _ = new_user(db)
    _, _, pay_id, rid = _request(app, db, email)
    actor = _admin(db)
    with db.begin() as conn:
        first = approve_refund(
            conn,
            gateway,
            Changes(),
            request_id=rid,
            actor_id=actor,
            amount_minor=99900,
            reason=None,
            now=NOW,
        )
    gateway.refunds[pay_id][0]["status"] = "failed"
    post_event(
        app,
        event(
            "refund.failed",
            refund={
                "id": first["razorpay_refund_id"],
                "payment_id": pay_id,
                "amount": 99900,
                "notes": {"refund_request_id": rid},
            },
        ),
    )
    with db.begin() as conn:
        again = approve_refund(
            conn,
            gateway,
            Changes(),
            request_id=rid,
            actor_id=actor,
            amount_minor=99900,
            reason="Retry",
            now=NOW,
        )
    assert again["razorpay_refund_id"] != first["razorpay_refund_id"]
    assert gateway.names().count("create_refund") == 2


def test_retried_approval_records_the_amount_actually_refunded(db, api):
    """M6: a retry finds the earlier refund and records its amount, not the retry's body."""
    app, _, _, gateway = api
    email, _ = new_user(db)
    _, rzp, pay_id, rid = _request(app, db, email)
    gateway.create_refund(pay_id, 30000, {"refund_request_id": rid})  # made before a crash
    with db.begin() as conn:
        out = approve_refund(
            conn,
            gateway,
            Changes(),
            request_id=rid,
            actor_id=_admin(db),
            amount_minor=99900,
            reason=None,
            now=NOW,
        )
    assert out["amount_minor"] == 30000 and out["access_outcome"] == "kept_until_period_end"
    assert sub_row(db, rzp)["status"] == "active"


def test_idempotency_key_is_scoped_to_the_path(db, api):
    """M7: one key on two different resources runs both actions."""
    _app, _, _, _ = api
    _a_email, a_uid = new_user(db)
    b_email, b_uid = new_user(db)
    from admin_support import ADMIN_OVERRIDES, new_staff, staff_signed_in

    app2, _, _, _ = billing_app(db, **ADMIN_OVERRIDES)
    s_email, _, secret = new_staff(db)
    admin = staff_signed_in(app2, s_email, secret)
    key = {"Idempotency-Key": str(uuid.uuid4())}
    body = {"plan_code": plan_code("pro_monthly"), "reason": "Goodwill"}
    assert (
        admin.post(f"/api/admin/v1/customers/{a_uid}/plan", headers=key, json=body).status_code
        == 200
    )
    assert (
        admin.post(f"/api/admin/v1/customers/{b_uid}/plan", headers=key, json=body).status_code
        == 200
    )
    assert me_plan(app2, b_email) == plan_code("pro_monthly")


def test_refund_event_before_payment_is_retried(db, api):
    """M8: refund.processed for a payment not recorded yet answers 500 so Razorpay retries."""
    app, _, _, _ = api
    body = event(
        "refund.processed",
        refund={"id": "rfnd_early0001", "payment_id": "pay_notyet01", "amount": 100, "notes": {}},
    )
    assert post_event(app, body).status_code == 500
