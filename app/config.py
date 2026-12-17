"""Settings, read from environment variables (see .env.example).

No key is hard-coded. Copy .env.example to .env and fill in your test keys.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

try:  # optional: load a local .env if python-dotenv is installed
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass


@dataclass(frozen=True)
class Settings:
    duffel_token: str = os.getenv("DUFFEL_TOKEN", "")
    liteapi_key: str = os.getenv("LITEAPI_KEY", "")
    stripe_secret_key: str = os.getenv("STRIPE_SECRET_KEY", "")  # optional
    openrouter_api_key: str = os.getenv("OPENROUTER_API_KEY", "")
    openrouter_model: str = os.getenv(
        "OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free"
    )
    # Hard-coded trip for Section 2 (override via env if these dates pass).
    origin: str = os.getenv("TRIP_ORIGIN", "LHR")
    destination: str = os.getenv("TRIP_DESTINATION", "CDG")
    depart_date: str = os.getenv("TRIP_DEPART", "2027-01-14")
    return_date: str = os.getenv("TRIP_RETURN", "2027-01-16")
    # One fixed LiteAPI hotel. Run `python -m app.find_hotel` to list sandbox IDs.
    hotel_id: str = os.getenv("HOTEL_ID", "")
    hotel_near: str = os.getenv("HOTEL_NEAR", "La Defense, Paris")
    currency: str = os.getenv("TRIP_CURRENCY", "GBP")

    def check(self) -> list[str]:
        missing = []
        if not self.duffel_token.startswith("duffel_test_"):
            missing.append("DUFFEL_TOKEN (must be a duffel_test_ token)")
        if not self.liteapi_key.startswith("sand_"):
            missing.append("LITEAPI_KEY (must be a sandbox key, sand_...)")
        if self.stripe_secret_key and not self.stripe_secret_key.startswith("sk_test_"):
            missing.append("STRIPE_SECRET_KEY must be a test key (sk_test_...)")
        return missing


settings = Settings()
