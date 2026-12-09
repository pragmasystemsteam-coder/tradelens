"""Data health for the admin app: the 11 x 5 series grid and gap history (DD 4.7; FR-ADM-11)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Connection

from tradelens.core.errors import not_found
from tradelens.modules.market_data import repository
from tradelens.modules.market_data.service import TIMEFRAMES

GAP_HISTORY = 100
TF_MINUTES = {"5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440}


def _delay(last: datetime | None, timeframe_minutes: int, now: datetime) -> int | None:
    """Seconds past the moment the next candle should have closed (0 when on time)."""
    if last is None:
        return None
    due = last.timestamp() + 2 * timeframe_minutes * 60  # open time + one bar + the next bar
    return max(0, int(now.timestamp() - due))


def data_health(conn: Connection, now: datetime) -> dict[str, Any]:
    """Every instrument with one cell per timeframe: status, last candle, delay, open gaps."""
    status = {(r["instrument"], r["timeframe"]): r for r in repository.series_status_rows(conn)}
    counts = repository.gap_counts(conn)
    items = []
    for inst in repository.instrument_rows(conn):
        series = []
        for tf in TIMEFRAMES:
            row = status.get((inst["code"], tf))
            last = None if row is None else row["last_candle_time"]
            series.append({
                "timeframe": tf, "status": "missing" if row is None else row["status"],
                "last_candle": last,
                "delay_seconds": None if row is None else _delay(last, TF_MINUTES[tf], now),
                "delayed_since": None if row is None else row["delayed_since"],
                "open_gaps": counts.get((inst["code"], tf), {}).get("open_gaps", 0),
            })  # fmt: skip
        items.append({"instrument": inst["code"], "display_name": inst["display_name"],
                      "asset_class": inst["asset_class"], "series": series})  # fmt: skip
    return {"timeframes": list(TIMEFRAMES), "as_of": now, "items": items}


def gap_history(conn: Connection, instrument: str, timeframe: str) -> dict[str, Any]:
    """One series: status and its newest gaps (``minutes`` missing per gap).

    Raises:
        ApiError: 404 for an unknown instrument or timeframe.
    """
    codes = {r["code"]: r for r in repository.instrument_rows(conn)}
    if instrument not in codes or timeframe not in TIMEFRAMES:
        raise not_found("Series not found")
    rows = repository.series_status_rows(conn)
    row = next((r for r in rows if (r["instrument"], r["timeframe"]) == (instrument, timeframe)),
               None)  # fmt: skip
    gaps = [{**g, "minutes": int((g["gap_to"] - g["gap_from"]).total_seconds() // 60)}
            for g in repository.gaps(conn, instrument, timeframe, GAP_HISTORY)]  # fmt: skip
    return {"instrument": instrument, "display_name": codes[instrument]["display_name"],
            "timeframe": timeframe, "status": "missing" if row is None else row["status"],
            "last_candle": None if row is None else row["last_candle_time"],
            "delayed_since": None if row is None else row["delayed_since"],
            "gaps": gaps}  # fmt: skip
