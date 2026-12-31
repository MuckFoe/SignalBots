"""Deterministic de/en texts for trip requirements (spec 014 FR1-FR6, FR9, FR11-FR16, FR18-FR20, FR22).

Pure functions: they only format what they are given. Requirement names are
shown as the members wrote them (FR16); conditions read as ``describe`` echoes
them ("bedrooms: at least 5"). Fact sources use the mark words of
``listing_render`` (spec 012).

A house is a listing row (sqlite Row, dict or object) with at least ``label``.
If the row also has ``idx`` (its number in the full list, as in the overview),
the house is named "House 1 "label""; otherwise "House "label"".

Results are ``requirement_check.Result`` objects; ``summary_line`` also accepts
the stored status strings ('met' / 'not_met' / 'unknown').
"""

from __future__ import annotations

import listing_render
import trip_store
from requirement_check import MET, NOT_MET, UNKNOWN
from requirement_parse import _fmt as _fmt_number
from requirement_parse import describe

_SYMBOL = {MET: "✓", NOT_MET: "✗", UNKNOWN: "?"}

_T = {
    "en": {
        "status": {MET: "met", NOT_MET: "not met", UNKNOWN: "unknown"},
        "house": "House", "not_set": "not set", "none": "none",
        "settings": "Settings of trip \"{trip}\":",
        "guests": "Guests", "time": "Time", "start": "Start address", "requirements": "Requirements",
        "guests_req": "at least {n} guests",
        "check": "last check", "about": "about", "coords": "from the coordinates",
        "period": "period {p}",
        "reason": {
            "no_fact": "not on the page or in a group note",
            "no_route": "no road route",
            "routing_down": "the route service is not reachable",
            "no_start": "the trip has no start address",
            "currency": "the price is in another currency",
            "no_window_search": "the trip's window cannot be searched yet",
            "no_text": "no page text kept",
            "llm_down": "the language model is not reachable",
            "trip_changed": "not checked for the new dates or guest count yet",
        },
        "added": "Trip \"{trip}\": requirement added: {req}.",
        "replaced": "Trip \"{trip}\": replaced \"{old}\" with \"{new}\".",
        "already": "Trip \"{trip}\" already has this requirement: {req}.",
        "removed": "Trip \"{trip}\": requirement \"{name}\" removed.",
        "not_found": "{trip} has no requirement \"{name}\". Nothing changed.",
        "unreadable": "I could not read \"{text}\" as a requirement, so I stored nothing. How is it meant? "
                      "For example \"sauna: yes\", \"bedrooms at least 5\", \"drive time under 6 h\" "
                      "or a text such as \"lake view\".",
        "flight": "I cannot check flight times, so I stored nothing. I can check the straight-line "
                  "distance instead, e.g. \"straight-line distance at most 3000 km\".",
        "guests_fixed": "The guest requirement of \"{trip}\" follows the trip's guest count and cannot be "
                        "removed on its own. Change or clear the guest count instead. Nothing changed.",
        "house_added": "Requirements of \"{trip}\":",
        "check_header": "Requirements check for \"{trip}\":",
        "check_empty": "Trip \"{trip}\" has no houses yet.",
        "no_reqs": "no requirements",
        "recheck_header": "Houses of \"{trip}\" re-checked:",
        "unchanged": "Unchanged: {houses}.",
        "why": "{house}: \"{req}\" is {status}",
        "why_value": ": {value} ({source})",
        "why_quote": ": the page says \"{quote}\"",
        "change_header": "Requirement changes for {house} in \"{trip}\":",
        "no_longer": "{house} no longer meets \"{req}\" for {trip}",
        "now_meets": "{house} now meets \"{req}\" for {trip}",
        "changed": "\"{req}\" for {house} in {trip} changed from {old} to {new}",
        "trip_alert": "After the change to \"{trip}\", these requirements are not met or unknown:",
    },
    "de": {
        "status": {MET: "erfüllt", NOT_MET: "nicht erfüllt", UNKNOWN: "unbekannt"},
        "house": "Unterkunft", "not_set": "nicht festgelegt", "none": "keine",
        "settings": "Einstellungen der Reise \"{trip}\":",
        "guests": "Gäste", "time": "Zeit", "start": "Startadresse", "requirements": "Anforderungen",
        "guests_req": "mindestens {n} Gäste",
        "check": "letzte Prüfung", "about": "etwa", "coords": "aus den Koordinaten",
        "period": "Zeitraum {p}",
        "reason": {
            "no_fact": "steht weder im Inserat noch in einer Gruppennotiz",
            "no_route": "keine Straßenverbindung",
            "routing_down": "der Routendienst ist nicht erreichbar",
            "no_start": "die Reise hat keine Startadresse",
            "currency": "der Preis ist in einer anderen Währung",
            "no_window_search": "das Zeitfenster der Reise kann noch nicht durchsucht werden",
            "no_text": "kein Seitentext gespeichert",
            "llm_down": "das Sprachmodell ist nicht erreichbar",
            "trip_changed": "für die neuen Daten oder Gästezahl noch nicht geprüft",
        },
        "added": "Reise \"{trip}\": Anforderung hinzugefügt: {req}.",
        "replaced": "Reise \"{trip}\": \"{old}\" durch \"{new}\" ersetzt.",
        "already": "Reise \"{trip}\" hat diese Anforderung schon: {req}.",
        "removed": "Reise \"{trip}\": Anforderung \"{name}\" entfernt.",
        "not_found": "{trip} hat keine Anforderung \"{name}\". Nichts geändert.",
        "unreadable": "Ich konnte \"{text}\" nicht als Anforderung lesen und habe nichts gespeichert. "
                      "Wie ist es gemeint? Zum Beispiel \"Sauna: ja\", \"Schlafzimmer mindestens 5\", "
                      "\"Fahrzeit unter 6 Std\" oder ein Text wie \"Seeblick\".",
        "flight": "Flugzeiten kann ich nicht prüfen, daher habe ich nichts gespeichert. Ich kann stattdessen "
                  "die Entfernung per Luftlinie prüfen, z. B. \"Luftlinie höchstens 3000 km\".",
        "guests_fixed": "Die Gäste-Anforderung von \"{trip}\" folgt der Gästezahl der Reise und kann nicht "
                        "einzeln entfernt werden. Ändere oder lösche stattdessen die Gästezahl. Nichts geändert.",
        "house_added": "Anforderungen von \"{trip}\":",
        "check_header": "Prüfung der Anforderungen für \"{trip}\":",
        "check_empty": "In der Reise \"{trip}\" sind noch keine Unterkünfte.",
        "no_reqs": "keine Anforderungen",
        "recheck_header": "Unterkünfte von \"{trip}\" neu geprüft:",
        "unchanged": "Unverändert: {houses}.",
        "why": "{house}: \"{req}\" ist {status}",
        "why_value": ": {value} ({source})",
        "why_quote": ": die Seite sagt \"{quote}\"",
        "change_header": "Geänderte Anforderungen für {house} in \"{trip}\":",
        "no_longer": "{house} erfüllt \"{req}\" für {trip} nicht mehr",
        "now_meets": "{house} erfüllt jetzt \"{req}\" für {trip}",
        "changed": "\"{req}\" für {house} in {trip} von {old} zu {new} geändert",
        "trip_alert": "Nach der Änderung an \"{trip}\" sind diese Anforderungen nicht erfüllt oder unbekannt:",
    },
}


def _lang(lang: str) -> str:
    return "de" if lang == "de" else "en"


def _t(lang: str) -> dict:
    return _T[_lang(lang)]


def _get(row, key):
    if row is None:
        return None
    if isinstance(row, dict):
        return row.get(key)
    keys = getattr(row, "keys", None)
    if callable(keys):
        return row[key] if key in keys() else None
    return getattr(row, key, None)


def _status_of(result) -> str:
    return result if isinstance(result, str) else result.status


# ---------------------------------------------------------------- names

def house_name(row, lang: str) -> str:
    """'House 1 "Chalet"' (with ``idx`` in the row) or 'House "Chalet"'; German 'Unterkunft'."""
    t = _t(lang)
    idx = _get(row, "idx")
    label = _get(row, "label") or ""
    return f"{t['house']} {idx} \"{label}\"" if idx is not None else f"{t['house']} \"{label}\""


def requirement_label(req, lang: str) -> str:
    """The requirement with its condition: "bedrooms: at least 5", "lake view", "at least 10 guests"."""
    cond = req.cond
    if cond.subject == "guests":
        return _t(lang)["guests_req"].format(n=_fmt_number(cond.number or 0, _lang(lang)))
    if cond.kind == "text":
        return cond.text or req.name
    return describe(cond, req.name, _lang(lang))


def _short_name(req, lang: str) -> str:
    return requirement_label(req, lang) if req.cond.subject == "guests" else req.name


def status_text(status: str, lang: str) -> str:
    """'met' / 'not met' / 'unknown' (German 'erfüllt' / 'nicht erfüllt' / 'unbekannt')."""
    return _t(lang)["status"][status]


def reason_text(reason, lang: str) -> str:
    """Why a result is unknown (FR19), in words."""
    return _t(lang)["reason"].get(reason or "no_fact", _t(lang)["reason"]["no_fact"])


# ---------------------------------------------------------------- settings and confirmations

def _time_text(trip, lang: str) -> str:
    if trip.start_date and trip.end_date:
        return f"{trip.start_date.isoformat()} – {trip.end_date.isoformat()}"
    if trip.start_date or trip.end_date:
        return (trip.start_date or trip.end_date).isoformat()
    return trip_store.window_text(trip, _lang(lang)) or _t(lang)["not_set"]


def settings_text(trip, reqs: list, lang: str) -> str:
    """FR1: guests, time (dates or open window), start address and every requirement in one message.

    The built-in guest requirement (id 0) is shown as the guest count, not again in the list.
    """
    t = _t(lang)
    lines = [t["settings"].format(trip=trip.name),
             f"- {t['guests']}: {trip.guests if trip.guests else t['not_set']}",
             f"- {t['time']}: {_time_text(trip, lang)}",
             f"- {t['start']}: {trip.start_address or t['not_set']}"]
    own = [r for r in reqs if r.id != 0 and r.cond.subject != "guests"]
    if not own:
        lines.append(f"- {t['requirements']}: {t['none']}")
    else:
        lines.append(f"- {t['requirements']}:")
        lines.extend(f"  - {_settings_label(r, lang)}" for r in own)
    return "\n".join(lines)


def _settings_label(req, lang: str) -> str:
    return describe(req.cond, req.name, _lang(lang))


def added_text(trip_name: str, req, lang: str, replaced=None) -> str:
    """FR2 / FR3: confirm a new requirement, echoing how it was understood; say so when it replaced one."""
    t = _t(lang)
    new = _settings_label(req, lang)
    if replaced is not None and replaced.cond == req.cond:
        return t["already"].format(trip=trip_name, req=new)
    if replaced is not None:
        return t["replaced"].format(trip=trip_name, old=_settings_label(replaced, lang), new=new)
    return t["added"].format(trip=trip_name, req=new)


def removed_text(trip_name: str, name: str, lang: str) -> str:
    """FR4: a requirement was removed (``name`` as stored)."""
    return _t(lang)["removed"].format(trip=trip_name, name=name)


def not_found_text(trip_name: str, name: str, lang: str) -> str:
    """FR4: the trip has no such requirement; nothing changed."""
    return _t(lang)["not_found"].format(trip=trip_name, name=name)


def unreadable_text(text: str, lang: str) -> str:
    """FR5: the condition is none of the kinds; ask how it is meant."""
    return _t(lang)["unreadable"].format(text=text)


def flight_time_text(lang: str) -> str:
    """FR18: flight times are not checked; offer a straight-line distance."""
    return _t(lang)["flight"]


def guests_not_removable_text(trip_name: str, lang: str) -> str:
    """FR6: the guest requirement follows the guest count."""
    return _t(lang)["guests_fixed"].format(trip=trip_name)


# ---------------------------------------------------------------- result lines

def _source_word(result, lang: str) -> str | None:
    source = result.source
    if source is None and result.fact is not None:
        source = result.fact.mark
    if source == "check":
        return _t(lang)["check"]
    if source in ("page", "note", "looked_up", "computed"):
        return listing_render._t(_lang(lang))[source]
    return source


def _value_text(req, result, lang: str) -> str | None:
    if result.value is None:
        return None
    if req.cond.subject == "crow_distance":
        return f"{_t(lang)['about']} {result.value}"
    return str(result.value)


def _period_text(result, lang: str) -> str:
    if not result.period:
        return ""
    a, b = result.period
    return ", " + _t(lang)["period"].format(p=f"{a.isoformat()} – {b.isoformat()}")


def _detail(req, result, lang: str) -> str:
    """What follows the label: value and source, the quote, or the reason for unknown."""
    if result.status == UNKNOWN:
        return f"{status_text(UNKNOWN, lang)}: {reason_text(result.reason, lang)}"
    if result.quote:
        return f"{listing_render._t(_lang(lang))['page_says']} \"{result.quote}\""
    source = _source_word(result, lang)
    value = None if req.cond.kind == "yes_no" else _value_text(req, result, lang)
    parts = [p for p in (value, source) if p]
    if not parts:
        return _period_text(result, lang).lstrip(", ")
    if value and source:
        text = f"{value} ({source})"
    else:
        text = parts[0]
    return text + _period_text(result, lang)


def result_line(req, result, lang: str) -> str:
    """One line: "✓ bedrooms: at least 5 — 6 (listing page)", "? sauna: yes — unknown: <reason>"."""
    detail = _detail(req, result, lang)
    line = f"{_SYMBOL[result.status]} {requirement_label(req, lang)}"
    return f"{line} — {detail}" if detail else line


def why_text(house_row, req, result, lang: str) -> str:
    """FR9 / FR18 / FR22: which fact decided the result and where it came from, in spec 012's words."""
    t = _t(lang)
    text = t["why"].format(house=house_name(house_row, lang), req=requirement_label(req, lang),
                           status=status_text(result.status, lang))
    if result.status == UNKNOWN:
        return f"{text}: {reason_text(result.reason, lang)}."
    if result.quote:
        return text + t["why_quote"].format(quote=result.quote) + "."
    if result.fact is not None:
        source = listing_render._describe(result.fact, _lang(lang), None)
    else:
        source = _source_word(result, lang) or ""
        if req.cond.subject == "crow_distance" and (result.source == "computed"):
            source = f"{source} {t['coords']}"
    value = _value_text(req, result, lang) or (str(result.value) if result.value is not None else None)
    if value is None:
        return f"{text} ({source}){_period_text(result, lang)}." if source else f"{text}."
    return text + t["why_value"].format(value=value, source=source) + _period_text(result, lang) + "."


# ---------------------------------------------------------------- blocks

def _house_block(row, results: list, lang: str) -> str:
    lines = [house_name(row, lang)]
    if not results:
        lines.append(f"  {_t(lang)['no_reqs']}")
    lines.extend(f"  {result_line(req, res, lang)}" for req, res in results)
    return "\n".join(lines)


def house_added_text(trip_name: str, results: list, lang: str) -> str:
    """FR11: the result lines appended to an add/assign reply; '' when the trip has no requirements.

    ``results``: list of (Requirement, Result).
    """
    if not results:
        return ""
    lines = [_t(lang)["house_added"].format(trip=trip_name)]
    lines.extend(result_line(req, res, lang) for req, res in results)
    return "\n".join(lines)


def check_trip_text(trip_name: str, houses: list, lang: str) -> str:
    """FR13: every house against every requirement. ``houses``: list of (listing_row, [(Requirement, Result)])."""
    t = _t(lang)
    if not houses:
        return t["check_empty"].format(trip=trip_name)
    blocks = [t["check_header"].format(trip=trip_name)]
    blocks.extend(_house_block(row, results, lang) for row, results in houses)
    return "\n\n".join(blocks)


def recheck_text(trip_name: str, changed: list, unchanged: list, lang: str) -> str:
    """FR12: one message after a requirement was added/changed/removed.

    ``changed``: list of (listing_row, [(Requirement, Result)]) shown per house;
    ``unchanged``: listing rows whose results did not change, summed up in one line.
    '' when the trip has no houses.
    """
    t = _t(lang)
    if not changed and not unchanged:
        return ""
    blocks = [t["recheck_header"].format(trip=trip_name)]
    blocks.extend(_house_block(row, results, lang) for row, results in changed)
    if unchanged:
        blocks.append(t["unchanged"].format(houses=", ".join(house_name(r, lang) for r in unchanged)))
    return "\n\n".join(blocks)


def summary_line(results: list, lang: str) -> str:
    """FR14: "3 met, 1 not met: sauna" (zero counts left out, failed names last); '' with no results.

    ``results``: list of (Requirement, Result or stored status string).
    """
    statuses = [(req, _status_of(res)) for req, res in results]
    met = sum(1 for _, s in statuses if s == MET)
    unknown = sum(1 for _, s in statuses if s == UNKNOWN)
    failed = [_short_name(req, lang) for req, s in statuses if s == NOT_MET]
    parts = []
    if met:
        parts.append(f"{met} {status_text(MET, lang)}")
    if unknown:
        parts.append(f"{unknown} {status_text(UNKNOWN, lang)}")
    if failed:
        parts.append(f"{len(failed)} {status_text(NOT_MET, lang)}: " + ", ".join(failed))
    return ", ".join(parts)


# ---------------------------------------------------------------- alerts

def _values(old_value, result, lang: str) -> str:
    new_value = result.value
    if old_value and new_value and str(old_value) != str(new_value):
        return f" ({old_value} → {new_value})"
    if new_value and result.status != UNKNOWN:
        return f" ({new_value})"
    return ""


def _change_line(trip_name: str, row, req, old_status: str, old_value, result, lang: str) -> str:
    t = _t(lang)
    house, label = house_name(row, lang), requirement_label(req, lang)
    if old_status == MET and result.status == NOT_MET:
        return t["no_longer"].format(house=house, req=label, trip=trip_name) + _values(old_value, result, lang) + "."
    if old_status == NOT_MET and result.status == MET:
        return t["now_meets"].format(house=house, req=label, trip=trip_name) + _values(old_value, result, lang) + "."
    text = t["changed"].format(req=label, house=house, trip=trip_name,
                               old=status_text(old_status, lang), new=status_text(result.status, lang))
    if result.status == UNKNOWN:
        return f"{text} ({reason_text(result.reason, lang)})."
    return text + _values(old_value, result, lang) + "."


def change_alert(trip_name: str, listing_row, changes: list, lang: str) -> str:
    """FR15: one message per (house, trip) after the nightly check; '' when nothing changed.

    ``changes``: list of (Requirement, old_status, old_value, new Result); old_status/old_value
    as stored in trip_requirement_result.
    """
    if not changes:
        return ""
    lines = [_change_line(trip_name, listing_row, req, old, old_value, res, lang)
             for req, old, old_value, res in changes]
    if len(lines) == 1:
        return lines[0]
    header = _t(lang)["change_header"].format(house=house_name(listing_row, lang), trip=trip_name)
    return "\n".join([header] + [f"- {line}" for line in lines])


def trip_change_alert(trip_name: str, houses: list, lang: str) -> str:
    """FR20: after a change to guests, start address, dates or window, name each house and each
    requirement that is not met or unknown; '' when there is none.

    ``houses``: list of (listing_row, [(Requirement, Result)]); met results are left out.
    """
    blocks = []
    for row, results in houses:
        bad = [(req, res) for req, res in results if res.status in (NOT_MET, UNKNOWN)]
        if bad:
            blocks.append(_house_block(row, bad, lang))
    if not blocks:
        return ""
    return "\n\n".join([_t(lang)["trip_alert"].format(trip=trip_name)] + blocks)
