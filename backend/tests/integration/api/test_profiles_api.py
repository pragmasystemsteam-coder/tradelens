"""Presets and custom profiles (DD 4.2, 7.6; task 3.7; FR-CUST-01..08, NFR-10)."""

import pytest
from api_support import make_app, new_user, sign_in
from sqlalchemy import text

pytestmark = pytest.mark.integration

BASE = {"internal_pivot": None, "external_pivot": 10, "fvg_min_m": 0, "eq_tol_m": 100,
        "displacement": "normal", "zone_max_age": 100, "zone_max_retests": 3,
        "counter_trend": "warn"}  # fmt: skip


def pro(db):
    app, _, _ = make_app(db)
    email, uid = new_user(db, plan="pro_monthly")
    return sign_in(app, email), uid


def new_profile(c, name="P", preset="default", **settings):
    r = c.post("/api/v1/profiles", json={"name": name, "base_preset": preset,
                                          "settings": settings})  # fmt: skip
    assert r.status_code == 201, r.text
    return r.json()


def test_presets_list_schema_and_rule_version(db):
    app, _, _ = make_app(db)
    c = sign_in(app, new_user(db)[0])
    body = c.get("/api/v1/presets").json()
    assert body["rule_version"] == "r1.0"
    assert [p["code"] for p in body["presets"]] == ["default", "scalping", "intraday", "swing"]
    assert body["schema"]["external_pivot"] == {"allowed": [8, 10, 15, 20], "mode": "basic"}
    assert body["schema"]["fvg_min_m"]["mode"] == "advanced"
    assert "weights" not in body["schema"]


def test_free_has_no_profiles(db):
    app, _, _ = make_app(db)
    c = sign_in(app, new_user(db)[0])
    r = c.get("/api/v1/profiles")
    assert r.status_code == 403 and r.json()["error"]["code"] == "plan_required"
    r = c.post("/api/v1/profiles", json={"name": "Mine", "base_preset": "default", "settings": {}})
    assert r.status_code == 403


def test_create_profile_v1_full_snapshot(db):
    c, _ = pro(db)
    v1 = new_profile(c, "Tight swings", external_pivot=8)
    assert v1["version"] == 1 and v1["settings"] == {**BASE, "external_pivot": 8}
    assert len(v1["settings_hash"]) == 64
    listed = c.get("/api/v1/profiles").json()
    assert listed["limits"] == {"max_profiles": 3, "used": 1}
    assert listed["items"][0]["name"] == "Tight swings"
    assert listed["items"][0]["latest_version"]["version"] == 1


def test_only_listed_values_saved(db):
    c, _ = pro(db)
    r = c.post("/api/v1/profiles", json={"name": "Bad", "base_preset": "default",
                                          "settings": {"external_pivot": 9}})  # fmt: skip
    assert r.status_code == 400
    assert r.json()["error"]["details"]["errors"][0]["field"] == "settings.external_pivot"
    r = c.post("/api/v1/profiles", json={"name": "Bad", "base_preset": "nope", "settings": {}})
    assert r.status_code == 400
    assert c.get("/api/v1/profiles").json()["items"] == []


def test_no_weights_field(db):
    c, _ = pro(db)
    for extra in ({"weights": {"q_permille": 1000}}, {"q_permille": 900}, {"bos_buffer_m": 5}):
        r = c.post("/api/v1/profiles", json={"name": "W", "base_preset": "default",
                                              "settings": extra})  # fmt: skip
        assert r.status_code == 400, extra
    r = c.post("/api/v1/profiles", json={"name": "W", "base_preset": "default", "settings": {},
                                          "weights": {}})  # fmt: skip
    assert r.status_code in (400, 422)


def test_version_immutable_and_history(db):
    c, _ = pro(db)
    pid = new_profile(c, "P", "swing")["profile_id"]
    r = c.post(f"/api/v1/profiles/{pid}/versions", json={"settings": {"displacement": "strong"}})
    assert r.status_code == 201
    v2 = r.json()
    assert v2["version"] == 2 and v2["settings"]["displacement"] == "strong"
    assert v2["settings"]["external_pivot"] == 15  # merged over v1 (swing)
    detail = c.get(f"/api/v1/profiles/{pid}").json()
    assert [v["version"] for v in detail["versions"]] == [2, 1]
    assert detail["versions"][1]["settings"]["displacement"] == "normal"
    with db.begin() as conn, pytest.raises(Exception):  # noqa: B017 - trigger
        conn.execute(text("UPDATE profile_versions SET settings = '{}' WHERE profile_id = :p"),
                     {"p": pid})  # fmt: skip


def test_max_profiles_and_duplicate_name(db):
    c, _ = pro(db)
    for n in ("A", "B", "C"):
        new_profile(c, n)
    r = c.post("/api/v1/profiles", json={"name": "D", "base_preset": "default", "settings": {}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "plan_limit"


def test_duplicate_name_conflict(db):
    c, _ = pro(db)
    new_profile(c, "Same")
    r = c.post("/api/v1/profiles", json={"name": "Same", "base_preset": "default", "settings": {}})
    assert r.status_code == 409


def test_cross_user_profile_version_404(db):
    c1, _ = pro(db)
    c2, _ = pro(db)
    made = new_profile(c1, "Mine")
    pid, vid = made["profile_id"], made["id"]
    assert c2.get(f"/api/v1/profiles/{pid}").status_code == 404
    assert c2.post(f"/api/v1/profiles/{pid}/versions", json={"settings": {}}).status_code == 404
    assert c2.delete(f"/api/v1/profiles/{pid}").status_code == 404
    assert c2.get(f"/api/v1/charts/EUR_USD/1h?profile_version_id={vid}").status_code == 404
    r = c2.post("/api/v1/alerts", json={"template": "enter_ob", "instruments": ["EUR_USD"],
                                         "timeframe": "1h", "min_score": 0,
                                         "profile_version_id": vid})  # fmt: skip
    assert r.status_code == 404
    assert c2.get("/api/v1/profiles/not-a-uuid").status_code == 404


def test_move_alerts_optional_and_delete_in_use(db):
    c, _ = pro(db)
    made = new_profile(c, "Movable")
    pid, v1 = made["profile_id"], made["id"]
    rule = c.post("/api/v1/alerts", json={"template": "enter_fvg", "instruments": ["EUR_USD"],
                                           "timeframe": "1h", "min_score": 0,
                                           "profile_version_id": v1})  # fmt: skip
    assert rule.status_code == 201, rule.text
    rid = rule.json()["id"]
    v2 = c.post(f"/api/v1/profiles/{pid}/versions", json={"settings": {"eq_tol_m": 200}}).json()
    assert v2["linked_alerts"] == 1
    # not moved by default: the rule stays pinned to v1 (FR-CUST-05)
    assert c.get(f"/api/v1/alerts/{rid}").json()["profile_version_id"] == v1
    moved = c.post(f"/api/v1/profiles/{pid}/versions/2/move-alerts", json={"from_version": 1})
    assert moved.status_code == 200 and moved.json() == {"moved": 1}
    assert c.get(f"/api/v1/alerts/{rid}").json()["profile_version_id"] == v2["id"]
    r = c.delete(f"/api/v1/profiles/{pid}")
    assert r.status_code == 409 and r.json()["error"]["code"] == "profile_in_use"
    assert c.delete(f"/api/v1/alerts/{rid}").status_code == 204
    assert c.delete(f"/api/v1/profiles/{pid}").status_code == 204
    assert c.get("/api/v1/profiles").json()["limits"]["used"] == 0


def test_custom_chart_label_and_hash(db):
    c, _ = pro(db)
    made = new_profile(c, "Chart", external_pivot=20)
    r = c.get(f"/api/v1/charts/EUR_USD/1h?profile_version_id={made['id']}")
    assert r.status_code == 200, r.text
    s = r.json()["settings"]
    assert s["kind"] == "custom" and s["profile_version_id"] == made["id"]
    assert s["settings_hash"] == made["settings_hash"]
    assert s["profile_name"] == "Chart" and s["profile_version"] == 1
    assert r.json()["setups"] == []  # setups exist only for official settings


def test_scanner_never_custom(db):
    c, _ = pro(db)
    made = new_profile(c, "Scan", external_pivot=20)
    plain = c.get("/api/v1/setups").json()
    with_profile = c.get(f"/api/v1/setups?profile_version_id={made['id']}&preset=swing")
    assert with_profile.status_code == 200
    assert with_profile.json()["items"] == plain["items"]
