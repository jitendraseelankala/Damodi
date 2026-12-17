"""One object the booking flow and the agent both use. Tests swap in a fake."""
from __future__ import annotations

from dataclasses import replace

from .duffel import Duffel
from .liteapi import LiteAPI
from .models import FlightOffer, HotelOffer, ProviderError, TripSpec, money


class LiveProviders:
    def __init__(self, duffel: Duffel, lite: LiteAPI):
        self.duffel = duffel
        self.lite = lite

    # ---------- shopping ----------
    async def search_flights(self, spec: TripSpec) -> list[FlightOffer]:
        return await self.duffel.search(spec.origin, spec.destination, spec.depart_date,
                                        spec.return_date, spec.adults)

    async def search_hotels(self, checkin: str, checkout: str, *, rooms: int = 1,
                            adults_per_room: int = 1, currency: str = "GBP",
                            near: str | None = None,
                            hotel_ids: list[str] | None = None) -> list[HotelOffer]:
        return await self.lite.search(checkin, checkout, rooms=rooms,
                                      adults_per_room=adults_per_room, currency=currency,
                                      near=near, hotel_ids=hotel_ids)

    # ---------- re-checks right before booking ----------
    async def refresh_flight(self, offer: FlightOffer, spec: TripSpec) -> FlightOffer:
        """Current price of the *same* flights. Offers expire, so re-search if needed."""
        try:
            return await self.duffel.get_offer(offer.offer_id)
        except ProviderError as e:
            if e.status not in (404, 410, 422):
                raise
        for cand in await self.search_flights(spec):
            if cand.identity == offer.identity:
                return cand
        raise ProviderError("Duffel", "the selected flight is no longer available")

    async def prebook_hotel(self, offer: HotelOffer) -> HotelOffer:
        """Prebook locks the rate and returns the current price (no money moves)."""
        try:
            pb = await self.lite.prebook(offer.offer_id)
        except ProviderError:
            # offer id expired: re-price the same hotel and same room name
            fresh = await self.search_hotels(offer.checkin, offer.checkout, rooms=offer.rooms,
                                             adults_per_room=offer.adults_per_room,
                                             currency=offer.currency, hotel_ids=[offer.hotel_id])
            same = [h for h in fresh if h.room_name == offer.room_name] or fresh
            if not same:
                raise ProviderError("LiteAPI", "the selected hotel has no availability now")
            offer = same[0]
            pb = await self.lite.prebook(offer.offer_id)
        price = pb.get("price", offer.total)
        return replace(offer, total=money(price), currency=pb.get("currency", offer.currency),
                       prebook_id=pb.get("prebookId", ""))

    # ---------- booking ----------
    async def create_flight_order(self, offer: FlightOffer, passengers: list[dict], hold: bool) -> dict:
        return await self.duffel.create_order(offer, passengers, hold)

    async def pay_flight(self, order_id: str, amount, currency: str) -> dict:
        return await self.duffel.pay_order(order_id, amount, currency)

    async def cancel_flight(self, order_id: str, max_loss=None) -> dict:
        """Cancel only if the refund covers what was paid (or nothing was paid)."""
        quote = await self.duffel.quote_cancellation(order_id)
        refund = money(quote.get("refund_amount") or 0)
        if max_loss is not None and refund < max_loss:
            return {"cancelled": False, "refund_amount": str(refund),
                    "currency": quote.get("refund_currency")}
        await self.duffel.confirm_cancellation(quote["id"])
        return {"cancelled": True, "refund_amount": str(refund),
                "currency": quote.get("refund_currency")}

    async def book_hotel(self, offer: HotelOffer, holder: dict) -> dict:
        return await self.lite.book(offer.prebook_id, holder, offer.rooms)

    async def cancel_hotel(self, booking_id: str) -> dict:
        return await self.lite.cancel(booking_id)
