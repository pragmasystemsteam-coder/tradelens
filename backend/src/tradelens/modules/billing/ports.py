"""The payment gateway port billing calls; ``integrations.razorpay`` implements it (ADR-0001).

Methods return the raw Razorpay entity as a mapping. Every failure is a ``GatewayError``,
which the API answers with 502 ``provider_error`` after rolling the transaction back, so
nothing changes locally when Razorpay refuses or cannot be reached (DD 4.1).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol

Entity = Mapping[str, Any]


class GatewayError(Exception):
    """A payment gateway call failed. The message never contains keys or secrets."""


class PaymentGateway(Protocol):
    """Razorpay Subscriptions and Refunds, as billing uses them."""

    @property
    def key_id(self) -> str:
        """The public key ID the browser opens Razorpay Checkout with."""
        ...

    def create_subscription(
        self, plan_id: str, total_count: int, notes: Mapping[str, str]
    ) -> Entity:
        """Create a subscription for a Razorpay plan; ``notes`` carry our IDs."""
        ...

    def update_subscription(
        self, subscription_id: str, plan_id: str, *, at_cycle_end: bool
    ) -> Entity:
        """Move a subscription to another plan now or at the end of the current cycle."""
        ...

    def cancel_subscription(self, subscription_id: str, *, at_cycle_end: bool) -> Entity:
        """Cancel now or at the end of the current cycle."""
        ...

    def create_refund(self, payment_id: str, amount_minor: int, notes: Mapping[str, str]) -> Entity:
        """Refund ``amount_minor`` of a captured payment."""
        ...

    def list_refunds(self, payment_id: str) -> Sequence[Entity]:
        """Refunds already made for a payment (to avoid paying a refund twice)."""
        ...


class UnconfiguredGateway:
    """Used when no Razorpay keys are set: every call fails with ``provider_error``."""

    key_id = ""

    def _fail(self) -> GatewayError:
        return GatewayError("Razorpay is not configured")

    def create_subscription(
        self, plan_id: str, total_count: int, notes: Mapping[str, str]
    ) -> Entity:
        """Always fails."""
        raise self._fail()

    def update_subscription(
        self, subscription_id: str, plan_id: str, *, at_cycle_end: bool
    ) -> Entity:
        """Always fails."""
        raise self._fail()

    def cancel_subscription(self, subscription_id: str, *, at_cycle_end: bool) -> Entity:
        """Always fails."""
        raise self._fail()

    def create_refund(self, payment_id: str, amount_minor: int, notes: Mapping[str, str]) -> Entity:
        """Always fails."""
        raise self._fail()

    def list_refunds(self, payment_id: str) -> Sequence[Entity]:
        """Always fails."""
        raise self._fail()
