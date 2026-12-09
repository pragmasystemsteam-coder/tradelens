"""Fabricated Razorpay webhook payloads, signed with a test-only secret (DD 7.5).

Shapes follow Razorpay's documented webhook bodies (``entity: event``, ``payload.<x>.entity``).
No network: the API under test uses ``integrations.fakes.razorpay.FakeRazorpay``.
"""

import hashlib
import hmac
import itertools
import json
import uuid
from datetime import timedelta

from api_support import NOW, make_app, sign_in
from plans_util import plan_code
from sqlalchemy import text

from tradelens.integrations.fakes.razorpay import FakeRazorpay

WEBHOOK_SECRET = "whsec-unit-tests-only"
_pay_ids = itertools.count(1)


def billing_app(db, **overrides):
    gateway = FakeRazorpay()
    app, clock, redis = make_app(
        db, gateway=gateway, razorpay_webhook_secret=WEBHOOK_SECRET, **overrides
    )
    return app, clock, redis, gateway


def idem():
    return {"Idempotency-Key": str(uuid.uuid4())}


def epoch(t):
    return int(t.timestamp())


def rzp_plan_id(db, seed_code, currency="INR"):
    with db.begin() as conn:
        return conn.execute(
            text("SELECT razorpay_plan_id FROM plan_prices WHERE plan_code = :p AND currency = :c"),
            {"p": plan_code(seed_code), "c": currency},
        ).scalar()


def sub_entity(sub_id, plan_id, *, start=NOW, end=None, paid_count=1, status="active"):
    end = end or start + timedelta(days=30)
    return {
        "id": sub_id,
        "entity": "subscription",
        "plan_id": plan_id,
        "status": status,
        "current_start": epoch(start),
        "current_end": epoch(end),
        "paid_count": paid_count,
        "notes": {},
    }


def payment_entity(amount, currency="INR", *, pay_id=None, status="captured", at=NOW, sub_id=None):
    return {
        "id": pay_id or f"pay_test{next(_pay_ids):08d}",
        "entity": "payment",
        "amount": amount,
        "currency": currency,
        "status": status,
        "created_at": epoch(at),
        "subscription_id": sub_id,
    }


def event(kind, *, subscription=None, payment=None, refund=None):
    payload = {}
    if subscription is not None:
        payload["subscription"] = {"entity": subscription}
    if payment is not None:
        payload["payment"] = {"entity": payment}
    if refund is not None:
        payload["refund"] = {"entity": refund}
    return {
        "entity": "event",
        "account_id": "acc_test",
        "event": kind,
        "contains": list(payload),
        "payload": payload,
        "created_at": epoch(NOW),
    }


def signed(body_obj, secret=WEBHOOK_SECRET):
    body = json.dumps(body_obj).encode()
    return body, hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def post_event(app, body_obj, event_id=None, secret=WEBHOOK_SECRET):
    from api_support import client

    body, sig = signed(body_obj, secret)
    headers = {
        "X-Razorpay-Signature": sig,
        "X-Razorpay-Event-Id": event_id or f"evt_{uuid.uuid4().hex[:14]}",
        "Content-Type": "application/json",
    }
    return client(app).post("/api/v1/webhooks/razorpay", content=body, headers=headers)


def subscribe(app, db, email, seed_code="pro_monthly", country="IN"):
    """Checkout + activation + first charge; returns (client, razorpay sub id, payment id)."""
    c = sign_in(app, email)
    r = c.post(
        "/api/v1/billing/checkout",
        headers=idem(),
        json={"plan_code": plan_code(seed_code), "billing_country": country},
    )
    assert r.status_code == 201, r.text
    rzp = r.json()["razorpay_subscription_id"]
    pid = rzp_plan_id(db, seed_code)
    entity = sub_entity(rzp, pid)
    assert post_event(app, event("subscription.activated", subscription=entity)).status_code == 200
    payment = payment_entity(r.json()["amount_minor"], sub_id=rzp)
    charged = event("subscription.charged", subscription=entity, payment=payment)
    assert post_event(app, charged).status_code == 200
    return c, rzp, payment["id"]


def sub_row(db, rzp_id):
    with db.begin() as conn:
        return dict(
            conn.execute(
                text("SELECT * FROM subscriptions WHERE razorpay_subscription_id = :r"),
                {"r": rzp_id},
            )
            .mappings()
            .one()
        )


def payment_row(db, rzp_payment_id):
    with db.begin() as conn:
        return dict(
            conn.execute(
                text("SELECT * FROM payments WHERE razorpay_payment_id = :r"), {"r": rzp_payment_id}
            )
            .mappings()
            .one()
        )
