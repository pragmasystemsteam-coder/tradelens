"""Razorpay REST adapter implementing ``billing.ports.PaymentGateway`` (DD 4.2, 4.5, 4.6).

Uses the Subscriptions and Refunds API over HTTPS with HTTP basic auth (key ID and secret).
The secret is only ever passed to httpx's auth; it never appears in URLs, logs or error
messages. Error messages carry Razorpay's error description and code only.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

import httpx

from tradelens.modules.billing.ports import Entity, GatewayError

BASE_URL = "https://api.razorpay.com/v1"
TIMEOUT_SECONDS = 15.0
HTTP_OK_MAX = 299
MESSAGE_LIMIT = 200

log = logging.getLogger("tradelens.integrations.razorpay")


class RazorpayGateway:
    """Calls the Razorpay API with one key pair (test or live, chosen by RAZORPAY_MODE)."""

    def __init__(
        self,
        key_id: str,
        key_secret: str,
        *,
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        """Create the client.

        Args:
            key_id: ``rzp_test_...`` or ``rzp_live_...``.
            key_secret: The matching secret.
            base_url: API root (tests pass a mock transport instead of the network).
            transport: Optional httpx transport (``httpx.MockTransport`` in tests).
        """
        self._key_id = key_id
        self._http = httpx.Client(
            base_url=base_url,
            auth=(key_id, key_secret),
            timeout=TIMEOUT_SECONDS,
            transport=transport,
        )

    @property
    def key_id(self) -> str:
        """The public key ID for Razorpay Checkout."""
        return self._key_id

    def _call(self, method: str, path: str, body: Mapping[str, Any] | None = None) -> Any:  # noqa: ANN401
        try:
            response = self._http.request(method, path, json=body)
        except httpx.HTTPError as exc:
            log.warning("razorpay %s %s failed: %s", method, path, type(exc).__name__)
            raise GatewayError(f"Razorpay could not be reached ({type(exc).__name__})") from None
        if response.status_code > HTTP_OK_MAX:
            raise GatewayError(_describe(response))
        try:
            return response.json()
        except ValueError:
            raise GatewayError("Razorpay sent a reply that is not JSON") from None

    def create_subscription(
        self, plan_id: str, total_count: int, notes: Mapping[str, str]
    ) -> Entity:
        """``POST /subscriptions`` (Checkout then collects the first payment)."""
        body = {
            "plan_id": plan_id,
            "total_count": total_count,
            "quantity": 1,
            "customer_notify": 1,
            "notes": dict(notes),
        }
        return dict(self._call("POST", "/subscriptions", body))

    def update_subscription(
        self, subscription_id: str, plan_id: str, *, at_cycle_end: bool
    ) -> Entity:
        """``PATCH /subscriptions/{id}`` with ``schedule_change_at`` now or cycle_end."""
        body = {
            "plan_id": plan_id,
            "schedule_change_at": "cycle_end" if at_cycle_end else "now",
            "customer_notify": 1,
        }
        return dict(self._call("PATCH", f"/subscriptions/{_safe(subscription_id)}", body))

    def cancel_subscription(self, subscription_id: str, *, at_cycle_end: bool) -> Entity:
        """``POST /subscriptions/{id}/cancel``."""
        body = {"cancel_at_cycle_end": 1 if at_cycle_end else 0}
        return dict(self._call("POST", f"/subscriptions/{_safe(subscription_id)}/cancel", body))

    def create_refund(self, payment_id: str, amount_minor: int, notes: Mapping[str, str]) -> Entity:
        """``POST /payments/{id}/refund`` (normal speed)."""
        body = {"amount": amount_minor, "speed": "normal", "notes": dict(notes)}
        return dict(self._call("POST", f"/payments/{_safe(payment_id)}/refund", body))

    def list_refunds(self, payment_id: str) -> Sequence[Entity]:
        """``GET /payments/{id}/refunds``."""
        doc = self._call("GET", f"/payments/{_safe(payment_id)}/refunds")
        return [dict(item) for item in doc.get("items", [])]


def _safe(entity_id: str) -> str:
    """Razorpay IDs are ``prefix_alnum``; anything else is refused before it reaches a URL."""
    if not entity_id or not all(c.isalnum() or c == "_" for c in entity_id):
        raise GatewayError("invalid Razorpay ID")
    return entity_id


def _describe(response: httpx.Response) -> str:
    try:
        error = response.json().get("error", {})
        text = f"{error.get('code', 'ERROR')}: {error.get('description', '')}"
    except (ValueError, AttributeError):
        text = "no description"
    return f"Razorpay answered {response.status_code} ({text[:MESSAGE_LIMIT]})"
