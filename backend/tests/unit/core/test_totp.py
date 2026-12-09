from datetime import UTC, datetime, timedelta

from tradelens.core.totp import code_at, code_ok, decrypt_secret, encrypt_secret, new_secret

NOW = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
KEY = "k" * 40  # fabricated test key (derived into a Fernet key)


def test_secret_round_trips_encrypted_and_wrong_key_fails():
    secret = new_secret()
    token = encrypt_secret(KEY, secret)
    assert secret not in token
    assert decrypt_secret(KEY, token) == secret
    assert decrypt_secret("other" * 10, token) is None
    assert decrypt_secret(KEY, "garbage") is None


def test_code_valid_now_and_one_step_either_side_only():
    secret = new_secret()
    assert code_ok(secret, code_at(secret, NOW), NOW)
    assert code_ok(secret, code_at(secret, NOW - timedelta(seconds=30)), NOW)
    assert not code_ok(secret, code_at(secret, NOW - timedelta(minutes=5)), NOW)
    assert not code_ok(secret, "12345", NOW) and not code_ok(secret, "abcdef", NOW)
