"""Staff users with a TOTP second factor and signed-in admin clients (task 3.5a)."""

import uuid

from api_support import FAST_HASH, NOW, PASSWORD
from fastapi.testclient import TestClient

from tradelens.core.totp import code_at, encrypt_secret, new_secret
from tradelens.modules.accounts.public import create_account, set_staff_totp

ADMIN_ORIGIN = "https://admin.test"
TOTP_KEY = "t" * 40  # fabricated test key
ADMIN_OVERRIDES = {"admin_url": ADMIN_ORIGIN, "totp_encryption_key": TOTP_KEY}


def new_staff(engine, role="admin", with_totp=True):
    """A staff user; returns (email, user id, TOTP secret or None)."""
    email = f"{role}{uuid.uuid4().hex[:10]}@example.com"
    secret = new_secret() if with_totp else None
    with engine.begin() as conn:
        uid = create_account(conn, email, role, FAST_HASH.hash(PASSWORD))
        if secret:
            set_staff_totp(conn, uid, encrypt_secret(TOTP_KEY, secret))
    return email, uid, secret


def admin_client(app, headers=None):
    return TestClient(
        app, base_url="https://testserver", headers={"Origin": ADMIN_ORIGIN, **(headers or {})}
    )


def admin_login(app, email, secret, password=PASSWORD, at=NOW, headers=None):
    c = admin_client(app, headers)
    r = c.post(
        "/api/admin/v1/auth/login",
        json={"email": email, "password": password, "totp_code": code_at(secret, at)},
    )
    return c, r


def staff_signed_in(app, email, secret, headers=None):
    c, r = admin_login(app, email, secret, headers=headers)
    assert r.status_code == 200, r.text
    c.headers["X-CSRF-Token"] = c.cookies.get("__Host-tl_admin_csrf")
    return c
