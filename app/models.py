"""Provider-neutral data shapes. All money is Decimal and comes from provider responses."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import ROUND_HALF_UP, Decimal


def money(value) -> Decimal:
    """Parse a provider amount (string or float) into a 2dp Decimal."""
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class ProviderError(Exception):
    def __init__(self, provider: str, message: str, status: int | None = None):
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.message = message
        self.status = status


@dataclass
class Segment:
    flight_number: str  # e.g. "ZZ 123"
    origin: str
    destination: str
    departing_at: str
    arriving_at: str


@dataclass
class FlightOffer:
    offer_id: str
    total: Decimal
    currency: str
    airline: str
    slices: list[list[Segment]]
    requires_instant_payment: bool
    passenger_ids: list[str]
    expires_at: str = ""

    @property
    def identity(self) -> tuple:
        """Same flights = same carrier, flight numbers and departure times."""
        return tuple(
            (s.flight_number, s.departing_at) for sl in self.slices for s in sl
        )

    @property
    def stops(self) -> int:
        return max((len(sl) - 1 for sl in self.slices), default=0)

    def public(self) -> dict:
        d = asdict(self)
        d["total"] = str(self.total)
        d["stops"] = self.stops
        return d


@dataclass
class HotelOffer:
    hotel_id: str
    name: str
    address: str
    offer_id: str
    room_name: str
    total: Decimal
    currency: str
    refundable: bool
    checkin: str
    checkout: str
    rooms: int = 1
    adults_per_room: int = 1
    stars: float | None = None
    distance_km: float | None = None
    prebook_id: str = ""  # filled at booking time

    def public(self) -> dict:
        d = asdict(self)
        d["total"] = str(self.total)
        return d


@dataclass
class TripSpec:
    origin: str
    destination: str
    depart_date: str
    return_date: str | None
    adults: int = 1
    hotel_near: str = ""
    checkin: str = ""
    checkout: str = ""
    rooms: int = 1


@dataclass
class Trip:
    spec: TripSpec
    flight: FlightOffer | None = None
    hotel: HotelOffer | None = None
    notes: list[str] = field(default_factory=list)

    def totals(self) -> dict[str, str]:
        """Sum per currency. We never convert currencies in code we can't verify."""
        out: dict[str, Decimal] = {}
        for part in (self.flight, self.hotel):
            if part is not None:
                out[part.currency] = out.get(part.currency, Decimal("0")) + part.total
        return {k: str(v) for k, v in out.items()}

    def public(self) -> dict:
        return {
            "spec": asdict(self.spec),
            "flight": self.flight.public() if self.flight else None,
            "hotel": self.hotel.public() if self.hotel else None,
            "totals": self.totals(),
            "notes": self.notes,
        }
