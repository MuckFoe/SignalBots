"""Decide trip requirements for a house (spec 014 FR6-FR8, FR17-FR19, FR22).

``decide`` is pure: it reads only the ``FactView`` built by the caller and
never fetches, looks up or asks anything. A fact that is not known gives
*unknown* with a reason, never a guess (FR7).

Source order for a yes/no or text requirement: a group note, then a page
fact, then the LLM answer on the kept page text. The first that decides wins.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional

import listing_facts as lf
import lookups
import page_store
import requirement_llm
import requirement_store
import scope_guard
import trip_store
from requirement_parse import Condition

logger = logging.getLogger(__name__)

MET, NOT_MET, UNKNOWN = "met", "not_met", "unknown"

_YES = {"yes", "ja", "true", "1", "y", "j", "allowed", "erlaubt", "vorhanden"}
_NO = {"no", "nein", "false", "0", "n", "not allowed", "nicht erlaubt", "verboten", "keine", "kein"}
_PRICE_SUBJECTS = ("price_per_night", "total_price")
_NUMBER_FACT_KEY = {"guests": "max_guests", "bedrooms": "bedrooms", "beds": "beds", "bathrooms": "bathrooms"}
_CURRENCY = {"€": "EUR"}
_NUM_RX = re.compile(r"-?\d+(?:[.,]\d+)?")


@dataclass(frozen=True)
class Result:
    status: str                              # 'met' | 'not_met' | 'unknown'
    value: Optional[str] = None              # deciding value as shown ("6", "380 €", "1900 km")
    fact: Optional[lf.Fact] = None           # for mark wording (FR9); None when from a snapshot
    source: Optional[str] = None             # 'page'|'note'|'looked_up'|'computed'|'check'
    reason: Optional[str] = None             # unknown: 'no_fact'|'no_route'|'routing_down'|'no_start'|
                                             # 'currency'|'no_window_search'|'no_text'|'llm_down'|
                                             # 'trip_changed'
    quote: Optional[str] = None              # FR22: the passage from the kept text
    period: Optional[tuple[date, date]] = None  # FR17


@dataclass(frozen=True)
class FactView:
    """Everything known about one listing for one trip; nothing is fetched."""

    file: list                               # listing_facts.Fact rows of the listing
    snapshot: Optional[dict]                 # trip_check_state of (listing, trip)
    page_answers: dict                       # requirement id -> PageAnswer | None, filled before decide()
    drive_minutes: Optional[int]
    coords: Optional[tuple[float, float]]
    start_geo: Optional[tuple[float, float]]
    route_status: Optional[str] = None       # 'no_route' | 'routing_down' when a routing lookup failed (FR19)
    has_text: bool = False                   # a kept page text exists (FR21), for the no_text / llm_down reason
    listing_row: object = None               # passed to window_search (FR17)
    note_answers: dict = field(default_factory=dict)  # requirement id -> (verdict, note Fact), FR10


def window_search(trip, listing_row, cond: Condition):
    """FR17 seam: search inside the trip's window (spec 011). Not available yet."""
    return None


def text_note_key(cond: Condition) -> str:
    """Fact key of a group note that answers a free-text requirement (FR10)."""
    return requirement_llm.question_key(cond.text or "", cond)


def _unknown(reason: str) -> Result:
    return Result(UNKNOWN, reason=reason)


def _fmt(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _num(text) -> Optional[float]:
    if text is None:
        return None
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text)
    m = _NUM_RX.search(str(text))
    return float(m.group().replace(",", ".")) if m else None


def _compare(value: float, op: str, threshold: float) -> bool:
    if op == ">=":
        return value >= threshold - 1e-9
    if op == ">":
        return value > threshold + 1e-9
    if op == "<=":
        return value <= threshold + 1e-9
    if op == "<":
        return value < threshold - 1e-9
    if op == "=":
        return abs(value - threshold) < 1e-9
    raise ValueError(f"unknown op {op!r}")


def _status(ok: bool) -> str:
    return MET if ok else NOT_MET


def _facts_of(view: FactView, key: str, marks) -> list:
    """Facts of ``key`` in the given mark order (newest first within a mark)."""
    out = []
    for mark in marks:
        out += [f for f in reversed(view.file) if f.fact_key == key and f.mark == mark]
    return out


def _yes_no_value(text: str) -> Optional[bool]:
    t = re.sub(r"\s+", " ", (text or "").strip().lower()).rstrip(".!")
    if t in _YES:
        return True
    if t in _NO:
        return False
    return None


def _window_only(trip) -> bool:
    return trip.start_date is None and getattr(trip, "window_start", None) is not None


def _haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2 - p1, math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def _fmt_minutes(minutes: float) -> str:
    m = int(round(minutes))
    h, rest = divmod(m, 60)
    if h and rest:
        return f"{h} h {rest} min"
    return f"{h} h" if h else f"{rest} min"


def decide(cond: Condition, view: FactView, trip, req_id: Optional[int] = None) -> Result:
    """Decide ``cond`` for one house and one trip from ``view`` only (FR7, FR8).

    ``req_id`` picks the LLM page answer from ``view.page_answers`` (FR22).
    """
    s = cond.subject
    if s in _PRICE_SUBJECTS or s == "available":
        if _window_only(trip):
            found = window_search(trip, view.listing_row, cond)
            if isinstance(found, Result):
                return found
            return _unknown("no_window_search")
        if (view.snapshot or {}).get("dates_stale"):
            return _unknown("trip_changed")  # NFR Honest: the read is for old dates or guests
        return _price(cond, view) if s in _PRICE_SUBJECTS else _available(cond, view)
    if s == "drive_time":
        return _drive_time(cond, view, trip)
    if s == "crow_distance":
        return _crow_distance(cond, view, trip)
    if cond.kind == "number":
        key = _NUMBER_FACT_KEY.get(s, s)
        for f in _facts_of(view, key, ("note", "page")):
            value = _num(f.value)
            if value is not None:
                return Result(_status(_compare(value, cond.op, cond.number)), _fmt(value), f, f.mark)
        return _unknown("no_fact")
    if cond.kind == "yes_no":
        wanted = cond.wanted is not False
        for f in _facts_of(view, s, ("note", "page")):
            has = _yes_no_value(f.value)
            if has is not None:
                return Result(_status(has == wanted), f.value, f, f.mark)
        return _from_page_answer(view, req_id, wanted)
    # free text
    for f in _facts_of(view, text_note_key(cond), ("note",)):
        has = _yes_no_value(f.value)
        if has is not None:
            return Result(_status(has), f.value, f, f.mark)
    if req_id in view.note_answers:
        verdict, f = view.note_answers[req_id]
        return Result(_status(verdict == "has"), f.note_text or f.value, f, "note")
    return _from_page_answer(view, req_id, True)


def _from_page_answer(view: FactView, req_id, wanted: bool) -> Result:
    ans = view.page_answers.get(req_id) if req_id is not None else None
    if ans is None:
        return _unknown("llm_down" if view.has_text else "no_text")
    if ans.verdict == "not_stated":
        return _unknown("no_fact")
    has = ans.verdict == "has"
    return Result(_status(has == wanted), ans.quote, None, "page", quote=ans.quote)


def _price(cond: Condition, view: FactView) -> Result:
    snap = view.snapshot or {}
    value = _num(snap.get(cond.subject))
    if value is None:
        return _unknown("no_fact")
    currency = snap.get("currency")
    want = _CURRENCY.get(cond.unit or "€", cond.unit)
    # Every scraper defaults to EUR, so a snapshot without a currency counts as EUR.
    if (currency or "EUR").upper() != want:
        return _unknown("currency")
    return Result(_status(_compare(value, cond.op, cond.number)), f"{_fmt(value)} {cond.unit or '€'}",
                  None, "check")


def _available(cond: Condition, view: FactView) -> Result:
    available = (view.snapshot or {}).get("available")
    if available is None:
        return _unknown("no_fact")
    wanted = cond.wanted is not False
    return Result(_status(bool(available) == wanted), "yes" if available else "no", None, "check")


def _drive_time(cond: Condition, view: FactView, trip) -> Result:
    if view.drive_minutes is not None:
        minutes, f, source = float(view.drive_minutes), None, "check"
    else:
        if not trip.start_address:
            return _unknown("no_start")
        key = lf.drive_time_key(trip.start_address)
        hits = [h for h in _facts_of(view, key, ("looked_up", "computed")) if _num(h.value) is not None]
        if not hits:
            return _unknown(view.route_status or "no_fact")
        f = hits[0]
        minutes, source = _num(f.value), f.mark
    return Result(_status(_compare(minutes, cond.op, cond.number)), _fmt_minutes(minutes), f, source)


def _crow_distance(cond: Condition, view: FactView, trip) -> Result:
    if not trip.start_address:
        return _unknown("no_start")
    if view.coords is not None and view.start_geo is not None:
        km = _haversine_km(view.start_geo, view.coords)
        return Result(_status(_compare(km, cond.op, cond.number)), f"{int(round(km))} km", None, "computed")
    hits = [h for h in _facts_of(view, lf.crow_distance_key(trip.start_address), ("computed",))
            if _num(h.value) is not None]
    if hits:
        f = hits[0]
        km = _num(f.value)
        return Result(_status(_compare(km, cond.op, cond.number)), f"{int(round(km))} km", f, "computed")
    if view.start_geo is None:
        return _unknown("no_start")
    return _unknown("no_fact")


# --- check flows (spec 014 FR11-FR13, FR18-FR20, FR22; NFR no extra page loads) -----------------
#
# These read what is stored about a listing and never fetch its page. With
# ``lookups_ok`` they may geocode or route once; what they find is stored as a
# derived fact (spec 012), so the next check needs no lookup.

SRC_OSRM = "OpenStreetMap (OSRM)"
_PAGE_REASONS = ("no_text", "llm_down")


def _req_key(req) -> str:
    return requirement_store.GUESTS_KEY if req.id == 0 else f"req:{req.id}"


def _geo(text) -> Optional[tuple[float, float]]:
    try:
        lat, lon = (float(x) for x in str(text).split(","))
        return lat, lon
    except (TypeError, ValueError):
        return None


def _row_value(row, key):
    try:
        return row[key]
    except (KeyError, IndexError):
        return None


def _start_geo(storage, conn, scope_id: str, trip, lookups_ok: bool) -> Optional[tuple[float, float]]:
    """The trip's start point: stored ``start_geo``, else (lookups only) geocoded and stored."""
    if not trip.start_address:
        return None
    geo = _geo(trip.start_geo) if trip.start_geo else None
    if geo or not lookups_ok:
        return geo
    import trip_planner
    try:
        origin = trip_planner._trip_origin(storage, conn, scope_id, trip, lookups.geocode)
    except lookups.LookupUnavailable:
        return None
    return (origin[1], origin[2]) if origin else None


def _listing_coords(conn, scope_id: str, listing_row, file, lookups_ok: bool, today: date):
    """(coords, basis) of the listing: cached, else (lookups only) geocoded and cached, else the scraper's."""
    if lookups_ok:
        import listing_questions  # lazy: it imports the chat flow modules
        try:
            coords, store, src = listing_questions._listing_coords(conn, scope_id, listing_row, file, today)
        except lookups.LookupUnavailable:
            coords = store = src = None
        if coords is not None:
            if store:
                store()
            return tuple(coords), src
    cached = lf.get_derived(conn, scope_id, listing_row["id"], lf.coords_key())
    if cached and _geo(cached.value):
        return _geo(cached.value), ("coords", cached.value)
    lat, lon = _row_value(listing_row, "lat"), _row_value(listing_row, "lon")
    if lat is not None and lon is not None:
        return (float(lat), float(lon)), ("coords", f"{lat},{lon}")
    return None, None


def _route(conn, scope_id: str, lid: int, trip, start_geo, coords, src, today: date) -> Optional[str]:
    """Look up the drive time and store it; returns the FR19 reason when it fails."""
    try:
        route = lookups.drive(tuple(start_geo), tuple(coords))
    except lookups.LookupUnavailable:
        return "routing_down"
    if route is None:
        return "no_route"
    seconds, metres = route
    km = f"{metres / 1000:.2f}".rstrip("0").rstrip(".")
    lf.put_derived(conn, scope_id, lid, lf.drive_time_key(trip.start_address),
                   f"{int(round(seconds / 60))} min ({km} km)", "looked_up", SRC_OSRM,
                   [src or ("coords", f"{coords[0]},{coords[1]}"), ("start", trip.start_address)], today)
    return None


def check_house(storage, conn, scope_id: str, trip, listing_row, *, lookups_ok: bool,
                ask_ok: bool = True, ask_notes: bool = False) -> list:
    """Decide every requirement of ``trip`` for one house and save the results.

    Never loads the page (NFR). ``lookups_ok`` allows a geocode or routing call,
    stored as derived facts; without it only stored values count. ``ask_ok``
    lets the LLM be asked about the kept page text and the free notes when no fresh
    answer exists, ``ask_notes`` about the notes only.
    Returns ``[(Requirement, Result)]`` in requirement order, and nothing when the
    chat was deleted while the LLM or a lookup was asked (spec 016 FR7).
    """
    deletions = scope_guard.deletions(scope_id)
    reqs = requirement_store.effective(conn, scope_id, trip)
    if not reqs:
        return []
    lid = listing_row["id"]
    today = date.today()
    file = lf.get_file(conn, scope_id, lid)
    snapshot = trip_store.get_check_state(conn, lid, trip.id)
    subjects = {r.cond.subject for r in reqs}
    coords = src = start_geo = route_status = None
    drive_minutes = (snapshot or {}).get("drive_minutes")
    if subjects & {"drive_time", "crow_distance"}:
        start_geo = _start_geo(storage, conn, scope_id, trip, lookups_ok)
        coords, src = _listing_coords(conn, scope_id, listing_row, file, lookups_ok, today)
    if "drive_time" in subjects and trip.start_address:
        # The snapshot may be from an older start address; a stored or looked-up
        # time for this address comes first.
        stored = lf.get_derived(conn, scope_id, lid, lf.drive_time_key(trip.start_address))
        if stored is not None or lookups_ok:
            drive_minutes = None
        if stored is None and lookups_ok and start_geo and coords:
            route_status = _route(conn, scope_id, lid, trip, start_geo, coords, src, today)
    if "crow_distance" in subjects and start_geo and coords:
        km = _haversine_km(start_geo, coords)
        lf.put_derived(conn, scope_id, lid, lf.crow_distance_key(trip.start_address), f"{int(round(km))} km",
                       "computed", None, [src or ("coords", f"{coords[0]},{coords[1]}"),
                                          ("start", trip.start_address)], today)
    conn.commit()
    file = lf.get_file(conn, scope_id, lid)
    has_text = page_store.get(conn, scope_id, lid) is not None
    view = FactView(file, snapshot, {}, drive_minutes, coords, start_geo, route_status, has_text, listing_row)
    free_notes = [f for f in file if f.mark == "note" and f.fact_key.startswith("note:")]
    out = []
    for req in reqs:
        if req.cond.kind == "text":
            said = requirement_llm.answer_from_notes(conn, scope_id, lid, req.name, req.cond,
                                                     [f.note_text or f.value for f in free_notes],
                                                     ask_ok=ask_ok or ask_notes)
            if said is not None and said.verdict != "not_stated":
                hit = next((f for f in free_notes if requirement_llm.quoted_in(said.quote, f.note_text or f.value)), None)
                if hit is not None:
                    view.note_answers[req.id] = (said.verdict, hit)
        res = decide(req.cond, view, trip, req.id)
        if res.status == UNKNOWN and res.reason in _PAGE_REASONS and has_text:
            # Only now ask the page (FR22): a fact or note decides without the LLM.
            view.page_answers[req.id] = requirement_llm.answer(
                conn, scope_id, lid, req.name, req.cond, ask_ok=ask_ok)
            res = decide(req.cond, view, trip, req.id)
        out.append((req, res))
    if scope_guard.deletions(scope_id) != deletions:
        return []
    requirement_store.save_results(conn, scope_id, trip.id, lid,
                                   {_req_key(req): (res.status, res.value) for req, res in out},
                                   datetime.now().isoformat(timespec="seconds"))
    return out


def check_trip(storage, scope_id: str, trip, *, lookups_ok: bool = True, ask_ok: bool = True) -> list:
    """Every house of the trip against every requirement (FR12, FR13).

    Returns ``[(listing_row, [(Requirement, Result)], changed)]``; ``changed`` is
    True when a result differs from the stored one or is new.
    """
    conn = storage._connect()
    try:
        trip = trip_store._get(conn, scope_id, trip.id) or trip
        out = []
        for lid in trip_store.listings_of(conn, scope_id, trip.id):
            row = conn.execute("SELECT * FROM listings WHERE id = ? AND scope_id = ?", (lid, scope_id)).fetchone()
            if row is None:
                continue
            before = requirement_store.get_results(conn, scope_id, trip.id, lid)
            results = check_house(storage, conn, scope_id, trip, row, lookups_ok=lookups_ok, ask_ok=ask_ok)
            changed = any((before.get(_req_key(req)) or (None,))[0] != res.status for req, res in results)
            out.append((row, results, changed))
        return out
    finally:
        conn.close()


def recheck_after_trip_change(storage, scope_id: str, trip, *, lookups_ok: bool = True,
                              lang: Optional[str] = None) -> str:
    """FR20: re-check every house; '' when all is met, else one message on what is not met or unknown.

    ``lang`` is the reply's language (the chat's language when omitted).
    """
    failing = []
    for row, results, _changed in check_trip(storage, scope_id, trip, lookups_ok=lookups_ok):
        bad = [(req, res) for req, res in results if res.status != MET]
        if bad:
            failing.append((row, bad))
    if not failing:
        return ""
    import requirement_render  # lazy: the renderer imports this module
    conn = storage._connect()
    try:
        current = trip_store._get(conn, scope_id, trip.id) or trip
    finally:
        conn.close()
    return requirement_render.trip_change_alert(current.name, failing, lang or storage.get_language(scope_id))


def after_poll(storage, outcomes, *, today: Optional[date] = None) -> list:
    """FR15: after the nightly read, re-decide every polled house of a trip with requirements.

    Runs after page facts, kept text and ``trip_check_state`` are written. Uses only
    what is stored (``lookups_ok=False``, never a page fetch). The LLM is asked only
    when no answer exists for the current kept text, i.e. the text changed (FR22).
    A (house, trip) whose read failed this night is left alone, so a scrape error
    does not turn a result into *unknown*. A requirement with no stored result is
    saved silently, and so is a change since before the chat was restored (spec 016 FR21).
    Returns ``[(scope_id, message)]``, one per (house, trip) with a change.
    """
    import requirement_render  # lazy: the renderer imports this module

    today = today or date.today()
    houses: dict = {}
    for outcome in outcomes:
        row, _changed, result = outcome
        failed = bool(getattr(result, "error", None))
        entry = houses.setdefault((row["scope_id"], row["id"]), {"ok": False, "failed_trips": set(), "restored": {}})
        trip_id = getattr(outcome, "trip_id", None)
        entry["restored"][trip_id] = getattr(outcome, "before_restore", False)
        if failed:
            if trip_id is not None:
                entry["failed_trips"].add(trip_id)
        else:
            entry["ok"] = True
    messages = []
    numbers: dict = {}
    for (scope_id, lid), entry in houses.items():
        if not entry["ok"]:
            continue
        try:
            messages += _after_poll_house(storage, scope_id, lid, entry["failed_trips"], entry["restored"], today,
                                          numbers, requirement_render)
        except Exception:
            logger.exception("Requirement check after poll failed for listing %s", lid)
    return messages


def _decided_at(conn, trip_id: int, lid: int) -> dict:
    """When each stored result was decided. ``checked_at`` is in the server's own time zone."""
    rows = conn.execute("SELECT req_key, checked_at FROM trip_requirement_result WHERE trip_id = ? AND listing_id = ?",
                        (trip_id, lid)).fetchall()
    return {row[0]: datetime.fromisoformat(row[1]).astimezone().isoformat() for row in rows}


def _after_poll_house(storage, scope_id: str, lid: int, failed_trips: set, restored: dict, today: date,
                      numbers: dict, render) -> list:
    """``restored``: per checked trip (None: the house's own dates), whether its last read was before a restore."""
    out = []
    conn = storage._connect()
    try:
        row = conn.execute("SELECT * FROM listings WHERE id = ? AND scope_id = ?", (lid, scope_id)).fetchone()
        if row is None:
            return out
        for trip in trip_store.trips_of(conn, scope_id, lid):
            if trip.id in failed_trips or (trip.end_date is not None and trip.end_date < today):
                continue
            if not requirement_store.effective(conn, scope_id, trip):
                continue
            before = requirement_store.get_results(conn, scope_id, trip.id, lid)
            decided_at = _decided_at(conn, trip.id, lid)
            results = check_house(storage, conn, scope_id, trip, row, lookups_ok=False, ask_ok=True)
            if restored.get(trip.id, any(restored.values())):
                continue
            changes = []
            for req, res in results:
                old = before.get(_req_key(req))
                if (old is not None and old[0] != res.status
                        and not storage.read_before_restore(scope_id, decided_at[_req_key(req)])):
                    changes.append((req, old[0], old[1], res))
            if not changes:
                continue
            if scope_id not in numbers:
                numbers[scope_id] = {r["id"]: n for n, r in enumerate(storage.list_listings(scope_id), start=1)}
            house = dict(row, idx=numbers[scope_id].get(lid))
            text = render.change_alert(trip.name, house, changes, storage.get_language(scope_id))
            if text:
                out.append((scope_id, text))
    finally:
        conn.close()
    return out
