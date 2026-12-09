"""Alert evaluation and delivery after a candle close (DD 7.6; task 3.7; FR-ALERT-01..05, 08).

The worker calls :func:`evaluate_close` for every instrument it stepped, after the batch is
saved. It reads what the close stored for the timeframes stepped (new setups, setup revisions
and zone transitions under the official settings) and matches every active official rule on
the instrument. A match is delivered in the app (``notifications`` row) and by e-mail (an
``email_outbox`` row the mailer sends), each recorded in ``alert_deliveries``. The unique
``(rule_id, event_ref, channel)`` key makes delivery once per event per rule, so a re-run over
an overlapping window sends nothing twice (FR-ALERT-04). A second event for the same rule and
instrument inside ``cooldown_minutes`` is stored as ``suppressed`` (reason ``cooldown``).
Nothing is evaluated while the series is delayed (FR-ALERT-05), for events confirmed before
the rule's ``watermark_time``, or for a user whose plan no longer covers the instrument.

Templates (``min_score`` applies to the setup the event belongs to):

* ``setup_confirmed``: a new setup with ``combined >= min_score``.
* ``enter_ob`` / ``enter_fvg``: an OB / FVG zone is first touched; ``min_score > 0`` needs a
  setup of at least that score built on the zone (``0``: any zone).
* ``mitigation_50``: a zone of either kind reaches 50% mitigation (same zone rule).
* ``setup_invalidated``: a setup scoring at least ``min_score`` is invalidated.
* ``score_threshold``: a setup's score reaches ``min_score`` (created at or above it, or
  revised from below it).

Profile-pinned rules (zone templates only) are evaluated by :func:`evaluate_profiles`: the
worker runs the engine with the pinned version's settings over the last ``PROFILE_DEPTH``
candles up to the close and delivers zone touches and 50% mitigations whose last transition
fell in the window (FR-CUST-05). Only versions with an active rule are computed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection

from tradelens.core.limits import Limits
from tradelens.modules.alerts import repository
from tradelens.modules.analysis.public import alert_floor, compute_overlays, official_rule
from tradelens.modules.billing.public import entitlements
from tradelens.modules.customization.public import version_engine_settings
from tradelens.modules.market_data.public import instrument_rows, load_last_candles
from tradelens.modules.notifications.public import NOTICE, notify, queue_email

TF_MINUTES = {"5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440}
TF_LABEL = {"5m": "5m", "15m": "15m", "1h": "1H", "4h": "4H", "1d": "1D"}
SIDE = {"bull": "bullish", "bear": "bearish"}
KIND = {"ob": "order block", "fvg": "fair value gap"}
ALERT_TIMEFRAMES = ("15m", "1h", "4h")
PROFILE_DEPTH = 600  # candles the engine runs over per pinned version and timeframe


@dataclass(frozen=True, slots=True)
class Fired:
    """An alert delivered in the app: what the ``notification`` SSE message carries."""

    user_id: str
    notification_id: int
    title: str
    link: str
    unread_count: int


def notification_data(fired: Fired) -> dict[str, Any]:
    """Data of the ``notification`` SSE message for one in-app alert (DD 4.4)."""
    return {"id": fired.notification_id, "title": fired.title, "link": fired.link,
            "unread_count": fired.unread_count}  # fmt: skip


@dataclass(frozen=True, slots=True)
class Event:
    """One thing a rule can match."""

    kind: str  # alert_deliveries.event_kind
    ref: str  # unique per event (and per threshold for score crossings)
    templates: tuple[str, ...]
    timeframe: str
    direction: str
    at: datetime
    score: int | None
    setup_id: str | None
    title: str
    summary: str
    threshold: int | None = None  # score_threshold: the min_score this crossing is for

    def link(self, instrument: str) -> str:
        """Relative path of the chart (with the setup when there is one)."""
        base = f"/chart/{instrument}/{self.timeframe}"
        return f"{base}?setup={self.setup_id}" if self.setup_id else base


def _price(value: int, scale: int) -> str:
    return f"{value / 10**scale:.{scale}f}"


class _Words:
    def __init__(self, instrument: str, name: str, scale: int) -> None:
        self.instrument, self.name, self.scale = instrument, name, scale

    def head(self, tf: str) -> str:
        return f"{self.name} {TF_LABEL[tf]}"

    def zone_range(self, low: int, high: int) -> str:
        return f"{_price(low, self.scale)} to {_price(high, self.scale)}"


def zone_event(words: _Words, tf: str, zone: Mapping[str, Any], *, ref_prefix: str = "zone"
               ) -> Event:  # fmt: skip
    """A zone transition (``touched`` or ``mitigated_50``) as an event."""
    side, kind = SIDE[zone["direction"]], KIND[zone["kind"]]
    rng = words.zone_range(int(zone["low"]), int(zone["high"]))
    if zone["state"] == "touched":
        templates = ("enter_ob",) if zone["kind"] == "ob" else ("enter_fvg",)
        title = f"{words.head(tf)}: price entered a {side} {kind}"
        ev_kind = "zone_touched"
    else:
        templates = ("mitigation_50",)
        title = f"{words.head(tf)}: {side} {kind} 50% mitigated"
        ev_kind = "zone_mitigated_50"
    score = zone.get("score")
    summary = f"{title} {rng}" + (f", setup score {score}" if score is not None else "")
    sid = zone.get("setup_id")
    return Event(ev_kind, f"{ref_prefix}:{zone['id']}:{zone['state']}", templates, tf,
                 zone["direction"], zone["at"], None if score is None else int(score),
                 None if sid is None else str(sid).strip(), title, summary)  # fmt: skip


def _events(words: _Words, tf: str, facts: Mapping[str, list[dict[str, Any]]],
            thresholds: Iterable[int]) -> list[Event]:  # fmt: skip
    out: list[Event] = []
    head = words.head(tf)
    for s in facts["setups"]:
        side = SIDE[s["direction"]]
        title = f"{head}: {side} setup confirmed"
        out.append(Event("setup_confirmed", f"setup:{s['id'].strip()}", ("setup_confirmed",), tf,
                         s["direction"], s["at"], int(s["combined"]), s["id"].strip(), title,
                         f"{title}, score {s['combined']}"))  # fmt: skip
    for r in facts["revisions"]:
        sid, side = r["setup_id"].strip(), SIDE[r["direction"]]
        if r["status"] == "invalidated":
            was = int(r["prev_combined"] if r["prev_combined"] is not None else r["combined"])
            title = f"{head}: {side} setup invalidated"
            out.append(Event("setup_invalidated", f"invalidated:{sid}", ("setup_invalidated",),
                             tf, r["direction"], r["at"], was, sid, title,
                             f"{title} (score was {was})"))  # fmt: skip
        elif r["status"] == "confirmed":
            now, prev = int(r["combined"]), r["prev_combined"]
            for t in thresholds:
                if now >= t and (prev is None or int(prev) < t):
                    title = f"{head}: {side} setup score crossed {t}"
                    out.append(Event("score_crossed", f"score:{sid}:{r['rev']}:{t}",
                                     ("score_threshold",), tf, r["direction"], r["at"], now,
                                     sid, title, f"{title} (now {now})", t))  # fmt: skip
    out.extend(zone_event(words, tf, z) for z in facts["zones"])
    return out


def _matches(rule: Mapping[str, Any], ev: Event) -> bool:
    if rule["template"] not in ev.templates or ev.timeframe != rule["timeframe"]:
        return False
    if rule["direction"] is not None and rule["direction"] != ev.direction:
        return False
    if ev.at < rule["watermark_time"]:
        return False
    if rule["template"] == "score_threshold":
        return bool(ev.threshold == rule["min_score"])
    if rule["profile_version_id"] is not None:  # profile zones carry no score
        return True
    if rule["template"] in ("enter_ob", "enter_fvg", "mitigation_50") and rule["min_score"] == 0:
        return True
    return ev.score is not None and ev.score >= rule["min_score"]


class _Entitled:
    """Per-user plan check at delivery time (cached for one evaluation)."""

    def __init__(self, conn: Connection, now: datetime) -> None:
        self.conn, self.now, self.cache = conn, now, dict[str, Limits]()

    def allows(self, user_id: str, asset_class: str, custom: bool) -> bool:
        limits = self.cache.get(user_id)
        if limits is None:
            limits = self.cache[user_id] = entitlements(self.conn, user_id, self.now)
        if custom and not limits["custom_settings"]:
            return False
        return limits.allows_asset(asset_class)


def _deliver(conn: Connection, rule: Mapping[str, Any], instrument: str, ev: Event,
             now: datetime, app_url: str) -> Fired | None:  # fmt: skip
    rid = str(rule["id"])
    snap = {"template": rule["template"], "timeframe": rule["timeframe"],
            "instruments": list(rule["instruments"]), "min_score": rule["min_score"]}  # fmt: skip
    suppressed = rule["cooldown_minutes"] > 0 and repository.in_cooldown(
        conn, rid, instrument, now - timedelta(minutes=int(rule["cooldown_minutes"]))
    )
    base = {"rule_id": rid, "snap": snap, "user_id": str(rule["user_id"]),
            "instrument": instrument, "timeframe": ev.timeframe, "direction": ev.direction,
            "setup_id": ev.setup_id, "event_kind": ev.kind, "event_ref": ev.ref,
            "summary": ev.summary, "outbox": None, "at": now}  # fmt: skip
    if suppressed:
        for channel in ("in_app", "email"):
            repository.insert_delivery(conn, {**base, "channel": channel, "status": "suppressed",
                                              "reason": "cooldown", "sent_at": None})  # fmt: skip
        return None
    in_app = repository.insert_delivery(conn, {**base, "channel": "in_app", "status": "sent",
                                               "reason": None, "sent_at": now})  # fmt: skip
    if in_app is None:
        return None  # already delivered for this rule
    link = ev.link(instrument)
    note_id, unread = notify(conn, str(rule["user_id"]), ev.title, f"{ev.summary}. {NOTICE}", link)
    email_row = repository.insert_delivery(conn, {**base, "channel": "email", "status": "queued",
                                                  "reason": None, "sent_at": None})  # fmt: skip
    if email_row is not None:
        outbox = queue_email(conn, "alert", rule["email"],
                             {"summary": ev.summary, "link": f"{app_url}{link}"},
                             user_id=str(rule["user_id"]),
                             dedupe_key=f"alert:{rid}:{ev.ref}")  # fmt: skip
        repository.set_outbox(conn, email_row, outbox)
    return Fired(str(rule["user_id"]), note_id, ev.title, link, unread)


def _windows(steps: Sequence[tuple[str, datetime]]) -> dict[str, tuple[datetime, datetime]]:
    """Per alert timeframe stepped: ``(start, end]`` covering its closes (two bars of slack)."""
    out: dict[str, tuple[datetime, datetime]] = {}
    for tf, close in steps:
        if tf not in ALERT_TIMEFRAMES:
            continue
        start = close - timedelta(minutes=2 * TF_MINUTES[tf])
        lo, hi = out.get(tf, (start, close))
        out[tf] = (min(lo, start), max(hi, close))
    return out


def deliver_events(conn: Connection, instrument: str, rules: Sequence[Mapping[str, Any]],
                   events: Sequence[Event], now: datetime, app_url: str = ""
                   ) -> list[Fired]:  # fmt: skip
    """Match ``events`` against ``rules`` and deliver; returns the in-app deliveries made."""
    meta = next((r for r in instrument_rows(conn) if r["code"] == instrument), None)
    if meta is None:
        return []
    entitled = _Entitled(conn, now)
    fired: list[Fired] = []
    delayed: dict[str, bool] = {}
    floor = alert_floor(conn)  # warm-up history of a newly activated rule version never alerts
    for ev in sorted(events, key=lambda e: (e.at, e.ref)):
        if floor is not None and ev.at <= floor:
            continue
        if ev.timeframe not in delayed:
            delayed[ev.timeframe] = repository.series_delayed(conn, instrument, ev.timeframe)
        if delayed[ev.timeframe]:
            continue
        for rule in rules:
            if not _matches(rule, ev):
                continue
            if not entitled.allows(str(rule["user_id"]), meta["asset_class"],
                                   rule["profile_version_id"] is not None):  # fmt: skip
                continue
            got = _deliver(conn, rule, instrument, ev, now, app_url)
            if got is not None:
                fired.append(got)
    return fired


def evaluate_close(conn: Connection, instrument: str, steps: Sequence[tuple[str, datetime]],
                   now: datetime, *, app_url: str = "") -> list[Fired]:  # fmt: skip
    """Deliver every official-settings alert the close of ``instrument`` triggered.

    Args:
        conn: Connection inside the caller's transaction.
        instrument: Instrument code.
        steps: ``(timeframe, close_time)`` of every candle stepped by the close.
        now: Delivery time (UTC).
        app_url: Customer app origin for the e-mail link.

    Returns:
        One :class:`Fired` per in-app alert delivered (publish ``notification`` after commit).
    """
    windows = _windows(steps)
    if not windows:
        return []
    rules = repository.active_rules(conn, instrument, list(windows), official=True)
    if not rules:
        return []
    meta = next((r for r in instrument_rows(conn) if r["code"] == instrument), None)
    if meta is None:
        return []
    words = _Words(instrument, meta["display_name"], int(meta["price_scale"]))
    h = official_rule(conn).settings_hash
    thresholds = sorted({int(r["min_score"]) for r in rules if r["template"] == "score_threshold"})
    events: list[Event] = []
    for tf, (start, end) in windows.items():
        facts = repository.facts(conn, instrument, tf, h, start, end)
        events.extend(_events(words, tf, facts, thresholds))
    return deliver_events(conn, instrument, rules, events, now, app_url)


def profile_rules(conn: Connection, instrument: str, steps: Sequence[tuple[str, datetime]]
                  ) -> list[dict[str, Any]]:  # fmt: skip
    """Active profile-pinned rules on ``instrument`` for the timeframes stepped."""
    windows = _windows(steps)
    if not windows:
        return []
    return repository.active_rules(conn, instrument, list(windows), official=False)


def profile_zone_events(conn: Connection, instrument: str, version_id: str, timeframe: str,
                        zones: Sequence[Mapping[str, Any]], start: datetime, end: datetime
                        ) -> list[Event]:  # fmt: skip
    """Events from a profile's computed zones whose last transition fell in ``(start, end]``.

    ``zones`` are chart overlay dictionaries (``state``, ``state_time`` as ISO strings).
    """
    meta = next((r for r in instrument_rows(conn) if r["code"] == instrument), None)
    if meta is None:
        return []
    words = _Words(instrument, meta["display_name"], int(meta["price_scale"]))
    out = []
    for z in zones:
        if z["state"] not in ("touched", "mitigated_50"):
            continue
        at = datetime.fromisoformat(str(z["state_time"]).replace("Z", "+00:00")).astimezone(UTC)
        if not start < at <= end:
            continue
        row = {"id": z["id"], "kind": z["kind"], "direction": z["direction"], "low": z["low"],
               "high": z["high"], "state": z["state"], "at": at}  # fmt: skip
        out.append(zone_event(words, timeframe, row, ref_prefix=f"pzone:{version_id}"))
    return out


def evaluate_profiles(conn: Connection, instrument: str, steps: Sequence[tuple[str, datetime]],
                      now: datetime, *, app_url: str = "") -> list[Fired]:  # fmt: skip
    """Deliver every profile-pinned alert the close of ``instrument`` triggered (FR-CUST-05).

    Each pinned version is run once per timeframe with its own stored settings, so a rule on
    v1 keeps v1's behaviour after v2 is saved.
    """
    windows = _windows(steps)
    rules = profile_rules(conn, instrument, steps)
    if not rules:
        return []
    version = official_rule(conn).version
    by_version: dict[str, list[dict[str, Any]]] = {}
    for r in rules:
        by_version.setdefault(str(r["profile_version_id"]), []).append(r)
    fired: list[Fired] = []
    for vid, group in by_version.items():
        cfg = version_engine_settings(conn, vid)
        if cfg is None:
            continue
        events: list[Event] = []
        for tf in sorted({str(r["timeframe"]) for r in group} & set(windows)):
            start, end = windows[tf]
            bars = [b for b in load_last_candles(conn, instrument, tf, PROFILE_DEPTH + 50)
                    if b.close_time <= end][-PROFILE_DEPTH:]  # fmt: skip
            if not bars:
                continue
            ov = compute_overlays(bars, instrument, tf, cfg, version)
            events.extend(profile_zone_events(conn, instrument, vid, tf, ov.zones, start, end))
        fired.extend(deliver_events(conn, instrument, group, events, now, app_url))
    return fired
