"""Trip handlers (spec 013, FR1-FR5, FR7, FR8, FR20): one step per intent
between the parser and the trip store, replies in the chat language.

`handle_trip_intent` takes a parsed intent. A delete only asks and writes
`pending_trip_delete`; `handle_pending_trip_delete` consumes the next message.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Callable, Optional

import trip_store as ts
from trip_parse import (Clarify, TripAssign, TripCreate, TripDelete, TripMove, TripUnassign,
                        TripUpdate, TripsList)
from utils import format_date

_TEXTS = {
    "en": {
        "created": "Trip \"{name}\" created{details}.",
        "name_taken": "A trip named \"{name}\" already exists, the name is taken (upper and lower case do not matter). Nothing changed.",
        "unknown_trip": "I do not know a trip \"{name}\". Trips: {trips}.",
        "no_trips_known": "none yet",
        "updated": "Trip \"{name}\" updated{details}.",
        "geo_missing": " Place \"{address}\" not found, so I kept the address but cannot use it for drive times yet.",
        "delete_ask": "Delete trip \"{name}\"? Its {n} listing(s) stay tracked. Reply yes or no.",
        "deleted": "Trip \"{name}\" deleted.",
        "deleted_orphans": " Now in no trip: {labels}.",
        "delete_cancelled": "OK, trip \"{name}\" is kept.",
        "list_empty": "No trips yet.",
        "list_header": "Trips:",
        "list_line": "- {name}: {dates}, {guests}, start {address}, {n} listing(s)",
        "no_dates": "no dates",
        "no_guests": "guests as in the listing",
        "guests": "{n} guests",
        "no_address": "current start point",
        "assigned": "House \"{label}\" is now in: {trips}.",
        "unassigned": "House \"{label}\" removed from trip \"{trip}\". It is still tracked.",
        "moved": "House \"{label}\" moved from trip \"{src}\" to \"{dst}\". It is still tracked.",
        "not_in_trip": "House \"{label}\" is not in trip \"{trip}\". Nothing changed.",
        "move_which": "House \"{label}\" is in several trips ({trips}). Say which one it leaves, e.g. \"trip move {ref} {first} to {dst}\". Nothing changed.",
        "unknown_listing": "I do not know house \"{ref}\". Nothing changed.",
        "clarify": "I am not sure which one you mean, so I changed nothing. Known: {cands}. Please say it again with the exact name.",
        "clarify_empty": "I am not sure what you mean, so I changed nothing. Please say it again.",
        "dates_clarify": "I could not read the dates, so I changed nothing.",
        "nothing": "Nothing to change.",
        "added_in": " In trip: {trips}.",
        "which_trip": " Which trip is it for? Trips: {trips}. Reply with a name, or \"none\".",
        "no_trip_ok": "OK, \"{label}\" stays in no trip.",
    },
    "de": {
        "created": "Reise \"{name}\" angelegt{details}.",
        "name_taken": "Es gibt schon eine Reise \"{name}\" (Groß-/Kleinschreibung egal). Name vergeben, nichts geändert.",
        "unknown_trip": "Ich kenne keine Reise \"{name}\". Reisen: {trips}.",
        "no_trips_known": "noch keine",
        "updated": "Reise \"{name}\" geändert{details}.",
        "geo_missing": " Ort \"{address}\" nicht gefunden, die Adresse bleibt gespeichert, kann aber noch nicht für Fahrzeiten genutzt werden.",
        "delete_ask": "Reise \"{name}\" löschen? Die {n} Unterkunft/Unterkünfte bleiben beobachtet. Antworte mit ja oder nein.",
        "deleted": "Reise \"{name}\" gelöscht.",
        "deleted_orphans": " Jetzt in keiner Reise: {labels}.",
        "delete_cancelled": "OK, Reise \"{name}\" bleibt.",
        "list_empty": "Noch keine Reisen. Keine angelegt.",
        "list_header": "Reisen:",
        "list_line": "- {name}: {dates}, {guests}, Start {address}, {n} Unterkunft/Unterkünfte",
        "no_dates": "keine Daten",
        "no_guests": "Gäste wie in der Unterkunft",
        "guests": "{n} Gäste",
        "no_address": "aktueller Startpunkt",
        "assigned": "Unterkunft \"{label}\" ist jetzt in: {trips}.",
        "unassigned": "Unterkunft \"{label}\" aus Reise \"{trip}\" entfernt. Sie wird weiter beobachtet.",
        "moved": "Unterkunft \"{label}\" von Reise \"{src}\" nach \"{dst}\" verschoben. Sie wird weiter beobachtet.",
        "not_in_trip": "Unterkunft \"{label}\" ist nicht in Reise \"{trip}\". Nichts geändert.",
        "move_which": "Unterkunft \"{label}\" ist in mehreren Reisen ({trips}). Sag, aus welcher sie raus soll, z. B. \"trip verschieben {ref} {first} nach {dst}\". Nichts geändert.",
        "unknown_listing": "Ich kenne die Unterkunft \"{ref}\" nicht. Nichts geändert.",
        "clarify": "Ich bin nicht sicher, was du meinst, daher habe ich nichts geändert. Bekannt: {cands}. Bitte nenne den genauen Namen.",
        "clarify_empty": "Ich bin nicht sicher, was du meinst, daher habe ich nichts geändert. Bitte sag es nochmal.",
        "dates_clarify": "Ich konnte die Daten nicht lesen, daher habe ich nichts geändert.",
        "nothing": "Nichts zu ändern.",
        "added_in": " In Reise: {trips}.",
        "which_trip": " Für welche Reise ist das? Reisen: {trips}. Antworte mit einem Namen oder \"keine\".",
        "no_trip_ok": "OK, \"{label}\" bleibt in keiner Reise.",
    },
}


def _t(lang: str, key: str, **kw) -> str:
    table = _TEXTS.get(lang) or _TEXTS["en"]
    return table[key].format(**kw)


def _yes_no(text: str) -> Optional[bool]:
    cleaned = text.strip().lower()
    if cleaned in {"yes", "y", "ja", "j"}:
        return True
    if cleaned in {"no", "n", "nein", "cancel", "abbrechen", "stop"}:
        return False
    return None


def _default_geocode(name: str):
    from commands import geocode_place  # lazy: commands will import this module
    return geocode_place(name)


def _geo(address: str, geocode: Optional[Callable]) -> Optional[str]:
    point = (geocode or _default_geocode)(address)
    return f"{point[0]},{point[1]}" if point else None


def _set_geo(conn, scope_id: str, trip_id: int, address: str, geocode) -> Optional[str]:
    geo = _geo(address, geocode)
    if geo:
        conn.execute("UPDATE trips SET start_geo = ? WHERE id = ? AND scope_id = ?",
                     (geo, trip_id, scope_id))
        conn.commit()
    return geo


def _details(lang: str, trip: ts.Trip) -> str:
    parts = []
    if trip.start_date:
        parts.append(f"{format_date(trip.start_date)} - {format_date(trip.end_date)}")
    elif trip.window_start:
        parts.append(ts.window_text(trip, lang))
    if trip.guests:
        parts.append(_t(lang, "guests", n=trip.guests))
    if trip.start_address:
        parts.append(trip.start_address)
    return f" ({', '.join(parts)})" if parts else ""


def _trip_names(conn, scope_id: str) -> list:
    return [s.trip.name for s in ts.list_trips(conn, scope_id)]


def _unknown_trip(conn, scope_id: str, lang: str, name: str) -> str:
    names = _trip_names(conn, scope_id)
    return _t(lang, "unknown_trip", name=name, trips=", ".join(names) or _t(lang, "no_trips_known"))


def _find_listing(storage, scope_id: str, ref: str):
    rows = storage.list_listings(scope_id)
    ref = ref.strip()
    if ref.isdigit():
        idx = int(ref)
        return rows[idx - 1] if 1 <= idx <= len(rows) else None
    hits = [r for r in rows if r["label"].casefold() == ref.casefold()]
    return hits[0] if len(hits) == 1 else None


def _create(conn, scope_id, intent: TripCreate, lang, geocode) -> str:
    res = ts.create_trip(conn, scope_id, intent.name, intent.start, intent.end,
                         intent.guests, intent.address, intent.window)
    if isinstance(res, ts.NameTaken):
        return _t(lang, "name_taken", name=intent.name)
    reply = _t(lang, "created", name=res.name, details=_details(lang, res))
    if intent.address and not _set_geo(conn, scope_id, res.id, intent.address, geocode):
        reply += _t(lang, "geo_missing", address=intent.address)
    return reply


def _update(conn, scope_id, intent: TripUpdate, lang, geocode) -> str:
    trip = ts.resolve_trip(conn, scope_id, intent.trip)
    if not isinstance(trip, ts.Trip):
        return _unknown_trip(conn, scope_id, lang, intent.trip)
    kw = {}
    if intent.name is not None:
        kw["name"] = intent.name
    if intent.start is not None and intent.end is not None:
        kw["dates"] = (intent.start, intent.end)
    if intent.window:
        kw["window"] = intent.window
    if intent.guests is not None:
        kw["guests"] = intent.guests
    if intent.address is not None:
        kw["address"] = intent.address
    if not kw:
        return _t(lang, "nothing")
    res = ts.update_trip(conn, scope_id, trip.id, **kw)
    if isinstance(res, ts.NameTaken):
        return _t(lang, "name_taken", name=intent.name)
    reply = _t(lang, "updated", name=res.name, details=_details(lang, res))
    if intent.address and not _set_geo(conn, scope_id, res.id, intent.address, geocode):
        reply += _t(lang, "geo_missing", address=intent.address)
    return reply


def _delete(conn, scope_id, intent: TripDelete, lang) -> str:
    trip = ts.resolve_trip(conn, scope_id, intent.trip)
    if not isinstance(trip, ts.Trip):
        return _unknown_trip(conn, scope_id, lang, intent.trip)
    ts.set_pending_delete(conn, scope_id, trip.id, datetime.now().isoformat(timespec="seconds"))
    return _t(lang, "delete_ask", name=trip.name, n=len(ts.listings_of(conn, scope_id, trip.id)))


def _list(conn, scope_id, lang) -> str:
    summaries = ts.list_trips(conn, scope_id)
    if not summaries:
        return _t(lang, "list_empty")
    lines = [_t(lang, "list_header")]
    for s in summaries:
        t = s.trip
        dates = (f"{format_date(t.start_date)} - {format_date(t.end_date)}"
                 if t.start_date else ts.window_text(t, lang) or _t(lang, "no_dates"))
        guests = _t(lang, "guests", n=t.guests) if t.guests else _t(lang, "no_guests")
        lines.append(_t(lang, "list_line", name=t.name, dates=dates, guests=guests,
                        address=t.start_address or _t(lang, "no_address"), n=s.listing_count))
    return "\n".join(lines)


def _assign(storage, conn, scope_id, intent: TripAssign, lang) -> str:
    row = _find_listing(storage, scope_id, intent.listing)
    if row is None:
        return _t(lang, "unknown_listing", ref=intent.listing)
    trips = []
    for name in intent.trips:
        t = ts.resolve_trip(conn, scope_id, name)
        if not isinstance(t, ts.Trip):
            return _unknown_trip(conn, scope_id, lang, name)
        trips.append(t)
    ts.add_to_trips(conn, scope_id, row["id"], [t.id for t in trips])
    return _t(lang, "assigned", label=row["label"], trips=", ".join(t.name for t in trips))


def _unassign(storage, conn, scope_id, intent: TripUnassign, lang) -> str:
    row = _find_listing(storage, scope_id, intent.listing)
    if row is None:
        return _t(lang, "unknown_listing", ref=intent.listing)
    t = ts.resolve_trip(conn, scope_id, intent.trip)
    if not isinstance(t, ts.Trip):
        return _unknown_trip(conn, scope_id, lang, intent.trip)
    ts.remove_from_trip(conn, scope_id, row["id"], t.id)
    return _t(lang, "unassigned", label=row["label"], trip=t.name)


def _move(storage, conn, scope_id, intent: TripMove, lang) -> str:
    row = _find_listing(storage, scope_id, intent.listing)
    if row is None:
        return _t(lang, "unknown_listing", ref=intent.listing)
    dst = ts.resolve_trip(conn, scope_id, intent.target)
    if not isinstance(dst, ts.Trip):
        return _unknown_trip(conn, scope_id, lang, intent.target)
    if intent.source is not None:
        src = ts.resolve_trip(conn, scope_id, intent.source)
        if not isinstance(src, ts.Trip):
            return _unknown_trip(conn, scope_id, lang, intent.source)
    else:
        current = [t for t in ts.trips_of(conn, scope_id, row["id"]) if t.id != dst.id]
        if len(current) > 1:
            return _t(lang, "move_which", label=row["label"], trips=", ".join(t.name for t in current),
                      ref=intent.listing, first=current[0].name, dst=dst.name)
        if not current:  # in no trip, or only in the target: it just ends up in the target
            ts.add_to_trips(conn, scope_id, row["id"], [dst.id])
            return _t(lang, "assigned", label=row["label"], trips=dst.name)
        src = current[0]
    if not ts.move_between(conn, scope_id, row["id"], src.id, dst.id):
        return _t(lang, "not_in_trip", label=row["label"], trip=src.name)
    return _t(lang, "moved", label=row["label"], src=src.name, dst=dst.name)


def _clarify(intent: Clarify, lang) -> str:
    if intent.reason == "dates":
        return _t(lang, "dates_clarify")
    if intent.candidates:
        return _t(lang, "clarify", cands=", ".join(str(c) for c in intent.candidates))
    return _t(lang, "clarify_empty")


def handle_trip_intent(storage, scope_id: str, sender: str, intent, lang: str,
                       geocode: Optional[Callable] = None) -> str:
    conn = storage._connect()
    try:
        ts.ensure_schema(conn)
        if isinstance(intent, Clarify):
            return _clarify(intent, lang)
        if isinstance(intent, TripCreate):
            return _create(conn, scope_id, intent, lang, geocode)
        if isinstance(intent, TripUpdate):
            return _update(conn, scope_id, intent, lang, geocode)
        if isinstance(intent, TripDelete):
            return _delete(conn, scope_id, intent, lang)
        if isinstance(intent, TripsList):
            return _list(conn, scope_id, lang)
        if isinstance(intent, TripAssign):
            return _assign(storage, conn, scope_id, intent, lang)
        if isinstance(intent, TripUnassign):
            return _unassign(storage, conn, scope_id, intent, lang)
        if isinstance(intent, TripMove):
            return _move(storage, conn, scope_id, intent, lang)
        return ""
    finally:
        conn.close()


def handle_pending_trip_delete(storage, scope_id: str, text: str, lang: str) -> Optional[str]:
    """Consume the answer to a delete question. None: nothing pending, or the
    message was not yes/no (the question is dropped, the trip kept, and the
    caller handles the message normally)."""
    conn = storage._connect()
    try:
        ts.ensure_schema(conn)
        pending = ts.get_pending_delete(conn, scope_id)
        if pending is None:
            return None
        ts.clear_pending_delete(conn, scope_id)
        trip = ts._get(conn, scope_id, pending[0])
        if trip is None:
            return None
        answer = _yes_no(text)
        if answer is None:
            return None
        if not answer:
            return _t(lang, "delete_cancelled", name=trip.name)
        orphans = ts.delete_trip(conn, scope_id, trip.id)
        reply = _t(lang, "deleted", name=trip.name)
        if orphans:
            labels = []
            for lid in orphans:
                r = conn.execute("SELECT label FROM listings WHERE id = ? AND scope_id = ?",
                                 (lid, scope_id)).fetchone()
                if r:
                    labels.append(r[0])
            if labels:
                reply += _t(lang, "deleted_orphans", labels=", ".join(labels))
        return reply
    finally:
        conn.close()


# add-listing flow (spec 013 task 8, FR9, FR10) ------------------------------

QUESTION_TTL = timedelta(hours=24)

_FOR_URL = re.compile(
    r"^(?:(?:this|that|it|dies|das|diese[sn]?)\s+)?(?:for|für|fuer)\s+(?P<trips>.+?)\s+(?P<rest>(?:https?://|www\.)\S.*)$",
    re.IGNORECASE | re.DOTALL)
_SPLIT_NAMES = re.compile(r"\s*(?:,|\band\b|\bund\b|&)\s*", re.IGNORECASE)


def split_trip_names(payload: str):
    """'this for skiing <url> ...' -> (['skiing'], '<url> ...'); no trip named -> ([], payload)."""
    m = _FOR_URL.match(payload.strip())
    if not m:
        return [], payload
    names = [n.strip() for n in _SPLIT_NAMES.split(m.group("trips")) if n.strip()]
    return names, m.group("rest").strip()


def looks_like_trip_add(text: str) -> bool:
    """True for a message like 'für Skifahren <url>' (an add without the add word)."""
    return bool(_FOR_URL.match(text.strip()))


def _ensure_names_table(conn) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS pending_add_trips ("
                 "scope_id TEXT NOT NULL, sender TEXT NOT NULL, trip_ids TEXT NOT NULL, "
                 "PRIMARY KEY(scope_id, sender))")


def resolve_add_trips(storage, scope_id: str, sender: str, names, lang: str):
    """Resolve the trips named in an add message and remember them for the confirm
    step. Returns None when fine, else the reply that asks again (nothing is added)."""
    conn = storage._connect()
    try:
        ts.ensure_schema(conn)
        _ensure_names_table(conn)
        conn.execute("DELETE FROM pending_add_trips WHERE scope_id = ? AND sender = ?", (scope_id, sender))
        ids = []
        for name in names:
            t = ts.resolve_trip(conn, scope_id, name)
            if not isinstance(t, ts.Trip):
                conn.commit()
                return _unknown_trip(conn, scope_id, lang, name)
            ids.append(t.id)
        if ids:
            conn.execute("INSERT INTO pending_add_trips VALUES (?, ?, ?)",
                         (scope_id, sender, ",".join(str(i) for i in ids)))
        conn.commit()
        return None
    finally:
        conn.close()


def finish_add(storage, scope_id: str, sender: str, listing_id: int, lang: str) -> str:
    """After the listing is stored: assign the trips named, or ask which trip.
    Returns the text to append to the add reply ('' when nothing applies, FR12)."""
    conn = storage._connect()
    try:
        ts.ensure_schema(conn)
        _ensure_names_table(conn)
        row = conn.execute("SELECT trip_ids FROM pending_add_trips WHERE scope_id = ? AND sender = ?",
                           (scope_id, sender)).fetchone()
        conn.execute("DELETE FROM pending_add_trips WHERE scope_id = ? AND sender = ?", (scope_id, sender))
        conn.commit()
        ts.clear_pending_question(conn, scope_id)  # a newer listing replaces the question
        if row:
            trips = [t for t in (ts._get(conn, scope_id, int(i)) for i in row[0].split(",")) if t]
            if trips:
                ts.add_to_trips(conn, scope_id, listing_id, [t.id for t in trips])
                return _t(lang, "added_in", trips=", ".join(t.name for t in trips))
        if ts.has_trips(conn, scope_id):
            ts.set_pending_question(conn, scope_id, listing_id, datetime.now().isoformat(timespec="seconds"))
            return _t(lang, "which_trip", trips=", ".join(_trip_names(conn, scope_id)))
        return ""
    finally:
        conn.close()


def discard_add_trips(storage, scope_id: str, sender: str) -> None:
    conn = storage._connect()
    try:
        _ensure_names_table(conn)
        conn.execute("DELETE FROM pending_add_trips WHERE scope_id = ? AND sender = ?", (scope_id, sender))
        conn.commit()
    finally:
        conn.close()


def expire_pending_question(storage, scope_id: str, now: Optional[datetime] = None) -> bool:
    """Drop the which-trip question once it is 24 h old. True if it is gone or never was."""
    conn = storage._connect()
    try:
        ts.ensure_schema(conn)
        pending = ts.get_pending_question(conn, scope_id)
        if pending is None:
            return True
        if (now or datetime.now()) - datetime.fromisoformat(pending[1]) >= QUESTION_TTL:
            ts.clear_pending_question(conn, scope_id)
            return True
        return False
    finally:
        conn.close()


def trip_answer(storage, scope_id: str, intent, lang: str, now: Optional[datetime] = None) -> str:
    """Consume the reply to the which-trip question (TripAnswer). '' when nothing
    is pending or it lapsed: the message is then not for this question."""
    expire_pending_question(storage, scope_id, now)
    conn = storage._connect()
    try:
        ts.ensure_schema(conn)
        pending = ts.get_pending_question(conn, scope_id)
        if pending is None:
            return ""
        row = conn.execute("SELECT label FROM listings WHERE id = ? AND scope_id = ?",
                           (pending[0], scope_id)).fetchone()
        if row is None:
            ts.clear_pending_question(conn, scope_id)
            return ""
        if intent.trips is None:
            ts.clear_pending_question(conn, scope_id)
            return _t(lang, "no_trip_ok", label=row[0])
        trips = []
        for name in intent.trips:
            t = ts.resolve_trip(conn, scope_id, name)
            if not isinstance(t, ts.Trip):
                return _unknown_trip(conn, scope_id, lang, name)
            trips.append(t)
        ts.add_to_trips(conn, scope_id, pending[0], [t.id for t in trips])
        ts.clear_pending_question(conn, scope_id)
        return _t(lang, "assigned", label=row[0], trips=", ".join(t.name for t in trips))
    finally:
        conn.close()
