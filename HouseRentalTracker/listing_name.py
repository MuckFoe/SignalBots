"""A short name for a new listing, read from its page (spec 007 FR2).

`add <link>` is enough: the bot reads the listing's title and makes a short
name of it, so nobody has to type one. Titles on rental sites are long
marketing sentences ("Familienorientiertes Chalet mit Garten, Grill und Sauna |
Ideal für Homeoffice - Casamundo"), so the name keeps the first clause, drops
the site's own name and adds the place when the title ends with one.
"""
from __future__ import annotations

import html as html_lib
import json
import re
from urllib.parse import urlparse

import scrapers
from utils import hostname

MAX_NAME = 40

# Pages that are a bot check or an error, not the listing: their title is never a name.
_JUNK_TITLES = (
    "just a moment", "attention required", "access denied", "pardon our interruption",
    "are you a robot", "captcha", "bitte warten", "page not found", "seite nicht gefunden",
    "403", "404", "forbidden", "error",
)
_CLAUSE_SPLIT = re.compile(r"\s+[|\-–—·]\s+|[,!:;]\s|\s\(|\s/\s")
_SUFFIX_SPLIT = re.compile(r"\s+[|\-–—]\s+")


def _brand(url: str) -> str:
    """'www.fewo-direkt.de' -> 'fewodirekt'; the site's own name as it shows in titles."""
    host = hostname(url)
    parts = host.split(".")
    label = parts[-2] if len(parts) >= 2 else host
    return re.sub(r"[^a-z0-9]", "", label.lower())


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _is_junk(title: str) -> bool:
    low = title.lower().strip()
    return not low or any(low == j or low.startswith(j) for j in _JUNK_TITLES)


def _cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return (cut or text[:limit]).rstrip(" ,.-–")


def name_from_title(title: str | None, url: str = "") -> str | None:
    """A short listing name from a page title; None when the title is no use."""
    if not title:
        return None
    text = " ".join(html_lib.unescape(title).split())
    if _is_junk(text):
        return None
    brand = _brand(url) if url else ""
    # The site's own name at the end ("… | FeWo-direkt", "… - Casamundo") goes.
    while brand:
        seps = list(_SUFFIX_SPLIT.finditer(text))
        if not seps or brand not in _squash(text[seps[-1].end():]):
            break
        text = text[: seps[-1].start()]
    if brand and _squash(text) == brand:
        return None
    # "… - Osenbach": a short last part after a dash is the place.
    place = None
    seps = list(_SUFFIX_SPLIT.finditer(text))
    if seps and seps[-1].group().strip() in "-–—":
        last = text[seps[-1].end():].strip()
        if 0 < len(last) <= 30 and len(last.split()) <= 3 and not re.search(r"\d", last):
            place = last
            text = text[: seps[-1].start()]
    main = _CLAUSE_SPLIT.split(text, maxsplit=1)[0].strip()
    main = re.sub(r"\s+\*", "*", main).strip(" ,.-–|")
    if len(main) < 3 or main.isdigit() or _is_junk(main):
        return None
    main = _cut(main, MAX_NAME)
    if place and place.lower() not in main.lower():
        return f"{main} ({place})"
    return main


def unique_name(name: str, existing: list[str]) -> str:
    """'Chalet' -> 'Chalet 2' when the chat already has a listing called 'Chalet'."""
    taken = {e.strip().lower() for e in existing}
    if name.lower() not in taken:
        return name
    n = 2
    while f"{name} {n}".lower() in taken:
        n += 1
    return f"{name} {n}"


def title_from_html(page: str | None) -> str | None:
    """The listing's title on a page: JSON-LD name of the rental, then og:title, then <title>."""
    if not page:
        return None
    for block in re.findall(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            data = json.loads(block.strip())
        except json.JSONDecodeError:
            continue
        for item in data if isinstance(data, list) else [data]:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("@type", ""))
            if any(k in kind for k in ("VacationRental", "LodgingBusiness", "House", "Accommodation")):
                name = item.get("name")
                if isinstance(name, str) and name.strip():
                    return name.strip()
    for pattern in (
        r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"',
        r'<meta[^>]+content="([^"]+)"[^>]+property="og:title"',
        r"<title[^>]*>([^<]+)</title>",
    ):
        m = re.search(pattern, page, re.I)
        if m and m.group(1).strip():
            return m.group(1).strip()
    return None


def fetch_title(url: str, adapter_id: str) -> str | None:
    """The listing's title from the web: the HomeToGo app data, else the page itself.

    Never raises: no name is a normal outcome and the bot then asks for one.
    """
    try:
        if adapter_id == "hometogo":
            offer_id = scrapers.extract_offer_id(url)
            if offer_id:
                parsed = urlparse(url)
                data = scrapers._request_json(
                    f"{parsed.scheme}://{parsed.netloc}/rental-app-data/{offer_id}", {"_format": "json"}
                ) or {}
                offer = (data.get("analyticsSnowPlow") or {}).get("offer") or {}
                title = data.get("pageTitle") or offer.get("title")
                if title:
                    return title
        return title_from_html(scrapers._request_text(url))
    except Exception:  # noqa: BLE001 - a missing name must never break the add
        return None


def infer_name(url: str, adapter_id: str, existing: list[str]) -> str | None:
    """The name a new listing gets from its page, unique in the chat; None: ask for one."""
    name = name_from_title(fetch_title(url, adapter_id), url)
    return unique_name(name, existing) if name else None
