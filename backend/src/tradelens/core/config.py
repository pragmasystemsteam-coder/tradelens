"""Application configuration read from environment variables (Detailed Design 6.1)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
DEFAULT_APP_ENV = "development"
DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 5
DEFAULT_HEARTBEAT_TTL_SECONDS = 15
RAZORPAY_MODES = ("test", "live")


def env_bool(value: str | None) -> bool:
    """Interpret an environment value as a boolean.

    Args:
        value: Raw value such as "true", "1", "no" or None.

    Returns:
        True only for 1, true, yes or on (any case); False otherwise.
    """
    return (value or "").strip().lower() in TRUE_VALUES


def env_int(source: Mapping[str, str], key: str, default: int) -> int:
    """Read an integer environment variable.

    Args:
        source: Environment mapping.
        key: Variable name.
        default: Value when the variable is unset or empty.

    Returns:
        The integer value.

    Raises:
        ValueError: If the value is not an integer (the message names the variable).
    """
    raw = source.get(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{key} must be an integer, got {raw!r}") from exc


@dataclass(frozen=True, slots=True)
class AppConfig:
    """Settings shared by the API and the worker.

    Attributes:
        app_env: development, staging or production.
        database_url: SQLAlchemy URL of the application role ("" when unset).
        redis_url: Redis URL ("" when unset).
        enable_api_docs: Serve /docs and /openapi.json (must be false in production).
        heartbeat_interval_seconds: How often the worker writes its heartbeat.
        heartbeat_ttl_seconds: Age after which the heartbeat counts as stale.
    """

    app_env: str
    database_url: str
    redis_url: str
    enable_api_docs: bool
    heartbeat_interval_seconds: int
    heartbeat_ttl_seconds: int
    session_secret: str = ""
    csrf_secret: str = ""
    app_url: str = "https://app.tradelens.com"
    config_dir: str = "config"
    session_idle_days: int = 7
    max_sessions_per_user: int = 2
    rate_login_account: int = 5
    rate_login_ip: int = 20
    rate_api_user: int = 120
    rate_custom_chart: int = 20
    sse_max_streams: int = 6
    sse_price_throttle_ms: int = 500
    sse_ping_seconds: int = 25
    price_stale_after_seconds: int = 60
    email_verify_ttl_hours: int = 24
    password_reset_ttl_minutes: int = 60
    rate_anon_ip: int = 5
    # Razorpay (DD 6.1): the three keys of RAZORPAY_MODE; secrets never appear in repr.
    razorpay_mode: str = "test"
    razorpay_key_id: str = ""
    razorpay_key_secret: str = field(default="", repr=False)
    razorpay_webhook_secret: str = field(default="", repr=False)
    refund_window_days: int = 7
    payment_grace_days: int = 3
    founder_reservation_minutes: int = 30
    # Admin app (DD 4.1, 6.1)
    admin_url: str = "https://admin.tradelens.com"
    admin_session_hours: int = 8
    totp_encryption_key: str = field(default="", repr=False)
    cf_access_enabled: bool = False
    cf_access_team_domain: str = ""
    cf_access_aud: str = ""
    admin_alert_emails: tuple[str, ...] = ()
    # RAZORPAY_GATEWAY=fake: an in-memory Razorpay for the E2E stack; development/test only.
    razorpay_fake: bool = False

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> AppConfig:
        """Build the configuration from environment variables.

        Args:
            env: Mapping to read instead of os.environ (used by tests).

        Returns:
            The parsed configuration.

        Raises:
            ValueError: If a numeric variable is not an integer, or the heartbeat TTL
                is not longer than its interval.
        """
        source: Mapping[str, str] = os.environ if env is None else env
        interval = env_int(source, "HEARTBEAT_INTERVAL_SECONDS", DEFAULT_HEARTBEAT_INTERVAL_SECONDS)
        ttl = env_int(source, "HEARTBEAT_TTL_SECONDS", DEFAULT_HEARTBEAT_TTL_SECONDS)
        if ttl <= interval:
            raise ValueError(
                "HEARTBEAT_TTL_SECONDS must be greater than HEARTBEAT_INTERVAL_SECONDS,"
                " or the worker flaps unhealthy"
            )
        return cls(
            app_env=source.get("APP_ENV", DEFAULT_APP_ENV),
            database_url=source.get("DATABASE_URL", ""),
            redis_url=source.get("REDIS_URL", ""),
            enable_api_docs=env_bool(source.get("ENABLE_API_DOCS")),
            heartbeat_interval_seconds=interval,
            heartbeat_ttl_seconds=ttl,
            session_secret=source.get("SESSION_SECRET", ""),
            csrf_secret=source.get("CSRF_SECRET", ""),
            app_url=source.get("APP_URL", "https://app.tradelens.com"),
            config_dir=source.get("CONFIG_DIR", "config"),
            session_idle_days=env_int(source, "SESSION_IDLE_DAYS", 7),
            max_sessions_per_user=env_int(source, "MAX_SESSIONS_PER_USER", 2),
            rate_login_account=env_int(source, "RATE_LIMIT_LOGIN_PER_ACCOUNT_PER_MIN", 5),
            rate_login_ip=env_int(source, "RATE_LIMIT_LOGIN_PER_IP_PER_MIN", 20),
            rate_api_user=env_int(source, "RATE_LIMIT_API_PER_USER_PER_MIN", 120),
            rate_custom_chart=env_int(source, "RATE_LIMIT_CUSTOM_CHART_PER_USER_PER_MIN", 20),
            sse_max_streams=env_int(source, "SSE_MAX_STREAMS_PER_USER", 6),
            sse_price_throttle_ms=env_int(source, "SSE_PRICE_THROTTLE_MS", 500),
            price_stale_after_seconds=env_int(source, "PRICE_STALE_AFTER_SECONDS", 60),
            email_verify_ttl_hours=env_int(source, "EMAIL_VERIFY_TTL_HOURS", 24),
            password_reset_ttl_minutes=env_int(source, "PASSWORD_RESET_TTL_MINUTES", 60),
            rate_anon_ip=env_int(source, "RATE_LIMIT_ANON_PER_IP_PER_MIN", 5),
            **_billing_admin(source),
        )


def _billing_admin(source: Mapping[str, str]) -> dict[str, Any]:
    """Razorpay, billing policy and admin keys (DD 6.1)."""
    mode = source.get("RAZORPAY_MODE", "test").strip().lower()
    suffix = mode.upper()
    emails = tuple(e.strip() for e in source.get("ADMIN_ALERT_EMAILS", "").split(",") if e.strip())
    return {
        "razorpay_mode": mode,
        "razorpay_key_id": source.get(f"RAZORPAY_KEY_ID_{suffix}", "").strip(),
        "razorpay_key_secret": source.get(f"RAZORPAY_KEY_SECRET_{suffix}", "").strip(),
        "razorpay_webhook_secret": source.get(f"RAZORPAY_WEBHOOK_SECRET_{suffix}", "").strip(),
        "refund_window_days": env_int(source, "REFUND_WINDOW_DAYS", 7),
        "payment_grace_days": env_int(source, "PAYMENT_GRACE_DAYS", 3),
        "founder_reservation_minutes": env_int(source, "FOUNDER_RESERVATION_MINUTES", 30),
        "admin_url": source.get("ADMIN_URL", "https://admin.tradelens.com"),
        "admin_session_hours": env_int(source, "ADMIN_SESSION_HOURS", 8),
        "totp_encryption_key": source.get("TOTP_ENCRYPTION_KEY", ""),
        "cf_access_enabled": env_bool(source.get("CF_ACCESS_ENABLED")),
        "cf_access_team_domain": source.get("CF_ACCESS_TEAM_DOMAIN", "").strip(),
        "cf_access_aud": source.get("CF_ACCESS_AUD", "").strip(),
        "admin_alert_emails": emails,
        "razorpay_fake": source.get("RAZORPAY_GATEWAY", "").strip().lower() == "fake"
        and source.get("APP_ENV", DEFAULT_APP_ENV) in ("development", "test")
        and mode != "live",
    }


def razorpay_problem(cfg: AppConfig) -> str | None:
    """Why the Razorpay settings must not be used, or None (DD 6.1).

    The mode must be ``test`` or ``live`` and a configured key ID must carry the matching
    ``rzp_test_`` / ``rzp_live_`` prefix, so test keys never run in live mode or the reverse.
    Missing keys are not a problem here: checkout then answers ``provider_error``.
    """
    if cfg.razorpay_mode not in RAZORPAY_MODES:
        return f"RAZORPAY_MODE must be one of {RAZORPAY_MODES}"
    prefix = f"rzp_{cfg.razorpay_mode}_"
    if cfg.razorpay_key_id and not cfg.razorpay_key_id.startswith(prefix):
        return f"RAZORPAY_KEY_ID_{cfg.razorpay_mode.upper()} must start with {prefix}"
    return None
