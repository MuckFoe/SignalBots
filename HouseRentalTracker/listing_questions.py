"""Answer flow for questions about a tracked listing (spec 012).

``answer_question`` plans with the LLM, then answers from the listing file,
the calculator or a lookup service. Numbers, marks and dates come only from
stored facts; one message is returned, nothing is sent while working.
"""

from __future__ import annotations

import logging
import re
from datetime import date

import answer_planner
import free_text
import listing_calc
import listing_facts as lf
import listing_render as render
import listing_resolver
import lookups
import start_points as sp_mod
from answer_planner import Compute, FromFile, Lookup, Unknown
from lookups import LookupUnavailable

logger = logging.getLogger(__name__)

SRC_OSRM = "OpenStreetMap (OSRM)"
SRC_OVERPASS = "OpenStreetMap (Overpass)"
SRC_WIKI = "Wikipedia"
SRC_NOMINATIM = "OpenStreetMap (Nominatim)"


def _names(storage, scope_id) -> dict:
    try:
        return {m["sender"]: m["name"] for m in storage.migration_members(scope_id)}
    except Exception:  # noqa: BLE001 - names are decoration only
        return {}


def _fmt_number(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".")


def _from_file(plan, file, lang, names) -> str:
    by_id = {f.id: f for f in file}
    keys = []
    for i in plan.fact_ids:
        k = by_id[i].fact_key
        if k not in keys:
            keys.append(k)
    used = []
    for k in keys:
        same = [f for f in file if f.fact_key == k]
        same.sort(key=lambda f: f.mark != "note")  # the note first (FR4)
        used.extend(same)
    if len(keys) == 1:
        value = used[0].value
    else:
        shown = [(render.fact_label(k, lang), next(f.value for f in used if f.fact_key == k)) for k in keys]
        value = "; ".join(f"{label}: {v}" if label else v for label, v in shown)  # a free note says it all itself
    return render.render_answer(value, used, lang, names)


def _compute(conn, scope_id, listing_id, plan, file, lang, names, today) -> str:
    by_id = {f.id: f for f in file}
    try:
        result = listing_calc.compute(plan.operation, plan.inputs)
    except ValueError:
        return render.unknown_text(lang)
    value = _fmt_number(result)
    if plan.operation.startswith("price"):
        value += " \u20ac"
    basis = [(by_id[i].fact_key, by_id[i].value) for i in plan.input_fact_ids]
    with conn:
        fact = lf.put_derived(conn, scope_id, listing_id, lf.calc_key(plan.operation),
                              value, "computed", None, basis, today)
    return render.render_answer(value, [fact], lang, names)


def _location_source(file):
    """(key, value) of the fact that names where the listing is, or None."""
    for key in ("address", "location"):
        found = [f for f in file if f.fact_key == key]
        found.sort(key=lambda f: f.mark != "note")
        if found:
            return key, found[0].value
    return None


def _listing_coords(conn, scope_id, listing, file, today):
    """Cached coordinates of the listing; returns (coords, pending_store).

    ``pending_store`` is a callable that writes the cache once the whole
    lookup succeeded, or None when nothing needs storing.
    """
    cached = lf.get_derived(conn, scope_id, listing["id"], lf.coords_key())
    if cached:
        lat, lon = cached.value.split(",")
        return (float(lat), float(lon)), None, (cached.basis[:1] or [("coords", cached.value)])[0]
    src = _location_source(file)
    if src is None:
        name = _row(listing, "location_name")
        if name:
            src = ("location", name)
    if src is not None:
        coords = lookups.geocode(src[1])
        if coords is None:
            return None, None, None
        value = f"{coords[0]},{coords[1]}"

        def store():
            lf.put_derived(conn, scope_id, listing["id"], lf.coords_key(), value,
                           "looked_up", SRC_NOMINATIM, [src], today)
        return tuple(coords), store, src
    lat, lon = _row(listing, "lat"), _row(listing, "lon")
    if lat is not None and lon is not None:
        return (float(lat), float(lon)), None, ("coords", f"{lat},{lon}")
    return None, None, None


def _row(listing, key):
    try:
        return listing[key]
    except (KeyError, IndexError):
        return None


def _lookup(conn, storage, scope_id, listing, plan, file, lang, names, today) -> str:
    lid = listing["id"]
    if plan.kind in ("drive_time", "distance"):
        return _lookup_route(conn, storage, scope_id, listing, plan, file, lang, names, today)
    if plan.kind == "nearest_poi":
        key = lf.nearest_poi_key(plan.category)
        hit = lf.get_derived(conn, scope_id, lid, key)
        if hit:
            return render.render_answer(hit.value, [hit], lang, names)
        coords, store_coords, src = _listing_coords(conn, scope_id, listing, file, today)
        if coords is None:
            return render.unknown_text(lang)
        poi = lookups.nearest_poi(coords, plan.category)
        if poi is None:
            return render.unknown_text(lang)
        value = f"{poi.name}, {poi.metres} m"
        basis = [src, ("category", plan.category)]
        with conn:
            if store_coords:
                store_coords()
            fact = lf.put_derived(conn, scope_id, lid, key, value, "looked_up", SRC_OVERPASS, basis, today)
        return render.render_answer(value, [fact], lang, names)
    # place_info
    key = lf.place_info_key()
    hit = lf.get_derived(conn, scope_id, lid, key)
    if hit:
        return render.render_answer(hit.value, [hit], lang, names)
    src = _location_source(file)
    place = src[1] if src else _row(listing, "location_name")
    if not place:
        return render.unknown_text(lang)
    text = lookups.place_summary(place, lang)
    if not text:
        return render.unknown_text(lang)
    with conn:
        fact = lf.put_derived(conn, scope_id, lid, key, text, "looked_up", SRC_WIKI,
                              [src or ("location", place)], today)
    return render.render_answer(text, [fact], lang, names)


def _lookup_route(conn, storage, scope_id, listing, plan, file, lang, names, today) -> str:
    lid = listing["id"]
    keyfn = lf.drive_time_key if plan.kind == "drive_time" else lf.distance_key
    # Names first (no network), so cached answers cost no HTTP call (FR13).
    starts = sp_mod.start_points(storage, scope_id, lid, explicit=plan.start,
                                 geocode_fn=lambda q: (0.0, 0.0))
    if isinstance(starts, sp_mod.AskForStart):
        return render.ask_start_point_text(lang)
    parts, pending = [], []
    coords = store_coords = src = None
    for sp in starts:
        key = keyfn(sp.name)
        hit = lf.get_derived(conn, scope_id, lid, key)
        if hit:
            parts.append(render.render_answer(f"{sp.label}: {hit.value}", [hit], lang, names))
            continue
        if coords is None:
            coords, store_coords, src = _listing_coords(conn, scope_id, listing, file, today)
            if coords is None:
                return render.unknown_text(lang)
        start_coords = lookups.geocode(sp.name)
        if start_coords is None:
            return render.ask_start_point_text(lang)
        route = lookups.drive(tuple(start_coords), coords)
        if route is None:
            return render.unknown_text(lang)
        seconds, metres = route
        if plan.kind == "drive_time":
            value = f"{int(round(seconds / 60))} min ({_fmt_number(metres / 1000)} km)"
        else:
            value = f"{_fmt_number(metres / 1000)} km"
        basis = [src, ("start", sp.name)]
        pending.append((sp, key, value, basis))
    facts = {}
    with conn:
        if store_coords:
            store_coords()
        for sp, key, value, basis in pending:
            facts[key] = (sp, lf.put_derived(conn, scope_id, lid, key, value, "looked_up",
                                             SRC_OSRM, basis, today))
    # Keep the order of the start points.
    out = []
    pi = 0
    for sp in starts:
        key = keyfn(sp.name)
        if key in facts:
            f = facts[key][1]
            out.append(render.render_answer(f"{sp.label}: {f.value}", [f], lang, names))
        else:
            out.append(parts[pi])
            pi += 1
    return "\n\n".join(out)


def answer_question(storage, scope_id, listing, question, lang, today: date) -> str:
    lid = listing["id"]
    names = _names(storage, scope_id)
    conn = storage._connect()
    try:
        file = lf.get_file(conn, scope_id, lid)
        plan = answer_planner.plan_answer(question, file)
        try:
            if isinstance(plan, FromFile):
                return _from_file(plan, file, lang, names)
            if isinstance(plan, Compute):
                return _compute(conn, scope_id, lid, plan, file, lang, names, today)
            if isinstance(plan, Lookup):
                return _lookup(conn, storage, scope_id, listing, plan, file, lang, names, today)
        except LookupUnavailable:
            return render.cannot_lookup_text(lang)
        # Nothing picked: a group note that shares a telling word with the question still answers it
        # ("dürfen wir den Hund mitnehmen?" and the note "Hunde sind ok").
        hit = _find_note(file, question) if _stems(question) else None
        if hit is not None:
            return render.render_answer(hit.note_text or hit.value, [hit], lang, names)
        return render.unknown_text(lang)
    finally:
        conn.close()


# --- spec 012 task 13: free text in a chat (notes, show file, questions) ---------

def _slug(text: str, words: int = 3) -> str:
    ascii_text = text.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    parts = re.findall(r"[a-z0-9]+", ascii_text)[:words]
    return "_".join(parts) or "note"


def _vocabulary_key(note: str) -> str | None:
    m = re.match(r"^\s*([a-z_]+(?::[\w-]+)?)\s*[:=]\s*\S", note, re.I)
    if m and lf.is_vocabulary_key(m.group(1).lower()):
        return m.group(1).lower()
    return None


_GUEST_WORD = r"(?:g(?:ä|ae)ste?n?|personen|person|leute|menschen|guests?|people|persons?)"
_CAPACITY_RX = (
    re.compile(rf"(?<![\d.,])(\d{{1,3}})\s*{_GUEST_WORD}(?!\w)", re.I),            # "max. 8 Gäste", "für 8 Personen"
    re.compile(r"\b(?:sleeps|schläft|schlaeft)\s+(\d{1,3})(?![\d.,])", re.I),         # "sleeps 8"
)


def _capacity_answer(note: str) -> tuple[str, str] | None:
    """("max_guests", "8") for a note that says how many people the house takes (spec 007 FR4).

    Exactly one number in the note, next to a guest word ("max. 8 Gäste", "Platz für
    8 Personen", "sleeps 8", "up to 8 guests"); anything else stays a free note.
    """
    if len(re.findall(r"\d+(?:[.,]\d+)?", note or "")) != 1:
        return None
    for rx in _CAPACITY_RX:
        m = rx.search(note)
        if m and 0 < int(m.group(1)) <= 100:
            return "max_guests", m.group(1)
    return None


_ROOMS_RX = (
    ("bedrooms", re.compile(r"(?<![\d.,])(\d{1,2})\s*(?:schlafzimmer|schlafräume|bedrooms?)(?!\w)", re.I)),
    ("bathrooms", re.compile(r"(?<![\d.,])(\d{1,2})\s*(?:badezimmer|bäder|baeder|bäder|bathrooms?)(?!\w)", re.I)),
    ("beds", re.compile(r"(?<![\d.,])(\d{1,2})\s*(?:betten|beds?)(?!\w)", re.I)),
)


def _rooms_answer(note: str) -> tuple[str, str] | None:
    """("bedrooms", "3") for "laut Vermieterin nur 3 Schlafzimmer, nicht 4": the count it says, first.

    A correction names the right number first and the wrong one after "nicht"/"not"; a note
    with counts of different things ("3 Schlafzimmer, 2 Bäder") stays a free note.
    """
    note = note or ""
    rest = re.sub(r"\b(?:nicht|not|statt|anstatt|instead of)\s+\d+", " ", note, flags=re.I)
    if len(re.findall(r"\d+(?:[.,]\d+)?", rest)) != 1:
        return None  # "3 Schlafzimmer für 8 Personen" says two things: a free note
    found = [(key, m) for key, rx in _ROOMS_RX for m in [rx.search(rest)] if m]
    if len(found) != 1:
        return None
    key, m = found[0]
    return key, m.group(1)


_HOUSE_PREFIX = re.compile(r"^\s*(?:haus|house|#)\s*\d+\s*(?::|hat|has|,)?\s*", re.I)
_COUNT_PART = re.compile(r"^(?:\D*\s)?(\d{1,3})\s+((?:[a-zäöüß-]+\s+)?[a-zäöüß-]+)\s*[.!]*$", re.I)
_OF_THEM = re.compile(r"\b(?:davon|of which|of them|nicht|not|statt|anstatt|instead)\b", re.I)


def _count_parts(note: str) -> list[str]:
    """["5 Schlafzimmer", "2 Bäder", "3 Toiletten"] for a note that only lists counts, else the note itself.

    Every part must be one number and its thing, and one of them a room or guest count; "davon 2 mit
    Balkon" or "nicht 4" belongs to the part before it, so such a note stays whole.
    """
    if _OF_THEM.search(note or ""):
        return [note]
    parts = [p.strip() for p in re.split(r"\s*[,;&+\n]\s*|\s+(?:und|and)\s+", _HOUSE_PREFIX.sub("", note or "")) if p.strip()]
    found = [_COUNT_PART.match(p) for p in parts]
    if len(parts) < 2 or not all(found) or not any(_rooms_answer(p) or _capacity_answer(p) for p in parts):
        return [note]
    return [f"{m.group(1)} {m.group(2)}" for m in found]


def _free_key(note: str) -> str:
    """``note:toiletten`` for a bare count, so a new count replaces the old one; else the first words."""
    m = re.fullmatch(r"\s*\d{1,3}\s+([a-zäöüß-]+(?:\s+[a-zäöüß-]+)?)\s*[.!]*", note or "", re.I)
    return f"note:{_slug(m.group(1) if m else note)}"


def _as_requirement(item):
    """A ``Requirement`` as is; a bare requirement name is read with ``parse_condition``."""
    if hasattr(item, "cond"):
        return item
    import requirement_store
    from requirement_parse import parse_condition
    cond = parse_condition(str(item), None, "en")
    return requirement_store.Requirement(0, 0, str(item), cond) if hasattr(cond, "kind") else None


_WORD_RX = re.compile(r"[\w-]+")
# Words that may stand between the subject and a negating predicate ("Haustiere sind verboten").
_COPULA = {"ist", "sind", "is", "are", "was", "war", "waren", "were"}
# A negating predicate right after the subject: "verboten", "nicht erlaubt", "not allowed", "Pool: nein".
_NEG_PREDICATE = {"verboten", "forbidden", "untersagt", "prohibited", "banned"}
_NOT = {"nicht", "not"}
_NOT_FOLLOWERS = {"erlaubt", "allowed", "gestattet", "permitted", "vorhanden", "available", "da", "there"}
_NO_ANSWER = {"nein", "no"}


def _spans(tokens: list, phrase: str) -> list:
    """Token spans ``(start, end)`` (end exclusive) where ``phrase`` occurs as whole words."""
    words = _WORD_RX.findall(phrase.lower())
    n = len(words)
    if not n:
        return []
    return [(i, i + n) for i in range(len(tokens) - n + 1) if tokens[i:i + n] == words]


def _after_negates(tokens: list, end: int) -> set:
    """Indices of the negation words of a negating predicate right after the subject."""
    i = end
    if i < len(tokens) and tokens[i] in _COPULA:
        i += 1
    if i >= len(tokens):
        return set()
    word = tokens[i]
    if word in _NEG_PREDICATE:
        return {i}
    if word in _NOT and (i + 1 >= len(tokens) or tokens[i + 1] in _NOT_FOLLOWERS):
        return {i}
    if word in _NO_ANSWER and i + 1 >= len(tokens):
        return {i}
    return set()


def _polarity(tokens: list, spans: list, neg_words: set) -> str | None:
    """'no' when a negation belongs to the subject, 'yes' when none does and every
    other negation clearly belongs to another word ("kein Problem"), else None."""
    negs = [i for i, w in enumerate(tokens) if w in neg_words or w in _NEG_PREDICATE]
    attached = set()
    for start, end in spans:
        attached |= {i for i in negs if start - 3 < i < start}  # at most one word between
        attached |= _after_negates(tokens, end)
    if attached:
        return "no"
    inside = {i for start, end in spans for i in range(start, end)}
    for i in negs:
        nxt = i + 1
        if nxt >= len(tokens) or nxt in inside or tokens[i] in _NEG_PREDICATE:
            return None  # a negation that belongs to nothing clear
    return "yes"


def _requirement_answer(note: str, requirements) -> tuple[str, str] | None:
    """FR10 (spec 014): ``(fact key, 'yes'|'no')`` when the note answers exactly one requirement subject.

    Only yes/no and free-text requirements are matched: the note must name the
    requirement (its name, or for a known subject one of its words, e.g.
    "Sauna", "Haustiere"). It is 'no' only when a negation belongs to the
    subject: right before it, with at most one word between ("keine Sauna",
    "kein eigener Pool"), or a negating predicate right after it ("Haustiere
    verboten", "pets not allowed"). A negation that belongs to another word
    ("kein Problem, hat Sauna") leaves it 'yes'. A note that names several
    subjects or none, or whose negation is unclear, gives None (stored as before).
    """
    from requirement_parse import _KNOWN, _NEG_WORDS, _YES_WORDS

    tokens = _WORD_RX.findall((note or "").lower())
    found = {}
    for item in requirements or ():
        req = _as_requirement(item)
        if req is None or req.cond.kind not in ("yes_no", "text"):
            continue
        if req.cond.kind == "text" and re.search(r"\d", req.cond.text or ""):
            continue  # a count ("at least 2 toilets") is compared by the LLM, not by the word alone
        core = " ".join(w for w in _WORD_RX.findall(req.name.lower())
                        if w not in _NEG_WORDS | _YES_WORDS)
        if req.cond.kind == "yes_no":
            phrases = [w for w, s in _KNOWN.items() if s == req.cond.subject] + [core]
        else:
            phrases = [req.cond.text or req.name, core]
        spans = [sp for p in phrases for sp in _spans(tokens, p)]
        if spans:
            found.setdefault(_fact_key_of(req), set()).update(spans)
    if len(found) != 1:
        return None
    key, spans = found.popitem()
    polarity = _polarity(tokens, sorted(spans), _NEG_WORDS | {"keinem"})
    return (key, polarity) if polarity else None


def _note_key(note: str, requirement_names=()) -> str:
    """The fact key a note is stored under.

    A vocabulary key when the note is written as ``key: value``; else the fact key
    of the one requirement (of ``requirement_names``: names or ``Requirement``
    rows) the note answers (spec 014 FR10); else a free ``note:<slug>`` key.
    """
    key = _vocabulary_key(note)
    if key:
        return key
    answer = _capacity_answer(note) or _rooms_answer(note) or _requirement_answer(note, requirement_names)
    if answer:
        return answer[0]
    return _free_key(note)


def _no_such_note_text(subject: str, lang: str) -> str:
    if lang == "de":
        return f"Dazu gibt es keine Gruppennotiz: {subject}."
    return f"There is no group note about: {subject}."


def _existing_notes(file):
    return [f for f in file if f.mark == "note"]


# Words that say nothing about what a note is about.
_PLAIN = {"haus", "house", "hauses", "chalet", "wohnung", "unterkunft", "listing", "notiz", "note", "gibt", "gibts",
          "dort", "there", "have", "haben", "hat", "habt", "sind", "ist", "wir", "the", "der", "die", "das", "den",
          "dem", "ein", "eine", "einen", "kein", "keine", "keinen", "mit", "with", "ohne", "without", "und", "and",
          "darf", "dürfen", "duerfen", "can", "could", "kann", "können", "koennen", "does", "do", "is", "are",
          "mitnehmen", "bring", "take", "auch", "also", "noch", "still", "wie", "what", "was", "how", "welche",
          "vergesst", "forget", "lösch", "löscht", "entfern", "entfernt", "remove", "delete", "zum", "beim", "vom"}


def _stems(text: str) -> set[str]:
    """First 4 letters of the telling words: "Hunde" and "Hund" share "hund"."""
    words = re.findall(r"[a-zäöüß]+", (text or "").lower())
    return {w[:4] for w in words if len(w) >= 4 and w not in _PLAIN}


def _find_note(file, subject: str):
    needle = (subject or "").strip().lower()
    slug = _slug(subject, 8)
    notes = _existing_notes(file)
    for f in notes:
        if needle and (needle in (f.note_text or "").lower() or slug in f.fact_key):
            return f
    # "mit Fernseher" for the note "es gibt keinen Fernseher": the one note sharing a telling word
    wanted = _stems(subject)
    hits = [f for f in notes if wanted & _stems(f.note_text or f.value)]
    return hits[0] if len(hits) == 1 else None


def _trip_requirements(conn, scope_id, listing_id) -> list:
    """``[(Trip, [Requirement])]`` for the trips of the listing that have requirements."""
    import requirement_store
    import trip_store
    out = []
    for trip in trip_store.trips_of(conn, scope_id, listing_id):
        reqs = requirement_store.effective(conn, scope_id, trip)
        if reqs:
            out.append((trip, reqs))
    return out


def _fact_key_of(req) -> str | None:
    """The note key that decides a yes/no or free-text requirement, else None."""
    import requirement_check
    if req.cond.kind == "yes_no":
        return req.cond.subject
    if req.cond.kind == "text":
        return requirement_check.text_note_key(req.cond)
    if req.cond.kind == "number":
        return requirement_check._NUMBER_FACT_KEY.get(req.cond.subject)
    return None


def _recheck_lines(storage, conn, scope_id, listing_id, trips, keys, lang) -> str:
    """FR10 (spec 014): re-decide the house for its trips; the changed result lines, or ''."""
    import requirement_check
    import requirement_render
    import requirement_store
    row = conn.execute("SELECT * FROM listings WHERE id = ? AND scope_id = ?", (listing_id, scope_id)).fetchone()
    if row is None:
        return ""
    blocks = []
    for trip, _reqs in trips:
        before = requirement_store.get_results(conn, scope_id, trip.id, listing_id)
        results = requirement_check.check_house(storage, conn, scope_id, trip, row,
                                                lookups_ok=False, ask_ok=False, ask_notes=True)
        changed = []
        for req, res in results:
            old = before.get(requirement_check._req_key(req))
            if old is not None:
                if old[0] != res.status:
                    changed.append((req, res))
            elif _fact_key_of(req) in keys or (res.source == "note" and res.fact is not None and res.fact.fact_key in keys):
                changed.append((req, res))
        text = requirement_render.house_added_text(trip.name, changed, lang)
        if text:
            blocks.append(text)
    return "\n\n".join(blocks)


def _save_note(conn, scope_id, listing_id, note, sender, lang, today, replace: bool, storage=None) -> str:
    """Store the note, one fact per count when it lists several, then re-decide the house once (FR10)."""
    trips = _trip_requirements(conn, scope_id, listing_id) if storage is not None else []
    saved = [_store_note(conn, scope_id, listing_id, part, sender, lang, today, replace, trips)
             for part in _count_parts(note)]
    keys = {key for key, _reply in saved}
    # A free note may answer a free-text requirement in other words: the LLM reads it.
    free = any(k.startswith("note:") for k in keys)
    trips = [(t, reqs) for t, reqs in trips
             if any(_fact_key_of(r) in keys or (free and r.cond.kind == "text") for r in reqs)]
    reply = "\n".join(text for _key, text in saved)
    lines = _recheck_lines(storage, conn, scope_id, listing_id, trips, keys, lang) if trips else ""
    return f"{reply}\n\n{lines}" if lines else reply


def _store_note(conn, scope_id, listing_id, note, sender, lang, today, replace: bool, trips) -> tuple[str, str]:
    """``(fact key, reply)`` of one stored note."""
    file = lf.get_file(conn, scope_id, listing_id)
    value = note
    key = _vocabulary_key(note)
    if key is None:
        answer = _capacity_answer(note) or _rooms_answer(note) or _requirement_answer(note, [r for _t, reqs in trips for r in reqs])
        if answer:
            key, value = answer
        else:
            key = _free_key(note)
    old = next((f for f in _existing_notes(file) if f.fact_key == key), None)
    if replace and old is None:
        first = _slug(note, 1)
        old = next((f for f in _existing_notes(file) if first and first in f.fact_key.split(":", 1)[-1].split("_")), None)
        if old is not None:
            key = old.fact_key
    with conn:
        lf.upsert_note(conn, scope_id, listing_id, key, value, note, sender, today)
    if old is not None:
        return key, render.note_changed_text(key, old.note_text or old.value, note, lang)
    return key, render.note_saved_text(key, note, lang)


def handle_free_text(storage, scope_id, sender, text, lang, today: date | None = None, intent=None) -> str | None:
    """Reply to a chat message that no command took, or None when it is chatter.

    Classifies the message; a note, a request for the file or a question about a
    tracked listing gets an answer in the chat's language (FR17).
    """
    today = today or date.today()
    intent = intent or free_text.classify(text, lang)
    if intent.kind == "chatter" or intent.kind not in free_text.KINDS:
        return None
    if not list(storage.list_listings(scope_id)):
        return None
    listing = listing_resolver.resolve_listing(storage, scope_id, intent.listing_ref)
    if isinstance(listing, listing_resolver.Ambiguous):
        return render.which_listing_text(lang)
    lid = listing["id"]
    if intent.kind == "question":
        return answer_question(storage, scope_id, listing, text, lang, today)
    conn = storage._connect()
    try:
        if intent.kind in ("add_note", "change_note"):
            if not intent.note:
                return None
            return _save_note(conn, scope_id, lid, intent.note, sender, lang, today, intent.kind == "change_note",
                              storage=storage)
        if intent.kind == "remove_note":
            found = _find_note(lf.get_file(conn, scope_id, lid), intent.note or "")
            if found is None:
                return _no_such_note_text(intent.note or "", lang)
            with conn:
                lf.remove_note(conn, scope_id, lid, found.fact_key)
            return render.note_removed_text(found.fact_key, lang, found.note_text)
        if intent.kind == "show_file":
            return render.render_file(lf.get_file(conn, scope_id, lid), lang, _names(storage, scope_id))
        return None
    finally:
        conn.close()
