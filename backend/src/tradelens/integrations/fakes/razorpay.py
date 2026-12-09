"""An in-memory Razorpay for tests and the E2E stack: no network, nothing is charged.

Records every call; IDs look like Razorpay's (``sub_...``, ``rfnd_...``). ``fail`` makes the
next calls raise ``GatewayError`` (provider down).
"""

from __future__ import annotations

import secrets
from collections.abc import Mapping, Sequence
from typing import Any

from tradelens.modules.billing.ports import Entity, GatewayError


class FakeRazorpay:
    """Implements ``billing.ports.PaymentGateway`` in memory."""

    def __init__(self, key_id: str = "rzp_test_fake") -> None:
        """Create an empty fake."""
        self._key_id = key_id
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.refunds: dict[str, list[dict[str, Any]]] = {}
        self.fail = False

    @property
    def key_id(self) -> str:
        """The fake public key."""
        return self._key_id

    def _record(self, name: str, **args: Any) -> None:  # noqa: ANN401
        if self.fail:
            raise GatewayError("fake Razorpay is down")
        self.calls.append((name, args))

    def create_subscription(
        self, plan_id: str, total_count: int, notes: Mapping[str, str]
    ) -> Entity:
        """A new ``created`` subscription."""
        self._record(
            "create_subscription", plan_id=plan_id, total_count=total_count, notes=dict(notes)
        )
        return {"id": f"sub_fake{secrets.token_hex(7)}", "plan_id": plan_id, "status": "created"}

    def update_subscription(
        self, subscription_id: str, plan_id: str, *, at_cycle_end: bool
    ) -> Entity:
        """Echo the update."""
        self._record(
            "update_subscription",
            subscription_id=subscription_id,
            plan_id=plan_id,
            at_cycle_end=at_cycle_end,
        )
        return {"id": subscription_id, "plan_id": plan_id}

    def cancel_subscription(self, subscription_id: str, *, at_cycle_end: bool) -> Entity:
        """Echo the cancellation."""
        self._record(
            "cancel_subscription", subscription_id=subscription_id, at_cycle_end=at_cycle_end
        )
        return {"id": subscription_id, "status": "active" if at_cycle_end else "cancelled"}

    def create_refund(self, payment_id: str, amount_minor: int, notes: Mapping[str, str]) -> Entity:
        """A ``pending`` refund."""
        self._record(
            "create_refund", payment_id=payment_id, amount_minor=amount_minor, notes=dict(notes)
        )
        refund = {
            "id": f"rfnd_fake{secrets.token_hex(7)}",
            "payment_id": payment_id,
            "amount": amount_minor,
            "notes": dict(notes),
            "status": "pending",
        }
        self.refunds.setdefault(payment_id, []).append(refund)
        return refund

    def list_refunds(self, payment_id: str) -> Sequence[Entity]:
        """Refunds made through this fake."""
        self._record("list_refunds", payment_id=payment_id)
        return list(self.refunds.get(payment_id, []))

    def names(self) -> list[str]:
        """Names of the calls made, in order (list_refunds lookups left out)."""
        return [name for name, _ in self.calls if name != "list_refunds"]
