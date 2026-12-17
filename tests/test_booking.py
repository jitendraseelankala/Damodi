"""Book now flow: happy path, price change, and each failure branch. No network."""
import asyncio
import json
from decimal import Decimal

import httpx

from app.booking import book_trip
from app.duffel import Duffel
from app.liteapi import LiteAPI
from app.models import Trip, TripSpec
from evals.mocks import FakeBookingProviders, MockProviders

TRAV = {"given_name": "Alex", "family_name": "Tester", "born_on": "1990-04-12",
        "email": "a@example.com", "phone_number": "+442071838750"}


def make_trip():
    spec = TripSpec("LHR", "CDG", "2027-01-14", "2027-01-16", checkin="2027-01-14", checkout="2027-01-16")
    mp = MockProviders()
    trip = Trip(spec=spec)
    trip.flight = asyncio.run(mp.search_flights(spec))[0]
    trip.hotel = asyncio.run(mp.search_hotels("2027-01-14", "2027-01-16", near="La Defense"))[0]
    return trip


def run(trip, prov, accepted=None):
    return asyncio.run(book_trip(trip, TRAV, prov, None, accepted))


def test_happy_path_holds_flight_then_books_hotel_then_pays():
    p = FakeBookingProviders()
    r = run(make_trip(), p)
    assert r.status == "booked"
    assert p.log == ["flight_order hold=True", "hotel_book", "pay_flight"]
    assert r.flight["booking_reference"] == "ZZ1ABC" and r.hotel["booking_id"] == "bk_1"


def test_price_change_stops_before_booking_then_accepts():
    trip = make_trip()
    p = FakeBookingProviders(flight_price="601.00")
    r = run(trip, p)
    assert r.status == "price_changed" and p.log == []
    assert r.price_changes[0] == {"part": "flight", "was": "570.00 GBP", "now": "601.00 GBP"}
    assert trip.flight.total == Decimal("601.00")  # page now shows the new price
    r2 = run(trip, p, accepted={"flight": "601.00 GBP"})
    assert r2.status == "booked"


def test_accepting_a_stale_price_is_not_enough():
    trip = make_trip()
    p = FakeBookingProviders(flight_price="601.00")
    run(trip, p)
    p.flight_price = "640.00"  # changed again
    r = run(trip, p, accepted={"flight": "601.00 GBP"})
    assert r.status == "price_changed" and "hotel_book" not in p.log


def test_flight_failure_books_nothing():
    p = FakeBookingProviders(fail_flight=True)
    r = run(make_trip(), p)
    assert r.status == "failed" and "hotel_book" not in p.log
    assert "hotel was not booked" in " ".join(r.messages)


def test_hotel_failure_cancels_held_flight_at_no_cost():
    p = FakeBookingProviders(fail_hotel=True)
    r = run(make_trip(), p)
    assert r.status == "failed" and r.flight["cancelled"]
    assert "cancel_flight max_loss=None" in p.log and "pay_flight" not in p.log


def test_hotel_failure_keeps_instant_flight_if_refund_is_partial():
    p = FakeBookingProviders(fail_hotel=True, instant=True, refund="100.00")
    r = run(make_trip(), p)
    assert r.status == "partial" and not r.flight.get("cancelled")
    assert "still booked" in " ".join(r.messages)


def test_hotel_failure_cancels_instant_flight_if_fully_refunded():
    p = FakeBookingProviders(fail_hotel=True, instant=True, refund="570.00")
    r = run(make_trip(), p)
    assert r.status == "failed" and r.flight["cancelled"]


def test_failed_payment_on_held_flight_cancels_hotel():
    p = FakeBookingProviders(fail_pay=True)
    r = run(make_trip(), p)
    assert r.status == "partial" and r.hotel["cancelled"] and "cancel_hotel" in p.log


# ---- provider parsing, against canned JSON shaped like the public docs ----
DUFFEL_OFFER = {"id": "off_1", "total_amount": "570.00", "total_currency": "GBP",
                "owner": {"name": "Duffel Airways"}, "expires_at": "2027-01-01T00:00:00Z",
                "payment_requirements": {"requires_instant_payment": False},
                "passengers": [{"id": "pas_1"}],
                "slices": [{"segments": [{"marketing_carrier": {"iata_code": "ZZ"},
                                          "marketing_carrier_flight_number": "0123",
                                          "origin": {"iata_code": "LHR"}, "destination": {"iata_code": "CDG"},
                                          "departing_at": "2027-01-14T08:00:00", "arriving_at": "2027-01-14T10:15:00"}]}]}


def test_duffel_search_parses_offers_and_sends_v2_header():
    seen = {}

    def handler(req: httpx.Request):
        seen["version"] = req.headers.get("Duffel-Version")
        seen["body"] = json.loads(req.content)
        return httpx.Response(201, json={"data": {"offers": [DUFFEL_OFFER]}})

    d = Duffel("duffel_test_x", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    offers = asyncio.run(d.search("LHR", "CDG", "2027-01-14", "2027-01-16"))
    assert seen["version"] == "v2" and len(seen["body"]["data"]["slices"]) == 2
    o = offers[0]
    assert o.total == Decimal("570.00") and o.slices[0][0].flight_number == "ZZ 0123"
    assert o.requires_instant_payment is False


def test_liteapi_search_picks_cheapest_room_per_hotel():
    def handler(req: httpx.Request):
        if req.url.path.endswith("/data/places"):
            return httpx.Response(200, json={"data": [{"placeId": "ChIJ_ladefense"}]})
        body = json.loads(req.content)
        assert body["placeId"] == "ChIJ_ladefense" and body["occupancies"] == [{"adults": 1}, {"adults": 1}]
        return httpx.Response(200, json={
            "data": [{"hotelId": "lp1", "roomTypes": [
                {"offerId": "A", "offerRetailRate": {"amount": 420.5, "currency": "GBP"},
                 "rates": [{"name": "Double", "cancellationPolicies": {"refundableTag": "RFN"}}]},
                {"offerId": "B", "offerRetailRate": {"amount": 380, "currency": "GBP"},
                 "rates": [{"name": "Twin", "cancellationPolicies": {"refundableTag": "NRFN"}}]}]}],
            "hotels": [{"id": "lp1", "name": "Hotel Test", "address": "1 Rue Test"}]})

    lite = LiteAPI("sand_x", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    offers = asyncio.run(lite.search("2027-01-14", "2027-01-16", rooms=2, near="La Defense"))
    assert offers[0].offer_id == "B" and offers[0].total == Decimal("380.00")
    assert offers[0].name == "Hotel Test" and offers[0].refundable is False
