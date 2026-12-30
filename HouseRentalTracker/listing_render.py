"""Deterministic de/en renderers for listing answers and files (spec 012)."""

from __future__ import annotations

import re

from listing_facts import Fact

_T = {
    "en": {
        "page": "listing page", "note": "group note", "looked_up": "looked up", "computed": "computed",
        "by": "by", "src": "source", "from": "from", "page_says": "the page says",
        "someone": "a group member", "sources": "Sources", "empty": "Nothing is known about this listing yet.",
        "file": "What I know about this listing",
        "which": "Which listing do you mean? Please name it or give its number.",
        "unknown": "I don't know that, and I can't work it out from what I have. "
                   "If someone knows, add a group note, e.g. \"note house 3: bedrooms 3\".",
        "nolookup": "I can't look that up right now. Please try again later.",
        "start": "Where should I measure from? Please tell me a start point.",
        "saved": "Note saved: {v}",
        "saved_as": "Note saved ({k}): {v}",
        "changed": "Note changed: was \"{old}\", now \"{v}\"",
        "changed_as": "Note changed ({k}): was \"{old}\", now \"{v}\"",
        "removed": "Note removed: {k}",
    },
    "de": {
        "page": "Inserat", "note": "Gruppennotiz", "looked_up": "nachgeschlagen", "computed": "berechnet",
        "by": "von", "src": "Quelle", "from": "aus", "page_says": "die Seite sagt",
        "someone": "einem Gruppenmitglied", "sources": "Quellen", "empty": "Zu diesem Inserat ist noch nichts bekannt.",
        "file": "Das weiß ich zu diesem Inserat",
        "which": "Welches Inserat meinst du? Bitte nenne den Namen oder die Nummer.",
        "unknown": "Das weiß ich nicht und kann es aus meinen Angaben auch nicht ableiten. "
                   "Wenn jemand es weiß, lege eine Gruppennotiz an, z. B. \"Notiz Haus 3: Schlafzimmer 3\".",
        "nolookup": "Das kann ich gerade nicht nachschlagen. Bitte versuche es später noch einmal.",
        "start": "Von wo aus soll ich messen? Bitte nenne einen Startpunkt.",
        "saved": "Notiz gespeichert: {v}",
        "saved_as": "Notiz gespeichert ({k}): {v}",
        "changed": "Notiz geändert: war „{old}“, jetzt „{v}“",
        "changed_as": "Notiz geändert ({k}): war „{old}“, jetzt „{v}“",
        "removed": "Notiz entfernt: {k}",
    },
}


def _t(lang):
    return _T["de" if lang == "de" else "en"]


# What a fact key is called in the chat (never the internal key).
_LABELS = {
    "en": {
        "bedrooms": "bedrooms", "beds": "beds", "bathrooms": "bathrooms", "max_guests": "max. guests",
        "address": "address", "location": "location", "checkin_time": "check-in from",
        "checkout_time": "check-out by", "price_total": "total price", "price_nights": "nights in the price",
        "drive_time": "drive time from {arg}", "distance": "road distance from {arg}",
        "crow_distance": "straight-line distance from {arg}", "nearest_poi": "nearest {arg}",
        "place_info": "about the place", "coords": "coordinates", "rule": "house rule", "rule:pets": "pets",
        "rule:smoking": "smoking", "rule:parties": "parties",
        "calc|price_per_night": "price per night", "calc|price_per_person": "price per person",
        "calc|price_per_person_per_night": "price per person and night", "calc|beds_per_guest": "beds per guest",
    },
    "de": {
        "bedrooms": "Schlafzimmer", "beds": "Betten", "bathrooms": "Badezimmer", "max_guests": "max. Gäste",
        "address": "Adresse", "location": "Ort", "checkin_time": "Anreise ab", "checkout_time": "Abreise bis",
        "price_total": "Gesamtpreis", "price_nights": "Nächte im Preis", "drive_time": "Fahrzeit ab {arg}",
        "distance": "Strecke ab {arg}", "crow_distance": "Luftlinie ab {arg}", "nearest_poi": "nächste(r) {arg}",
        "place_info": "über den Ort", "coords": "Koordinaten", "rule": "Hausregel", "rule:pets": "Haustiere",
        "rule:smoking": "Rauchen", "rule:parties": "Partys",
        "calc|price_per_night": "Preis pro Nacht", "calc|price_per_person": "Preis pro Person",
        "calc|price_per_person_per_night": "Preis pro Person und Nacht", "calc|beds_per_guest": "Betten pro Gast",
    },
}


def fact_label(key: str, lang: str) -> str | None:
    """'max_guests' -> 'max. Gäste'; None for a free note (``note:…``), whose own text says it all."""
    if key.startswith("note:"):
        return None
    labels = _LABELS["de" if lang == "de" else "en"]
    if key in labels:
        return labels[key]
    base, _, arg = key.partition("|")
    if base in labels and "{arg}" in labels[base]:
        return labels[base].format(arg=arg.removeprefix("from=").replace("_", " "))
    family, _, name = key.partition(":")
    if family == "amenity" and name:
        return name.replace("_", " ")
    if family == "rule" and name:
        return f"{labels['rule']}: {name.replace('_', ' ')}"
    return labels.get(key, key.replace("_", " "))


_DECIMAL = re.compile(r"(?<![\d.,])(\d+)\.(\d+)(?![\d.,])")


def show_value(value, lang: str) -> str:
    """A stored value as the chat reads it: yes/no and decimals in the chat's language."""
    text = str(value)
    if lang != "de":
        return text
    low = text.strip().lower()
    if low in ("yes", "true"):
        return "ja"
    if low in ("no", "false"):
        return "nein"
    return _DECIMAL.sub(r"\1,\2", text)


def _line(f: Fact, lang, names) -> str:
    label = fact_label(f.fact_key, lang)
    what = f.note_text or f.value if label is None else f"{label}: {show_value(f.value, lang)}"
    return f"- {what} ({_describe(f, lang, names)})"


def _describe(f: Fact, lang, names) -> str:
    t = _t(lang)
    parts = [t[f.mark], f.recorded_at]
    if f.mark == "note":
        who = (names or {}).get(f.author_member_id) or t["someone"]
        parts.append(f"{t['by']} {who}")
    elif f.mark == "looked_up" and f.source:
        parts.append(f"{t['src']}: {f.source}")
    elif f.mark == "computed" and f.basis:
        parts.append(f"{t['from']} " + ", ".join(
            f"{fact_label(k, lang) or k} {show_value(v, lang)}" for k, v in f.basis))
    return ", ".join(parts)


def render_answer(answer_value: str, facts_used: list[Fact], lang: str, names: dict | None = None) -> str:
    t = _t(lang)
    lines = [show_value(answer_value, lang)]
    notes = {f.fact_key for f in facts_used if f.mark == "note"}
    src = []
    for f in facts_used:
        line = _line(f, lang, names)
        if f.mark == "page" and f.fact_key in notes:
            line = f"- {t['page_says']} {f.value} ({t['page']}, {f.recorded_at})"
        src.append(line)
    if src:
        lines.append(f"{t['sources']}:")
        lines.extend(src)
    return "\n".join(lines)


def render_file(facts: list[Fact], lang: str, names: dict | None = None) -> str:
    t = _t(lang)
    if not facts:
        return t["empty"]
    lines = [f"{t['file']}:"]
    for f in facts:
        lines.append(_line(f, lang, names))
    return "\n".join(lines)


def which_listing_text(lang): return _t(lang)["which"]
def unknown_text(lang): return _t(lang)["unknown"]
def cannot_lookup_text(lang): return _t(lang)["nolookup"]
def ask_start_point_text(lang): return _t(lang)["start"]
def note_saved_text(key, value, lang):
    label = fact_label(key, lang)
    return _t(lang)["saved_as" if label else "saved"].format(k=label, v=value)


def note_changed_text(key, old, new, lang):
    label = fact_label(key, lang)
    return _t(lang)["changed_as" if label else "changed"].format(k=label, old=old, v=new)


def note_removed_text(key, lang, note_text=None):
    """The note that went, by its own words (a free note) or by what it was about."""
    return _t(lang)["removed"].format(k=note_text or fact_label(key, lang) or key)
