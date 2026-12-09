"""``make create-staff EMAIL= ROLE=``: a staff user with a TOTP second factor (task 3.5a).

Development and staging only (fail closed, like ``create-user``). ``ROLE`` is ``support`` or
``admin``. The password comes from ``CREATE_USER_PASSWORD`` or is generated; a fresh TOTP
secret is stored encrypted with ``TOTP_ENCRYPTION_KEY``. The generated password, the secret
and its ``otpauth://`` URI are printed once, for the authenticator app; nothing else keeps
them. ``--reset-totp`` gives an existing staff user a new secret.
"""

from __future__ import annotations

import os
import secrets
import sys

from argon2 import PasswordHasher
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError

from tradelens.core.totp import encrypt_secret, new_secret, provisioning_uri
from tradelens.modules.accounts.public import (
    STAFF_ROLES,
    AccountError,
    create_account,
    set_staff_totp,
    staff_id_by_email,
    validate_account,
)

EXIT_OK, EXIT_FAILED = 0, 1
ALLOWED_ENVS = ("development", "staging")
MIN_KEY_LEN = 32
CONNECT_TIMEOUT_SECONDS = 5
USAGE = "usage: python -m tradelens.cli create-staff EMAIL support|admin [--reset-totp]\n"


def _fail(message: str) -> int:
    sys.stderr.write(f"create-staff: {message}\n")
    return EXIT_FAILED


def main(argv: list[str]) -> int:
    """Create (or re-key) one staff user in the database named by DATABASE_MIGRATION_URL."""
    app_env = os.environ.get("APP_ENV", "")
    if app_env not in ALLOWED_ENVS:
        return _fail(f"refused unless APP_ENV is development or staging (got {app_env or 'unset'})")
    reset = "--reset-totp" in argv
    args = [a for a in argv if a != "--reset-totp"]
    if len(args) != 2:  # noqa: PLR2004
        sys.stderr.write(USAGE)
        return EXIT_FAILED
    email, role = args
    if role not in STAFF_ROLES:
        return _fail(f"role must be one of {STAFF_ROLES}")
    try:
        validate_account(email, role)
    except AccountError as exc:
        return _fail(str(exc))
    key = os.environ.get("TOTP_ENCRYPTION_KEY", "")
    if len(key) < MIN_KEY_LEN or key == "change-me":
        return _fail("set TOTP_ENCRYPTION_KEY (32+ characters or a Fernet key)")
    url = os.environ.get("DATABASE_MIGRATION_URL")
    if not url:
        return _fail("set DATABASE_MIGRATION_URL")
    given = os.environ.get("CREATE_USER_PASSWORD", "")
    password = given or secrets.token_urlsafe(12)
    secret = new_secret()
    engine = create_engine(url, connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS})
    try:
        with engine.begin() as conn:
            if reset:
                found = staff_id_by_email(conn, email)
                if found is None:
                    return _fail(f"no staff user {email}")
                user_id = found
            else:
                user_id = create_account(conn, email, role, PasswordHasher().hash(password))
            set_staff_totp(conn, user_id, encrypt_secret(key, secret))
    except (SQLAlchemyError, ValueError) as exc:
        return _fail(f"failed ({type(exc).__name__}): {exc}")
    finally:
        engine.dispose()
    out = sys.stdout
    out.write(f"create-staff: {email} ({role}) id {user_id}\n")
    if not reset and not given:
        out.write(f"create-staff: generated password (shown once): {password}\n")
    out.write(f"create-staff: TOTP secret (shown once, add it to an authenticator): {secret}\n")
    out.write(f"create-staff: {provisioning_uri(secret, email)}\n")
    return EXIT_OK
