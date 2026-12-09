"""Alert rules, history and in-app notifications over HTTP (DD 4.2, 7.4, 7.6; task 3.7).

Covers FR-ALERT-01, 02, 05..08, NFR-10. Delivery itself is in ``test_alerts_eval.py``.
"""

import pytest
from api_support import make_app, new_user, sign_in
from seed_api import T0, set_status
from sqlalchemy import text

pytestmark = pytest.mark.integration

RULE = {"template": "setup_confirmed", "instruments": ["EUR_USD"], "timeframe": "1h"}


def client_for(db, plan=None):
    app, _, _ = make_app(db)
    email, uid = new_user(db, plan=plan)
    return sign_in(app, email), uid


def test_create_list_defaults_and_limits(db):
    c, _ = client_for(db)
    r = c.post("/api/v1/alerts", json=RULE)
    assert r.status_code == 201, r.text
    rule = r.json()
    assert rule["min_score"] == 60 and rule["cooldown_minutes"] == 15
    assert rule["direction"] is None and rule["paused"] is False
    assert rule["profile_version_id"] is None and rule["inactive_reason"] is None
    body = c.get("/api/v1/alerts").json()
    assert body["limits"] == {"max_alert_rules": 3, "active": 1}
    assert [x["id"] for x in body["items"]] == [rule["id"]]


def test_validation(db):
    c, _ = client_for(db, "pro_monthly")
    bad = [
        {**RULE, "template": "price_cross"},
        {**RULE, "instruments": []},
        {**RULE, "instruments": ["NOPE"]},
        {**RULE, "timeframe": "5m"},
        {**RULE, "direction": "up"},
        {**RULE, "min_score": 101},
        {**RULE, "cooldown_minutes": 1441},
        {**RULE, "extra": 1},
    ]
    for body in bad:
        r = c.post("/api/v1/alerts", json=body)
        assert r.status_code in (400, 404, 422), (body, r.status_code)
        assert r.json()["error"]["code"] in ("validation_error", "not_found"), body
    dup = c.post("/api/v1/alerts", json={**RULE, "instruments": ["EUR_USD", "EUR_USD"]})
    assert dup.status_code == 201 and dup.json()["instruments"] == ["EUR_USD"]


def test_free_commodity_403_and_fourth_rule_403(db):
    c, _ = client_for(db)
    r = c.post("/api/v1/alerts", json={**RULE, "instruments": ["XAU_USD"]})
    assert r.status_code == 403 and r.json()["error"]["details"]["limit_key"] == "asset_classes"
    for _ in range(3):
        assert c.post("/api/v1/alerts", json=RULE).status_code == 201
    r = c.post("/api/v1/alerts", json=RULE)
    assert r.status_code == 403 and r.json()["error"]["details"]["limit_key"] == "max_alert_rules"


def test_paused_rules_do_not_count_and_resume_rechecks(db):
    c, _ = client_for(db)
    ids = [c.post("/api/v1/alerts", json=RULE).json()["id"] for _ in range(3)]
    p = c.patch(f"/api/v1/alerts/{ids[0]}", json={"paused": True})
    assert p.status_code == 200 and p.json()["paused"] is True
    assert c.get("/api/v1/alerts").json()["limits"]["active"] == 2
    fourth = c.post("/api/v1/alerts", json=RULE)
    assert fourth.status_code == 201
    r = c.patch(f"/api/v1/alerts/{ids[0]}", json={"paused": False})
    assert r.status_code == 403 and r.json()["error"]["code"] == "plan_required"
    assert c.delete(f"/api/v1/alerts/{fourth.json()['id']}").status_code == 204
    assert c.patch(f"/api/v1/alerts/{ids[0]}", json={"paused": False}).status_code == 200


def test_edit_fields(db):
    c, _ = client_for(db, "pro_monthly")
    rid = c.post("/api/v1/alerts", json=RULE).json()["id"]
    r = c.patch(f"/api/v1/alerts/{rid}", json={"instruments": ["GBP_USD", "XAU_USD"],
                                               "min_score": 75, "direction": "bear",
                                               "cooldown_minutes": 60})  # fmt: skip
    assert r.status_code == 200, r.text
    got = c.get(f"/api/v1/alerts/{rid}").json()
    assert got["instruments"] == ["GBP_USD", "XAU_USD"] and got["min_score"] == 75
    assert got["direction"] == "bear" and got["cooldown_minutes"] == 60
    assert c.patch(f"/api/v1/alerts/{rid}", json={"direction": None}).json()["direction"] is None


def test_cross_user_alert_404(db):
    c1, _ = client_for(db)
    c2, _ = client_for(db)
    rid = c1.post("/api/v1/alerts", json=RULE).json()["id"]
    assert c2.get(f"/api/v1/alerts/{rid}").status_code == 404
    assert c2.patch(f"/api/v1/alerts/{rid}", json={"paused": True}).status_code == 404
    assert c2.delete(f"/api/v1/alerts/{rid}").status_code == 404
    assert c2.get("/api/v1/alerts/not-a-uuid").status_code == 404
    assert c1.get(f"/api/v1/alerts/{rid}").json()["paused"] is False


def test_data_delayed_shows_suspended_instruments(db):
    c, _ = client_for(db)
    with db.begin() as conn:
        set_status(conn, "AUD_USD", "delayed", T0)
    rid = c.post("/api/v1/alerts", json={**RULE, "instruments": ["AUD_USD", "NZD_USD"]}).json()
    got = next(x for x in c.get("/api/v1/alerts").json()["items"] if x["id"] == rid["id"])
    assert got["suspended_instruments"] == ["AUD_USD"]
    with db.begin() as conn:
        set_status(conn, "AUD_USD", "ok", T0)


def test_suspended_after_downgrade_shows_reason(db):
    c, _uid = client_for(db)
    rid = c.post("/api/v1/alerts", json=RULE).json()["id"]
    with db.begin() as conn:
        conn.execute(text("UPDATE alert_rules SET suspended_reason = 'plan_assets' WHERE id = :i"),
                     {"i": rid})  # fmt: skip
    got = c.get(f"/api/v1/alerts/{rid}").json()
    assert got["inactive_reason"] == "plan_assets"
    assert c.get("/api/v1/alerts").json()["limits"]["active"] == 0


def test_profile_rule_rules(db):
    c, _ = client_for(db, "pro_monthly")
    vid = c.post("/api/v1/profiles", json={"name": "Alerts", "base_preset": "default",
                                            "settings": {}}).json()["id"]  # fmt: skip
    ok = c.post("/api/v1/alerts", json={**RULE, "template": "enter_ob", "min_score": 0,
                                         "profile_version_id": vid})  # fmt: skip
    assert ok.status_code == 201 and ok.json()["profile_version_id"] == vid
    assert ok.json()["profile"] == {"id": ok.json()["profile"]["id"], "name": "Alerts",
                                    "version": 1}  # fmt: skip
    # setups and scores exist only for official settings (FR-CUST-04)
    r = c.post("/api/v1/alerts", json={**RULE, "profile_version_id": vid})
    assert r.status_code == 400
    assert r.json()["error"]["details"]["errors"][0]["field"] == "profile_version_id"


def test_history_survives_rule_deletion(db):
    c, uid = client_for(db)
    rid = c.post("/api/v1/alerts", json=RULE).json()["id"]
    with db.begin() as conn:
        conn.execute(text(
            "INSERT INTO alert_deliveries (rule_id, rule_snapshot, user_id, instrument, timeframe,"
            " direction, event_kind, event_ref, channel, status, summary, created_at, sent_at)"
            " VALUES (:r, CAST(:snap AS jsonb), :u, 'EUR_USD', '1h', 'bull', 'setup_confirmed',"
            " 'x1', 'in_app', 'sent', 'EUR/USD 1H: bullish setup confirmed, score 72', now(),"
            " now())"), {"r": rid, "u": uid,
                         "snap": '{"template": "setup_confirmed", "timeframe": "1h"}'})  # fmt: skip
    assert c.delete(f"/api/v1/alerts/{rid}").status_code == 204
    items = c.get("/api/v1/alerts/history").json()["items"]
    assert len(items) == 1
    h = items[0]
    assert h["rule"]["deleted"] is True and h["rule"]["template"] == "setup_confirmed"
    assert h["channel"] == "in_app" and h["status"] == "sent"
    assert h["event"]["summary"].startswith("EUR/USD 1H")


def test_notifications_list_read_and_read_all(db):
    c, uid = client_for(db)
    with db.begin() as conn:
        for n in range(3):
            conn.execute(
                text(
                    "INSERT INTO notifications (user_id, title, body, link) VALUES"
                    " (:u, :t, 'b', '/alerts/history')"
                ),
                {"u": uid, "t": f"N{n}"},
            )
    body = c.get("/api/v1/notifications").json()
    assert body["unread_count"] == 3 and next(n["title"] for n in body["items"]) == "N2"
    assert c.get("/api/v1/me").json()["unread_notifications"] == 3
    first = body["items"][0]["id"]
    assert c.post(f"/api/v1/notifications/{first}/read").status_code == 200
    assert c.get("/api/v1/notifications?unread=1").json()["unread_count"] == 2
    assert len(c.get("/api/v1/notifications?unread=1").json()["items"]) == 2
    assert c.post("/api/v1/notifications/read-all").json() == {"unread_count": 0}
    assert c.post("/api/v1/notifications/999999999/read").status_code == 404
    other, _ = client_for(db)
    assert other.post(f"/api/v1/notifications/{first}/read").status_code == 404
