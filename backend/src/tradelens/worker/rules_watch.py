"""Rule activation in the close loop: warm the new hash, then switch (DD 4.7; task 3.5b).

At the start of every close pass the job asks :meth:`RulesWatch.tick`:

* a ``pending`` activation is warmed: every instrument's stored candles are stepped under the
  new version's settings (engine output and series state, never setups), and the request is
  marked ``warmed`` once every instrument whose data is ``ok`` has a state. The pass then
  runs on the old version as usual.
* a ``warmed`` activation is switched: ``is_active`` moves to the new version and the job gets
  a new processor (new settings, weights and scorer), so this close is the first one on the
  new version (FR-ADM-10). Its setups come only from candles after the warm-up.

A warm-up error marks the request ``failed`` and the active version stays.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from datetime import datetime

from sqlalchemy import Connection

from tradelens.modules.analysis.public import (
    ActiveRule,
    AnalysisStore,
    CandleSource,
    CloseProcessor,
    load_active_rule,
    mark_failed,
    mark_warmed,
    open_activation,
    rule_settings,
    switch_active,
    warm_instrument,
)

log = logging.getLogger("tradelens.worker.rules")
Transaction = Callable[[], AbstractContextManager[tuple[CandleSource, AnalysisStore]]]


class RulesWatch:
    """Warms and switches official rule versions requested by an Admin."""

    def __init__(
        self,
        *,
        begin: Callable[[], AbstractContextManager[Connection]],
        transaction: Transaction,
        instruments: Sequence[str],
        make_processor: Callable[[ActiveRule], CloseProcessor],
    ) -> None:
        """Wire the watch.

        Args:
            begin: Opens one database transaction.
            transaction: Opens one transaction with candle and analysis stores.
            instruments: Every instrument code the worker steps.
            make_processor: Builds the close processor (with scorer) for a rule version.
        """
        self._begin = begin
        self._transaction = transaction
        self._instruments = list(instruments)
        self._make = make_processor

    def _warm(self, activation_id: int, version: str, now: datetime) -> None:
        with self._begin() as conn:
            cfg = rule_settings(conn, version)
        done = True
        for code in self._instruments:
            with self._transaction() as (candles, store):
                done = warm_instrument(candles, store, cfg, version, code, now) and done
        if done:
            with self._begin() as conn:
                mark_warmed(conn, activation_id, now)
            log.info("rule version warmed", extra={"version": version})
        else:
            log.info("rule warm-up waits for delayed series", extra={"version": version})

    def tick(self, now: datetime) -> CloseProcessor | None:
        """Advance an open activation; returns the new processor when the switch happened."""
        with self._begin() as conn:
            act = open_activation(conn)
            if act is not None and act["status"] == "warmed":
                switch_active(conn, act["id"], act["version"], now)
                rule = load_active_rule(conn)
                log.info("rule version active", extra={"version": rule.version})
                return self._make(rule)
        if act is None:
            return None
        try:
            self._warm(act["id"], act["version"], now)
        except Exception as exc:
            log.exception("rule warm-up failed", extra={"version": act["version"]})
            with self._begin() as conn:
                mark_failed(conn, act["id"], f"{type(exc).__name__}: {exc}")
        return None
