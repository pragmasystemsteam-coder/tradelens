"""SQL for checkout, founder slots and subscription state (DD 2.2, 2.3, 4.5, 4.6)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

Row = dict[str, Any]

SUB_COLUMNS = (
    "s.id, s.user_id, s.plan_code, s.source, s.currency, s.status, s.trial_ends_at,"
    " s.current_period_end, s.grace_until, s.cancel_at_period_end, s.pending_plan_code,"
    " s.pending_effective_at, s.ended_at, s.razorpay_subscription_id, s.created_at,"
    " s.updated_at"
)
# Columns a service may set through ``update_subscription`` (names never come from input).
UPDATABLE = frozenset(
    {
        "plan_code",
        "currency",
        "status",
        "current_period_end",
        "grace_until",
        "cancel_at_period_end",
        "pending_plan_code",
        "pending_effective_at",
        "ended_at",
        "razorpay_subscription_id",
    }
)

LOCK_USER = text("SELECT id FROM users WHERE id = :id AND deleted_at IS NULL FOR UPDATE")
SELECT_CURRENCY = text(
    "SELECT currency FROM country_currency WHERE country = :country"
    " UNION ALL SELECT currency FROM country_currency WHERE country = '*' LIMIT 1"
)
PRICE_COLUMNS = (
    "pp.plan_code, pp.currency, pp.amount_minor, pp.interval, pp.razorpay_plan_id,"
    " p.name, p.is_paid, p.is_public, p.tier_rank, p.renews_into, p.limits, p.sort_order,"
    " (fs.plan_code IS NOT NULL) AS is_founder, fs.cap AS founder_cap, fs.used AS founder_used"
)
SELECT_PRICE = text(
    f"SELECT {PRICE_COLUMNS} FROM plan_prices pp JOIN plans p ON p.code = pp.plan_code"  # noqa: S608
    " LEFT JOIN founder_slots fs ON fs.plan_code = pp.plan_code"
    " WHERE pp.plan_code = :code AND pp.currency = :currency AND pp.active AND p.active"
)
SELECT_PRICES = text(
    f"SELECT {PRICE_COLUMNS} FROM plan_prices pp JOIN plans p ON p.code = pp.plan_code"  # noqa: S608
    " LEFT JOIN founder_slots fs ON fs.plan_code = pp.plan_code"
    " WHERE pp.currency = :currency AND pp.active AND p.active AND p.is_public"
    " ORDER BY p.sort_order, p.code"
)
SELECT_FREE_PLANS = text(
    "SELECT code, name, limits, sort_order FROM plans"
    " WHERE NOT is_paid AND active AND is_public ORDER BY sort_order, code"
)
SELECT_BY_RAZORPAY_PLAN = text(
    "SELECT plan_code, currency, interval FROM plan_prices WHERE razorpay_plan_id = :id"
)
SELECT_PLAN_NAME = text("SELECT name FROM plans WHERE code = :code")
SELECT_CREATED = text(
    f"SELECT {SUB_COLUMNS} FROM subscriptions s WHERE s.user_id = :user_id"  # noqa: S608
    " AND s.status = 'created' FOR UPDATE"
)
SELECT_CURRENT = text(
    f"SELECT {SUB_COLUMNS} FROM subscriptions s WHERE s.user_id = :user_id"  # noqa: S608
    " AND s.status IN ('trialing', 'active', 'grace', 'cancelled')"
    " ORDER BY s.created_at DESC, s.id LIMIT 1"
)
SELECT_BY_RAZORPAY_ID = text(
    f"SELECT {SUB_COLUMNS} FROM subscriptions s"  # noqa: S608
    " WHERE s.razorpay_subscription_id = :id FOR UPDATE"
)
SELECT_BY_ID = text(f"SELECT {SUB_COLUMNS} FROM subscriptions s WHERE s.id = :id FOR UPDATE")  # noqa: S608
INSERT_CHECKOUT = text(
    "INSERT INTO subscriptions (user_id, plan_code, source, currency, status, created_at,"
    " updated_at) VALUES (:user_id, :plan_code, 'razorpay', :currency, 'created', :now, :now)"
    " RETURNING id"
)
INSERT_MANUAL = text(
    "INSERT INTO subscriptions (user_id, plan_code, source, status, current_period_end,"
    " created_at, updated_at) VALUES (:user_id, :plan_code, 'manual', 'active', :period_end,"
    " :now, :now) RETURNING id"
)
EXPIRE_TRIALS = text(
    "UPDATE subscriptions SET status = 'expired', ended_at = :now, updated_at = :now"
    " WHERE user_id = :user_id AND status = 'trialing'"
)
# RETURNING gives the status each row had before the update (the caller cancels live ones).
END_LIVE = text(
    "UPDATE subscriptions s SET status = 'expired',"
    " current_period_end = LEAST(COALESCE(s.current_period_end, :now), :now),"
    " grace_until = LEAST(s.grace_until, :now), ended_at = COALESCE(s.ended_at, :now),"
    " pending_plan_code = NULL, pending_effective_at = NULL, updated_at = :now"
    " FROM (SELECT id, status AS old_status FROM subscriptions WHERE user_id = :user_id"
    "   AND status IN ('created', 'trialing', 'active', 'grace', 'cancelled')"
    "   AND ended_at IS NULL FOR UPDATE) old"
    " WHERE s.id = old.id RETURNING s.id, s.razorpay_subscription_id, old.old_status AS status"
)
# ---------------------------------------------------------------- founder slots (DD 2.2)
CLAIM_SLOT = text(
    "UPDATE founder_slots SET used = used + 1 WHERE plan_code = :code AND used < cap RETURNING used"
)
GIVE_BACK_SLOT = text(
    "UPDATE founder_slots SET used = used - 1 WHERE plan_code = :code AND used > 0"
)
INSERT_CLAIM = text(
    "INSERT INTO founder_claims (plan_code, user_id, subscription_id, status, reserved_until,"
    " created_at) VALUES (:code, :user_id, :sub_id, 'reserved', :until, :now) RETURNING id"
)
INSERT_CONFIRMED_CLAIM = text(
    "INSERT INTO founder_claims (plan_code, user_id, subscription_id, status, created_at,"
    " confirmed_at) VALUES (:code, :user_id, :sub_id, 'confirmed', :now, :now) RETURNING id"
)
SELECT_CLAIM_FOR_SUB = text(
    "SELECT id, plan_code, user_id, status, reserved_until FROM founder_claims"
    " WHERE subscription_id = :sub_id ORDER BY created_at DESC LIMIT 1 FOR UPDATE"
)
SELECT_USER_CLAIM = text(
    "SELECT id, status FROM founder_claims WHERE plan_code = :code AND user_id = :user_id"
    " AND status IN ('reserved', 'confirmed') FOR UPDATE"
)
CONFIRM_CLAIM = text(
    "UPDATE founder_claims SET status = 'confirmed', confirmed_at = :now, reserved_until = NULL"
    " WHERE id = :id AND status = 'reserved'"
)
RELEASE_CLAIM = text(
    "UPDATE founder_claims SET status = 'released', released_at = :now"
    " WHERE id = :id AND status = 'reserved' RETURNING plan_code"
)
SELECT_LAPSED_CLAIMS = text(
    "SELECT c.id, c.plan_code, c.user_id, c.subscription_id, s.status AS sub_status,"
    " s.razorpay_subscription_id FROM founder_claims c"
    " LEFT JOIN subscriptions s ON s.id = c.subscription_id"
    " WHERE c.status = 'reserved' AND c.reserved_until < :now"
    " ORDER BY c.reserved_until LIMIT :limit FOR UPDATE OF c SKIP LOCKED"
)
SELECT_SLOTS = text("SELECT plan_code, cap, used FROM founder_slots ORDER BY plan_code")
# ---------------------------------------------------------------- expiry job (DD 4.5, task 3.4)
DUE_TRIALS = text(
    "SELECT id, user_id, plan_code FROM subscriptions WHERE status = 'trialing'"
    " AND trial_ends_at <= :now FOR UPDATE SKIP LOCKED"
)
DUE_GRACE = text(
    "SELECT id, user_id, plan_code, razorpay_subscription_id FROM subscriptions"
    " WHERE status = 'grace'"
    " AND grace_until <= :now FOR UPDATE SKIP LOCKED"
)
DUE_CANCELLED = text(
    "SELECT id, user_id, plan_code FROM subscriptions WHERE status = 'cancelled'"
    " AND (current_period_end IS NULL OR current_period_end <= :now) FOR UPDATE SKIP LOCKED"
)
# A manual grant with an end date ends then; a Razorpay subscription set to cancel at the period
# end ends a day later if Razorpay's own subscription.cancelled never arrived (code review H1).
DUE_ENDED = text(
    "SELECT id, user_id, plan_code, source, razorpay_subscription_id FROM subscriptions"
    " WHERE status IN ('active', 'grace') AND current_period_end IS NOT NULL AND ("
    "   (source = 'manual' AND current_period_end <= :now)"
    "   OR (source = 'razorpay' AND cancel_at_period_end"
    "       AND current_period_end <= :now - interval '1 day'))"
    " FOR UPDATE SKIP LOCKED"
)
DUE_PENDING = text(
    "SELECT id, user_id, plan_code, pending_plan_code FROM subscriptions"
    " WHERE pending_plan_code IS NOT NULL AND pending_effective_at <= :now"
    " AND status IN ('active', 'grace') FOR UPDATE SKIP LOCKED"
)
STALE_CHECKOUTS = text(
    "SELECT s.id, s.user_id, s.razorpay_subscription_id FROM subscriptions s"
    " WHERE s.status = 'created' AND s.created_at <= :before"
    " AND NOT EXISTS (SELECT 1 FROM founder_claims c WHERE c.subscription_id = s.id"
    "   AND c.status = 'reserved') FOR UPDATE OF s SKIP LOCKED"
)
TRIALS_ENDING = text(
    "SELECT s.id, s.user_id, s.trial_ends_at, u.email, u.timezone FROM subscriptions s"
    " JOIN users u ON u.id = s.user_id AND u.deleted_at IS NULL"
    " WHERE s.status = 'trialing' AND s.trial_ends_at > :now AND s.trial_ends_at <= :soon"
)
SELECT_USER_EMAIL = text(
    "SELECT email, name, timezone FROM users WHERE id = :id AND deleted_at IS NULL"
)


def _one(conn: Connection, stmt: Any, params: Mapping[str, Any]) -> Row | None:  # noqa: ANN401
    row = conn.execute(stmt, dict(params)).mappings().first()
    return None if row is None else dict(row)


def _all(conn: Connection, stmt: Any, params: Mapping[str, Any]) -> list[Row]:  # noqa: ANN401
    return [dict(r) for r in conn.execute(stmt, dict(params)).mappings()]


def lock_user(conn: Connection, user_id: str) -> bool:
    """Lock the user row (serialises a user's checkouts); False when the user is gone."""
    return conn.execute(LOCK_USER, {"id": user_id}).first() is not None


def currency_for(conn: Connection, country: str | None) -> str:
    """The currency of a billing country, else the ``*`` row (DD 4.6)."""
    found = conn.execute(SELECT_CURRENCY, {"country": (country or "").upper()}).scalar()
    return str(found) if found else "USD"


def fetch_price(conn: Connection, plan_code: str, currency: str) -> Row | None:
    """An active price of an active plan, with founder slot numbers when it has them."""
    return _one(conn, SELECT_PRICE, {"code": plan_code, "currency": currency})


def fetch_prices(conn: Connection, currency: str) -> list[Row]:
    """Every active public price in ``currency``."""
    return _all(conn, SELECT_PRICES, {"currency": currency})


def fetch_free_plans(conn: Connection) -> list[Row]:
    """Active public free plans."""
    return _all(conn, SELECT_FREE_PLANS, {})


def plan_for_razorpay(conn: Connection, razorpay_plan_id: str) -> Row | None:
    """Our plan code, currency and interval for a Razorpay plan ID."""
    return _one(conn, SELECT_BY_RAZORPAY_PLAN, {"id": razorpay_plan_id})


def plan_name(conn: Connection, code: str) -> str:
    """Display name of a plan (the code when unknown)."""
    found = conn.execute(SELECT_PLAN_NAME, {"code": code}).scalar()
    return str(found) if found else code


def fetch_created(conn: Connection, user_id: str) -> Row | None:
    """The user's open checkout (status ``created``), locked."""
    return _one(conn, SELECT_CREATED, {"user_id": user_id})


def fetch_current(conn: Connection, user_id: str) -> Row | None:
    """The newest trialing, active, grace or cancelled subscription (all columns)."""
    return _one(conn, SELECT_CURRENT, {"user_id": user_id})


def lock_by_razorpay_id(conn: Connection, razorpay_id: str) -> Row | None:
    """The subscription with this Razorpay ID, locked."""
    return _one(conn, SELECT_BY_RAZORPAY_ID, {"id": razorpay_id})


def lock_by_id(conn: Connection, sub_id: str) -> Row | None:
    """A subscription by our ID, locked."""
    return _one(conn, SELECT_BY_ID, {"id": sub_id})


def insert_checkout(
    conn: Connection, user_id: str, plan_code: str, currency: str, now: datetime
) -> str:
    """A ``created`` Razorpay subscription row (one per user, unique index)."""
    params = {"user_id": user_id, "plan_code": plan_code, "currency": currency, "now": now}
    return str(conn.execute(INSERT_CHECKOUT, params).scalar())


def insert_manual(
    conn: Connection, user_id: str, plan_code: str, period_end: datetime | None, now: datetime
) -> str:
    """An ``active`` manual subscription (admin plan change, FR-ADM-04)."""
    params = {"user_id": user_id, "plan_code": plan_code, "period_end": period_end, "now": now}
    return str(conn.execute(INSERT_MANUAL, params).scalar())


def update_subscription(conn: Connection, sub_id: str, now: datetime, **fields: Any) -> None:  # noqa: ANN401
    """Set the given columns (whitelisted names) and ``updated_at``."""
    bad = sorted(set(fields) - UPDATABLE)
    if bad:
        raise ValueError(f"not updatable: {bad}")
    sets = ", ".join(f"{name} = :{name}" for name in fields)
    stmt = text(f"UPDATE subscriptions SET {sets}, updated_at = :now WHERE id = :id")  # noqa: S608
    conn.execute(stmt, {**fields, "id": sub_id, "now": now})


def expire_trials(conn: Connection, user_id: str, now: datetime) -> int:
    """End the user's running trial (before an activation; one live row per user)."""
    return conn.execute(EXPIRE_TRIALS, {"user_id": user_id, "now": now}).rowcount


def end_live(conn: Connection, user_id: str, now: datetime) -> list[Row]:
    """Expire every open subscription now (admin plan change); returns what was ended."""
    return _all(conn, END_LIVE, {"user_id": user_id, "now": now})


def claim_slot(conn: Connection, plan_code: str) -> bool:
    """Take one founder slot if any is left (atomic; the CHECK keeps used <= cap)."""
    return conn.execute(CLAIM_SLOT, {"code": plan_code}).first() is not None


def give_back_slot(conn: Connection, plan_code: str) -> None:
    """Return one slot (a reservation lapsed or was replaced)."""
    conn.execute(GIVE_BACK_SLOT, {"code": plan_code})


def insert_claim(
    conn: Connection,
    plan_code: str,
    user_id: str,
    sub_id: str | None,
    until: datetime,
    now: datetime,
) -> str:
    """A ``reserved`` founder claim."""
    params = {"code": plan_code, "user_id": user_id, "sub_id": sub_id, "until": until, "now": now}
    return str(conn.execute(INSERT_CLAIM, params).scalar())


def insert_confirmed_claim(
    conn: Connection, plan_code: str, user_id: str, sub_id: str, now: datetime
) -> str:
    """A ``confirmed`` claim (a payment re-claimed a slot after its reservation lapsed)."""
    params = {"code": plan_code, "user_id": user_id, "sub_id": sub_id, "now": now}
    return str(conn.execute(INSERT_CONFIRMED_CLAIM, params).scalar())


def attach_claim(conn: Connection, claim_id: str, sub_id: str) -> None:
    """Link a reservation to its checkout row."""
    conn.execute(
        text("UPDATE founder_claims SET subscription_id = :s WHERE id = :c"),
        {"s": sub_id, "c": claim_id},
    )


def claim_for_subscription(conn: Connection, sub_id: str) -> Row | None:
    """The newest founder claim of a subscription, locked."""
    return _one(conn, SELECT_CLAIM_FOR_SUB, {"sub_id": sub_id})


def user_claim(conn: Connection, plan_code: str, user_id: str) -> Row | None:
    """The user's reserved or confirmed claim on a founder plan, locked."""
    return _one(conn, SELECT_USER_CLAIM, {"code": plan_code, "user_id": user_id})


def confirm_claim(conn: Connection, claim_id: str, now: datetime) -> None:
    """``reserved`` -> ``confirmed``."""
    conn.execute(CONFIRM_CLAIM, {"id": claim_id, "now": now})


def release_claim(conn: Connection, claim_id: str, now: datetime) -> bool:
    """``reserved`` -> ``released`` and the slot back, in one statement pair."""
    code = conn.execute(RELEASE_CLAIM, {"id": claim_id, "now": now}).scalar()
    if code is None:
        return False
    give_back_slot(conn, str(code))
    return True


def lapsed_claims(conn: Connection, now: datetime, limit: int = 200) -> list[Row]:
    """Reservations past ``reserved_until``, locked (skips rows another worker holds)."""
    return _all(conn, SELECT_LAPSED_CLAIMS, {"now": now, "limit": limit})


def founder_slots(conn: Connection) -> list[Row]:
    """Cap and used of every founder plan."""
    return _all(conn, SELECT_SLOTS, {})


def due(conn: Connection, kind: str, now: datetime) -> list[Row]:
    """Rows the expiry job must move (trial, grace, cancelled, ended or pending)."""
    stmt = {
        "trial": DUE_TRIALS,
        "grace": DUE_GRACE,
        "cancelled": DUE_CANCELLED,
        "pending": DUE_PENDING,
        "ended": DUE_ENDED,
    }[kind]
    return _all(conn, stmt, {"now": now})


def stale_checkouts(conn: Connection, before: datetime) -> list[Row]:
    """``created`` rows older than ``before`` with no live founder reservation."""
    return _all(conn, STALE_CHECKOUTS, {"before": before})


def trials_ending(conn: Connection, now: datetime, soon: datetime) -> list[Row]:
    """Running trials that end between ``now`` and ``soon``."""
    return _all(conn, TRIALS_ENDING, {"now": now, "soon": soon})


def user_contact(conn: Connection, user_id: str) -> Row | None:
    """E-mail, name and time zone of a live user."""
    return _one(conn, SELECT_USER_EMAIL, {"id": user_id})


def plans_by_code(conn: Connection, codes: Sequence[str]) -> dict[str, str]:
    """Names for plan codes."""
    rows = conn.execute(
        text("SELECT code, name FROM plans WHERE code = ANY(:c)"), {"c": list(codes)}
    ).mappings()
    return {r["code"]: r["name"] for r in rows}


SELECT_HISTORY = text(
    f"SELECT {SUB_COLUMNS} FROM subscriptions s WHERE s.user_id = :user_id"  # noqa: S608
    " ORDER BY s.created_at DESC, s.id LIMIT 50"
)
SELECT_ALL_PRICES = text(
    "SELECT p.code, p.name, p.is_paid, p.is_default, p.active, p.is_public, pp.currency,"
    " pp.amount_minor, pp.interval, (pp.razorpay_plan_id IS NOT NULL) AS checkout_available"
    " FROM plans p LEFT JOIN plan_prices pp ON pp.plan_code = p.code AND pp.active"
    " ORDER BY p.sort_order, p.code, pp.currency"
)


def subscription_history(conn: Connection, user_id: str) -> list[Row]:
    """Every subscription of a user, newest first."""
    return _all(conn, SELECT_HISTORY, {"user_id": user_id})


def plan_price_rows(conn: Connection) -> list[Row]:
    """Plans joined with their active prices (no Razorpay IDs)."""
    return _all(conn, SELECT_ALL_PRICES, {})
