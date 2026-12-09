"""Razorpay adapter over a mock transport: requests, auth, errors (no network)."""

import base64
import json

import httpx
import pytest

from tradelens.integrations.razorpay.client import RazorpayGateway
from tradelens.modules.billing.ports import GatewayError

KEY, SECRET = "rzp_test_unitkey", "unit-secret-never-shown"  # fabricated


def gateway(handler):
    return RazorpayGateway(KEY, SECRET, transport=httpx.MockTransport(handler))


def test_create_subscription_sends_plan_and_basic_auth():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers["authorization"]
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "sub_abc", "status": "created"})

    out = gateway(handler).create_subscription("plan_X1", 120, {"user_id": "u1"})
    assert out["id"] == "sub_abc"
    assert seen["path"] == "/v1/subscriptions"
    assert seen["body"] == {
        "plan_id": "plan_X1",
        "total_count": 120,
        "quantity": 1,
        "customer_notify": 1,
        "notes": {"user_id": "u1"},
    }
    assert seen["auth"] == "Basic " + base64.b64encode(f"{KEY}:{SECRET}".encode()).decode()


def test_update_cancel_and_refund_paths():
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path, json.loads(request.content or b"{}")))
        return httpx.Response(200, json={"id": "x", "items": []})

    gw = gateway(handler)
    gw.update_subscription("sub_1", "plan_2", at_cycle_end=True)
    gw.cancel_subscription("sub_1", at_cycle_end=False)
    gw.create_refund("pay_9", 500, {"refund_request_id": "r"})
    gw.list_refunds("pay_9")
    assert calls[0][:2] == ("PATCH", "/v1/subscriptions/sub_1")
    assert calls[0][2]["schedule_change_at"] == "cycle_end"
    assert calls[1] == ("POST", "/v1/subscriptions/sub_1/cancel", {"cancel_at_cycle_end": 0})
    assert calls[2][1] == "/v1/payments/pay_9/refund" and calls[2][2]["amount"] == 500
    assert calls[3][:2] == ("GET", "/v1/payments/pay_9/refunds")


def test_errors_never_contain_the_secret():
    def bad(_request):
        return httpx.Response(
            400,
            json={
                "error": {
                    "code": "BAD_REQUEST_ERROR",
                    "description": "The id provided does not exist",
                }
            },
        )

    with pytest.raises(GatewayError) as err:
        gateway(bad).cancel_subscription("sub_1", at_cycle_end=True)
    assert "does not exist" in str(err.value) and SECRET not in str(err.value)

    def down(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(GatewayError) as err:
        gateway(down).list_refunds("pay_1")
    assert SECRET not in str(err.value) and KEY not in str(err.value)


def test_ids_are_checked_before_they_reach_a_url():
    with pytest.raises(GatewayError):
        gateway(lambda r: httpx.Response(200, json={})).cancel_subscription(
            "../x", at_cycle_end=True
        )
