"""``Idempotency-Key`` replay for money-moving posts (DD 4.1).

The answer to a key is kept 24 hours in Redis under ``idem:{actor}:{key}`` with a hash of
the request body. The same key with the same body replays the stored answer; with another
body it is 422 ``idempotency_conflict``. Without Redis nothing is replayed and the database
unique keys (one open checkout per user, one open refund per payment) are the backstop.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from redis.exceptions import RedisError

from tradelens.core.errors import ApiError

TTL_SECONDS = 24 * 3600
RedisClient = Any  # redis.Redis (sync); a fake in tests
Json = Any  # a JSON-serialisable answer


@dataclass(frozen=True, slots=True)
class Stored:
    """A replayed answer."""

    status: int
    body: Any


def require_key(header: str | None) -> str:
    """The key as a canonical UUID; 400 ``idempotency_key_required`` when missing or bad."""
    if not header:
        raise ApiError(400, "idempotency_key_required", "Idempotency-Key header is required")
    try:
        return str(uuid.UUID(header.strip()))
    except ValueError:
        raise ApiError(400, "idempotency_key_required",
                       "Idempotency-Key must be a UUID") from None  # fmt: skip


def _digest(body: Mapping[str, Any] | None) -> str:
    raw = json.dumps(body or {}, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def replay(
    redis: RedisClient, actor: str, key: str, body: Mapping[str, Any] | None
) -> Stored | None:
    """The stored answer for this key, or None; 422 when the body differs."""
    try:
        raw = redis.get(f"idem:{actor}:{key}")
    except (RedisError, OSError):
        return None
    if not raw:
        return None
    doc = json.loads(raw)
    if doc["hash"] != _digest(body):
        raise ApiError(422, "idempotency_conflict",
                       "This Idempotency-Key was used with a different request")  # fmt: skip
    return Stored(int(doc["status"]), doc["body"])


def remember(
    redis: RedisClient,
    actor: str,
    key: str,
    body: Mapping[str, Any] | None,
    status: int,
    answer: Json,
) -> None:
    """Keep the answer for 24 hours (best effort)."""
    doc = {"hash": _digest(body), "status": status, "body": answer}
    with contextlib.suppress(RedisError, OSError):
        redis.set(f"idem:{actor}:{key}", json.dumps(doc, default=str), ex=TTL_SECONDS)
