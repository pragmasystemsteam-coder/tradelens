"""The billing thread: founder sweeper, expiry job, trial mails and daily retention (task 3.4).

Every minute: release lapsed founder reservations. Every 5 minutes: trial, grace and period
ends, pending plan changes, stale checkouts and the ``trial_ending`` e-mail. Once a day:
retention. Users whose plan changed get their alert rules suspended or restored in the same
transaction, then (after the commit) their cached entitlements dropped and ``plan.changed``
published. A failing pass is logged and retried on the next tick, never fatal.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from tradelens.modules.alerts.public import apply_limits
from tradelens.modules.billing.public import (
    BillingRules,
    Changes,
    PaymentGateway,
    announce,
    entitlements,
    expire_due,
    release_lapsed_reservations,
    trial_ending_mails,
)
from tradelens.worker.retention import run_retention

logger = logging.getLogger(__name__)

TICK_SECONDS = 60.0
EXPIRY_EVERY = timedelta(minutes=5)
RETENTION_EVERY = timedelta(days=1)


def billing_pass(engine: Engine, gateway: PaymentGateway, redis: Any, rules: BillingRules,  # noqa: ANN401
                 now: datetime, *, expiry: bool) -> Changes:  # fmt: skip
    """One pass: the sweeper always, the expiry job when ``expiry`` is set."""
    changes = Changes()
    with engine.begin() as conn:
        release_lapsed_reservations(conn, gateway, now)
        if expiry:
            expire_due(conn, rules, changes, now, gateway)
            trial_ending_mails(conn, rules, now)
        changes.settle(conn, entitlements, apply_limits, now)
    announce(redis, sorted(changes.users))
    return changes


def run_billing_jobs(engine: Engine, gateway: PaymentGateway, redis: Any,  # noqa: ANN401
                     rules: BillingRules, clock: Callable[[], datetime],
                     stop: threading.Event) -> None:  # fmt: skip
    """Run the billing jobs until ``stop`` is set."""
    logger.info("billing jobs started")
    last_expiry: datetime | None = None
    last_retention: datetime | None = None
    while not stop.is_set():
        now = clock()
        expiry = last_expiry is None or now - last_expiry >= EXPIRY_EVERY
        try:
            billing_pass(engine, gateway, redis, rules, now, expiry=expiry)
            if expiry:
                last_expiry = now
            if last_retention is None or now - last_retention >= RETENTION_EVERY:
                with engine.begin() as conn:
                    run_retention(conn, now)
                last_retention = now
        except (SQLAlchemyError, OSError):
            logger.exception("billing pass failed; retrying")
        stop.wait(TICK_SECONDS)
