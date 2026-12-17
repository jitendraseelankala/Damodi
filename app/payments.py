"""Optional Stripe test-mode charge for Case 2 (traveller pays Damodi once).

If STRIPE_SECRET_KEY is not set, the app skips the charge and says so on screen.
We authorise first (capture_method=manual), book, then capture only what was booked.
Uses Stripe's test PaymentMethod `pm_card_visa`, so no card number is handled here.
"""
from __future__ import annotations

from decimal import Decimal

import httpx

from .models import ProviderError

API = "https://api.stripe.com/v1"


def to_minor(amount: Decimal) -> int:
    return int((amount * 100).to_integral_value())


class StripeCharge:
    def __init__(self, secret_key: str, client: httpx.AsyncClient | None = None):
        if not secret_key.startswith("sk_test_"):
            raise ValueError("Only Stripe test keys are allowed")
        self.key = secret_key
        self.client = client or httpx.AsyncClient(timeout=30)

    async def _post(self, path: str, data: dict) -> dict:
        r = await self.client.post(API + path, data=data, auth=(self.key, ""))
        body = r.json()
        if r.status_code >= 400:
            raise ProviderError("Stripe", body.get("error", {}).get("message", r.text[:200]), r.status_code)
        return body

    async def authorise(self, amount: Decimal, currency: str, description: str,
                        idempotency_key: str) -> dict:
        return await self._post("/payment_intents", {
            "amount": to_minor(amount), "currency": currency.lower(),
            "payment_method": "pm_card_visa",
            "automatic_payment_methods[enabled]": "true",
            "automatic_payment_methods[allow_redirects]": "never",
            "confirm": "true", "capture_method": "manual",
            "description": description,
            "metadata[idempotency]": idempotency_key,
        })

    async def capture(self, pi_id: str, amount: Decimal) -> dict:
        return await self._post(f"/payment_intents/{pi_id}/capture",
                                {"amount_to_capture": to_minor(amount)})

    async def cancel(self, pi_id: str) -> dict:
        return await self._post(f"/payment_intents/{pi_id}/cancel", {})
