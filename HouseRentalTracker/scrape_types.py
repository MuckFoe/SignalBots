from __future__ import annotations

from dataclasses import asdict, dataclass, field as dataclass_field, fields
from typing import Any


NON_TRACKED_FIELDS = ("error", "fallback_failed", "read_failed", "price_later", "page_html", "page_text", "nights")


@dataclass
class ScrapeResult:
    available: bool | None = None
    price_per_night: float | None = None
    total_price: float | None = None
    currency: str = "EUR"
    title: str | None = None
    location_name: str | None = None
    lat: float | None = None
    lon: float | None = None
    guests_max: int | None = None
    bedrooms: int | None = None
    bathrooms: float | None = None
    rating: float | None = None
    review_count: int | None = None
    min_nights: int | None = None
    cleaning_fee: float | None = None
    pets_allowed: bool | None = None
    property_type: str | None = None
    error: str | None = None
    # Set when the LLM/browser fallback was needed but failed (Mac mini off, timeout, render error).
    # Not stored; the poller then keeps the last known values instead of reporting "unknown".
    fallback_failed: bool = dataclass_field(default=False, compare=False)
    # Set when the website itself could not be read (down, refused, timed out). Not stored; the
    # poller then keeps the last known values, so an outage is not announced as a change.
    read_failed: bool = dataclass_field(default=False, compare=False)
    # Price and availability come from a separate browser read (browser_sites), not this one.
    price_later: bool = dataclass_field(default=False, compare=False)
    # The page the scraper already fetched, carried for the listing file (spec 012). Not stored,
    # not compared, not tracked: they never trigger a change alert.
    page_html: str | None = dataclass_field(default=None, compare=False, repr=False)
    page_text: str | None = dataclass_field(default=None, compare=False, repr=False)
    nights: int | None = dataclass_field(default=None, compare=False)

    def tracked_values(self) -> dict[str, Any]:
        tracked = {}
        for field in fields(self):
            if field.name in NON_TRACKED_FIELDS:
                continue
            tracked[field.name] = getattr(self, field.name)
        return tracked

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


TRACKED_FIELDS = [
    "available",
    "price_per_night",
    "total_price",
    "currency",
    "title",
    "location_name",
    "lat",
    "lon",
    "guests_max",
    "bedrooms",
    "bathrooms",
    "rating",
    "review_count",
    "min_nights",
    "cleaning_fee",
    "pets_allowed",
    "property_type",
]

# Fields that trigger history entries and Signal notifications.
NOTIFY_CHANGE_FIELDS = [
    "available",
    "price_per_night",
    "total_price",
    "currency",
    "cleaning_fee",
    "min_nights",
]
