"""FastAPI app: one page, a trip panel, Book now, and the chat agent.

Run:  uvicorn app.main:app --reload   then open http://localhost:8000
"""
from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

from fastapi import Cookie, FastAPI, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from .agent import Session, TripAgent
from .booking import book_trip
from .config import settings
from .duffel import Duffel
from .liteapi import LiteAPI
from .llm import OpenRouterLLM
from .models import ProviderError, Trip, TripSpec
from .payments import StripeCharge
from .providers import LiveProviders

app = FastAPI(title="Damodi: one button books the whole trip")
STATIC = Path(__file__).parent / "static"

problems = settings.check()
providers = None if problems else LiveProviders(Duffel(settings.duffel_token),
                                                LiteAPI(settings.liteapi_key))
stripe = StripeCharge(settings.stripe_secret_key) if settings.stripe_secret_key.startswith("sk_test_") else None
llm = OpenRouterLLM(settings.openrouter_api_key, settings.openrouter_model) if settings.openrouter_api_key else None

SESSIONS: dict[str, Session] = {}
LOCKS: dict[str, asyncio.Lock] = {}
BOOKED: dict[str, set] = {}  # offer ids already booked per session (Duffel offers are single-use)


def default_spec() -> TripSpec:
    return TripSpec(origin=settings.origin, destination=settings.destination,
                    depart_date=settings.depart_date, return_date=settings.return_date,
                    hotel_near=settings.hotel_near, checkin=settings.depart_date,
                    checkout=settings.return_date)


def session_for(sid: str | None, response: Response) -> tuple[str, Session]:
    if not sid or sid not in SESSIONS:
        sid = uuid.uuid4().hex
        SESSIONS[sid] = Session(trip=Trip(spec=default_spec()))
        LOCKS[sid] = asyncio.Lock()
        response.set_cookie("sid", sid, httponly=True, samesite="lax")
    return sid, SESSIONS[sid]


async def load_offers(trip: Trip) -> None:
    """Fetch live offers for the hard-coded trip (offers expire, so never cache IDs)."""
    trip.notes.clear()
    flights = await providers.search_flights(trip.spec)
    if not flights:
        raise ProviderError("Duffel", "no offers for this route and date")
    duffel_airways = [f for f in flights if "Duffel" in f.airline]
    trip.flight = (duffel_airways or flights)[0]
    kw = dict(rooms=trip.spec.rooms, currency=trip.flight.currency)
    if settings.hotel_id:
        hotels = await providers.search_hotels(trip.spec.checkin, trip.spec.checkout,
                                               hotel_ids=[settings.hotel_id], **kw)
    else:
        hotels = await providers.search_hotels(trip.spec.checkin, trip.spec.checkout,
                                               near=trip.spec.hotel_near, **kw)
        trip.notes.append("HOTEL_ID not set: showing the cheapest hotel near "
                          f"{trip.spec.hotel_near}. Set HOTEL_ID to pin one.")
    if not hotels:
        raise ProviderError("LiteAPI", "no availability for these nights")
    refundable = [h for h in hotels if h.refundable]
    trip.hotel = (refundable or hotels)[0]  # prefer a rate we could cancel if the flight fails


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/status")
async def status():
    return {"missing_config": problems, "stripe": bool(stripe), "agent": bool(llm),
            "model": settings.openrouter_model if llm else None}


@app.get("/api/trip")
async def get_trip(response: Response, refresh: bool = False, sid: str | None = Cookie(None)):
    _, s = session_for(sid, response)
    if problems:
        return JSONResponse({"error": "Missing config: " + ", ".join(problems)}, status_code=503)
    if refresh or s.trip.flight is None:
        if refresh:  # back to the hard-coded trip
            s.trip = Trip(spec=default_spec())
            s.messages.clear()
        try:
            await load_offers(s.trip)
        except ProviderError as e:
            return JSONResponse({"error": str(e), "trip": s.trip.public()}, status_code=502)
    return s.trip.public()


class Traveller(BaseModel):
    title: str = "mr"
    gender: str = "m"
    given_name: str
    family_name: str
    born_on: str
    email: str
    phone_number: str


class BookRequest(BaseModel):
    traveller: Traveller
    accepted: dict | None = None  # {"flight": "123.45 GBP", "hotel": "..."} after a price change


@app.post("/api/book")
async def book(req: BookRequest, response: Response, sid: str | None = Cookie(None)):
    sid, s = session_for(sid, response)
    if problems:
        return JSONResponse({"error": "Missing config"}, status_code=503)
    if s.trip.flight is None or s.trip.hotel is None:
        return JSONResponse({"error": "Your trip expired (the server restarted). Reload the page and try again."},
                            status_code=409)
    done = BOOKED.setdefault(sid, set())
    if s.trip.flight.offer_id in done or s.trip.hotel.offer_id in done:
        return JSONResponse({"error": "This trip is already booked. Press 'Reset to the default trip' "
                                      "or ask the assistant for a new trip to book again."}, status_code=409)
    lock = LOCKS[sid]
    if lock.locked():
        return JSONResponse({"error": "A booking is already in progress."}, status_code=409)
    async with lock:
        result = await book_trip(s.trip, req.traveller.model_dump(), providers, stripe, req.accepted)
    if result.status in ("booked", "partial"):
        s.trip.notes.append(f"Booking finished: {result.status}")
        if result.flight and not result.flight.get("cancelled"):
            done.add(s.trip.flight.offer_id)
        if result.hotel and not result.hotel.get("cancelled"):
            done.add(s.trip.hotel.offer_id)
    return {"result": result.public(), "trip": s.trip.public()}


class ChatRequest(BaseModel):
    message: str


@app.post("/api/chat")
async def chat(req: ChatRequest, response: Response, sid: str | None = Cookie(None)):
    _, s = session_for(sid, response)
    if not llm or problems:
        return JSONResponse({"error": "Agent needs OPENROUTER_API_KEY and provider keys."}, status_code=503)
    agent = TripAgent(providers, llm, default_currency=settings.currency)
    try:
        reply = await agent.chat(s, req.message)
    except RuntimeError as e:  # LLM outage / rate limit
        return JSONResponse({"error": str(e), "trip": s.trip.public()}, status_code=502)
    return {"reply": reply, "trip": s.trip.public()}
