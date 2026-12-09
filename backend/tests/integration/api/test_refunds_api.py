"""Payments history, receipts and refund requests (DD 4.2, 4.6, 7.5; task 3.6).

Admin decisions are exercised through the billing service here; the admin API itself (roles,
audit, E2E-6) is tested in ``test_admin_api.py``.
"""

from datetime import timedelta

import pytest
from api_support import NOW, new_user, sign_in
from billing_support import billing_app, event, idem, payment_row, post_event, sub_row, subscribe
from plans_util import plan_code
from sqlalchemy import text

from tradelens.modules.billing.public import Changes, approve_refund, reject_refund

pytestmark = pytest.mark.integration
REASON = "The scanner does not cover my broker's instruments."


@pytest.fixture
def api(db):
    return billing_app(db)


def ask(c, payment_id, reason=REASON, headers=None):
    return c.post(
        "/api/v1/billing/refund-requests",
        headers=headers or idem(),
        json={"payment_id": payment_id, "reason": reason},
    )


def our_payment_id(c):
    items = c.get("/api/v1/billing/payments").json()["items"]
    return items[0]["id"]


def kinds(db, uid):
    with db.begin() as conn:
        return [
            r.kind
            for r in conn.execute(
                text("SELECT kind FROM email_outbox WHERE user_id = :u ORDER BY id"), {"u": uid}
            )
        ]


def admin_id(db):
    _email, uid = new_user(db)
    with db.begin() as conn:
        conn.execute(text("UPDATE users SET role = 'admin' WHERE id = :u"), {"u": uid})
    return uid


def test_payments_history_and_receipt(db, api):
    """FR-SUB-06: history newest first and a receipt with the Razorpay reference."""
    app, _, _, _ = api
    email, _ = new_user(db)
    c, _, pay_id = subscribe(app, db, email)
    items = c.get("/api/v1/billing/payments").json()["items"]
    assert len(items) == 1 and items[0]["razorpay_payment_id"] == pay_id
    assert items[0]["amount_minor"] == 99900 and items[0]["currency"] == "INR"
    assert items[0]["refund"] == {"within_policy": True, "can_request": True, "status": None}
    receipt = c.get(f"/api/v1/billing/payments/{items[0]['id']}").json()
    assert receipt["billed_to"]["email"] == email
    assert receipt["plan_code"] == plan_code("pro_monthly")


def test_refund_inside_7_days_within_policy(db, api):
    app, clock, _, _ = api
    email, uid = new_user(db)
    c, _, _ = subscribe(app, db, email)
    clock.now = NOW + timedelta(days=6, hours=23)
    r = ask(c, our_payment_id(c))
    assert r.status_code == 201, r.text
    assert r.json()["within_policy"] is True and r.json()["amount_minor"] == 99900
    assert r.json()["status"] == "requested"
    with db.begin() as conn:
        queued = conn.execute(
            text(
                "SELECT count(*) FROM refund_requests WHERE user_id = :u AND status = 'requested'"
            ),
            {"u": uid},
        ).scalar()
    assert queued == 1


def test_refund_for_renewal_or_after_7_days_flagged(db, api):
    """Recorded, never refused, but flagged outside the policy (CD-53)."""
    app, clock, _, _ = api
    email, _ = new_user(db)
    c, _, _ = subscribe(app, db, email)
    pid = our_payment_id(c)
    clock.now = NOW + timedelta(days=8)
    r = ask(sign_in(app, email), pid)  # the 7-day session has lapsed: sign in again
    assert r.status_code == 201 and r.json()["within_policy"] is False


def test_one_open_request_per_payment(db, api):
    app, _, _, _ = api
    email, _ = new_user(db)
    c, _, _ = subscribe(app, db, email)
    pid = our_payment_id(c)
    assert ask(c, pid).status_code == 201
    again = ask(c, pid)
    assert again.status_code == 422 and again.json()["error"]["code"] == "refund_not_eligible"
    item = c.get("/api/v1/billing/payments").json()["items"][0]
    assert item["refund"]["can_request"] is False and item["refund"]["status"] == "requested"


def test_cross_user_refund_404(db, api):
    """NFR-10: someone else's payment is 404 for receipts and refund requests."""
    app, _, _, _ = api
    owner, _ = new_user(db)
    c_owner, _, _ = subscribe(app, db, owner)
    pid = our_payment_id(c_owner)
    other = sign_in(app, new_user(db)[0])
    assert other.get(f"/api/v1/billing/payments/{pid}").status_code == 404
    assert ask(other, pid).status_code == 404
    assert other.get("/api/v1/billing/payments/not-a-uuid").status_code == 404
    assert other.get("/api/v1/billing/refund-requests").json()["items"] == []


def test_reason_length_checked(db, api):
    app, _, _, _ = api
    email, _ = new_user(db)
    c, _, _ = subscribe(app, db, email)
    assert ask(c, our_payment_id(c), reason="too short").status_code == 400
    assert ask(c, our_payment_id(c), reason="x" * 1001).status_code == 400


def test_approve_full_free_at_once_and_emails_at_each_step(db, api):
    """One Razorpay refund; full: Free at once (CD-55); mails at request, decision, completion."""
    app, _, _, gateway = api
    email, uid = new_user(db)
    c, rzp, pay_id = subscribe(app, db, email)
    request_id = ask(c, our_payment_id(c)).json()["id"]
    actor = admin_id(db)
    with db.begin() as conn:
        out = approve_refund(
            conn,
            gateway,
            Changes(),
            request_id=request_id,
            actor_id=actor,
            amount_minor=99900,
            reason=None,
            now=NOW,
        )
    assert out["access_outcome"] == "downgraded_now"
    assert gateway.names().count("create_refund") == 1
    assert sub_row(db, rzp)["status"] == "refunded"
    assert sign_in(app, email).get("/api/v1/me").json()["plan"]["code"] == plan_code("free")
    processed = event(
        "refund.processed",
        refund={
            "id": out["razorpay_refund_id"],
            "payment_id": pay_id,
            "amount": 99900,
            "notes": {"refund_request_id": request_id},
        },
    )
    assert post_event(app, processed).status_code == 200
    assert payment_row(db, pay_id)["status"] == "refunded"
    mine = c.get("/api/v1/billing/refund-requests").json()["items"][0]
    assert mine["status"] == "completed" and mine["access_outcome"] == "downgraded_now"
    assert [k for k in kinds(db, uid) if k.startswith("refund")] == [
        "refund_requested",
        "refund_approved",
        "refund_completed",
    ]


def test_approve_partial_keeps_access_until_period_end(db, api):
    app, _, _, gateway = api
    email, _ = new_user(db)
    c, rzp, pay_id = subscribe(app, db, email)
    request_id = ask(c, our_payment_id(c)).json()["id"]
    with db.begin() as conn:
        out = approve_refund(
            conn,
            gateway,
            Changes(),
            request_id=request_id,
            actor_id=admin_id(db),
            amount_minor=40000,
            reason="Half",
            now=NOW,
        )
    assert out["access_outcome"] == "kept_until_period_end"
    row = sub_row(db, rzp)
    assert row["status"] == "active" and row["cancel_at_period_end"] is True
    assert ("cancel_subscription", {"subscription_id": rzp, "at_cycle_end": True}) in gateway.calls
    post_event(
        app,
        event(
            "refund.processed",
            refund={
                "id": out["razorpay_refund_id"],
                "payment_id": pay_id,
                "amount": 40000,
                "notes": {"refund_request_id": request_id},
            },
        ),
    )
    pay = payment_row(db, pay_id)
    assert (pay["status"], pay["refunded_minor"]) == ("partially_refunded", 40000)
    assert c.get("/api/v1/me").json()["plan"]["code"] == plan_code("pro_monthly")


def test_approve_twice_409_and_one_refund(db, api):
    app, _, _, gateway = api
    email, _ = new_user(db)
    c, _, _ = subscribe(app, db, email)
    request_id = ask(c, our_payment_id(c)).json()["id"]
    actor = admin_id(db)
    with db.begin() as conn:
        approve_refund(
            conn,
            gateway,
            Changes(),
            request_id=request_id,
            actor_id=actor,
            amount_minor=99900,
            reason=None,
            now=NOW,
        )
    from tradelens.core.errors import ApiError

    with pytest.raises(ApiError) as err, db.begin() as conn:
        approve_refund(
            conn,
            gateway,
            Changes(),
            request_id=request_id,
            actor_id=actor,
            amount_minor=99900,
            reason=None,
            now=NOW,
        )
    assert err.value.status == 409
    assert gateway.names().count("create_refund") == 1


def test_retried_approval_after_provider_failure_never_pays_twice(db, api):
    """Refund made at Razorpay, then the cancel failed: the retry finds the refund."""
    app, _, _, gateway = api
    email, _ = new_user(db)
    c, _, _ = subscribe(app, db, email)
    request_id = ask(c, our_payment_id(c)).json()["id"]
    actor = admin_id(db)
    original = gateway.cancel_subscription

    def failing_cancel(*_a, **_k):
        from tradelens.modules.billing.public import GatewayError

        raise GatewayError("down")

    gateway.cancel_subscription = failing_cancel
    from tradelens.core.errors import ApiError

    with pytest.raises(ApiError) as err, db.begin() as conn:
        approve_refund(
            conn,
            gateway,
            Changes(),
            request_id=request_id,
            actor_id=actor,
            amount_minor=99900,
            reason=None,
            now=NOW,
        )
    assert err.value.status == 502
    gateway.cancel_subscription = original
    with db.begin() as conn:
        approve_refund(
            conn,
            gateway,
            Changes(),
            request_id=request_id,
            actor_id=actor,
            amount_minor=99900,
            reason=None,
            now=NOW,
        )
    assert gateway.names().count("create_refund") == 1


def test_refund_failed_shown(db, api):
    app, _, _, gateway = api
    email, _ = new_user(db)
    c, _, pay_id = subscribe(app, db, email)
    request_id = ask(c, our_payment_id(c)).json()["id"]
    with db.begin() as conn:
        out = approve_refund(
            conn,
            gateway,
            Changes(),
            request_id=request_id,
            actor_id=admin_id(db),
            amount_minor=1000,
            reason=None,
            now=NOW,
        )
    post_event(
        app,
        event(
            "refund.failed",
            refund={
                "id": out["razorpay_refund_id"],
                "payment_id": pay_id,
                "amount": 1000,
                "notes": {"refund_request_id": request_id},
            },
        ),
    )
    assert c.get("/api/v1/billing/refund-requests").json()["items"][0]["status"] == "failed"


def test_reject_needs_reason_and_emails(db, api):
    app, _, _, _ = api
    email, uid = new_user(db)
    c, _, _ = subscribe(app, db, email)
    request_id = ask(c, our_payment_id(c)).json()["id"]
    with db.begin() as conn:
        reject_refund(
            conn,
            request_id=request_id,
            actor_id=admin_id(db),
            reason="Outside the refund policy",
            now=NOW,
        )
    mine = c.get("/api/v1/billing/refund-requests").json()["items"][0]
    assert mine["status"] == "rejected" and mine["decision_reason"] == "Outside the refund policy"
    assert "refund_rejected" in kinds(db, uid)
    item = c.get("/api/v1/billing/payments").json()["items"][0]
    assert item["refund"]["can_request"] is True  # a rejected request is not open
