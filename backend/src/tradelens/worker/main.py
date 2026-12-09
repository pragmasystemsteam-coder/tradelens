"""Worker entry point: ``python -m tradelens.worker.main``.

Runs the heartbeat (main thread, every 5 s) and, when ``DATABASE_URL`` is set, four
background threads (DD 8.1 task 1.9, 8.3 task 3.1):

* close: ingest, engine processing and live messages at every 5-minute boundary + 2 s;
* prices: price ticks into ``price:{instrument}`` / ``prices:{instrument}`` (CR-004: from the
  newest stored 5m candle, as the Twelve Data FREE plan has no price stream);
* stale watch: marks a price stale after ``PRICE_STALE_AFTER_SECONDS`` without a tick;
* mailer: sends the e-mail outbox through ``EMAIL_TRANSPORT`` (smtp, or console in development).
"""

from __future__ import annotations

import logging
import os
import signal
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from types import FrameType
from typing import Any

from redis.exceptions import RedisError
from sqlalchemy import Engine

from tradelens.core.config import AppConfig, env_int
from tradelens.core.db import get_engine
from tradelens.core.logging import configure_logging
from tradelens.core.redis import create_redis
from tradelens.integrations.email import build_email_transport
from tradelens.integrations.providers import build_candle_provider
from tradelens.integrations.razorpay.client import RazorpayGateway
from tradelens.modules.alerts.public import Fired, evaluate_close, evaluate_profiles
from tradelens.modules.analysis.public import (
    ActiveRule,
    CloseProcessor,
    InstrumentMeta,
    SqlAnalysisStore,
    load_active_rule,
    load_scanner_rows,
    scorer_for,
)
from tradelens.modules.billing.public import BillingRules, PaymentGateway, UnconfiguredGateway
from tradelens.modules.market_data.public import (
    IngestService,
    SqlCandleStore,
    load_instrument_specs,
)
from tradelens.worker.billing_jobs import run_billing_jobs
from tradelens.worker.heartbeat import HeartbeatStore, beat
from tradelens.worker.jobs.close import CloseJob, run_close_loop
from tradelens.worker.jobs.ingest import run_ingest_once
from tradelens.worker.mailer import run_mailer
from tradelens.worker.prices import (
    PriceBook,
    candle_close_ticks,
    run_price_stream,
    run_stale_watch,
)
from tradelens.worker.publish import Publisher
from tradelens.worker.rules_watch import RulesWatch

DEFAULT_CONFIG_DIR = "config"
DEFAULT_HISTORY = 2500
DEFAULT_GRACE_SECONDS = 60
DEFAULT_OFFSET_SECONDS = 2
DEFAULT_THROTTLE_MS = 500
DEFAULT_STALE_SECONDS = 10
CANDLE_PRICE_STALE_SECONDS = 420  # one 5m candle + 60 s grace, rounded up
SHUTDOWN_JOIN_SECONDS = 20
DEFAULT_EMAIL_ATTEMPTS = 5

logger = logging.getLogger(__name__)


def run_heartbeat(
    redis: HeartbeatStore,
    interval: float,
    ttl: int,
    stop: threading.Event,
    clock: Callable[[], float] = time.time,
) -> None:
    """Write the heartbeat every ``interval`` seconds until ``stop`` is set.

    A Redis outage is logged and retried; it never stops the worker.

    Args:
        redis: Redis client.
        interval: Seconds between beats.
        ttl: Heartbeat TTL in seconds.
        stop: Event that ends the loop.
        clock: Time source (injected for tests).
    """
    while not stop.is_set():
        try:
            beat(redis, clock(), ttl)
        except (RedisError, OSError) as exc:
            logger.warning("heartbeat write failed (%s)", type(exc).__name__)
        stop.wait(interval)


def utc_now() -> datetime:
    """The worker clock (UTC)."""
    return datetime.now(UTC)


def build_ingest_service(
    env: Mapping[str, str], clock: Callable[[], datetime] = utc_now
) -> IngestService:
    """Build the ingest service from the environment (provider chosen by MARKET_DATA_PROVIDER).

    Raises:
        ValueError: On invalid provider settings.
    """
    specs = load_instrument_specs(Path(env.get("CONFIG_DIR", DEFAULT_CONFIG_DIR)))
    provider = build_candle_provider(env, specs, clock)
    return IngestService(
        provider,
        specs,
        history_count=env_int(env, "BACKFILL_MIN_CANDLES", DEFAULT_HISTORY),
        grace=timedelta(seconds=env_int(env, "CANDLE_RETRY_MAX_SECONDS", DEFAULT_GRACE_SECONDS)),
    )


@contextmanager
def sql_transaction(engine: Engine) -> Iterator[tuple[SqlCandleStore, SqlAnalysisStore]]:
    """One transaction with the candle store and the analysis store on the same connection."""
    with engine.begin() as conn:
        yield SqlCandleStore(conn), SqlAnalysisStore(conn)


def build_close_job(env: Mapping[str, str], engine: Engine, publisher: Publisher) -> CloseJob:
    """Wire ingest, the engine for the active rule version and the publisher.

    Raises:
        ValueError: On invalid provider settings or no active rule version.
    """
    service = build_ingest_service(env)
    with engine.connect() as conn:
        rule = load_active_rule(conn)
    specs = load_instrument_specs(Path(env.get("CONFIG_DIR", DEFAULT_CONFIG_DIR)))
    metas = {s.code: InstrumentMeta(s.asset_class, s.price_scale, s.normal_spread) for s in specs}

    def make_processor(active: ActiveRule) -> CloseProcessor:
        scorer = scorer_for(active.weights, active.settings.counter_trend, metas)
        return CloseProcessor(active.settings, active.version, scorer)

    def scanner_rows() -> list[dict[str, Any]]:
        current = job.processor  # replaced when an Admin's activation switches (task 3.5b)
        high = current.scorer.weights.high_quality if current.scorer is not None else 0
        with engine.connect() as conn:
            return load_scanner_rows(conn, current.settings_hash, high)

    rules = RulesWatch(
        begin=engine.begin,
        transaction=lambda: sql_transaction(engine),
        instruments=[s.code for s in specs],
        make_processor=make_processor,
    )

    app_url = AppConfig.from_env(env).app_url

    def alert_pass(instrument: str, last_close: dict[str, datetime], now: datetime
                   ) -> list[Fired]:  # fmt: skip
        steps = list(last_close.items())
        with engine.begin() as conn:
            fired = evaluate_close(conn, instrument, steps, now, app_url=app_url)
            return fired + evaluate_profiles(conn, instrument, steps, now, app_url=app_url)

    job = CloseJob(
        ingest=lambda: run_ingest_once(engine, service, utc_now),
        transaction=lambda: sql_transaction(engine),
        processor=make_processor(rule),
        publisher=publisher,
        clock=utc_now,
        scanner=scanner_rows,
        alerts=alert_pass,
        rules=rules.tick,
    )
    return job


def build_gateway(env: Mapping[str, str]) -> PaymentGateway:
    """Razorpay with the keys of ``RAZORPAY_MODE`` (the sweeper cancels unpaid checkouts)."""
    cfg = AppConfig.from_env(env)
    if cfg.razorpay_fake:  # E2E only (development/test)
        from tradelens.integrations.fakes.razorpay import FakeRazorpay

        return FakeRazorpay()
    if not (cfg.razorpay_key_id and cfg.razorpay_key_secret):
        return UnconfiguredGateway()
    return RazorpayGateway(cfg.razorpay_key_id, cfg.razorpay_key_secret)


def billing_rules(env: Mapping[str, str]) -> BillingRules:
    """Billing policy from the environment (DD 6.1)."""
    cfg = AppConfig.from_env(env)
    return BillingRules(cfg.refund_window_days, cfg.payment_grace_days,
                        cfg.founder_reservation_minutes, cfg.app_url)  # fmt: skip


def _thread(name: str, target: Callable[..., None], *args: object) -> threading.Thread:
    thread = threading.Thread(target=target, args=args, name=name, daemon=True)
    thread.start()
    return thread


def start_pipeline(
    env: Mapping[str, str], database_url: str, publisher: Publisher, stop: threading.Event
) -> list[threading.Thread]:
    """Start the close, price and stale-watch threads, or log why they are not started.

    Raises:
        ValueError: On invalid settings (the worker must not run half-configured).
    """
    if not database_url:
        logger.warning("DATABASE_URL not set: ingestion and processing are off")
        return []
    engine = get_engine(database_url)
    transport = build_email_transport(env)  # console outside development refuses to start
    max_attempts = env_int(env, "EMAIL_OUTBOX_MAX_ATTEMPTS", DEFAULT_EMAIL_ATTEMPTS)
    mailer = partial(run_mailer, max_attempts=max_attempts)
    job = build_close_job(env, engine, publisher)
    specs = load_instrument_specs(Path(env.get("CONFIG_DIR", DEFAULT_CONFIG_DIR)))
    book = PriceBook(
        publisher,
        time.time,
        throttle_ms=env_int(env, "SSE_PRICE_THROTTLE_MS", DEFAULT_THROTTLE_MS),
        # CR-004: prices come from 5m closes, so a price is stale only when a close is missing.
        stale_after_s=max(
            env_int(env, "PRICE_STALE_AFTER_SECONDS", DEFAULT_STALE_SECONDS),
            CANDLE_PRICE_STALE_SECONDS,
        ),
    )
    offset = env_int(env, "SCHEDULER_OFFSET_SECONDS", DEFAULT_OFFSET_SECONDS)
    threads = [
        _thread("close", run_close_loop, job, utc_now, stop, offset),
        _thread(
            "prices",
            run_price_stream,
            candle_close_ticks(engine, specs, stop, on_poll=book.mark_alive),
            book,
            stop,
        ),
        _thread("stale-watch", run_stale_watch, book, stop),
        _thread("mailer", mailer, engine, transport, utc_now, stop),
        _thread(
            "billing",
            run_billing_jobs,
            engine,
            build_gateway(env),
            publisher,
            billing_rules(env),
            utc_now,
            stop,
        ),
    ]
    logger.info("worker pipeline started", extra={"provider": env.get("MARKET_DATA_PROVIDER")})
    return threads


def main() -> int:
    """Start the worker and run until SIGTERM or SIGINT.

    Returns:
        The process exit code.
    """
    configure_logging()
    config = AppConfig.from_env()
    stop = threading.Event()

    def request_stop(signum: int, _frame: FrameType | None) -> None:
        logger.info("worker stopping (signal %s)", signum)
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    logger.info("worker started")
    redis = create_redis(config.redis_url)
    threads = start_pipeline(os.environ, config.database_url, redis, stop)
    run_heartbeat(redis, config.heartbeat_interval_seconds, config.heartbeat_ttl_seconds, stop)
    for thread in threads:
        thread.join(timeout=SHUTDOWN_JOIN_SECONDS)  # let a running pass finish its statement
    return 0


if __name__ == "__main__":
    sys.exit(main())
