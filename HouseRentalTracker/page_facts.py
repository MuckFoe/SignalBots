"""Page fact extractor (spec 012, FR1/FR2): turns an already fetched listing page into PageFacts.

Step 1 takes what the scraper and the page's JSON-LD already state. Step 2 asks the local LLM for
the rest; a value is kept only if it is written on the page, so nothing is invented.
"""
from __future__ import annotations

import json
import logging
import re

import llm_extract
from listing_facts import FACT_KEYS, PageFact, is_vocabulary_key

logger = logging.getLogger(__name__)

_NUMERIC = {"bedrooms", "beds", "bathrooms", "max_guests", "price_total", "price_nights"}
_TIME = {"checkin_time", "checkout_time"}


def _num(value) -> str | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    return str(int(number)) if number == int(number) else str(number)


def result_facts(result) -> dict[str, str]:
    """The facts a scrape result itself states (no page needed)."""
    return _from_result(result)


def _from_result(result) -> dict[str, str]:
    facts: dict[str, str] = {}
    if result is None:
        return facts
    for key, attr in (("bedrooms", "bedrooms"), ("bathrooms", "bathrooms"),
                      ("max_guests", "guests_max"), ("price_total", "total_price"),
                      ("price_nights", "nights")):
        value = _num(getattr(result, attr, None))
        if value:
            facts[key] = value
    location = getattr(result, "location_name", None)
    if location:
        facts["location"] = str(location)
    pets = getattr(result, "pets_allowed", None)
    if pets is not None:
        facts["rule:pets"] = "yes" if pets else "no"
    return facts


def _json_ld_items(page_html: str):
    for block in re.findall(r"<script[^>]*ld\+json[^>]*>(.*?)</script>", page_html or "", re.DOTALL | re.I):
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        stack = [data]
        while stack:
            item = stack.pop()
            if isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, dict):
                yield item
                stack.extend(item.get("@graph", []) if isinstance(item.get("@graph"), list) else [])


def _from_json_ld(page_html: str) -> dict[str, str]:
    facts: dict[str, str] = {}
    for item in _json_ld_items(page_html):
        for key, value in (
            ("bedrooms", item.get("numberOfBedrooms")),
            ("beds", item.get("numberOfBeds")),
            ("bathrooms", item.get("numberOfBathroomsTotal") or item.get("numberOfBathrooms")),
        ):
            if (n := _num(value)) and key not in facts:
                facts[key] = n
        occupancy = item.get("occupancy")
        guests = (occupancy.get("maxValue") or occupancy.get("value")) if isinstance(occupancy, dict) else None
        if (n := _num(guests)) and "max_guests" not in facts:
            facts["max_guests"] = n
    return facts


SYSTEM_PROMPT = (
    "You read a holiday-rental listing page. Reply with ONE JSON object and nothing else. "
    "Allowed keys: " + ", ".join(FACT_KEYS) + ", amenity:<name> and rule:<name>. "
    "Name every amenity the page lists as amenity:<name> with true (e.g. amenity:sauna, "
    "amenity:ski_room, amenity:wifi, amenity:fireplace, amenity:dishwasher), not only common ones. "
    "Name every house rule the page states as rule:<name> with true if allowed or false if not "
    "(e.g. rule:pets false for \"no pets\", rule:smoking, rule:parties). "
    "<name> is a short English word or words in lower case joined by _. Numbers as numbers. "
    "Include a key only if the page states it. Never guess."
)


def _on_page(key: str, value: str, text: str) -> bool:
    norm_text = llm_extract._norm(text)
    if key in _NUMERIC:
        try:
            return llm_extract.number_on_page(float(value), text)
        except ValueError:
            return False
    if key.startswith(("amenity:", "rule:")):
        name = key.split(":", 1)[1].replace("_", " ")
        return llm_extract._norm(name) in norm_text
    return llm_extract._norm(value) in norm_text


def _from_llm(page_text: str, known: set[str]) -> dict[str, str]:
    client = llm_extract.get_client()
    if client is None or not page_text:
        return {}
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": "Page text:\n" + page_text}]
    try:
        raw = llm_extract.complete_json(client, messages)
    except Exception as exc:  # never break a poll
        logger.warning("Page fact LLM call failed: %s", exc)
        return {}
    data = llm_extract._parse_json(raw) if raw else None
    if not data:
        return {}
    facts: dict[str, str] = {}
    for key, value in data.items():
        if key in known or not isinstance(key, str) or not is_vocabulary_key(key):
            continue
        is_family = key.startswith(("amenity:", "rule:"))
        if value is None or (value is False and not is_family) or isinstance(value, (dict, list)):
            continue
        if key in _NUMERIC:
            text_value = _num(value)
        elif is_family:
            text_value = "yes" if value is True else "no" if value is False else str(value).strip()
        else:
            text_value = str(value).strip()
        if text_value and _on_page(key, text_value, page_text):
            facts[key] = text_value
    return facts


def extract_page_facts(page_html: str, page_text: str, scrape_result=None) -> list[PageFact]:
    facts = _from_json_ld(page_html)
    facts.update(_from_result(scrape_result))
    facts.update({k: v for k, v in _from_llm(page_text, set(facts)).items()})
    return [PageFact(key, value) for key, value in facts.items()]
