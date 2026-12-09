"""Staff second factor: 6-digit TOTP codes and the encrypted secret (DD 4.1, 4.7; task 3.5a).

The TOTP secret is stored only encrypted with Fernet (``users.totp_secret_enc``). The key
comes from ``TOTP_ENCRYPTION_KEY``: a Fernet key is used as is; any other value of at least
32 characters is turned into one with SHA-256, so a long random secret also works.
"""

from __future__ import annotations

import base64
import hashlib
from datetime import datetime

import pyotp
from cryptography.fernet import Fernet, InvalidToken

ISSUER = "TradeLens Admin"
VALID_WINDOW = 1  # the previous and next 30-second step are accepted (clock drift)
CODE_DIGITS = 6


def _fernet(key: str) -> Fernet:
    if not key:
        raise ValueError("TOTP_ENCRYPTION_KEY is not set")
    try:
        return Fernet(key.encode())
    except ValueError:
        return Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))


def new_secret() -> str:
    """A fresh base32 TOTP secret (160 bits)."""
    return pyotp.random_base32(32)


def encrypt_secret(key: str, secret: str) -> str:
    """The secret encrypted for ``users.totp_secret_enc``."""
    return _fernet(key).encrypt(secret.encode()).decode()


def decrypt_secret(key: str, token: str) -> str | None:
    """The plain secret, or None when the key does not match (never raises on bad input)."""
    try:
        return _fernet(key).decrypt(token.encode()).decode()
    except (InvalidToken, ValueError):
        return None


def code_ok(secret: str, code: str, now: datetime) -> bool:
    """Whether a 6-digit code is valid at ``now``."""
    code = code.replace(" ", "")
    if len(code) != CODE_DIGITS or not code.isdigit():
        return False
    return bool(pyotp.TOTP(secret).verify(code, for_time=now, valid_window=VALID_WINDOW))


def code_at(secret: str, now: datetime) -> str:
    """The code for ``now`` (tests and the setup CLI's self-check)."""
    return str(pyotp.TOTP(secret).at(now))


def provisioning_uri(secret: str, email: str) -> str:
    """``otpauth://`` URI for an authenticator app."""
    return str(pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=ISSUER))
