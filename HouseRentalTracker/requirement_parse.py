"""Deterministic reader for trip requirement conditions (spec 014 FR2, FR5, FR16, FR18).

The model only copies out the requirement name and the condition as written;
this module turns them into a ``Condition``. Anything it cannot read gives
``Unreadable`` (FR5: ask how it is meant, store nothing); a condition on flight
time gives ``FlightTime`` (FR18: offer a straight-line distance instead).

Thresholds are kept in the subject's base unit: drive time in minutes,
distance in km, prices in €. ``unit`` keeps the unit the member wrote, so the
echo shows "6 h" and not "360 min".
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Condition:
    kind: str                 # 'yes_no' | 'number' | 'text'
    subject: str              # bedrooms, beds, bathrooms, price_per_night, total_price,
                              # available, drive_time, crow_distance, amenity:<slug>,
                              # rule:<slug>, text
    op: str | None = None
    number: float | None = None
    unit: str | None = None
    wanted: bool | None = None
    text: str | None = None


@dataclass(frozen=True)
class Unreadable:
    """FR5: the condition is none of the kinds of FR2."""


@dataclass(frozen=True)
class FlightTime:
    """FR18: a flight-time condition; offer a straight-line distance instead."""


def _rx(*aliases: str) -> re.Pattern:
    body = "|".join(sorted(aliases, key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{body})(?!\w)")


_FLIGHT = _rx(r"flights?", "flying", "fly", r"flug(?!hafen)\w*", r"fliegen", r"\w+flug", r"\w+flüge")

# Numeric subjects, checked in this order (crow before drive/distance words).
_NUMBER_SUBJECTS: list[tuple[str, re.Pattern]] = [
    ("crow_distance", _rx(r"straight[- ]line(?: distance)?", r"as the crow flies", r"crow(?:[- ]flies)? distance",
                          r"(?:distance )?(?:as the )?crow", r"luftlinie\w*", r"distanz luftlinie")),
    ("drive_time", _rx(r"drive time", r"driving time", r"drive", r"driving", r"car journey",
                       r"fahrzeit", r"fahrtzeit", r"fahrtdauer", r"autofahrt", r"anfahrt")),
    ("price_per_night", _rx(r"price per night", r"price a night", r"per night", r"a night", r"nightly(?: price)?",
                            r"preis pro nacht", r"pro nacht", r"je nacht", r"nachtpreis")),
    ("total_price", _rx(r"total price", r"total cost", r"total", r"overall price",
                        r"gesamtpreis", r"gesamtkosten", r"insgesamt")),
    ("bedrooms", _rx(r"bedrooms?", r"schlafzimmer", r"schlafräume?n?")),
    ("bathrooms", _rx(r"bathrooms?", r"baths?", r"badezimmer[n]?", r"bäder[n]?", r"bad")),
    ("beds", _rx(r"beds?", r"betten?")),
]

_OPS: list[tuple[str, str]] = [
    (">=", r">=|=>|≥"), ("<=", r"<=|=<|≤"), (">", r">"), ("<", r"<"), ("=", r"="),
]
_OP_WORDS: list[tuple[str, str]] = [
    ("<=", "no more than"), ("<=", "not more than"), ("<=", "at most"), ("<=", "maximum"), ("<=", "maximal"),
    ("<=", "max"), ("<=", "up to"), ("<=", "höchstens"), ("<=", "bis zu"), ("<=", "bis"),
    (">=", "at least"), (">=", "minimum"), (">=", "mindestens"), (">=", "wenigstens"),
    (">=", "ab"),
    (">", "more than"), (">", "over"), (">", "above"), (">", "mehr als"), (">", "über"), (">", "ueber"),
    ("<", "less than"), ("<", "under"), ("<", "below"), ("<", "weniger als"), ("<", "unter"),
    ("=", "exactly"), ("=", "genau"),
]
_OP_WORD_RX = re.compile(
    r"(?<!\w)(" + "|".join(re.escape(w) for _, w in sorted(_OP_WORDS, key=lambda o: len(o[1]), reverse=True))
    + r")\.?(?!\w)")
_OP_BY_WORD = {w: op for op, w in _OP_WORDS}

_NUM_RX = re.compile(r"\d+(?:[.,]\d+)*")
_HOURS_RX = _rx(r"h", r"hrs?", r"hours?", r"std\.?", r"stunden?", r"stunde")
_MINUTES_RX = _rx(r"min\.?", r"mins", r"minutes?", r"minuten?")
_KM_RX = _rx(r"km", r"kilometers?", r"kilometres?", r"kilometer[n]?")
_EUR_RX = re.compile(r"€|(?<!\w)(?:eur|euro|euros)(?!\w)")
_OTHER_UNIT_RX = re.compile(r"\$|£|(?<!\w)(?:chf|usd|gbp|m|meters?|metres?|meter[n]?|miles?|meilen|tage?|days?)(?!\w)")

_NEG_WORDS = {"no", "not", "without", "none", "kein", "keine", "keinen", "keiner", "nicht", "ohne", "nein",
              "forbidden", "verboten"}
_YES_WORDS = {"yes", "ja", "allowed", "erlaubt", "with", "mit", "needs", "need", "braucht", "brauchen",
              "has", "hat", "have", "haben", "must", "muss", "required", "a", "an", "the", "eine", "ein",
              "einen", "einem", "einer", "should", "sollte", "wanted", "gewünscht", "ok", "okay", "please",
              "bitte", "y", "j"}

_FILLER = {"a", "an", "the", "eine", "ein", "einen", "einem", "einer", "please", "bitte"}

_KNOWN: dict[str, str] = {}
for _subject, _words in {
    "amenity:sauna": ["sauna"],
    "amenity:pool": ["pool", "swimming pool", "swimmingpool", "schwimmbad", "schwimmbecken"],
    "amenity:hot_tub": ["hot tub", "whirlpool", "jacuzzi"],
    "amenity:fireplace": ["fireplace", "kamin", "kaminofen"],
    "amenity:wifi": ["wifi", "wi-fi", "wlan", "internet"],
    "amenity:garden": ["garden", "garten"],
    "amenity:balcony": ["balcony", "balkon"],
    "amenity:terrace": ["terrace", "terrasse"],
    "amenity:parking": ["parking", "parkplatz", "parkplätze", "parking space"],
    "amenity:garage": ["garage"],
    "amenity:air_conditioning": ["air conditioning", "aircon", "ac", "klimaanlage", "klima"],
    "amenity:washing_machine": ["washing machine", "washer", "waschmaschine"],
    "amenity:dishwasher": ["dishwasher", "spülmaschine", "geschirrspüler", "geschirrspülmaschine"],
    "amenity:stairs": ["stairs", "staircase", "steps", "treppe", "treppen", "stufen"],
    "amenity:elevator": ["elevator", "lift", "aufzug", "fahrstuhl"],
    "amenity:grill": ["grill", "bbq", "barbecue"],
    "amenity:crib": ["crib", "cot", "baby cot", "kinderbett", "babybett", "reisebett"],
    "amenity:high_chair": ["high chair", "hochstuhl"],
    "amenity:ski_storage": ["ski storage", "ski room", "skiraum", "skikeller"],
    "amenity:ev_charger": ["ev charger", "wallbox", "ladestation", "e-auto ladestation"],
    "rule:pets": ["pets", "pet", "pets allowed", "haustiere", "haustier", "dogs", "dog", "hunde", "hund"],
    "rule:smoking": ["smoking", "rauchen", "raucher"],
    "rule:parties": ["parties", "party", "partys", "feiern"],
    "available": ["available", "availability", "verfügbar", "frei"],
}.items():
    for _w in _words:
        _KNOWN[_w] = _subject


def _number(raw: str) -> float:
    parts = re.split(r"[.,]", raw)
    if len(parts) == 1:
        return float(raw)
    if len(parts) == 2 and len(parts[1]) != 3:
        return float(parts[0] + "." + parts[1])  # decimal: 5,5 or 1.5
    if all(len(p) == 3 for p in parts[1:]):
        return float("".join(parts))  # thousands: 3.000 or 3,000
    raise ValueError(raw)


def _find_op(text: str) -> str | None:
    for op, pattern in _OPS:
        if re.search(pattern, text):
            return op
    m = _OP_WORD_RX.search(text)
    return _OP_BY_WORD[m.group(1)] if m else None


def _read_number(subject: str, rest: str) -> Condition | Unreadable:
    op = _find_op(rest)
    numbers = _NUM_RX.findall(rest)
    if op is None or not numbers:
        return Unreadable()
    try:
        values = [_number(n) for n in numbers]
    except ValueError:
        return Unreadable()
    if _OTHER_UNIT_RX.search(rest):
        return Unreadable()
    hours, minutes = bool(_HOURS_RX.search(rest)), bool(_MINUTES_RX.search(rest))
    km, eur = bool(_KM_RX.search(rest)), bool(_EUR_RX.search(rest))
    if subject == "drive_time":
        if km or eur:
            return Unreadable()
        if hours and minutes and len(values) == 2:  # "6 h 30 min"
            return Condition("number", subject, op, values[0] * 60 + values[1], "h")
        if len(values) != 1 or hours == minutes:
            return Unreadable()
        return Condition("number", subject, op, values[0] * 60 if hours else values[0], "h" if hours else "min")
    if len(values) != 1 or hours or minutes:
        return Unreadable()
    if subject == "crow_distance":
        return Unreadable() if eur else Condition("number", subject, op, values[0], "km")
    if subject in ("price_per_night", "total_price"):
        return Unreadable() if km else Condition("number", subject, op, values[0], "€")
    if km or eur:
        return Unreadable()
    return Condition("number", subject, op, values[0])


def number_subjects(text: str) -> dict[str, str]:
    """The numeric subjects a text names, with the word it uses: "at least 6 beds" -> {"beds": "beds"}."""
    hits = ((subject, rx.search(text.lower())) for subject, rx in _NUMBER_SUBJECTS)
    return {subject: m.group(0) for subject, m in hits if m}


def _words(text: str) -> list[str]:
    return re.findall(r"[\w-]+", text.lower())


def _slug(words: list[str]) -> str:
    text = " ".join(words)
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def parse_condition(name: str, condition: str | None, lang: str) -> Condition | Unreadable | FlightTime:
    """Read ``name`` and ``condition`` (as written) in German or English."""
    name = (name or "").strip()
    condition = (condition or "").strip() or None
    if not name:
        if condition is None:
            return Unreadable()
        name, condition = condition, None
    full = f"{name} {condition or ''}".lower().strip()

    if _FLIGHT.search(full):
        return FlightTime()
    for subject, rx in _NUMBER_SUBJECTS:
        if rx.search(full):
            return _read_number(subject, rx.sub(" ", full))

    if _NUM_RX.search(full):
        if _find_op(full) is None:
            return Unreadable()
        # FR24: a count of anything else ("at least 2 toilets") is free text the LLM checks on the page
        return Condition("text", "text", text=f"{condition} {name}" if condition else name)
    name_words = _words(name)
    cond_words = _words(condition) if condition else []
    if any(w not in _NEG_WORDS | _YES_WORDS for w in cond_words):
        return Unreadable()  # "pool: nice"
    all_words = name_words + cond_words
    wanted = not any(w in _NEG_WORDS for w in all_words)
    core = [w for w in name_words if w not in _NEG_WORDS | _YES_WORDS]
    if not core:
        return Unreadable()
    key = " ".join(core)
    subject = _KNOWN.get(key) or _KNOWN.get(" ".join(name_words))
    if subject:
        return Condition("yes_no", subject, wanted=wanted)
    if cond_words or any(w in _NEG_WORDS or (w in _YES_WORDS and w not in _FILLER) for w in name_words):
        return Condition("yes_no", "amenity:" + _slug(core), wanted=wanted)
    return Condition("text", "text", text=name)


_OP_TEXT = {
    "en": {">=": "at least", ">": "more than", "<=": "at most", "<": "under", "=": "exactly"},
    "de": {">=": "mindestens", ">": "mehr als", "<=": "höchstens", "<": "unter", "=": "genau"},
}


def _fmt(value: float, lang: str) -> str:
    if value == int(value):
        return str(int(value))
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text.replace(".", ",") if lang == "de" else text


def _clean_name(name: str) -> str:
    kept = [w for w in name.split() if w.lower().strip(".,:;!?") not in _NEG_WORDS | _YES_WORDS]
    return " ".join(kept) or name


def describe(cond: Condition, name: str, lang: str) -> str:
    """The echo of how a condition was understood, e.g. "bedrooms: at least 5"."""
    lang = "de" if lang == "de" else "en"
    if cond.kind == "number":
        value = cond.number or 0
        if cond.subject == "drive_time" and cond.unit == "h":
            value = value / 60
        unit = f" {cond.unit}" if cond.unit else ""
        return f"{name}: {_OP_TEXT[lang][cond.op]} {_fmt(value, lang)}{unit}"
    if cond.kind == "yes_no":
        answer = ("ja" if cond.wanted else "nein") if lang == "de" else ("yes" if cond.wanted else "no")
        return f"{_clean_name(name)}: {answer}"
    suffix = "(Freitext)" if lang == "de" else "(free text)"
    return f"{cond.text or name} {suffix}"
