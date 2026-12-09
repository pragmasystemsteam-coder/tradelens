"""Shared pieces of the billing flows: policy values, change tracking, money and time helpers.

A plan change has effects outside the transaction (the cached entitlements and the
``plan.changed`` message). ``Changes`` collects the users whose plan may have moved; the
caller settles it inside the transaction (alert suspension) and announces it after the
commit, so no browser refetches ``/me`` before the new state is visible (DD 4.1, 4.4).
"""

from __future__ import annotations

import contextlib
import json
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from redis.exceptions import RedisError
from sqlalchemy import Connection

from tradelens.core.config import AppConfig
from tradelens.core.errors import ApiError
from tradelens.core.keys import user_channel
from tradelens.core.limits import Limits
from tradelens.modules.billing.ports import GatewayError
from tradelens.modules.billing.service import entitlements

log = logging.getLogger("tradelens.modules.billing")

ApplyLimits = Callable[[Connection, str, Limits], object]
LoadLimits = Callable[[Connection, str, datetime], Limits]
TERMINAL = frozenset({"expired", "refunded"})
CURRENCY_SIGNS = {"INR": "₹", "USD": "$"}


@dataclass(frozen=True, slots=True)
class BillingRules:
    """Billing policy from configuration (DD 6.1).

    Attributes:
        refund_window_days: First-payment refund window (7).
        grace_days: Access kept after a failed renewal (3).
        reservation_minutes: How long a founder slot is held at checkout (30).
        app_url: Customer app URL for links in e-mails.
    """

    refund_window_days: int = 7
    grace_days: int = 3
    reservation_minutes: int = 30
    app_url: str = "https://app.tradelens.com"


@dataclass(slots=True)
class Changes:
    """Users whose subscription state changed in this transaction."""

    users: set[str] = field(default_factory=set)

    def add(self, user_id: object) -> None:
        """Remember a user."""
        self.users.add(str(user_id))

    def merge(self, other: Changes) -> None:
        """Take over another collector's users."""
        self.users |= other.users

    def settle(
        self, conn: Connection, load: LoadLimits, apply: ApplyLimits | None, now: datetime
    ) -> None:
        """Inside the transaction: suspend or restore what the new limits allow (DD 4.3)."""
        if apply is None:
            return
        for user_id in sorted(self.users):
            apply(conn, user_id, load(conn, user_id, now))


def announce(redis: Any, user_ids: Iterable[str]) -> None:  # noqa: ANN401 - redis.Redis
    """After the commit: drop cached entitlements and publish ``plan.changed`` (DD 4.4)."""
    message = json.dumps({"event": "plan.changed", "data": {}})
    for user_id in user_ids:
        with contextlib.suppress(RedisError, OSError):
            redis.delete(f"ent:{user_id}")
            redis.publish(user_channel(user_id), message)


def provider_error(exc: GatewayError) -> ApiError:
    """502 ``provider_error``: Razorpay failed and nothing changed locally (DD 4.1)."""
    log.warning("razorpay call failed: %s", exc)
    return ApiError(
        502,
        "provider_error",
        "The payment provider could not complete this. Nothing was changed; please try again.",
    )


def money(amount_minor: int, currency: str) -> str:
    """``₹999.00`` / ``$19.99`` for e-mails."""
    sign = CURRENCY_SIGNS.get(currency, f"{currency} ")
    return f"{sign}{amount_minor // 100:,}.{amount_minor % 100:02d}"


def from_epoch(value: object) -> datetime | None:
    """A Razorpay Unix time as a UTC datetime (None when missing or zero)."""
    if not isinstance(value, int | float) or value <= 0:
        return None
    return datetime.fromtimestamp(int(value), UTC)


def iso(t: datetime | None) -> str | None:
    """ISO 8601 UTC with ``Z``."""
    return None if t is None else t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def entity(payload: Mapping[str, Any], name: str) -> dict[str, Any]:
    """``payload.<name>.entity`` of a webhook body, or ``{}``."""
    part = payload.get("payload", {}).get(name, {})
    found = part.get("entity") if isinstance(part, Mapping) else None
    return dict(found) if isinstance(found, Mapping) else {}


def billing_rules(cfg: AppConfig) -> BillingRules:
    """Billing policy from configuration (DD 6.1)."""
    return BillingRules(cfg.refund_window_days, cfg.payment_grace_days,
                        cfg.founder_reservation_minutes, cfg.app_url)  # fmt: skip


def settle(conn: Connection, changes: Changes, apply: ApplyLimits | None,
           now: datetime) -> list[str]:  # fmt: skip
    """Apply alert suspension for every changed user; returns the users to announce."""
    changes.settle(conn, entitlements, apply, now)
    return sorted(changes.users)
