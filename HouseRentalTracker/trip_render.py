"""Spec 013 FR12-FR14: the list of listings, for one trip or grouped by trip.

A chat without trips gets the unchanged overview. Listing numbers are always
those of the full list, so "house 3" means the same everywhere.
"""

from __future__ import annotations

import trip_store

_TEXT = {
    "en": {
        "no_dates": "no dates yet",
        "trip_header": "🧳 {name} ({dates})",
        "no_trip": "📂 No trip",
        "trip_empty": "No houses in this trip yet.",
        "header": "🏠 Rental overview:",
    },
    "de": {
        "no_dates": "noch ohne Datum",
        "trip_header": "🧳 {name} ({dates})",
        "no_trip": "📂 Kein Trip",
        "trip_empty": "In diesem Trip sind noch keine Unterkünfte.",
        "header": "🏠 Übersicht der Unterkünfte:",
    },
}


def _t(language: str, key: str, **kw) -> str:
    return _TEXT.get(language, _TEXT["en"])[key].format(**kw)


def _dates(trip, language: str) -> str:
    if trip.start_date and trip.end_date:
        return f"{trip.start_date.isoformat()} – {trip.end_date.isoformat()}"
    if trip.start_date or trip.end_date:
        return (trip.start_date or trip.end_date).isoformat()
    return trip_store.window_text(trip, language) or _t(language, "no_dates")


def render_list(storage, scope_id: str, language: str, trip=None) -> str:
    # Imported here: commands will import this module for dispatch (task 9).
    from commands import _format_listing_block, _format_overview
    from dialogue_utils import mobile_blocks

    with storage._connect() as conn:
        trip_store.ensure_schema(conn)
        if trip is None and not trip_store.has_trips(conn, scope_id):
            grouped = None
        else:
            grouped = [(s.trip, trip_store.listings_of(conn, scope_id, s.trip.id))
                       for s in trip_store.list_trips(conn, scope_id)] if trip is None else \
                [(trip, trip_store.listings_of(conn, scope_id, trip.id))]
    if grouped is None:
        return _format_overview(storage, scope_id, language)

    rows = storage.list_listings(scope_id)
    origin_name, _, _ = storage.get_drive_origin(scope_id)
    numbered = {row["id"]: (idx, row) for idx, row in enumerate(rows, start=1)}

    def section(title: str, ids: list) -> list:
        parts = [title]
        shown = sorted((numbered[i] for i in ids if i in numbered), key=lambda p: p[0])
        if not shown:
            parts.append(_t(language, "trip_empty"))
        parts.extend(_format_listing_block(row, idx, origin_name, language) for idx, row in shown)
        return parts

    blocks = []
    if trip is not None:
        blocks.extend(section(_t(language, "trip_header", name=trip.name, dates=_dates(trip, language)),
                              grouped[0][1]))
        return mobile_blocks(*blocks)

    blocks.append(_t(language, "header"))
    in_trip = set()
    for t, ids in grouped:
        in_trip.update(ids)
        blocks.extend(section(_t(language, "trip_header", name=t.name, dates=_dates(t, language)), ids))
    loose = [row["id"] for row in rows if row["id"] not in in_trip]
    if loose:
        blocks.extend(section(_t(language, "no_trip"), loose))
    return mobile_blocks(*blocks)
