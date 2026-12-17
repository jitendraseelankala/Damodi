"""Thin Duffel Flights client (test mode). Docs: https://duffel.com/docs/api/v2"""
from __future__ import annotations

import httpx

from .models import FlightOffer, ProviderError, Segment, money

BASE = "https://api.duffel.com"


class Duffel:
    def __init__(self, token: str, client: httpx.AsyncClient | None = None):
        self.client = client or httpx.AsyncClient(timeout=60)
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Duffel-Version": "v2",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    async def _req(self, method: str, path: str, **kw) -> dict:
        try:
            r = await self.client.request(method, BASE + path, headers=self.headers, **kw)
        except httpx.HTTPError as e:
            raise ProviderError("Duffel", f"network error: {e}") from e
        if r.status_code >= 400:
            try:
                errs = r.json().get("errors", [])
                msg = "; ".join(e.get("message", "") for e in errs) or r.text[:300]
            except ValueError:
                msg = r.text[:300]
            raise ProviderError("Duffel", msg, r.status_code)
        return r.json()

    # ---------- search ----------
    async def search(self, origin: str, destination: str, depart: str,
                     ret: str | None, adults: int = 1) -> list[FlightOffer]:
        slices = [{"origin": origin, "destination": destination, "departure_date": depart}]
        if ret:
            slices.append({"origin": destination, "destination": origin, "departure_date": ret})
        body = {"data": {
            "slices": slices,
            "passengers": [{"type": "adult"} for _ in range(adults)],
            "cabin_class": "economy",
        }}
        data = await self._req("POST", "/air/offer_requests?return_offers=true&supplier_timeout=20000", json=body)
        offers = [parse_offer(o) for o in data["data"].get("offers", [])]
        return sorted(offers, key=lambda o: o.total)

    async def get_offer(self, offer_id: str) -> FlightOffer:
        data = await self._req("GET", f"/air/offers/{offer_id}")
        return parse_offer(data["data"])

    # ---------- orders ----------
    async def create_order(self, offer: FlightOffer, passengers: list[dict], hold: bool) -> dict:
        pax = []
        for pid, p in zip(offer.passenger_ids, passengers):
            pax.append({"id": pid, **p})
        body: dict = {"data": {"selected_offers": [offer.offer_id], "passengers": pax}}
        if hold:
            body["data"]["type"] = "hold"
        else:
            body["data"]["type"] = "instant"
            body["data"]["payments"] = [{
                "type": "balance", "currency": offer.currency, "amount": str(offer.total)}]
        data = await self._req("POST", "/air/orders", json=body)
        return data["data"]

    async def pay_order(self, order_id: str, amount, currency: str) -> dict:
        body = {"data": {"order_id": order_id, "payment": {
            "type": "balance", "amount": str(amount), "currency": currency}}}
        return (await self._req("POST", "/air/payments", json=body))["data"]

    async def get_order(self, order_id: str) -> dict:
        return (await self._req("GET", f"/air/orders/{order_id}"))["data"]

    async def quote_cancellation(self, order_id: str) -> dict:
        body = {"data": {"order_id": order_id}}
        return (await self._req("POST", "/air/order_cancellations", json=body))["data"]

    async def confirm_cancellation(self, cancellation_id: str) -> dict:
        return (await self._req(
            "POST", f"/air/order_cancellations/{cancellation_id}/actions/confirm"))["data"]


def parse_offer(o: dict) -> FlightOffer:
    slices = []
    for sl in o.get("slices", []):
        segs = []
        for s in sl.get("segments", []):
            carrier = (s.get("marketing_carrier") or {}).get("iata_code", "")
            segs.append(Segment(
                flight_number=f"{carrier} {s.get('marketing_carrier_flight_number', '')}".strip(),
                origin=(s.get("origin") or {}).get("iata_code", ""),
                destination=(s.get("destination") or {}).get("iata_code", ""),
                departing_at=s.get("departing_at", ""),
                arriving_at=s.get("arriving_at", ""),
            ))
        slices.append(segs)
    req = o.get("payment_requirements") or {}
    return FlightOffer(
        offer_id=o["id"],
        total=money(o["total_amount"]),
        currency=o["total_currency"],
        airline=(o.get("owner") or {}).get("name", ""),
        slices=slices,
        requires_instant_payment=bool(req.get("requires_instant_payment", True)),
        passenger_ids=[p["id"] for p in o.get("passengers", [])],
        expires_at=o.get("expires_at", ""),
    )
