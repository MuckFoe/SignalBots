"""Spec 012 FR21-FR23: a message that asks for several things becomes a plan.

The classifier gives a list of intents. `build` fixes their references (a
misspelt house gets its nearest tracked house, a trip that does not exist gets
a create step in front of the step that needs it). A plan that interpreted
something, or that writes in more than one step, is shown to the member first
and runs only after "yes"; any other reply is handed back to the model as a
correction. Plain exact requests run at once, as before.
"""
from __future__ import annotations

import difflib
import re
import json
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
from typing import Callable, Optional

import free_text
from utils import hostname, parse_date
import listing_questions
import listing_render
import listing_resolver
import stay_text
import trip_free_text
import trip_parse as tp
import trip_handlers
import trip_match
import trip_store as ts
from free_text import Intent

WRITES = frozenset({"add_listing", "remove_listing", "add_note", "change_note", "remove_note", "trip_new", "trip_change", "trip_delete",
                    "trip_assign", "trip_unassign", "trip_move", "trip_require", "trip_unrequire"})
STALE = timedelta(hours=1)

_T = {
    "en": {
        "ask": "I understood this:\n{lines}\nShall I do it? Reply yes or no, or tell me what to change.",
        "cancelled": "OK, nothing changed.",
        "approx": " (you wrote \"{ref}\")",
        "new_trip": " (new)",
        "command": "run \"{cmd}\"",
        "history": "show the price history of house \"{ref}\"",
        "question": "answer your question about house \"{ref}\"",
        "show_file": "show what is known about house \"{ref}\"",
        "add_note": "note on house \"{ref}\": {note}",
        "change_note": "change a note on house \"{ref}\": {note}",
        "remove_note": "remove the note \"{note}\" from house \"{ref}\"",
        "remove_listing": "stop watching house \"{ref}\" and remove it",
        "trip_new": "create trip \"{trip}\"{new}",
        "trip_change": "change trip \"{trip}\"",
        "trip_delete": "delete trip \"{trip}\"",
        "trip_assign": "put house \"{ref}\" into trip {trips}",
        "trip_unassign": "take house \"{ref}\" out of trip \"{trip}\"",
        "trip_move": "move house \"{ref}\" from trip \"{trip}\" to \"{dst}\"",
        "trip_show": "show the trips",
        "trip_answer": "note the trip for the new house",
        "trip_settings": "show the settings of trip \"{trip}\"",
        "trip_require": "trip \"{trip}\" needs: {req}",
        "trip_unrequire": "remove the requirement \"{req}\" from trip \"{trip}\"",
        "trip_check": "check the houses of trip \"{trip}\" against its requirements",
        "trip_why": "say why house \"{ref}\" meets \"{req}\" for trip \"{trip}\" or not",
        "add_listing": "track the house at {host}{in_trips}",
        "in_trips": " for trip {trips}",
    },
    "de": {
        "ask": "Ich habe das verstanden:\n{lines}\nSoll ich das tun? Antworte mit ja oder nein, oder sag mir, was ich ändern soll.",
        "cancelled": "OK, nichts geändert.",
        "approx": " (du hast \"{ref}\" geschrieben)",
        "new_trip": " (neu)",
        "command": "\"{cmd}\" ausführen",
        "history": "den Preisverlauf von Haus \"{ref}\" zeigen",
        "question": "deine Frage zu Haus \"{ref}\" beantworten",
        "show_file": "zeigen, was zu Haus \"{ref}\" bekannt ist",
        "add_note": "Notiz zu Haus \"{ref}\": {note}",
        "change_note": "Notiz zu Haus \"{ref}\" ändern: {note}",
        "remove_note": "die Notiz \"{note}\" von Haus \"{ref}\" entfernen",
        "remove_listing": "Haus \"{ref}\" nicht mehr beobachten und entfernen",
        "trip_new": "Reise \"{trip}\" anlegen{new}",
        "trip_change": "Reise \"{trip}\" ändern",
        "trip_delete": "Reise \"{trip}\" löschen",
        "trip_assign": "Haus \"{ref}\" in die Reise {trips} legen",
        "trip_unassign": "Haus \"{ref}\" aus Reise \"{trip}\" nehmen",
        "trip_move": "Haus \"{ref}\" von Reise \"{trip}\" nach \"{dst}\" verschieben",
        "trip_show": "die Reisen zeigen",
        "trip_answer": "die Reise für das neue Haus merken",
        "trip_settings": "die Einstellungen der Reise \"{trip}\" zeigen",
        "trip_require": "Reise \"{trip}\" braucht: {req}",
        "trip_unrequire": "die Anforderung \"{req}\" aus Reise \"{trip}\" entfernen",
        "trip_check": "die Häuser der Reise \"{trip}\" gegen ihre Anforderungen prüfen",
        "trip_why": "erklären, warum Haus \"{ref}\" \"{req}\" für Reise \"{trip}\" erfüllt oder nicht",
        "add_listing": "das Haus auf {host} beobachten{in_trips}",
        "in_trips": " für die Reise {trips}",
    },
}


def _t(lang: str) -> dict:
    return _T.get(lang) or _T["en"]


# --- storage ---------------------------------------------------------------

def _ensure(conn) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS pending_plan (scope_id TEXT NOT NULL, sender TEXT NOT NULL, "
                 "payload TEXT NOT NULL, asked_at TEXT NOT NULL, PRIMARY KEY (scope_id, sender))")


def _save(storage, scope_id, sender, text, steps) -> None:
    payload = json.dumps({"text": text, "steps": [asdict(s) for s in steps]}, ensure_ascii=False)
    with storage._connect() as conn:
        _ensure(conn)
        conn.execute("INSERT OR REPLACE INTO pending_plan VALUES (?, ?, ?, ?)",
                     (scope_id, sender, payload, datetime.now().isoformat(timespec="seconds")))
        conn.commit()


def _load(storage, scope_id, sender):
    with storage._connect() as conn:
        _ensure(conn)
        row = conn.execute("SELECT payload, asked_at FROM pending_plan WHERE scope_id = ? AND sender = ?",
                           (scope_id, sender)).fetchone()
    if row is None:
        return None
    if datetime.now() - datetime.fromisoformat(row[1]) > STALE:
        _clear(storage, scope_id, sender)
        return None
    data = json.loads(row[0])
    steps = [Intent(**{**d, "trips": tuple(d.get("trips") or ()),
                                 "skip_months": tuple(d.get("skip_months") or ())}) for d in data["steps"]]
    return data["text"], steps


def _clear(storage, scope_id, sender) -> None:
    with storage._connect() as conn:
        _ensure(conn)
        conn.execute("DELETE FROM pending_plan WHERE scope_id = ? AND sender = ?", (scope_id, sender))
        conn.commit()


# --- building --------------------------------------------------------------

def build(storage, scope_id: str, intents: list[Intent], text: str = "") -> tuple[list[Intent], bool]:
    """Steps with fixed references, and whether anything was interpreted.

    `text` is the message: an add whose trips the model left out takes the chat's trips it names.
    """
    interpreted = False
    with storage._connect() as conn:
        ts.ensure_schema(conn)
        known = {ts.name_key(s.trip.name): s.trip.name for s in ts.list_trips(conn, scope_id)}
    steps: list[Intent] = []

    def trip(name: Optional[str], create: bool) -> Optional[str]:
        nonlocal interpreted
        if not name:
            return name
        key = ts.name_key(name)
        if key in known:
            return known[key]
        picked = trip_match.pick(name, list(known.values()))  # spec 014 FR23, before the near-miss rule
        if picked is not None:
            interpreted = True
            return picked
        close = difflib.get_close_matches(key, list(known), n=2, cutoff=0.8)
        if len(close) == 1:
            interpreted = True
            return known[close[0]]
        if create:
            steps.append(Intent("trip_new", trip=name))
            known[key] = name
            interpreted = True
        return name

    def house(ref: Optional[str]) -> Optional[str]:
        nonlocal interpreted
        if not ref or not list(storage.list_listings(scope_id)):
            return ref
        if not isinstance(listing_resolver.resolve_listing(storage, scope_id, ref), listing_resolver.Ambiguous):
            return ref
        near = listing_resolver.fuzzy_listing(storage, scope_id, ref)
        if near is None:
            return ref
        interpreted = True
        return near["label"]

    for it in intents:
        if it.kind == "remove_listing":
            row = listing_resolver.resolve_listing(storage, scope_id, it.listing_ref)
            ref = row["label"] if row is not None and not isinstance(row, listing_resolver.Ambiguous) else house(it.listing_ref)
            steps.append(replace(it, listing_ref=ref))
        elif it.kind in ("command", "question", "add_note", "change_note", "remove_note", "show_file"):
            steps.append(replace(it, listing_ref=house(it.listing_ref)))
        elif it.kind == "trip_new":
            if it.trip:
                known.setdefault(ts.name_key(it.trip), it.trip)
            steps.append(it)
        elif it.kind == "add_listing":
            names = it.trips or _trips_named(text, known.values())
            steps.append(replace(it, trips=tuple(trip(n, True) for n in names)))
        elif it.kind == "trip_assign":
            ref = house(it.listing_ref)
            names = list(it.trips) or ([it.trip] if it.trip else [])
            steps.append(replace(it, listing_ref=ref, trips=tuple(trip(n, True) for n in names), trip=None))
        elif it.kind == "trip_move":
            ref = house(it.listing_ref)
            target = tuple(trip(n, True) for n in it.trips[:1])
            steps.append(replace(it, listing_ref=ref, trips=target, trip=trip(it.trip, False)))
        elif it.kind in ("trip_unassign", "trip_change", "trip_delete", "trip_show",
                         "trip_settings", "trip_require", "trip_unrequire", "trip_check"):
            steps.append(replace(it, listing_ref=house(it.listing_ref), trip=trip(it.trip, False)))
        else:
            steps.append(it)
    return steps, interpreted


def _auto(step: Intent, original: list[Intent]) -> bool:
    """True for a create step the builder added (not one the member asked for)."""
    return not any(o is step or o == step for o in original)


def needs_confirmation(steps: list[Intent], interpreted: bool) -> bool:
    if interpreted or any(s.kind == "remove_listing" for s in steps):  # removing is never done unasked
        return True
    return sum(1 for s in steps if s.kind in WRITES) > 1


def describe(steps: list[Intent], lang: str, original: Optional[list[Intent]] = None) -> str:
    tx = _t(lang)
    lines = []
    for n, s in enumerate(steps, start=1):
        data = dict(ref=s.listing_ref or "?", note=s.note or "", trip=s.trip or "", dst=(s.trips or ("",))[0],
                    trips=", ".join(f"\"{t}\"" for t in s.trips), cmd=s.command or "",
                    new=tx["new_trip"] if original is not None and _auto(s, original) else "",
                    host=hostname(s.url) if s.url else "?",
                    req=f"{s.requirement}: {s.condition}" if s.requirement and s.condition else (s.requirement or "?"))
        data["in_trips"] = tx["in_trips"].format(**data) if s.trips else ""
        key = ("history" if s.command == "history" else "command") if s.kind == "command" else s.kind
        if s.kind == "trip_check" and s.listing_ref and s.requirement:
            key = "trip_why"
        lines.append(f"{n}. {tx[key].format(**data)}")
    return tx["ask"].format(lines="\n".join(lines))


# --- running ---------------------------------------------------------------

def _flat(reply) -> list[str]:
    return [r for r in (reply if isinstance(reply, list) else [reply]) if r]


def execute(storage, scope_id: str, sender: str, steps: list[Intent], text: str, lang: str,
            run_command: Callable[[str], object]) -> list[str]:
    replies: list[str] = []
    for s in steps:
        if s.kind == "command":
            if s.command == "history":
                row = listing_resolver.resolve_listing(storage, scope_id, s.listing_ref)
                if row is None or isinstance(row, listing_resolver.Ambiguous):
                    replies.append(listing_render.which_listing_text(lang))
                    break
                cmd = f"{'verlauf' if lang == 'de' else 'history'} {row['label']}"
            else:
                cmd = {"overview": ("overview", "übersicht"), "stats": ("stats", "statistik"),
                       "check": ("check", "prüfen"), "websites": ("websites", "webseiten"),
                       "help": ("help", "hilfe")}[s.command][lang == "de"]
            replies += _flat(run_command(cmd))
        elif s.kind == "remove_listing":
            row = listing_resolver.resolve_listing(storage, scope_id, s.listing_ref)
            if row is None or isinstance(row, listing_resolver.Ambiguous):
                replies.append(listing_render.which_listing_text(lang))
                break
            replies += _flat(run_command(f"{'entfernen' if lang == 'de' else 'remove'} {row['label']}"))
        elif s.kind == "add_listing":
            # the same path as a typed "add für <trips> <link>" (spec 013 FR9/FR10)
            trips = f"für {', '.join(s.trips)} " if s.trips else ""
            stay = _stay(s, text) or _trip_stay(storage, scope_id, s.trips)
            replies += _flat(run_command(f"add {trips}{s.url}{stay}"))
        elif s.kind in free_text.TRIP_KINDS and s.kind not in ("trip_answer", "trip_show"):
            parsed = trip_free_text.to_trip_intent(storage, scope_id, s)
            if parsed is None:
                continue
            replies += _flat(trip_handlers.handle_trip_intent(storage, scope_id, sender, parsed, lang))
            if isinstance(parsed, tp.Clarify):
                break  # later steps may depend on this one: stop rather than guess
        elif s.kind in free_text.TRIP_KINDS:
            replies += _flat(trip_free_text.route(storage, scope_id, sender, s, lang))
        else:
            replies += _flat(listing_questions.handle_free_text(
                storage, scope_id, sender, text, lang, date.today(), s))
    return replies


def _trips_named(text: str, names) -> tuple[str, ...]:
    """The chat's trips a message names word for word ("here's one for the ski trip <link>")."""
    low = re.sub(r"https?://\S+", " ", (text or "").lower())
    return tuple(n for n in names if n and re.search(r"(?<!\w)" + re.escape(n.lower()) + r"(?!\w)", low))


def _trip_stay(storage, scope_id: str, names) -> str:
    """" <check-in> <check-out> <guests>" of the first named trip with dates, else ""."""
    with storage._connect() as conn:
        for name in names:
            t = ts.resolve_trip(conn, scope_id, name)
            if isinstance(t, ts.Trip) and t.start_date and t.end_date:
                return f" {t.start_date.isoformat()} {t.end_date.isoformat()}" + (f" {t.guests}" if t.guests else "")
    return ""


def _stay(step, text: str = "", today: date | None = None) -> str:
    """" <check-in> <check-out> [guests]" when the message named a stay that makes sense, else "".

    What the model read comes first; what it left out is read from the message text (stay_text).
    """
    start, end = parse_date(step.start or ""), parse_date(step.end or "")
    guests_n = step.guests
    if start is None or end is None or end <= start or not guests_n:
        t_start, t_end, t_guests = stay_text.stay_from_text(text, today or date.today())
        if start is None or end is None or end <= start:
            start, end = t_start, t_end
        guests_n = guests_n or t_guests
    if start is None or end is None or end <= start:
        return ""
    guests = f" {guests_n}" if guests_n and 1 <= guests_n <= 30 else ""
    return f" {start.isoformat()} {end.isoformat()}{guests}"


def _ask(storage, scope_id, sender, text, steps, lang, original) -> str:
    _save(storage, scope_id, sender, text, steps)
    return describe(steps, lang, original)


def handle(storage, scope_id: str, sender: str, text: str, lang: str, intents: list[Intent],
           run_command: Callable[[str], object]):
    """Reply for the intents of a new message; None when it is chatter."""
    intents = [i for i in intents if i.kind != "chatter"]
    if not intents:
        return None
    steps, interpreted = build(storage, scope_id, intents, text)
    if needs_confirmation(steps, interpreted):
        return _ask(storage, scope_id, sender, text, steps, lang, intents)
    replies = execute(storage, scope_id, sender, steps, text, lang, run_command)
    if not replies:
        return None
    return replies if len(replies) > 1 else replies[0]


def handle_pending(storage, scope_id: str, sender: str, text: str, lang: str,
                   run_command: Callable[[str], object]):
    """Answer to a plan the bot proposed: yes runs it, no drops it, anything else corrects it (None: unrelated)."""
    loaded = _load(storage, scope_id, sender)
    if loaded is None:
        return None
    original_text, steps = loaded
    answer = trip_handlers._yes_no(text)
    if answer is True:
        _clear(storage, scope_id, sender)
        replies = execute(storage, scope_id, sender, steps, original_text, lang, run_command)
        return (replies if len(replies) > 1 else replies[0]) if replies else None
    if answer is False:
        _clear(storage, scope_id, sender)
        return _t(lang)["cancelled"]
    context = replace(trip_free_text.build_context(storage, scope_id), previous_plan=describe(steps, lang))
    revised = [i for i in free_text._ask_model(text, lang, context) if i.kind != "chatter"]
    if not revised:
        return None  # not about the plan: the message goes its normal way, the plan stays
    new_steps, _ = build(storage, scope_id, revised, text)
    if not any(s.kind in WRITES for s in new_steps):
        # A question or the overview is no correction of a pending change: answer it, the plan waits.
        replies = execute(storage, scope_id, sender, new_steps, text, lang, run_command)
        return (replies if len(replies) > 1 else replies[0]) if replies else None
    return _ask(storage, scope_id, sender, text, new_steps, lang, revised)
