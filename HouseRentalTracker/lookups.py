"""Lookup services for listing questions (spec 012, FR10/FR15).

Thin clients for free, keyless public services: Nominatim (geocode), public
OSRM (drive), Overpass (nearest POI) and Wikipedia REST (place summary).
Requests carry only coordinates, a place name/address and a category/title.
"nothing found" returns None; an unreachable service raises LookupUnavailable.
"""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Callable

import requests

from drive_time import OSRM_URL

USER_AGENT = "HouseRentalTracker/1.0"
TIMEOUT_SECONDS = 15
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
WIKIPEDIA_URL = "https://{lang}.wikipedia.org/api/rest_v1/page/summary/{title}"
POI_RADIUS_METRES = 15000

# Minimum seconds between two calls to the same service.
MIN_GAP = {"nominatim": 1.0, "osrm": 0.5, "overpass": 1.0, "wikipedia": 0.2}

# category -> list of OSM tag selectors
POI_TAGS: dict[str, list[str]] = {
    "ski_lift": ['"aerialway"~"^(chair_lift|gondola|cable_car|drag_lift|t-bar|platter|j-bar|magic_carpet|mixed_lift)$"'],
    "lake": ['"natural"="water"]["water"="lake"', '"water"="lake"'],
    "supermarket": ['"shop"="supermarket"'],
    "shop": ['"shop"~"^(supermarket|convenience|bakery|general)$"'],
    "town": ['"place"~"^(town|city)$"'],
    "village": ['"place"~"^(village|town|city)$"'],
    "restaurant": ['"amenity"="restaurant"'],
    "pharmacy": ['"amenity"="pharmacy"'],
    "train_station": ['"railway"="station"'],
    "beach": ['"natural"="beach"'],
    "playground": ['"leisure"="playground"'],
}


class LookupUnavailable(Exception):
    """A lookup service could not be reached or refused (timeout, 429, 5xx)."""


@dataclass(frozen=True)
class PoiResult:
    name: str
    metres: int


def _default_http(url, params=None, headers=None, data=None, timeout=None):
    if data is not None:
        return requests.post(url, params=params, headers=headers, data=data, timeout=timeout)
    return requests.get(url, params=params, headers=headers, timeout=timeout)


class _RealClock:
    now = staticmethod(time.monotonic)
    sleep = staticmethod(time.sleep)


class LookupClient:
    def __init__(self, http_get: Callable | None = None, clock=None):
        self._http = http_get or _default_http
        self._clock = clock or _RealClock()
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def _request(self, service: str, url: str, params=None, data=None):
        with self._lock:
            last = self._last.get(service)
            if last is not None:
                wait = MIN_GAP[service] - (self._clock.now() - last)
                if wait > 0:
                    self._clock.sleep(wait)
            self._last[service] = self._clock.now()
        try:
            response = self._http(
                url,
                params=params,
                headers={"User-Agent": USER_AGENT},
                data=data,
                timeout=TIMEOUT_SECONDS,
            )
        except requests.RequestException as exc:
            raise LookupUnavailable(f"{service}: {exc}") from exc
        status = response.status_code
        if status == 429 or status >= 500:
            raise LookupUnavailable(f"{service}: HTTP {status}")
        return response

    def _json(self, response, service: str):
        if response.status_code >= 400:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise LookupUnavailable(f"{service}: bad response") from exc

    def geocode(self, query: str):
        r = self._request("nominatim", NOMINATIM_URL, params={"q": query, "format": "json", "limit": 1})
        payload = self._json(r, "nominatim")
        if not payload:
            return None
        try:
            return float(payload[0]["lat"]), float(payload[0]["lon"])
        except (KeyError, ValueError, TypeError, IndexError):
            return None

    def drive(self, origin, dest):
        url = f"{OSRM_URL}/{origin[1]},{origin[0]};{dest[1]},{dest[0]}"
        r = self._request("osrm", url, params={"overview": "false"})
        payload = self._json(r, "osrm")
        if not payload or payload.get("code") != "Ok" or not payload.get("routes"):
            return None
        route = payload["routes"][0]
        if route.get("duration") is None or route.get("distance") is None:
            return None
        return int(round(route["duration"])), int(round(route["distance"]))

    def nearest_poi(self, at, category: str):
        selectors = POI_TAGS.get(category)
        if not selectors:
            return None
        lat, lon = at
        parts = []
        for sel in selectors:
            for kind in ("node", "way"):
                parts.append(f"{kind}[{sel}](around:{POI_RADIUS_METRES},{lat},{lon});")
        query = "[out:json][timeout:15];(" + "".join(parts) + ");out center 50;"
        r = self._request("overpass", OVERPASS_URL, data={"data": query})
        payload = self._json(r, "overpass")
        best = None
        for el in (payload or {}).get("elements", []):
            plat = el.get("lat") or (el.get("center") or {}).get("lat")
            plon = el.get("lon") or (el.get("center") or {}).get("lon")
            if plat is None or plon is None:
                continue
            d = _haversine(lat, lon, plat, plon)
            name = (el.get("tags") or {}).get("name") or category
            if best is None or d < best[0]:
                best = (d, name)
        if best is None:
            return None
        return PoiResult(name=best[1], metres=int(round(best[0])))

    def place_summary(self, place_name: str, lang: str):
        wiki_lang = "de" if lang == "de" else "en"
        title = requests.utils.quote(place_name.replace(" ", "_"), safe="")
        url = WIKIPEDIA_URL.format(lang=wiki_lang, title=title)
        r = self._request("wikipedia", url)
        payload = self._json(r, "wikipedia")
        extract = (payload or {}).get("extract") if isinstance(payload, dict) else None
        return extract or None


def _haversine(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371000 * 2 * math.asin(math.sqrt(a))


_default = LookupClient()


def geocode(query: str):
    return _default.geocode(query)


def drive(origin, dest):
    return _default.drive(origin, dest)


def nearest_poi(at, category: str):
    return _default.nearest_poi(at, category)


def place_summary(place_name: str, lang: str):
    return _default.place_summary(place_name, lang)
