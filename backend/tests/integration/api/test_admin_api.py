"""Admin access, roles, customers, refunds and the audit log (DD 4.1, 4.7; tasks 3.5a, 3.6)."""

import time

import jwt
import pytest
from admin_support import (
    ADMIN_OVERRIDES,
    admin_client,
    admin_login,
    new_staff,
    staff_signed_in,
)
from api_support import NOW, client, make_app, new_user, sign_in
from billing_support import billing_app, event, idem, post_event, sub_row, subscribe
from cryptography.hazmat.primitives.asymmetric import rsa
from plans_util import plan_code
from sqlalchemy import text

pytestmark = pytest.mark.integration
REASON = "Customer says the plan does not fit their broker."


@pytest.fixture
def api(db):
    return billing_app(db, **ADMIN_OVERRIDES)


def audit_rows(db, action):
    with db.begin() as conn:
        return [
            dict(r)
            for r in conn.execute(
                text("SELECT * FROM admin_audit_log WHERE action = :a ORDER BY id"), {"a": action}
            ).mappings()
        ]


# ---------------------------------------------------------------- sign-in and sessions


def test_totp_required(db, api):
    """Password alone is not enough; one message for any wrong part (DD 4.1)."""
    app, _, _, _ = api
    email, _, secret = new_staff(db)
    c = admin_client(app)
    no_code = c.post(
        "/api/admin/v1/auth/login",
        json={"email": email, "password": "correct horse battery", "totp_code": "000000"},
    )
    assert no_code.status_code == 401
    assert no_code.json()["error"]["code"] == "invalid_credentials"
    bad_pw = admin_login(app, email, secret, password="wrong password")[1]
    assert bad_pw.json()["error"]["message"] == no_code.json()["error"]["message"]
    no_secret_email, _, _ = new_staff(db, with_totp=False)
    r = c.post(
        "/api/admin/v1/auth/login",
        json={"email": no_secret_email, "password": "correct horse battery", "totp_code": "123456"},
    )
    assert r.status_code == 401
    ok_client, ok = admin_login(app, email, secret)
    assert ok.status_code == 200 and ok.json()["user"]["role"] == "admin"
    assert ok_client.get("/api/admin/v1/me").json()["user"]["email"] == email
    assert len(audit_rows(db, "admin.login")) >= 1


def test_customer_cannot_sign_in_to_admin(db, api):
    app, _, _, _ = api
    email, _ = new_user(db)
    r = admin_client(app).post(
        "/api/admin/v1/auth/login",
        json={"email": email, "password": "correct horse battery", "totp_code": "123456"},
    )
    assert r.status_code == 401


def test_customer_cookie_on_admin_401_and_reverse(db, api):
    """Customer cookies are never valid on admin routes, and the reverse (DD 4.1)."""
    app, _, _, _ = api
    customer = sign_in(app, new_user(db)[0])
    assert customer.get("/api/admin/v1/me").status_code == 401
    token = customer.cookies.get("__Host-tl_session")
    forged = admin_client(app)
    forged.cookies.set("__Host-tl_admin", token)
    assert forged.get("/api/admin/v1/me").status_code == 401
    email, _, secret = new_staff(db)
    staff = staff_signed_in(app, email, secret)
    assert staff.get("/api/v1/me").status_code == 401
    other = client(app)
    other.cookies.set("__Host-tl_session", staff.cookies.get("__Host-tl_admin"))
    assert other.get("/api/v1/me").status_code == 401


def test_admin_session_8_hours_absolute(db, api):
    app, clock, _, _ = api
    email, _, secret = new_staff(db)
    c = staff_signed_in(app, email, secret)
    clock.now = NOW.replace(hour=19, minute=59)
    assert c.get("/api/admin/v1/me").status_code == 200
    clock.now = NOW.replace(hour=20, minute=0, second=1)
    assert c.get("/api/admin/v1/me").status_code == 401
    clock.now = NOW


def test_admin_posts_need_admin_origin_and_csrf(db, api):
    app, _, _, _ = api
    email, _, secret = new_staff(db)
    c = staff_signed_in(app, email, secret)
    c.headers.pop("X-CSRF-Token")
    assert c.post("/api/admin/v1/auth/logout").status_code == 403
    other_email, _, other_secret = new_staff(db)  # a code works once
    wrong = staff_signed_in(app, other_email, other_secret)
    wrong.headers["Origin"] = "https://app.test"
    assert wrong.post("/api/admin/v1/auth/logout").status_code == 403


# ---------------------------------------------------------------- Cloudflare Access


TEAM, AUD, KID = "team.example.com", "a" * 64, "test-kid-1"


@pytest.fixture
def access(db):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    jwks = {"keys": [{**jwk, "kid": KID, "alg": "RS256", "use": "sig"}]}
    app, _, _ = make_app(
        db,
        jwks=lambda: jwks,
        cf_access_enabled=True,
        cf_access_team_domain=TEAM,
        cf_access_aud=AUD,
        **ADMIN_OVERRIDES,
    )

    def token(email, aud=AUD, exp=None, signer=key):
        claims = {
            "email": email,
            "aud": aud,
            "iss": f"https://{TEAM}",
            "exp": exp or int(time.time()) + 600,
            "iat": int(time.time()),
        }
        return jwt.encode(claims, signer, algorithm="RS256", headers={"kid": KID})

    return app, token


def test_access_jwt_required(db, access):
    """With Access on, no token, a wrong audience, an expired or foreign-signed token is 401."""
    app, token = access
    email, _, secret = new_staff(db)
    assert admin_login(app, email, secret)[1].status_code == 401  # no Access header
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    for bad in (
        token(email, aud="b" * 64),
        token(email, exp=int(time.time()) - 60),
        token(email, signer=other_key),
        "not-a-jwt",
    ):
        r = admin_login(app, email, secret, headers={"Cf-Access-Jwt-Assertion": bad})[1]
        assert r.status_code == 401
    good = {"Cf-Access-Jwt-Assertion": token(email)}
    c = staff_signed_in(app, email, secret, headers=good)
    assert c.get("/api/admin/v1/me").status_code == 200
    c.headers.pop("Cf-Access-Jwt-Assertion")
    assert c.get("/api/admin/v1/me").status_code == 401  # checked on every request


def test_access_email_must_match_session(db, access):
    app, token = access
    email, _, secret = new_staff(db)
    other, _, _ = new_staff(db)
    r = admin_login(app, email, secret, headers={"Cf-Access-Jwt-Assertion": token(other)})[1]
    assert r.status_code == 401
    c = staff_signed_in(app, email, secret, headers={"Cf-Access-Jwt-Assertion": token(email)})
    c.headers["Cf-Access-Jwt-Assertion"] = token(other)
    assert c.get("/api/admin/v1/me").status_code == 401


# ---------------------------------------------------------------- customers and plans


def test_customer_search_and_detail(db, api):
    app, _, _, _ = api
    email, uid = new_user(db)
    _, _, _ = subscribe(app, db, email)
    s_email, _, s_secret = new_staff(db, "support")
    support = staff_signed_in(app, s_email, s_secret)
    assert support.get("/api/admin/v1/customers?email=ab").status_code == 400  # 3+ chars
    found = support.get(f"/api/admin/v1/customers?email={email[:8]}").json()["items"]
    assert any(c["id"] == uid for c in found)
    assert support.get("/api/admin/v1/customers?email=%25%25%25").json()["items"] == []
    detail = support.get(f"/api/admin/v1/customers/{uid}").json()
    assert detail["plan"]["code"] == plan_code("pro_monthly")
    assert detail["payments"][0]["currency"] == "INR"
    assert detail["subscriptions"][0]["status"] == "active"
    assert support.get("/api/admin/v1/customers/not-a-uuid").status_code == 404
    plans = support.get("/api/admin/v1/plans").json()["items"]
    founder = next(p for p in plans if p["founder"])
    assert founder["founder"]["cap"] == 100
    assert "plan_" not in str(plans)


def test_support_cannot_change_plan(db, api):
    """FR-ADM-02: Support gets 403 on every Admin action."""
    app, _, _, _ = api
    _, uid = new_user(db)
    email, _, secret = new_staff(db, "support")
    support = staff_signed_in(app, email, secret)
    body = {"plan_code": plan_code("pro_monthly"), "reason": "Goodwill"}
    r = support.post(f"/api/admin/v1/customers/{uid}/plan", headers=idem(), json=body)
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    assert support.get("/api/admin/v1/audit-log").status_code == 403


def test_plan_change_audited(db, api):
    """FR-ADM-04: a manual plan with a required reason, audited, cache cleared."""
    app, _, _redis, gateway = api
    email, uid = new_user(db)
    c_customer, rzp, _ = subscribe(app, db, email)
    a_email, a_uid, a_secret = new_staff(db)
    admin = staff_signed_in(app, a_email, a_secret)
    body = {"plan_code": plan_code("pro_annual"), "reason": "Goodwill after outage"}
    live = admin.post(f"/api/admin/v1/customers/{uid}/plan", headers=idem(), json=body)
    assert live.status_code == 409 and live.json()["error"]["code"] == "subscription_active"
    no_reason = admin.post(
        f"/api/admin/v1/customers/{uid}/plan",
        headers=idem(),
        json={"plan_code": plan_code("pro_annual")},
    )
    assert no_reason.status_code == 400
    r = admin.post(
        f"/api/admin/v1/customers/{uid}/plan",
        headers=idem(),
        json={**body, "cancel_razorpay": True},
    )
    assert r.status_code == 200, r.text
    assert ("cancel_subscription", {"subscription_id": rzp, "at_cycle_end": False}) in gateway.calls
    assert sub_row(db, rzp)["status"] == "expired"
    assert c_customer.get("/api/v1/me").json()["plan"]["code"] == plan_code("pro_annual")
    row = audit_rows(db, "plan.change")[-1]
    assert (str(row["actor_id"]), str(row["customer_id"])) == (a_uid, uid)
    assert row["reason"] == "Goodwill after outage"
    log = admin.get(f"/api/admin/v1/audit-log?action=plan.change&target={uid}").json()
    assert log["items"][0]["actor"] == a_email and log["items"][0]["customer"]["id"] == uid


def test_audit_log_is_insert_only(db, api):
    with pytest.raises(Exception), db.begin() as conn:  # noqa: B017 - trigger raises
        conn.execute(text("UPDATE admin_audit_log SET reason = 'x'"))


# ---------------------------------------------------------------- refunds (task 3.6)


def test_support_records_admin_decides(db, api):
    """E2E-6 at the API: Support records, Admin approves, the audit log shows both."""
    app, _, _, gateway = api
    email, uid = new_user(db)
    _, rzp, pay_id = subscribe(app, db, email)
    s_email, _, s_secret = new_staff(db, "support")
    a_email, _, a_secret = new_staff(db, "admin")
    support = staff_signed_in(app, s_email, s_secret)
    admin = staff_signed_in(app, a_email, a_secret)
    payment_id = admin.get(f"/api/admin/v1/customers/{uid}").json()["payments"][0]["id"]
    recorded = support.post(
        "/api/admin/v1/refunds",
        headers=idem(),
        json={"payment_id": payment_id, "reason": REASON, "amount_minor": 50000},
    )
    assert recorded.status_code == 201, recorded.text
    rid = recorded.json()["id"]
    queue = support.get("/api/admin/v1/refunds?status=requested").json()["items"]
    item = next(q for q in queue if q["id"] == rid)
    assert item["within_policy"] is True and item["requested_by"] == s_email
    denied = support.post(
        f"/api/admin/v1/refunds/{rid}/approve", headers=idem(), json={"amount_minor": 50000}
    )
    assert denied.status_code == 403
    key = idem()
    ok = admin.post(
        f"/api/admin/v1/refunds/{rid}/approve", headers=key, json={"amount_minor": 50000}
    )
    again = admin.post(
        f"/api/admin/v1/refunds/{rid}/approve", headers=key, json={"amount_minor": 50000}
    )
    assert ok.status_code == again.status_code == 200 and ok.json() == again.json()
    assert ok.json()["access_outcome"] == "kept_until_period_end"
    assert gateway.names().count("create_refund") == 1
    twice = admin.post(
        f"/api/admin/v1/refunds/{rid}/approve", headers=idem(), json={"amount_minor": 50000}
    )
    assert twice.status_code == 409
    assert [
        r["action"] for r in admin.get(f"/api/admin/v1/audit-log?target={rid}").json()["items"]
    ] == ["refund.approve", "refund.record"]
    post_event(
        app,
        event(
            "refund.processed",
            refund={
                "id": ok.json()["razorpay_refund_id"],
                "payment_id": pay_id,
                "amount": 50000,
                "notes": {"refund_request_id": rid},
            },
        ),
    )
    assert admin.get(f"/api/admin/v1/refunds/{rid}").json()["status"] == "completed"
    assert sub_row(db, rzp)["cancel_at_period_end"] is True


def test_reject_requires_reason_and_is_audited(db, api):
    app, _, _, _ = api
    email, _ = new_user(db)
    c, _, _ = subscribe(app, db, email)
    pid = c.get("/api/v1/billing/payments").json()["items"][0]["id"]
    rid = c.post(
        "/api/v1/billing/refund-requests",
        headers=idem(),
        json={"payment_id": pid, "reason": REASON},
    ).json()["id"]
    a_email, _, a_secret = new_staff(db)
    admin = staff_signed_in(app, a_email, a_secret)
    empty = admin.post(f"/api/admin/v1/refunds/{rid}/reject", headers=idem(), json={})
    assert empty.status_code == 400
    r = admin.post(
        f"/api/admin/v1/refunds/{rid}/reject",
        headers=idem(),
        json={"reason": "Outside the refund policy"},
    )
    assert r.status_code == 200
    assert audit_rows(db, "refund.reject")[-1]["reason"] == "Outside the refund policy"
    assert c.get("/api/v1/billing/refund-requests").json()["items"][0]["status"] == "rejected"


def test_totp_code_works_once(db, api):
    """Security review: a code cannot be replayed within its 90-second window."""
    app, _, _, _ = api
    email, _, secret = new_staff(db)
    assert admin_login(app, email, secret)[1].status_code == 200
    assert admin_login(app, email, secret)[1].status_code == 401


def test_manual_period_end_capped(db, api):
    app, _, _, _ = api
    _, uid = new_user(db)
    a_email, _, a_secret = new_staff(db)
    admin = staff_signed_in(app, a_email, a_secret)
    r = admin.post(f"/api/admin/v1/customers/{uid}/plan", headers=idem(),
                   json={"plan_code": plan_code("pro_monthly"), "reason": "Long goodwill",
                         "period_end": "2036-01-01T00:00:00Z"})  # fmt: skip
    assert r.status_code == 400


def test_customer_list_plan_and_detail_activity(db, api):
    """Day 9 (report issue 16): plan column in the list, activity on the customer page."""
    app, _, _, _ = api
    email, uid = new_user(db)
    a_email, _, a_secret = new_staff(db)
    admin = staff_signed_in(app, a_email, a_secret)
    found = admin.get(f"/api/admin/v1/customers?email={email[:8]}").json()["items"]
    me = next(c for c in found if c["id"] == uid)
    assert me["plan"]["code"] == plan_code("free")
    body = {"plan_code": plan_code("pro_monthly"), "reason": "Demo account for review"}
    assert admin.post(f"/api/admin/v1/customers/{uid}/plan", headers=idem(),
                      json=body).status_code == 200  # fmt: skip
    found = admin.get(f"/api/admin/v1/customers?email={email[:8]}").json()["items"]
    assert next(c for c in found if c["id"] == uid)["plan"]["code"] == plan_code("pro_monthly")
    activity = admin.get(f"/api/admin/v1/customers/{uid}").json()["activity"]
    assert activity[0]["action"] == "plan.change"
    assert activity[0]["actor"] == a_email and activity[0]["reason"] == "Demo account for review"
    assert "." not in activity[0]["at"][:19]  # no microseconds
    s_email, _, s_secret = new_staff(db, "support")
    support = staff_signed_in(app, s_email, s_secret)
    assert support.get(f"/api/admin/v1/customers/{uid}").json()["activity"] is None
