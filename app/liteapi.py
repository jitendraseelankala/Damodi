"""Thin LiteAPI (Nuitee) hotel client, sandbox. Docs: https://docs.liteapi.travel

Response parsing is defensive: field names follow the public docs/examples, and
anything missing degrades to "unknown" rather than an invented value.
"""
from __future__ import annotations

import asyncio

import httpx

from .models import HotelOffer, ProviderError, money

API = "https://api.liteapi.travel/v3.0"
BOOK = "https://book.liteapi.travel/v3.0"


class LiteAPI:
    def __init__(self, key: str, client: httpx.AsyncClient | None = None):
        self.client = client or httpx.AsyncClient(timeout=60)
        self.headers = {"X-API-Key": key, "Accept": "application/json",
                        "Content-Type": "application/json"}

    async def _req(self, method: str, url: str, **kw) -> dict:
        try:
            r = await self.client.request(method, url, headers=self.headers, **kw)
        except httpx.HTTPError as e:
            raise ProviderError("LiteAPI", f"network error: {e}") from e
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code >= 400 or (isinstance(body, dict) and body.get("error")):
            err = body.get("error") if isinstance(body, dict) else None
            msg = (err.get("message") if isinstance(err, dict) else err) or r.text[:300]
            raise ProviderError("LiteAPI", str(msg), r.status_code)
        return body

    async def find_place(self, text: str) -> str | None:
        body = await self._req("GET", f"{API}/data/places", params={"textQuery": text})
        places = body.get("data") or []
        return places[0].get("placeId") if places else None

    async def search(self, checkin: str, checkout: str, *, rooms: int = 1,
                     adults_per_room: int = 1, currency: str = "GBP",
                     hotel_ids: list[str] | None = None, near: str | None = None,
                     limit: int = 15) -> list[HotelOffer]:
        body: dict = {
            "occupancies": [{"adults": adults_per_room} for _ in range(rooms)],
            "currency": currency,
            "guestNationality": "GB",
            "checkin": checkin,
            "checkout": checkout,
            "limit": limit,
            "margin": 0,  # net rates in the app (Case 2); Damodi's margin sits on its own charge
        }
        if hotel_ids:
            body["hotelIds"] = hotel_ids
            body["includeHotelData"] = True
        elif near:
            place = await self.find_place(near)
            if not place:
                raise ProviderError("LiteAPI", f"no place found for '{near}'")
            body["placeId"] = place
        else:
            raise ValueError("hotel_ids or near required")
        data = await self._req("POST", f"{API}/hotels/rates", json=body)
        hotels_meta = {h.get("id"): h for h in (data.get("hotels") or []) if isinstance(h, dict)}
        offers: list[HotelOffer] = []
        for h in data.get("data") or []:
            meta = hotels_meta.get(h.get("hotelId")) or h.get("hotel") or {}
            best = None
            for rt in h.get("roomTypes") or []:
                try:
                    total = rt["offerRetailRate"]["amount"]
                    cur = rt["offerRetailRate"].get("currency", currency)
                except (KeyError, TypeError):
                    continue
                rate0 = (rt.get("rates") or [{}])[0]
                tag = ((rate0.get("cancellationPolicies") or {}).get("refundableTag") or "")
                cand = HotelOffer(
                    hotel_id=h.get("hotelId", ""),
                    name=str(meta.get("name") or h.get("hotelId", "Unknown hotel"))[:80],
                    address=str(meta.get("address") or "")[:120],
                    offer_id=rt.get("offerId", ""),
                    room_name=str(rate0.get("name") or "Room")[:80],
                    total=money(total), currency=cur,
                    refundable=(tag == "RFN"),
                    checkin=checkin, checkout=checkout,
                    rooms=rooms, adults_per_room=adults_per_room,
                    stars=meta.get("stars") or meta.get("starRating"),
                )
                if best is None or cand.total < best.total:
                    best = cand
            if best:
                offers.append(best)
        offers.sort(key=lambda o: o.total)
        # Rates searched by place carry no hotel names: look up the top few.
        unnamed = [o for o in offers if o.name == o.hotel_id][:8]
        if unnamed:
            infos = await asyncio.gather(*(self.hotel_info(o.hotel_id) for o in unnamed),
                                         return_exceptions=True)
            for o, info in zip(unnamed, infos):
                if isinstance(info, dict):
                    o.name = str(info.get("name") or o.name)[:80]
                    o.address = str(info.get("address") or o.address)[:120]
                    o.stars = info.get("starRating") or o.stars
        return offers

    async def hotel_info(self, hotel_id: str) -> dict:
        body = await self._req("GET", f"{API}/data/hotel", params={"hotelId": hotel_id})
        return body.get("data") or {}

    async def prebook(self, offer_id: str) -> dict:
        body = {"offerId": offer_id, "usePaymentSdk": False}
        return (await self._req("POST", f"{BOOK}/rates/prebook", json=body))["data"]

    async def book(self, prebook_id: str, holder: dict, rooms: int) -> dict:
        guests = [{"occupancyNumber": i + 1, **holder} for i in range(rooms)]
        body = {
            "prebookId": prebook_id,
            "holder": holder,
            "payment": {"method": "ACC_CREDIT_CARD"},  # Case 2: Damodi's own card
            "guests": guests,
        }
        return (await self._req("POST", f"{BOOK}/rates/book", json=body))["data"]

    async def cancel(self, booking_id: str) -> dict:
        return (await self._req("PUT", f"{BOOK}/bookings/{booking_id}"))["data"]
