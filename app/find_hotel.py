"""List sandbox hotels with availability near HOTEL_NEAR, so you can pin HOTEL_ID.

    python -m app.find_hotel
"""
import asyncio

from .config import settings
from .liteapi import LiteAPI


async def main():
    lite = LiteAPI(settings.liteapi_key)
    offers = await lite.search(settings.depart_date, settings.return_date,
                               near=settings.hotel_near, currency=settings.currency)
    for o in offers[:15]:
        print(f"{o.hotel_id:>12}  {o.total:>8} {o.currency}  {'RFN' if o.refundable else 'NRF'}  {o.name}")


if __name__ == "__main__":
    asyncio.run(main())
