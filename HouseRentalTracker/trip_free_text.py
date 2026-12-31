"""Spec 013 task 10: route trip intents from the shared free-text classifier.

The model's pick is checked here against the chat's real trips and listings;
anything invalid or ambiguous becomes a clarify question (never a guess).
"""
from __future__ import annotations

from datetime import date

import free_text
import listing_resolver
import requirement_parse
import trip_handlers
import trip_parse as tp
import trip_render
import trip_store as ts

TRIP_KINDS = free_text.TRIP_KINDS


def build_context(storage, scope_id: str) -> free_text.Context:
    import requirement_store

    with storage._connect() as conn:
        ts.ensure_schema(conn)
        trips = [s.trip for s in ts.list_trips(conn, scope_id)]
        names = tuple(t.name for t in trips)
        stored = [(t.name, tuple(r.name for r in requirement_store.of_trip(conn, scope_id, t.id))) for t in trips]
        question = ts.get_pending_question(conn, scope_id) is not None
    refs: list[str] = []
    for idx, row in enumerate(storage.list_listings(scope_id), start=1):
        refs.append(f"{idx}: {row['label']}")
    return free_text.Context(names, tuple(refs), question, tuple((t, r) for t, r in stored if r))


def _date(value):
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return False


def _trip(storage, scope_id, name):
    """The chat's trip name for the model's pick, or a Clarify. No name and one trip: that one."""
    with storage._connect() as conn:
        ts.ensure_schema(conn)
        names = [s.trip.name for s in ts.list_trips(conn, scope_id)]
        found = ts.resolve_trip(conn, scope_id, name) if name else None
    if isinstance(found, ts.Trip):
        return found.name
    if not name and len(names) == 1:
        return names[0]  # "actually we're 8 now" in a chat with one trip
    return tp.Clarify("unknown", names)


def _trips_with_requirement(storage, scope_id, requirement: str) -> list[str]:
    """The trips that have a requirement of that name ("forget the sauna requirement")."""
    import requirement_store

    want = (requirement or "").strip().lower()
    hits = []
    with storage._connect() as conn:
        ts.ensure_schema(conn)
        requirement_store.ensure_schema(conn)
        for summary in ts.list_trips(conn, scope_id):
            names = [r.name.lower() for r in requirement_store.of_trip(conn, scope_id, summary.trip.id)]
            if want and any(n == want or want in n or n in want for n in names):
                hits.append(summary.trip.name)
    return hits


def _listing(storage, scope_id, ref):
    """The position of the listing as a string, or a Clarify."""
    rows = list(storage.list_listings(scope_id))
    found = listing_resolver.resolve_listing(storage, scope_id, ref) if rows else None
    if found is None or isinstance(found, listing_resolver.Ambiguous):
        return tp.Clarify("listing", [r["label"] for r in rows])
    return str(next(i for i, r in enumerate(rows, start=1) if r["id"] == found["id"]))


def _one_trip(storage, scope_id, intent: free_text.Intent):
    """The one trip a spec 014 request names, or a Clarify when it names none or several (NFR Clear on doubt)."""
    named = {ts.name_key(n): n for n in ([intent.trip] if intent.trip else []) + list(intent.trips)}
    if not named and intent.kind == "trip_unrequire" and intent.requirement:
        having = _trips_with_requirement(storage, scope_id, intent.requirement)
        if len(having) == 1:
            return having[0]
    if not named:
        return _trip(storage, scope_id, None)
    if len(named) != 1:
        with storage._connect() as conn:
            ts.ensure_schema(conn)
            names = [s.trip.name for s in ts.list_trips(conn, scope_id)]
        return tp.Clarify("unknown", names)
    return _trip(storage, scope_id, next(iter(named.values())))


def _requirement_intent(storage, scope_id: str, intent: free_text.Intent):
    """Spec 014 FR1/FR2/FR4/FR9/FR13/FR16: settings, require, unrequire, check (names copied as written)."""
    trip = _one_trip(storage, scope_id, intent)
    if isinstance(trip, tp.Clarify):
        return trip
    if intent.kind == "trip_settings":
        return tp.TripSettings(trip=trip)
    if intent.kind == "trip_check":
        listing = _listing(storage, scope_id, intent.listing_ref) if intent.listing_ref else None
        if isinstance(listing, tp.Clarify):
            return listing
        return tp.TripCheck(trip=trip, listing=listing, requirement=intent.requirement)
    if not intent.requirement:
        return tp.Clarify("unknown", [])
    if intent.kind == "trip_require":
        name, condition = intent.requirement, intent.condition
        if condition and not any(c.isdigit() for c in condition) and isinstance(
                requirement_parse.parse_condition(name, condition, "en"), requirement_parse.Unreadable):
            name, condition = f"{name} {condition}", None  # FR24: "Piste" + "direkt" is one free-text need
        return tp.TripRequire(trip=trip, name=name, condition=condition)
    return tp.TripUnrequire(trip=trip, name=intent.requirement)


def to_trip_intent(storage, scope_id: str, intent: free_text.Intent):
    """A trip_parse intent (or Clarify) for a trip kind of the classifier."""
    kind = intent.kind
    if kind == "trip_show":
        if not intent.trip:
            return tp.TripsList()
        trip = _trip(storage, scope_id, intent.trip)
        return trip if isinstance(trip, tp.Clarify) else tp.TripList(trip=trip)
    if kind == "trip_new":
        if not intent.trip:
            return tp.Clarify("unknown", [])
        start, end = _date(intent.start), _date(intent.end)
        if start is False or end is False or (start is None) != (end is None) or (start and end < start):
            return tp.Clarify("dates")
        if intent.skip_months and start:
            return tp.TripCreate(name=intent.trip, guests=intent.guests, address=intent.address,
                                 window=(start, end, intent.skip_months))
        return tp.TripCreate(name=intent.trip, start=start, end=end, guests=intent.guests, address=intent.address)
    if kind in ("trip_change", "trip_delete"):
        trip = _trip(storage, scope_id, intent.trip)
        if isinstance(trip, tp.Clarify):
            return trip
        if kind == "trip_delete":
            return tp.TripDelete(trip=trip)
        start, end = _date(intent.start), _date(intent.end)
        if start is False or end is False or (start is None) != (end is None) or (start and end < start):
            return tp.Clarify("dates")
        if not (intent.new_name or start or intent.guests or intent.address):
            return tp.Clarify("unknown", [])
        if intent.skip_months and start:
            return tp.TripUpdate(trip=trip, name=intent.new_name, guests=intent.guests, address=intent.address,
                                 window=(start, end, intent.skip_months))
        return tp.TripUpdate(trip=trip, name=intent.new_name, start=start, end=end,
                             guests=intent.guests, address=intent.address)
    if kind == "trip_move":
        listing = _listing(storage, scope_id, intent.listing_ref)
        if isinstance(listing, tp.Clarify):
            return listing
        if len(intent.trips) != 1:
            return tp.Clarify("unknown", [])
        target = _trip(storage, scope_id, intent.trips[0])
        source = _trip(storage, scope_id, intent.trip) if intent.trip else None
        for p in (target, source):
            if isinstance(p, tp.Clarify):
                return p
        return tp.TripMove(listing=listing, source=source, target=target)
    if kind in ("trip_settings", "trip_require", "trip_unrequire", "trip_check"):
        return _requirement_intent(storage, scope_id, intent)
    if kind in ("trip_assign", "trip_unassign"):
        listing = _listing(storage, scope_id, intent.listing_ref)
        if isinstance(listing, tp.Clarify):
            return listing
        names = list(intent.trips) or ([intent.trip] if intent.trip else [])
        picked = [_trip(storage, scope_id, n) for n in names] or [tp.Clarify("unknown", [])]
        for p in picked:
            if isinstance(p, tp.Clarify):
                return p
        if kind == "trip_assign":
            return tp.TripAssign(listing=listing, trips=picked)
        return tp.TripUnassign(listing=listing, trip=picked[0])
    return None


def route(storage, scope_id: str, sender: str, intent: free_text.Intent, lang: str) -> str | None:
    """Reply for a trip intent; None when the message is not for the trip feature."""
    if intent.kind not in TRIP_KINDS:
        return None
    if intent.kind == "trip_answer":
        answer = tp.TripAnswer(trips=None if intent.no_trip else list(intent.trips))
        if not intent.no_trip and not intent.trips:
            return None
        reply = trip_handlers.trip_answer(storage, scope_id, answer, lang)
        return reply or None
    parsed = to_trip_intent(storage, scope_id, intent)
    if parsed is None:
        return None
    if isinstance(parsed, tp.TripList):
        with storage._connect() as conn:
            trip = next((x.trip for x in ts.list_trips(conn, scope_id) if x.trip.name == parsed.trip), None)
        return trip_render.render_list(storage, scope_id, lang, trip)
    return trip_handlers.handle_trip_intent(storage, scope_id, sender, parsed, lang)
