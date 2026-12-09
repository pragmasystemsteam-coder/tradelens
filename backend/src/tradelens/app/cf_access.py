"""Cloudflare Access JWT verification for the admin app (DD 4.1, 6.1; task 3.5a).

Every admin request carries ``Cf-Access-Jwt-Assertion``: RS256-signed by the team's keys
(``https://<team>/cdn-cgi/access/certs``), ``aud`` = ``CF_ACCESS_AUD``, not expired, and its
``email`` must equal the signed-in staff user's. Off (``CF_ACCESS_ENABLED=false``) outside
production; the API refuses to start with it off in production.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

import httpx
import jwt

from tradelens.core.errors import not_authenticated

JWKS_TTL_SECONDS = 3600
MISS_REFETCH_SECONDS = 60  # an unknown kid refetches the keys at most once a minute
TIMEOUT_SECONDS = 5.0
HEADER = "cf-access-jwt-assertion"

JwksFetch = Callable[[], Mapping[str, Any]]


def https_jwks(team_domain: str) -> JwksFetch:
    """Fetch the team's signing keys over HTTPS."""

    def fetch() -> Mapping[str, Any]:
        url = f"https://{team_domain}/cdn-cgi/access/certs"
        response = httpx.get(url, timeout=TIMEOUT_SECONDS)
        response.raise_for_status()
        return dict(response.json())

    return fetch


class AccessVerifier:
    """Checks Cloudflare Access tokens; keys are cached for an hour and refetched on a miss."""

    def __init__(self, team_domain: str, audience: str, fetch: JwksFetch) -> None:
        """Create the verifier for one team and application audience."""
        self._issuer = f"https://{team_domain}"
        self._audience = audience
        self._fetch = fetch
        self._keys: dict[str, Any] = {}
        self._at = 0.0
        self._lock = threading.Lock()

    def _key(self, kid: str) -> Any:  # noqa: ANN401 - a cryptography public key
        with self._lock:
            age = time.monotonic() - self._at
            stale = age > JWKS_TTL_SECONDS or not self._keys
            if stale or (kid not in self._keys and age > MISS_REFETCH_SECONDS):
                try:
                    doc = self._fetch()
                except (httpx.HTTPError, ValueError):
                    raise not_authenticated() from None
                self._keys = {k["kid"]: jwt.PyJWK(k).key for k in doc.get("keys", [])
                              if "kid" in k}  # fmt: skip
                self._at = time.monotonic()
            key = self._keys.get(kid)
        if key is None:
            raise not_authenticated()
        return key

    def email(self, token: str | None) -> str:
        """The verified e-mail of an Access token; 401 ``not_authenticated`` otherwise."""
        if not token:
            raise not_authenticated()
        try:
            kid = jwt.get_unverified_header(token).get("kid")
            if not isinstance(kid, str):
                raise not_authenticated()
            claims = jwt.decode(token, self._key(kid), algorithms=["RS256"],
                                audience=self._audience, issuer=self._issuer,
                                options={"require": ["exp", "aud", "email"]})  # fmt: skip
        except jwt.PyJWTError:
            raise not_authenticated() from None
        email = claims.get("email")
        if not isinstance(email, str) or not email:
            raise not_authenticated()
        return email
