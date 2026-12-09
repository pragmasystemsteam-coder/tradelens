"""Official rules and data health in the admin API (DD 4.7, 5.3; task 3.5b; FR-ADM-10, 11)."""

from datetime import timedelta

import pytest
from admin_support import ADMIN_OVERRIDES, new_staff, staff_signed_in
from billing_support import billing_app
from seed_api import T0
from sqlalchemy import text

pytestmark = pytest.mark.integration
REASON = "Client approved wider external pivots."


@pytest.fixture
def api(db):
    yield billing_app(db, **ADMIN_OVERRIDES)
    with db.begin() as conn:  # never leave another rule version active for later tests
        conn.execute(text("UPDATE rule_activations SET status = 'failed', error = 'test'"
                          " WHERE status IN ('pending', 'warmed')"))  # fmt: skip
        conn.execute(text("UPDATE rule_versions SET is_active = false"
                          " WHERE is_active AND version <> 'r1.0'"))  # fmt: skip
        conn.execute(
            text(
                "UPDATE rule_versions SET is_active = true WHERE version = 'r1.0'"
                " AND NOT EXISTS (SELECT 1 FROM rule_versions WHERE is_active)"
            )
        )


def staff(db, app, role="admin"):
    email, uid, secret = new_staff(db, role)
    return staff_signed_in(app, email, secret), uid


def audit_rows(db, action):
    with db.begin() as conn:
        return [dict(r) for r in conn.execute(text(
            "SELECT * FROM admin_audit_log WHERE action = :a ORDER BY id"), {"a": action}
        ).mappings()]  # fmt: skip


def test_rule_versions_list_and_detail(db, api):
    admin, _ = staff(db, api[0])
    body = admin.get("/api/admin/v1/rule-versions").json()
    active = [v for v in body["items"] if v["is_active"]]
    assert [v["version"] for v in active] == ["r1.0"]
    assert set(active[0]) >= {"version", "note", "settings_hash", "created_at", "is_active",
                              "scoring_version", "activation"}  # fmt: skip
    d = admin.get("/api/admin/v1/rule-versions/r1.0").json()
    assert d["user"]["external_pivot"] == 10 and "constants" in d
    assert d["weights"]["q_permille"] + d["weights"]["c_permille"] == 1000
    assert [p["code"] for p in d["presets"]] == ["default", "scalping", "intraday", "swing"]
    assert d["presets"][0]["settings"] == d["user"]
    assert admin.get("/api/admin/v1/rule-versions/r9.9").status_code == 404


def test_create_from_active_validates_and_is_audited(db, api):
    admin, uid = staff(db, api[0])
    bad = admin.post("/api/admin/v1/rule-versions", json={
        "version": "r1.1", "note": "x", "user": {"external_pivot": 12}})  # fmt: skip
    assert bad.status_code == 400 and bad.json()["error"]["details"]["errors"][0]["field"] == "user"
    weights = admin.post("/api/admin/v1/rule-versions", json={
        "version": "r1.1", "note": "x", "weights": {"q_permille": 700}})  # fmt: skip
    assert (
        weights.status_code == 400
        and weights.json()["error"]["details"]["errors"][0]["field"] == "weights"
    )
    bad_name = admin.post("/api/admin/v1/rule-versions", json={"version": "v2", "note": "x"})
    assert bad_name.status_code == 400
    r = admin.post("/api/admin/v1/rule-versions", json={
        "version": "r1.1", "note": "Wider pivots", "user": {"external_pivot": 15},
        "presets": {"swing": {"external_pivot": 20}}})  # fmt: skip
    assert r.status_code == 201, r.text
    made = r.json()
    assert made["is_active"] is False and made["user"]["external_pivot"] == 15
    presets = {p["code"]: p["settings"] for p in made["presets"]}
    assert presets["default"] == made["user"] and presets["swing"]["external_pivot"] == 20
    assert (
        made["settings_hash"]
        != admin.get("/api/admin/v1/rule-versions/r1.0").json()["settings_hash"]
    )
    dup = admin.post("/api/admin/v1/rule-versions", json={"version": "r1.1", "note": "x"})
    assert dup.status_code == 409
    row = audit_rows(db, "rules.create")[-1]
    assert str(row["actor_id"]) == uid and row["target_id"] == "r1.1"


def test_activate_needs_reason_one_at_a_time_and_is_audited(db, api):
    admin, _ = staff(db, api[0])
    assert (
        admin.post(
            "/api/admin/v1/rule-versions",
            json={"version": "r1.2", "note": "n", "user": {"zone_max_age": 200}},
        ).status_code
        == 201
    )
    assert admin.post("/api/admin/v1/rule-versions/r1.2/activate", json={}).status_code == 400
    assert (
        admin.post("/api/admin/v1/rule-versions/r1.0/activate", json={"reason": REASON}).status_code
        == 409
    )  # already active
    r = admin.post("/api/admin/v1/rule-versions/r1.2/activate", json={"reason": REASON})
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "pending"
    again = admin.post("/api/admin/v1/rule-versions/r1.2/activate", json={"reason": REASON})
    assert again.status_code == 409 and again.json()["error"]["code"] == "activation_open"
    listed = {v["version"]: v for v in admin.get("/api/admin/v1/rule-versions").json()["items"]}
    assert listed["r1.2"]["activation"]["status"] == "pending"
    assert listed["r1.0"]["is_active"] is True  # nothing switches until the worker warms up
    assert audit_rows(db, "rules.activate")[-1]["reason"] == REASON


def test_support_cannot_activate_rules(db, api):
    support, _ = staff(db, api[0], "support")
    for method, path, body in (
        ("get", "/api/admin/v1/rule-versions", None),
        ("get", "/api/admin/v1/rule-versions/r1.0", None),
        ("post", "/api/admin/v1/rule-versions", {"version": "r1.9", "note": "x"}),
        ("post", "/api/admin/v1/rule-versions/r1.0/activate", {"reason": REASON}),
    ):
        r = getattr(support, method)(path, **({} if body is None else {"json": body}))
        assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden", path


def test_audit_log_admin_only(db, api):
    support, _ = staff(db, api[0], "support")
    admin, _ = staff(db, api[0])
    assert support.get("/api/admin/v1/audit-log").status_code == 403
    assert admin.get("/api/admin/v1/audit-log").status_code == 200


def test_data_health_gap_history(db, api):
    support, _ = staff(db, api[0], "support")
    with db.begin() as conn:
        conn.execute(text(
            "INSERT INTO data_gaps (instrument, timeframe, gap_from, gap_to, detected_at,"
            " filled_at) VALUES ('NZD_USD', '15m', :a, :b, :b, :c), ('NZD_USD', '15m', :d, :e,"
            " :e, NULL)"), {"a": T0, "b": T0 + timedelta(minutes=30),
                             "c": T0 + timedelta(minutes=40), "d": T0 + timedelta(hours=2),
                             "e": T0 + timedelta(hours=3)})  # fmt: skip
    grid = support.get("/api/admin/v1/data-health").json()
    assert grid["timeframes"] == ["5m", "15m", "1h", "4h", "1d"]
    assert len(grid["items"]) == 11
    nzdusd = next(i for i in grid["items"] if i["instrument"] == "NZD_USD")
    cell = next(s for s in nzdusd["series"] if s["timeframe"] == "15m")
    assert set(cell) >= {"timeframe", "status", "last_candle", "delay_seconds", "open_gaps"}
    assert cell["open_gaps"] == 1
    hist = support.get("/api/admin/v1/data-health/NZD_USD/15m").json()
    assert [g["filled_at"] is None for g in hist["gaps"]] == [True, False]  # newest first
    assert hist["gaps"][1]["minutes"] == 30
    assert support.get("/api/admin/v1/data-health/NOPE/15m").status_code == 404
    assert support.get("/api/admin/v1/data-health/NZD_USD/2h").status_code in (400, 404, 422)
