"""Razorpay webhook signature: HMAC-SHA256 of the raw body (DD 4.5). Fabricated payloads only."""

import hashlib
import hmac

from tradelens.modules.billing.public import webhook_signature_ok

SECRET = "unit-test-webhook-secret"
BODY = b'{"event":"subscription.activated","payload":{}}'


def sign(body, secret=SECRET):
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_good_signature_accepted():
    assert webhook_signature_ok(SECRET, BODY, sign(BODY))


def test_bad_or_missing_signature_refused():
    assert not webhook_signature_ok(SECRET, BODY, sign(BODY, "other"))
    assert not webhook_signature_ok(SECRET, BODY + b" ", sign(BODY))
    assert not webhook_signature_ok(SECRET, BODY, None)
    assert not webhook_signature_ok(SECRET, BODY, "é")
    assert not webhook_signature_ok("", BODY, sign(BODY, ""))  # no secret configured
