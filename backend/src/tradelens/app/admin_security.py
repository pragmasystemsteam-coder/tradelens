"""The signed-in staff user of an admin request (DD 4.1, 4.7; task 3.5a).

Order: Cloudflare Access token when enabled (401), admin session cookie ``__Host-tl_admin``
(8 hours absolute; customer cookies are never valid here and the reverse), the Access
e-mail must equal the staff user's, then on unsafe methods ``Origin`` = ``ADMIN_URL`` and
``X-CSRF-Token`` (403), then 120 requests a minute. Roles: ``support`` and ``admin``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy import Connection

from tradelens.app.cf_access import HEADER, AccessVerifier
from tradelens.core.config import AppConfig
from tradelens.core.deps import Staff, get_clock, get_config, get_conn, get_redis
from tradelens.core.errors import ApiError, not_authenticated
from tradelens.core.rate_limit import enforce
from tradelens.core.security import UNSAFE_METHODS, csrf_ok, origin_of, origin_ok
from tradelens.modules.accounts.public import resolve_staff_session

ADMIN_COOKIE = "__Host-tl_admin"
ADMIN_CSRF_COOKIE = "__Host-tl_admin_csrf"
CSRF_HEADER = "X-CSRF-Token"


def check_admin_origin(request: Request, cfg: AppConfig) -> None:
    """403 ``origin_mismatch`` unless ``Origin`` is the admin app's own origin."""
    if not origin_ok(request.headers.get("origin"), (origin_of(cfg.admin_url),)):
        raise ApiError(403, "origin_mismatch", "Request origin not allowed")


def make_staff_dependency(verifier: AccessVerifier | None) -> Callable[..., Staff]:
    """The ``get_staff`` implementation; ``verifier`` is None when Access is off."""

    def staff(
        request: Request,
        conn: Annotated[Connection, Depends(get_conn, scope="function")],
        redis: Annotated[Any, Depends(get_redis)],  # noqa: ANN401 - redis.Redis
        cfg: Annotated[AppConfig, Depends(get_config)],
        clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    ) -> Staff:
        access_email = None if verifier is None else verifier.email(request.headers.get(HEADER))
        token = request.cookies.get(ADMIN_COOKIE)
        if not token:
            raise not_authenticated()
        user, sid = resolve_staff_session(conn, cfg.session_secret, token, clock())
        if access_email is not None and access_email.lower() != str(user["email"]).lower():
            raise not_authenticated()
        if request.method in UNSAFE_METHODS:
            check_admin_origin(request, cfg)
            if not csrf_ok(cfg.csrf_secret, sid, request.headers.get(CSRF_HEADER)):
                raise ApiError(403, "csrf_failed", "Missing or wrong CSRF token")
        uid = str(user["id"])
        enforce(redis, f"api:admin:{uid}", cfg.rate_api_user)
        return Staff(user_id=uid, email=str(user["email"]), role=str(user["role"]),
                     session_id=sid)  # fmt: skip

    return staff


def access_email_for_login(verifier: AccessVerifier | None, request: Request) -> str | None:
    """Sign-in is behind Access too: its token e-mail must match the account signing in."""
    return None if verifier is None else verifier.email(request.headers.get(HEADER))
