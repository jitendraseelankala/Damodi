"""The page's API end to end with mock providers: load, book, price change, double booking."""
from fastapi.testclient import TestClient

import app.main as main
from evals.mocks import FakeBookingProviders, MockProviders


class Both(FakeBookingProviders):
    search_flights = MockProviders.search_flights
    search_hotels = MockProviders.search_hotels

    def __init__(self, **kw):
        super().__init__(**kw)
        self.calls = []
        self.hotel_names = ["Hotel Grande Arche"]


def client(monkeypatch, **kw):
    monkeypatch.setattr(main, "problems", [])
    monkeypatch.setattr(main, "providers", Both(**kw))
    monkeypatch.setattr(main, "stripe", None)
    return TestClient(main.app)


TRAV = {"given_name": "Alex", "family_name": "Tester", "born_on": "1990-04-12",
        "email": "a@example.com", "phone_number": "+442071838750"}


def test_load_and_book(monkeypatch):
    c = client(monkeypatch)
    trip = c.get("/api/trip").json()
    assert trip["flight"]["total"] == "570.00" and trip["totals"] == {"GBP": "950.00"}
    r = c.post("/api/book", json={"traveller": TRAV}).json()
    assert r["result"]["status"] == "booked"


def test_second_press_after_booking_is_refused(monkeypatch):
    c = client(monkeypatch)
    c.get("/api/trip")
    assert c.post("/api/book", json={"traveller": TRAV}).json()["result"]["status"] == "booked"
    r = c.post("/api/book", json={"traveller": TRAV})
    assert r.status_code == 409 and "already booked" in r.json()["error"]
    c.get("/api/trip?refresh=true")  # reset gives fresh offers... same mock ids here, so still refused
    # a genuinely new offer id would be bookable; the mock reuses ids, which is fine for this check


def test_price_change_round_trip(monkeypatch):
    c = client(monkeypatch, hotel_price="410.00")
    c.get("/api/trip")
    r = c.post("/api/book", json={"traveller": TRAV}).json()
    assert r["result"]["status"] == "price_changed"
    assert r["trip"]["totals"] == {"GBP": "980.00"}
    r2 = c.post("/api/book", json={"traveller": TRAV, "accepted": {"hotel": "410.00 GBP"}}).json()
    assert r2["result"]["status"] == "booked"
