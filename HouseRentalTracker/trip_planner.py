"""Check planner (spec 013): turns a listing's trips into check targets.

A listing in no dated, not-ended trip gets exactly one target (its own dates).
Origin is (name, lat, lon), as Storage.get_drive_origin returns it.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Callable, Optional

import trip_store as ts


@dataclass(frozen=True)
class CheckTarget:
    trip_id: Optional[int]
    start: date
    end: date
    guests: int
    origin: tuple


def _as_date(value) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def _default_geocode(address: str):
    from commands import geocode_place  # lazy: commands imports this module's users
    return geocode_place(address)


def _trip_origin(storage, conn, scope_id: str, trip, geocode) -> Optional[tuple]:
    """The trip's start point, geocoded once and cached in start_geo; None if unusable."""
    if not trip.start_address:
        return None
    if trip.start_geo:
        try:
            lat, lon = (float(x) for x in trip.start_geo.split(","))
            return trip.start_address, lat, lon
        except ValueError:
            pass
    coords = (geocode or _default_geocode)(trip.start_address)
    if not coords:
        return None
    conn.execute("UPDATE trips SET start_geo = ? WHERE id = ? AND scope_id = ?",
                 (f"{coords[0]},{coords[1]}", trip.id, scope_id))
    conn.commit()
    return trip.start_address, coords[0], coords[1]


def check_targets(storage, scope_id: str, listing_row, today: date, geocode: Callable = None) -> list:
    own_origin = storage.get_drive_origin(scope_id)
    with storage._connect() as conn:
        trips = [t for t in ts.trips_of(conn, scope_id, listing_row["id"])
                 if t.start_date and t.end_date and t.end_date >= today]
        if not trips:
            return [CheckTarget(None, _as_date(listing_row["check_in"]),
                                _as_date(listing_row["check_out"]),
                                listing_row["guests"], own_origin)]
        return [
            CheckTarget(t.id, t.start_date, t.end_date, t.guests or listing_row["guests"],
                        _trip_origin(storage, conn, scope_id, t, geocode) or own_origin)
            for t in trips
        ]


def ended_trips_to_announce(storage, today: date) -> list:
    """Trips (all chats) with end_date < today and no notice sent yet."""
    with storage._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM trips WHERE end_date IS NOT NULL AND end_date < ? AND ended_notified IS NULL "
            "ORDER BY scope_id, id", (today.isoformat(),)).fetchall()
        return [ts._trip(r) for r in rows]


def mark_ended_notified(storage, scope_id: str, trip_id: int, today: date) -> None:
    with storage._connect() as conn:
        conn.execute("UPDATE trips SET ended_notified = ? WHERE id = ? AND scope_id = ?",
                     (today.isoformat(), trip_id, scope_id))
        conn.commit()


def drive_origin(storage, scope_id: str, listing_id: int, trip_id: Optional[int],
                 geocode: Callable = None) -> tuple:
    """The trip's start address when it has one, otherwise the chat's start point."""
    if trip_id is not None:
        with storage._connect() as conn:
            trip = ts._get(conn, scope_id, trip_id)
            if trip is not None:
                origin = _trip_origin(storage, conn, scope_id, trip, geocode)
                if origin:
                    return origin
    return storage.get_drive_origin(scope_id)


def trip_start_addresses(storage, scope_id: str, listing_id: int) -> list:
    with storage._connect() as conn:
        return [(t.name, t.start_address) for t in ts.trips_of(conn, scope_id, listing_id)
                if t.start_address]
