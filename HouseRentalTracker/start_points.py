"""Start-point resolver for listing questions (spec 012 FR18-FR20)."""
from __future__ import annotations

from dataclasses import dataclass

import lookups
import trip_planner


@dataclass(frozen=True)
class StartPoint:
    label: str
    name: str
    coords: tuple


class AskForStart:
    """No start point is known: the chat must be asked for one."""


def normalize_start(name: str) -> str:
    """Key form of a start name for the `drive_time|from=` fact key."""
    return " ".join(name.lower().split())


def start_points(storage, scope_id, listing_id, explicit=None, geocode_fn=None):
    geocode = geocode_fn or lookups.geocode
    if explicit:
        coords = geocode(explicit)
        return [StartPoint(explicit, explicit, tuple(coords))] if coords else AskForStart()
    found = []
    for trip_name, address in trip_planner.trip_start_addresses(storage, scope_id, listing_id):
        coords = geocode(address)
        if coords:
            found.append(StartPoint(trip_name, address, tuple(coords)))
    if found:
        return found
    origin = storage.get_drive_origin(scope_id)
    if origin:
        name, lat, lon = origin
        return [StartPoint(name, name, (lat, lon))]
    return AskForStart()
