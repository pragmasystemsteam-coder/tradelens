"""Alert evaluation after a candle close (DD 7.6; task 3.7; FR-ALERT-01..05, 08).

``evaluate_close`` reads what the close stored (setups, revisions, zone transitions) for the
instrument and the timeframes stepped, and delivers to every matching active rule: one
in-app notification and one queued e-mail, at most once per event per rule.
"""

import json
from datetime import timedelta

import pytest
from api_support import new_user
from seed_api import T0, hexid, insert_setup, official_hash
from sqlalchemy import text

from tradelens.modules.alerts.public import evaluate_close

pytestmark = pytest.mark.integration
NOW = T0 + timedelta(seconds=40)


def add_rule(db, uid, **fields):
    row = {"template": "setup_confirmed", "instruments": ["EUR_USD"], "timeframe": "1h",
           "direction": None, "min_score": 60, "cooldown_minutes": 15, "paused": False,
           "watermark_time": T0 - timedelta(days=1), **fields}  # fmt: skip
    with db.begin() as conn:
        return str(conn.execute(text(
            "INSERT INTO alert_rules (user_id, template, instruments, timeframe, direction,"
            " min_score, cooldown_minutes, paused, watermark_time) VALUES (:u, :template,"
            " :instruments, :timeframe, :direction, :min_score, :cooldown_minutes, :paused,"
            " :watermark_time) RETURNING id"), {"u": uid, **row}).scalar_one())  # fmt: skip


def run(db, instrument="EUR_USD", tf="1h", close=T0, now=NOW):
    with db.begin() as conn:
        return evaluate_close(conn, instrument, [(tf, close)], now)


def deliveries(db, rule_id):
    with db.connect() as conn:
        rows = conn.execute(text("SELECT channel, status, reason, event_kind, summary,"
                                 " email_outbox_id FROM alert_deliveries WHERE rule_id = :r"
                                 " ORDER BY id"), {"r": rule_id}).mappings()  # fmt: skip
        return [dict(r) for r in rows]


def user(db, plan=None):
    return new_user(db, plan=plan)[1]


def transition(db, zone_id, state, when):
    with db.begin() as conn:
        conn.execute(text("INSERT INTO zone_transitions (zone_id, state, candle_time) VALUES"
                          " (:z, :s, :t)"), {"z": zone_id, "s": state, "t": when})  # fmt: skip
        conn.execute(text("UPDATE zones SET state = :s, state_time = :t WHERE id = :z"),
                     {"z": zone_id, "s": state, "t": when})  # fmt: skip


def zone_of(db, setup_id):
    with db.connect() as conn:
        return conn.execute(text("SELECT ob_zone_id FROM setups WHERE id = :s"),
                            {"s": setup_id}).scalar_one()  # fmt: skip


@pytest.fixture
def clean(db):
    with db.begin() as conn:
        conn.execute(text("DELETE FROM alert_deliveries"))
        conn.execute(text("DELETE FROM alert_rules"))
        conn.execute(text("DELETE FROM notifications"))
    return db


def test_setup_confirmed_fires_once_with_notification_and_email(clean):
    db = clean
    uid = user(db)
    rid = add_rule(db, uid)
    with db.begin() as conn:
        sid = insert_setup(conn, "EUR_USD", "1h", "bull", 72, confirm_time=T0)
    fired = run(db)
    assert [f.user_id for f in fired] == [uid]
    assert fired[0].link == f"/chart/EUR_USD/1h?setup={sid}"
    assert fired[0].unread_count == 1
    got = deliveries(db, rid)
    assert [(d["channel"], d["status"]) for d in got] == [("in_app", "sent"), ("email", "queued")]
    assert got[0]["summary"] == "EUR/USD 1H: bullish setup confirmed, score 72"
    with db.connect() as conn:
        note = conn.execute(text("SELECT title, body, link FROM notifications WHERE user_id = :u"),
                            {"u": uid}).mappings().one()  # fmt: skip
        mail = conn.execute(text("SELECT kind, payload FROM email_outbox WHERE id = :i"),
                            {"i": got[1]["email_outbox_id"]}).mappings().one()  # fmt: skip
    assert note["title"] == "EUR/USD 1H: bullish setup confirmed"
    assert "not a probability of profit" in note["body"]
    assert note["link"] == f"/chart/EUR_USD/1h?setup={sid}"
    assert mail["kind"] == "alert" and mail["payload"]["summary"] == got[0]["summary"]
    assert run(db) == []  # same close again: nothing new (one alert per event per rule)
    assert len(deliveries(db, rid)) == 2


def test_near_misses_do_not_fire(clean):
    db = clean
    uid = user(db)
    low = add_rule(db, uid, min_score=80)
    bear = add_rule(db, uid, direction="bear")
    other_tf = add_rule(db, uid, timeframe="4h")
    other_inst = add_rule(db, uid, instruments=["GBP_USD"])
    paused = add_rule(db, uid, paused=True)
    late = add_rule(db, uid, watermark_time=T0 + timedelta(minutes=1))
    with db.begin() as conn:
        insert_setup(conn, "EUR_USD", "1h", "bull", 72, confirm_time=T0)
        conn.execute(text("UPDATE alert_rules SET suspended_reason = 'plan_limit' WHERE id = :i"),
                     {"i": other_inst})  # fmt: skip
    assert run(db) == []
    for rid in (low, bear, other_tf, other_inst, paused, late):
        assert deliveries(db, rid) == []


def test_enter_ob_once_for_five_closes_and_cooldown_suppresses(clean):
    db = clean
    uid = user(db)
    rid = add_rule(db, uid, template="enter_ob", cooldown_minutes=1440)
    with db.begin() as conn:
        sid = insert_setup(conn, "EUR_USD", "1h", "bull", 72, confirm_time=T0 - timedelta(hours=6))
        sid2 = insert_setup(conn, "EUR_USD", "1h", "bull", 70, confirm_time=T0 - timedelta(hours=6))
    z = zone_of(db, sid)
    for k in range(5):  # five closes inside the same zone: one alert
        t = T0 + timedelta(hours=k)
        transition(db, z, "touched", t)
        run(db, close=t, now=t + timedelta(seconds=30))
    sent = [d for d in deliveries(db, rid) if d["status"] != "suppressed"]
    assert [d["channel"] for d in sent] == ["in_app", "email"]
    assert sent[0]["summary"].startswith("EUR/USD 1H: price entered a bullish order block")
    # a second zone inside the 24-hour cooldown is stored as suppressed, not sent
    t = T0 + timedelta(hours=4, minutes=30)
    transition(db, zone_of(db, sid2), "touched", T0 + timedelta(hours=4))
    run(db, close=T0 + timedelta(hours=4), now=t)
    sup = [d for d in deliveries(db, rid) if d["status"] == "suppressed"]
    assert [(d["channel"], d["reason"]) for d in sup] == [("in_app", "cooldown"),
                                                          ("email", "cooldown")]  # fmt: skip


def test_each_template_fires_on_its_trigger(clean):
    db = clean
    b0 = T0 + timedelta(days=10)  # its own close, clear of other tests' setups
    uid = user(db, "pro_monthly")
    rules = {t: add_rule(db, uid, template=t, cooldown_minutes=0)
             for t in ("setup_confirmed", "enter_ob", "enter_fvg", "mitigation_50",
                       "setup_invalidated", "score_threshold")}  # fmt: skip
    with db.begin() as conn:
        fvg = hexid()
        conn.execute(text(
            "INSERT INTO zones (id, kind, instrument, timeframe, settings_hash, rule_version,"
            " direction, low, high, origin_time, confirm_time, state, state_time) VALUES (:id,"
            " 'fvg', 'EUR_USD', '1h', :h, 'r1.0', 'bear', 108100, 108200, :o, :o, 'confirmed',"
            " :o)"), {"id": fvg, "h": official_hash(), "o": b0 - timedelta(hours=2)})  # fmt: skip
        sid = insert_setup(conn, "EUR_USD", "1h", "bear", 65, confirm_time=b0, fvg=fvg)
    transition(db, zone_of(db, sid), "touched", b0)
    transition(db, fvg, "touched", b0)
    first = run(db, close=b0, now=b0 + timedelta(seconds=40))
    assert len(first) == 4  # confirmed, OB, FVG, score crossed 60
    for t in ("setup_confirmed", "enter_ob", "enter_fvg", "score_threshold"):
        assert deliveries(db, rules[t]), t
    assert deliveries(db, rules["mitigation_50"]) == []
    assert deliveries(db, rules["setup_invalidated"]) == []
    t2 = b0 + timedelta(hours=1)
    transition(db, zone_of(db, sid), "mitigated_50", t2)
    with db.begin() as conn:
        conn.execute(text(
            "INSERT INTO setup_revisions (setup_id, rev, q, c, combined, status, factors, reason,"
            " effective_time) VALUES (:s, 2, 65, 65, 65, 'invalidated', CAST(:f AS jsonb),"
            " 'zone_invalidated', :t)"), {"s": sid, "f": json.dumps([]), "t": t2})  # fmt: skip
        conn.execute(text("UPDATE setups SET status = 'invalidated', status_time = :t,"
                          " revision = 2 WHERE id = :s"), {"s": sid, "t": t2})  # fmt: skip
    second = run(db, close=t2, now=t2 + timedelta(seconds=30))
    assert len(second) == 2
    assert deliveries(db, rules["mitigation_50"])[0]["summary"].startswith(
        "EUR/USD 1H: bearish order block 50% mitigated"
    )
    assert deliveries(db, rules["setup_invalidated"])[0]["summary"] == (
        "EUR/USD 1H: bearish setup invalidated (score was 65)"
    )


def test_score_threshold_fires_on_crossing_only(clean):
    db = clean
    b0 = T0 + timedelta(days=20)  # its own close, clear of other tests' setups
    uid = user(db)
    rid = add_rule(db, uid, template="score_threshold", min_score=70, cooldown_minutes=0)
    with db.begin() as conn:
        sid = insert_setup(conn, "EUR_USD", "1h", "bull", 64, confirm_time=b0)
    assert run(db, close=b0, now=b0 + timedelta(seconds=40)) == []
    t2 = b0 + timedelta(hours=1)
    with db.begin() as conn:
        conn.execute(text(
            "INSERT INTO setup_revisions (setup_id, rev, q, c, combined, status, factors, reason,"
            " effective_time) VALUES (:s, 2, 64, 84, 72, 'confirmed', CAST('[]' AS jsonb),"
            " 'ltf_confirmation', :t)"), {"s": sid, "t": t2})  # fmt: skip
        conn.execute(text("UPDATE setups SET combined = 72, revision = 2 WHERE id = :s"),
                     {"s": sid})  # fmt: skip
    assert len(run(db, close=t2, now=t2)) == 1
    assert (
        deliveries(db, rid)[0]["summary"] == "EUR/USD 1H: bullish setup score crossed 70 (now 72)"
    )


def test_delayed_series_sends_nothing(clean):
    db = clean
    uid = user(db)
    rid = add_rule(db, uid)
    with db.begin() as conn:
        insert_setup(conn, "EUR_USD", "1h", "bull", 72, confirm_time=T0)
        conn.execute(text(
            "INSERT INTO series_status (instrument, timeframe, status, delayed_since) VALUES"
            " ('EUR_USD', '5m', 'delayed', :t) ON CONFLICT (instrument, timeframe) DO UPDATE"
            " SET status = 'delayed', delayed_since = :t"), {"t": T0})  # fmt: skip
    try:
        assert run(db) == []
        assert [d["reason"] for d in deliveries(db, rid)] == []
    finally:
        with db.begin() as conn:
            conn.execute(text("UPDATE series_status SET status = 'ok', delayed_since = NULL"
                              " WHERE instrument = 'EUR_USD'"))  # fmt: skip


def test_commodity_rule_on_free_is_never_sent(clean):
    db = clean
    uid = user(db)  # a Free user whose rule was not yet suspended still gets nothing
    rid = add_rule(db, uid, instruments=["XAU_USD"])
    with db.begin() as conn:
        insert_setup(conn, "XAU_USD", "1h", "bull", 72, confirm_time=T0)
    assert run(db, instrument="XAU_USD") == []
    assert deliveries(db, rid) == []


def test_alert_pinned_to_v1_fires_on_v1_after_v2_saved(clean, request):
    """A rule pinned to v1 keeps using v1's settings after v2 is saved (FR-CUST-05)."""
    from api_support import make_app, sign_in

    from tradelens.integrations.fakes.synthetic import SyntheticProvider
    from tradelens.modules.alerts.public import evaluate_profiles
    from tradelens.modules.market_data.candles import to_stored
    from tradelens.modules.market_data.public import SqlCandleStore, load_instrument_specs

    db = clean
    app, _, _ = make_app(db)
    email, _ = new_user(db, plan="pro_monthly")
    c = sign_in(app, email)
    v1 = c.post("/api/v1/profiles", json={"name": "Pin", "base_preset": "default",
                                          "settings": {"external_pivot": 20}}).json()  # fmt: skip
    rids = [c.post("/api/v1/alerts", json={
        "template": t, "instruments": ["USD_CHF"], "timeframe": "1h", "min_score": 0,
        "cooldown_minutes": 0, "profile_version_id": v1["id"]}).json()["id"]
        for t in ("enter_ob", "enter_fvg", "mitigation_50")]  # fmt: skip
    v2 = c.post(f"/api/v1/profiles/{v1['profile_id']}/versions",
                json={"settings": {"external_pivot": 8}}).json()  # fmt: skip
    assert v2["version"] == 2
    end = T0 + timedelta(days=30)
    provider = SyntheticProvider(load_instrument_specs(request.config.rootpath / "config"),
                                 lambda: end)  # fmt: skip
    bars = provider.fetch("USD_CHF", "1h", count=600, end=end - timedelta(hours=1))
    with db.begin() as conn:
        SqlCandleStore(conn).add([to_stored(b, "USD_CHF", "1h", "synthetic") for b in bars])
        conn.execute(text("UPDATE alert_rules SET watermark_time = :t WHERE id = ANY(:r)"),
                     {"t": end - timedelta(days=60), "r": rids})  # fmt: skip
    closes = [b.open_time + timedelta(hours=1) for b in bars[-200:]]
    fired = []
    for close in closes:  # walk the last 200 closes, as the worker would
        with db.begin() as conn:
            fired += evaluate_profiles(conn, "USD_CHF", [("1h", close)], close)
    assert fired, "zone touches under v1 settings should alert in 200 closes"
    with db.connect() as conn:
        refs = conn.execute(text("SELECT DISTINCT event_ref FROM alert_deliveries"
                                 " WHERE rule_id = ANY(:r)"), {"r": rids}).scalars().all()  # fmt: skip
        pinned = conn.execute(text("SELECT DISTINCT profile_version_id FROM alert_rules"
                                   " WHERE id = ANY(:r)"), {"r": rids}).scalars().all()  # fmt: skip
    assert [str(p) for p in pinned] == [v1["id"]]  # saving v2 never moves the rules
    assert refs and all(r.startswith(f"pzone:{v1['id']}:") for r in refs)
