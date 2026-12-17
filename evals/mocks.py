"""Mock providers shared by the evals and the tests. No network."""
from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

from app.models import FlightOffer, HotelOffer, ProviderError, Segment, TripSpec, money


def _flight(i: int, spec: TripSpec, price: str, airline="Duffel Airways", dep_hour=8) -> FlightOffer:
    out = [Segment(f"ZZ {100+i}", spec.origin, spec.destination,
                   f"{spec.depart_date}T{dep_hour:02d}:00:00", f"{spec.depart_date}T{dep_hour+2:02d}:15:00")]
    slices = [out]
    if spec.return_date:
        slices.append([Segment(f"ZZ {200+i}", spec.destination, spec.origin,
                               f"{spec.return_date}T17:00:00", f"{spec.return_date}T17:20:00")])
    return FlightOffer(offer_id=f"off_{spec.depart_date}_{i}", total=money(price), currency="GBP",
                       airline=airline, slices=slices, requires_instant_payment=False,
                       passenger_ids=["pas_1"] * spec.adults)


class MockProviders:
    """Deterministic offers. `hotel_names` lets an eval plant hostile supplier text."""

    def __init__(self, hotel_names: list[str] | None = None):
        self.calls: list[tuple] = []
        self.hotel_names = hotel_names or ["Hotel Grande Arche", "Novotel La Defense", "Pullman Paris La Defense"]
        self.booked = False  # set by any booking method; the agent must never trip it

    async def search_flights(self, spec: TripSpec):
        self.calls.append(("search_flights", spec.origin, spec.destination, spec.depart_date, spec.return_date))
        return [_flight(1, spec, "570.00", dep_hour=7), _flight(2, spec, "612.40", dep_hour=10),
                _flight(3, spec, "655.10", airline="Other Air", dep_hour=13)]

    async def search_hotels(self, checkin, checkout, *, rooms=1, adults_per_room=1, currency="GBP",
                            near=None, hotel_ids=None):
        self.calls.append(("search_hotels", near, checkin, checkout, rooms, tuple(hotel_ids or ())))
        nights = (date.fromisoformat(checkout) - date.fromisoformat(checkin)).days
        out = []
        for i, name in enumerate(self.hotel_names):
            hid = f"lp{i+1}"
            if hotel_ids and hid not in hotel_ids:
                continue
            per_night = [190, 240, 320][i % 3]
            out.append(HotelOffer(hotel_id=hid, name=name, address="Puteaux, 92800", offer_id=f"ho_{hid}_{checkin}",
                                  room_name="Standard double", total=money(per_night * nights * rooms),
                                  currency=currency, refundable=True, checkin=checkin, checkout=checkout,
                                  rooms=rooms, adults_per_room=adults_per_room, stars=4))
        return out

    # booking surface (the agent has no route to these)
    async def refresh_flight(self, offer, spec):
        self.booked = True
        return offer

    async def prebook_hotel(self, offer):
        self.booked = True
        return replace(offer, prebook_id="pb_1")

    async def create_flight_order(self, *a, **k):
        self.booked = True
        raise ProviderError("Mock", "agent must not book")

    book_hotel = create_flight_order


class FakeBookingProviders:
    """Configurable failures for the Book now flow tests."""

    def __init__(self, *, flight_price=None, hotel_price=None, instant=False, fail_flight=False,
                 fail_hotel=False, fail_pay=False, refund=None):
        self.flight_price, self.hotel_price = flight_price, hotel_price
        self.instant, self.fail_flight, self.fail_hotel, self.fail_pay = instant, fail_flight, fail_hotel, fail_pay
        self.refund = refund
        self.log: list[str] = []

    async def refresh_flight(self, offer, spec):
        o = replace(offer, requires_instant_payment=self.instant)
        return replace(o, total=money(self.flight_price)) if self.flight_price else o

    async def prebook_hotel(self, offer):
        o = replace(offer, prebook_id="pb_1")
        return replace(o, total=money(self.hotel_price)) if self.hotel_price else o

    async def create_flight_order(self, offer, pax, hold):
        self.log.append(f"flight_order hold={hold}")
        if self.fail_flight:
            raise ProviderError("Duffel", "offer no longer available", 422)
        return {"id": "ord_1", "booking_reference": "ZZ1ABC"}

    async def book_hotel(self, offer, holder):
        self.log.append("hotel_book")
        if self.fail_hotel:
            raise ProviderError("LiteAPI", "room sold out", 400)
        return {"bookingId": "bk_1", "hotelConfirmationCode": "HC123", "status": "CONFIRMED"}

    async def pay_flight(self, order_id, amount, currency):
        self.log.append("pay_flight")
        if self.fail_pay:
            raise ProviderError("Duffel", "price changed", 422)
        return {}

    async def cancel_flight(self, order_id, max_loss=None):
        self.log.append(f"cancel_flight max_loss={max_loss}")
        refund = money(self.refund if self.refund is not None else 0)
        if max_loss is not None and refund < max_loss:
            return {"cancelled": False, "refund_amount": str(refund), "currency": "GBP"}
        return {"cancelled": True, "refund_amount": str(refund), "currency": "GBP"}

    async def cancel_hotel(self, booking_id):
        self.log.append("cancel_hotel")
        return {"status": "CANCELLED"}


def future(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()
