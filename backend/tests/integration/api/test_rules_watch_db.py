"""Rule activation in the worker: warm the new hash, then switch at the next close (task 3.5b).

FR-ADM-10: an Admin's activation takes effect from the next candle close after the worker has
warmed the new settings hash. Warm-up writes engine output and series state only: no setups
and no alerts from warm-up history.
"""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from admin_support import new_staff
from api_support import new_user
from sqlalchemy import text

from tradelens.integrations.fakes.synthetic import SyntheticProvider
from tradelens.modules.alerts.public import evaluate_close
from tradelens.modules.analysis.output_store import SqlAnalysisStore
from tradelens.modules.analysis.public import (
    CloseProcessor,
    create_rule_version,
    load_active_rule,
    request_activation,
)
from tradelens.modules.market_data.public import (
    IngestService,
    SqlCandleStore,
    load_instrument_specs,
)
from tradelens.worker.rules_watch import RulesWatch

pytestmark = pytest.mark.integration
T0 = datetime(2026, 11, 11, 21, 55, 2, tzinfo=UTC)
FIVE = timedelta(minutes=5)
CODE = "EUR_USD"


@pytest.fixture
def world(db, request):
    specs = [s for s in load_instrument_specs(request.config.rootpath / "config")
             if s.code == CODE]  # fmt: skip

    def ingest(now):
        service = IngestService(SyntheticProvider(specs, lambda: now), specs, history_count=300)
        with db.begin() as conn:
            assert service.ingest_instrument(SqlCandleStore(conn), CODE, now).status == "ok"

    @contextmanager
    def transaction():
        with db.begin() as conn:
            yield SqlCandleStore(conn), SqlAnalysisStore(conn)

    def make_processor(rule):
        return CloseProcessor(rule.settings, rule.version)

    watch = RulesWatch(begin=db.begin, transaction=transaction, instruments=[CODE],
                       make_processor=make_processor)  # fmt: skip
    return ingest, transaction, watch


def count(db, sql, **args):
    with db.connect() as conn:
        return conn.execute(text(sql), args).scalar_one()


def test_activation_warms_new_hash_then_switches_at_next_close(db, world):
    ingest, transaction, watch = world
    ingest(T0)
    with db.begin() as conn:
        official = load_active_rule(conn)
    with transaction() as (candles, store):
        CloseProcessor(official.settings, official.version).process(candles, store, CODE, T0)
    _, staff_id, _ = new_staff(db)
    with db.begin() as conn:
        made = create_rule_version(conn, staff_id, version="r1.1", note="wider",
                                   user={"external_pivot": 15})  # fmt: skip
        request_activation(conn, "r1.1", staff_id, "Client approved", T0)
    new_hash = made["settings_hash"]
    _, uid = new_user(db, plan="pro_monthly")
    with db.begin() as conn:  # rules that would alert on any zone touch, from long ago
        conn.execute(text(
            "INSERT INTO alert_rules (user_id, template, instruments, timeframe, min_score,"
            " cooldown_minutes, watermark_time) VALUES (:u, 'mitigation_50', ARRAY['EUR_USD'],"
            " '15m', 0, 0, :w), (:u, 'enter_fvg', ARRAY['EUR_USD'], '15m', 0, 0, :w),"
            " (:u, 'enter_ob', ARRAY['EUR_USD'], '15m', 0, 0, :w)"),
            {"u": uid, "w": T0 - timedelta(days=30)})  # fmt: skip

    assert watch.tick(T0) is None  # warm-up pass: nothing switches yet
    h = {"h": new_hash}
    assert count(db, "SELECT count(*) FROM series_state WHERE settings_hash = :h", **h) == 5
    assert count(db, "SELECT count(*) FROM market_events WHERE settings_hash = :h", **h) > 0
    assert count(db, "SELECT count(*) FROM setups WHERE settings_hash = :h", **h) == 0
    assert count(db, "SELECT status FROM rule_activations WHERE version = 'r1.1'") == "warmed"
    assert count(db, "SELECT version FROM rule_versions WHERE is_active") == "r1.0"

    ingest(T0 + FIVE)
    switched = watch.tick(T0 + FIVE)  # the next close switches
    assert switched is not None and switched.settings_hash == new_hash
    assert count(db, "SELECT version FROM rule_versions WHERE is_active") == "r1.1"
    assert count(db, "SELECT status FROM rule_activations WHERE version = 'r1.1'") == "done"
    with transaction() as (candles, store):
        batch = switched.process(candles, store, CODE, T0 + FIVE)
    assert batch is not None and batch.settings_hash == new_hash
    assert all(t > T0 for _, t in batch.steps)  # only candles after the warm-up are stepped
    assert count(db, "SELECT count(*) FROM setups WHERE settings_hash = :h AND confirm_time <= :t",
                 h=new_hash, t=T0) == 0  # fmt: skip
    with db.begin() as conn:  # warm-up history never alerts, even inside the close window
        fired = evaluate_close(conn, CODE, [("15m", T0 - timedelta(seconds=2))], T0 + FIVE)
    assert fired == []
    assert watch.tick(T0 + 2 * FIVE) is None  # nothing open any more


def test_failed_warm_up_is_marked_and_rules_stay(db, world, monkeypatch):
    _, _, watch = world
    _, staff_id, _ = new_staff(db)
    with db.begin() as conn:
        conn.execute(text("UPDATE rule_activations SET status = 'failed'"
                          " WHERE status IN ('pending', 'warmed')"))  # fmt: skip
        create_rule_version(conn, staff_id, version="r1.2", note="n", user={"zone_max_age": 50})
        request_activation(conn, "r1.2", staff_id, "Try it", T0)

    def boom(*_a, **_k):
        raise RuntimeError("engine exploded")

    monkeypatch.setattr(CloseProcessor, "process", boom)
    active = count(db, "SELECT version FROM rule_versions WHERE is_active")
    assert watch.tick(T0) is None
    assert count(db, "SELECT status FROM rule_activations WHERE version = 'r1.2'") == "failed"
    assert count(db, "SELECT version FROM rule_versions WHERE is_active") == active
