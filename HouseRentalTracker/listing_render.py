"""Deterministic de/en renderers for listing answers and files (spec 012)."""

from __future__ import annotations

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
        "saved": "Note saved: {k} = {v}.",
        "changed": "Note changed: {k} was {old}, now {v}.",
        "removed": "Note removed: {k}.",
    },
    "de": {
        "page": "Inserat", "note": "Gruppennotiz", "looked_up": "nachgeschlagen", "computed": "berechnet",
        "by": "von", "src": "Quelle", "from": "aus", "page_says": "die Seite sagt",
        "someone": "ein Gruppenmitglied", "sources": "Quellen", "empty": "Zu diesem Inserat ist noch nichts bekannt.",
        "file": "Das weiß ich zu diesem Inserat",
        "which": "Welches Inserat meinst du? Bitte nenne den Namen oder die Nummer.",
        "unknown": "Das weiß ich nicht und kann es aus meinen Angaben auch nicht ableiten. "
                   "Wenn jemand es weiß, lege eine Gruppennotiz an, z. B. \"Notiz Haus 3: Schlafzimmer 3\".",
        "nolookup": "Das kann ich gerade nicht nachschlagen. Bitte versuche es später noch einmal.",
        "start": "Von wo aus soll ich messen? Bitte nenne einen Startpunkt.",
        "saved": "Notiz gespeichert: {k} = {v}.",
        "changed": "Notiz geändert: {k} war {old}, jetzt {v}.",
        "removed": "Notiz entfernt: {k}.",
    },
}


def _t(lang):
    return _T["de" if lang == "de" else "en"]


def _describe(f: Fact, lang, names) -> str:
    t = _t(lang)
    parts = [t[f.mark], f.recorded_at]
    if f.mark == "note":
        who = (names or {}).get(f.author_member_id) or t["someone"]
        parts.append(f"{t['by']} {who}")
    elif f.mark == "looked_up" and f.source:
        parts.append(f"{t['src']}: {f.source}")
    elif f.mark == "computed" and f.basis:
        parts.append(f"{t['from']} " + ", ".join(f"{k}={v}" for k, v in f.basis))
    return ", ".join(parts)


def render_answer(answer_value: str, facts_used: list[Fact], lang: str, names: dict | None = None) -> str:
    t = _t(lang)
    lines = [str(answer_value)]
    notes = {f.fact_key for f in facts_used if f.mark == "note"}
    src = []
    for f in facts_used:
        line = f"- {f.fact_key}: {f.value} ({_describe(f, lang, names)})"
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
        lines.append(f"- {f.fact_key}: {f.value} ({_describe(f, lang, names)})")
    return "\n".join(lines)


def which_listing_text(lang): return _t(lang)["which"]
def unknown_text(lang): return _t(lang)["unknown"]
def cannot_lookup_text(lang): return _t(lang)["nolookup"]
def ask_start_point_text(lang): return _t(lang)["start"]
def note_saved_text(key, value, lang): return _t(lang)["saved"].format(k=key, v=value)
def note_changed_text(key, old, new, lang): return _t(lang)["changed"].format(k=key, old=old, v=new)
def note_removed_text(key, lang): return _t(lang)["removed"].format(k=key)
