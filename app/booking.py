"""The Book now flow. The agent never calls this; only the button does.

Order (see README "Failure policy"):
  1. Re-check both prices in parallel (Duffel offer, LiteAPI prebook). No money moves.
  2. If either price differs from what the traveller saw, stop and show it.
  3. (Optional) authorise the traveller's single payment on Stripe (manual capture).
  4. Flight first: a HOLD order when the offer allows it, otherwise an instant order.
  5. Hotel: LiteAPI book (charges Damodi's account card immediately; no hold exists).
  6. Pay the held flight from the Duffel balance.
  7. Capture only what was actually booked; void the rest.
If the hotel fails, a held flight is cancelled at no cost; an instant flight is
cancelled only if the refund is full, otherwise it is kept and the traveller is told.
"""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from decimal import Decimal

from .models import ProviderError, Trip, money


@dataclass
class BookingResult:
    status: str  # booked | partial | failed | price_changed
    flight: dict | None = None
    hotel: dict | None = None
    messages: list[str] = field(default_factory=list)
    price_changes: list[dict] = field(default_factory=list)
    charge: dict | None = None

    def public(self) -> dict:
        return self.__dict__


def passenger_from(t: dict) -> dict:
    return {
        "title": t.get("title", "mr"), "gender": t.get("gender", "m"),
        "given_name": t["given_name"], "family_name": t["family_name"],
        "born_on": t["born_on"], "email": t["email"], "phone_number": t["phone_number"],
    }


def holder_from(t: dict) -> dict:
    return {"firstName": t["given_name"], "lastName": t["family_name"], "email": t["email"]}


async def book_trip(trip: Trip, traveller: dict, providers, stripe=None,
                    accepted: dict | None = None) -> BookingResult:
    if not trip.flight or not trip.hotel:
        return BookingResult("failed", messages=["The trip needs both a flight and a hotel."])

    # 1. re-check prices
    try:
        flight, hotel = await asyncio.gather(
            providers.refresh_flight(trip.flight, trip.spec),
            providers.prebook_hotel(trip.hotel))
    except ProviderError as e:
        return BookingResult("failed", messages=[f"Nothing was booked. {e.provider} said: {e.message}"])

    # 2. never book silently at a new price
    changes = []
    for part, old, new in (("flight", trip.flight, flight), ("hotel", trip.hotel, hotel)):
        if (old.total, old.currency) != (new.total, new.currency):
            ok = accepted and accepted.get(part) == f"{new.total} {new.currency}"
            if not ok:
                changes.append({"part": part, "was": f"{old.total} {old.currency}",
                                "now": f"{new.total} {new.currency}"})
    trip.flight, trip.hotel = flight, hotel  # page shows the latest prices either way
    if changes:
        return BookingResult("price_changed", price_changes=changes, messages=[
            "Prices changed since the page loaded. Nothing was booked. "
            "Review the new prices and press Book now again to accept them."])

    res = BookingResult("failed")
    key = str(uuid.uuid4())

    # 3. one charge for the traveller (Case 2), authorised not captured
    pi = None
    single_ccy = flight.currency == hotel.currency
    total = flight.total + hotel.total
    if stripe and single_ccy:
        try:
            pi = await stripe.authorise(total, flight.currency, "Damodi trip", key)
            res.charge = {"payment_intent": pi["id"], "authorised": f"{total} {flight.currency}"}
        except ProviderError as e:
            res.messages.append(f"Card payment failed, nothing was booked: {e.message}")
            return res
    elif stripe:
        res.messages.append("Flight and hotel are in different currencies; skipped the Stripe charge.")
    else:
        res.messages.append("Stripe not configured: no traveller charge was taken (test mode).")

    async def settle(amount: Decimal):
        if not pi:
            return
        try:
            if amount > 0:
                await stripe.capture(pi["id"], amount)
                res.charge["captured"] = f"{amount} {flight.currency}"
            else:
                await stripe.cancel(pi["id"])
                res.charge["captured"] = "0 (authorisation released)"
        except ProviderError as e:
            res.messages.append(f"Stripe {('capture' if amount > 0 else 'void')} failed: {e.message}. Needs manual review.")

    # 4. flight first, held when possible
    hold = not flight.requires_instant_payment
    try:
        order = await providers.create_flight_order(flight, [passenger_from(traveller)], hold=hold)
    except ProviderError as e:
        await settle(Decimal("0"))
        res.messages.append(f"Flight booking failed ({e.message}). The hotel was not booked, and no money was taken.")
        return res
    res.flight = {"order_id": order["id"], "booking_reference": order.get("booking_reference"),
                  "held": hold, "amount": f"{flight.total} {flight.currency}"}

    # 5. hotel
    try:
        hb = await providers.book_hotel(hotel, holder_from(traveller))
        res.hotel = {"booking_id": hb.get("bookingId"),
                     "confirmation": hb.get("hotelConfirmationCode"),
                     "status": hb.get("status"), "amount": f"{hotel.total} {hotel.currency}"}
    except ProviderError as e:
        res.messages.append(f"Hotel booking failed: {e.message}.")
        try:
            c = await providers.cancel_flight(order["id"], max_loss=None if hold else flight.total)
        except ProviderError as ce:
            c = {"cancelled": False, "error": ce.message}
        if c.get("cancelled"):
            res.messages.append("The flight was cancelled" + (" (it was only on hold, so nothing was paid)." if hold else f" with a full refund of {c['refund_amount']} {c.get('currency')}."))
            res.flight["cancelled"] = True
            await settle(Decimal("0"))
            return res
        res.messages.append("The flight is still booked because cancelling it would not be fully refunded"
                            f" (refund offered: {c.get('refund_amount', 'unknown')}). Choose another hotel, or cancel the flight yourself.")
        await settle(flight.total if not hold else Decimal("0"))
        res.status = "partial"
        return res

    # 6. pay the held flight
    if hold:
        try:
            await providers.pay_flight(order["id"], flight.total, flight.currency)
            res.flight["held"] = False
        except ProviderError as e:
            res.messages.append(f"Paying for the held flight failed ({e.message}).")
            try:
                await providers.cancel_hotel(res.hotel["booking_id"])
                res.hotel["cancelled"] = True
                res.messages.append("The hotel was cancelled; the refund depends on its cancellation policy"
                                    + (" (refundable rate)." if hotel.refundable else " (NON-refundable rate: check it)."))
            except ProviderError as he:
                res.messages.append(f"Hotel cancellation also failed ({he.message}); needs manual review.")
            await settle(Decimal("0") if res.hotel.get("cancelled") and hotel.refundable else hotel.total)
            res.status = "partial"
            return res

    # 7. capture what was booked
    await settle(total)
    res.status = "booked"
    res.messages.insert(0, "Flight and hotel are both booked.")
    return res
