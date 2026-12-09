from tradelens.core.config import AppConfig


def test_config_defaults_when_env_empty():
    cfg = AppConfig.from_env({})
    assert cfg.app_env == "development"
    assert (cfg.database_url, cfg.redis_url) == ("", "")
    assert cfg.enable_api_docs is False
    assert (cfg.heartbeat_interval_seconds, cfg.heartbeat_ttl_seconds) == (5, 15)


def test_config_reads_values():
    cfg = AppConfig.from_env(
        {"APP_ENV": "production", "ENABLE_API_DOCS": "TRUE", "HEARTBEAT_TTL_SECONDS": "20"}
    )
    assert cfg.app_env == "production" and cfg.enable_api_docs is True
    assert cfg.heartbeat_ttl_seconds == 20


def test_config_rejects_ttl_not_above_interval():
    import pytest

    with pytest.raises(ValueError, match="HEARTBEAT_TTL_SECONDS"):
        AppConfig.from_env({"HEARTBEAT_INTERVAL_SECONDS": "15", "HEARTBEAT_TTL_SECONDS": "15"})


def test_config_rejects_non_integer_value():
    import pytest

    with pytest.raises(ValueError, match="HEARTBEAT_TTL_SECONDS"):
        AppConfig.from_env({"HEARTBEAT_TTL_SECONDS": "abc"})


# ---------------------------------------------------------------- Day 7: billing and admin keys


def test_razorpay_keys_follow_mode_and_secrets_stay_out_of_repr():
    """DD 6.1: the keys of RAZORPAY_MODE are used; secrets never appear in repr or logs."""
    cfg = AppConfig.from_env({
        "RAZORPAY_MODE": "test", "RAZORPAY_KEY_ID_TEST": "rzp_test_abc",
        "RAZORPAY_KEY_SECRET_TEST": "sekret-value-1", "RAZORPAY_WEBHOOK_SECRET_TEST": "hook-2",
        "RAZORPAY_KEY_ID_LIVE": "rzp_live_zzz", "TOTP_ENCRYPTION_KEY": "totp-key-3",
    })  # fmt: skip
    assert (cfg.razorpay_mode, cfg.razorpay_key_id) == ("test", "rzp_test_abc")
    assert cfg.razorpay_key_secret == "sekret-value-1"
    assert cfg.razorpay_webhook_secret == "hook-2"
    text = repr(cfg)
    for secret in ("sekret-value-1", "hook-2", "totp-key-3", "s" * 0 + "rzp_live_zzz"):
        assert secret not in text


def test_billing_policy_and_admin_defaults():
    cfg = AppConfig.from_env({})
    assert (cfg.refund_window_days, cfg.payment_grace_days) == (7, 3)
    assert cfg.founder_reservation_minutes == 30
    assert cfg.admin_session_hours == 8
    assert cfg.cf_access_enabled is False


def test_razorpay_problem_names_a_wrong_prefix():
    from tradelens.core.config import razorpay_problem

    ok = AppConfig.from_env({"RAZORPAY_MODE": "test", "RAZORPAY_KEY_ID_TEST": "rzp_test_x"})
    bad = AppConfig.from_env({"RAZORPAY_MODE": "live", "RAZORPAY_KEY_ID_LIVE": "rzp_test_x"})
    unknown = AppConfig.from_env({"RAZORPAY_MODE": "sandbox"})
    assert razorpay_problem(ok) is None
    assert "rzp_live_" in str(razorpay_problem(bad))
    assert "RAZORPAY_MODE" in str(razorpay_problem(unknown))
    assert razorpay_problem(AppConfig.from_env({})) is None  # no keys: checkout unavailable


def test_fake_razorpay_only_in_development_and_test():
    on = {"RAZORPAY_GATEWAY": "fake"}
    assert AppConfig.from_env({**on, "APP_ENV": "development"}).razorpay_fake is True
    assert AppConfig.from_env({**on, "APP_ENV": "test"}).razorpay_fake is True
    for env in ("staging", "production"):
        assert AppConfig.from_env({**on, "APP_ENV": env}).razorpay_fake is False
