"""The internet as the rental bot sees it during a user test.

Every HTTP request the bot makes goes through `FakeWeb.request` (requests'
Session.request is patched). Known sites answer from recorded fixtures, which a
scenario can change between messages ("the price went up"); everything else is
refused and logged, so a test never reaches a real rental site. With --llm the
local LLM host is let through.

Sites:
- casamundo.de: rental 950127ede8c77b30, recorded 2026-12-30 (HomeToGo API:
  rental-app-data, availabilityCheck, priceDetails). Its HTML page is behind a
  Cloudflare check (HTTP 403), as on the real site.
- fewo-direkt.de: listing p1332801a, page head recorded 2026-12-30 (title,
  meta, breadcrumb JSON-LD). No price on the page, as on the real site.
- haus-am-see.example: a made-up site with a full schema.org VacationRental
  (price, availability, coordinates), for syncing and drive times.
- nominatim / OSRM: a small table of towns and a fixed 80 km/h estimate.
"""
from __future__ import annotations

import copy
import json
import math
import os
import re
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import parse_qs, urlsplit

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures")

CASA_ID = "950127ede8c77b30"
FEWO_PATH = "/ferienwohnung-ferienhaus/p1332801a"

TOWNS = {
    "freiburg": (47.9990, 7.8421),
    "freiburg im breisgau": (47.9990, 7.8421),
    "stuttgart": (48.7758, 9.1829),
    "münchen": (48.1372, 11.5756),
    "munich": (48.1372, 11.5756),
    "karlsruhe": (49.0069, 8.4037),
    "colmar": (48.0794, 7.3585),
    "basel": (47.5596, 7.5886),
}


def _load(*parts: str):
    with open(os.path.join(FIXTURES, *parts), encoding="utf-8") as fh:
        return json.load(fh) if parts[-1].endswith(".json") else fh.read()


@dataclass
class Site:
    """What a site says right now; a scenario changes it with `@site`."""
    available: bool = True
    price: float | None = None  # per night
    total: float | None = None
    cleaning: float | None = None
    title: str | None = None
    down: bool = False
    refuses: bool = False  # the site's bot protection refuses the page reader


@dataclass
class FakeWeb:
    passthrough_hosts: tuple[str, ...] = ()
    sites: dict[str, Site] = field(default_factory=dict)
    hits: list[str] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.sites = {
            "casamundo": Site(available=True, price=364, total=5085.97, cleaning=294.0),
            "fewo-direkt": Site(available=True, price=202.5, total=2835.0),
            "haus-am-see": Site(available=True, price=180, total=None),
        }
        self.hits.clear()
        self.blocked.clear()

    # ------------------------------------------------------------------ scenario side
    def change(self, site: str, what: str, value: str | None) -> None:
        s = self.sites[site]
        if what == "price":
            new = float(value)
            if s.price and s.total:
                s.total = round(s.total * new / s.price, 2)
            s.price = new
        elif what == "total":
            s.total = float(value)
        elif what == "cleaning":
            s.cleaning = float(value)
        elif what == "available":
            s.available = value in ("yes", "true", "ja")
        elif what == "booked":
            s.available = False
        elif what == "title":
            s.title = value
        elif what == "down":
            s.down = True
        elif what == "up":
            s.down = False
        elif what == "refuses":
            s.refuses = True
        elif what == "allows":
            s.refuses = False
        else:
            raise ValueError(f"unknown site change: {what}")

    # ------------------------------------------------------------------ bot side
    def request(self, original, session, method, url, params=None, **kwargs):
        parsed = urlsplit(url)
        host = (parsed.hostname or "").removeprefix("www.")
        if host in self.passthrough_hosts:
            return original(session, method, url, params=params, **kwargs)
        query = dict(parse_qs(parsed.query))
        query.update({k: [str(v)] for k, v in (params or {}).items()})
        self.hits.append(f"{method} {host}{parsed.path}")
        handler = {
            "casamundo.de": self._casamundo,
            "fewo-direkt.de": self._fewo,
            "haus-am-see.example": self._haus_am_see,
            "nominatim.openstreetmap.org": self._nominatim,
            "router.project-osrm.org": self._osrm,
        }.get(host)
        if handler is None:
            self.blocked.append(f"{method} {url}")
            raise requests.ConnectionError(f"user test: no network to {host}")
        return handler(url, parsed.path, query)

    # ------------------------------------------------------------------ sites
    def _casamundo(self, url, path, query):
        s = self.sites["casamundo"]
        if s.down:
            return _response(url, 503, "Service Unavailable", "text/plain")
        if path == f"/rental-app-data/{CASA_ID}":
            data = _load("casamundo", "rental-app-data.json")
            if s.title:
                data["pageTitle"] = f"{s.title} - Casamundo"
            return _response(url, 200, data)
        if path == f"/booking/checkout/availabilityCheck/{CASA_ID}":
            data = _load("casamundo", "availability-check.json")
            data["content"]["isAvailable"] = s.available
            data["content"]["pandaTracking"]["isAvailable"] = s.available
            data["content"]["pandaTracking"]["ppnEur"] = round(s.price) if s.available and s.price else None
            return _response(url, 200, data)
        if path == f"/booking/checkout/priceDetails/{CASA_ID}":
            if not s.available:
                return _response(url, 200, {"hasErrors": True, "errorMessage": "not_available", "content": None})
            data = _load("casamundo", "price-details.json")
            details = data["content"]["priceDetails"]
            details["travelPrice"]["raw"] = details["travelPrice"]["rawEuro"] = s.total
            details["nightPrice"]["raw"] = s.price
            cleaning = [i for i in details["includedServices"] if i.get("category") == "FINAL_CLEANING"]
            if s.cleaning is not None and cleaning:
                for item in cleaning[1:]:
                    item["rawPrice"] = 0
                cleaning[0]["rawPrice"] = s.cleaning
            return _response(url, 200, data)
        if path.startswith("/rental/"):
            return _response(url, 403, "<html><title>Just a moment...</title></html>", "text/html")
        return _response(url, 404, "not found", "text/plain")

    def _fewo(self, url, path, query):
        s = self.sites["fewo-direkt"]
        if s.down:
            return _response(url, 503, "Service Unavailable", "text/plain")
        if path != FEWO_PATH:
            return _response(url, 404, "<title>Seite nicht gefunden</title>", "text/html")
        page = _load("fewo-direkt", "listing.html")
        if s.title:
            page = page.replace("Geräumiges 4 * Cocooning Chalet, umgeben von Natur, Garten in Südlage, "
                                "in der Nähe von Colmar - Osenbach", s.title)
        return _response(url, 200, page, "text/html")

    def page_reader(self, url, wait_for, browser):
        """The Mac mini's page reader (spec 015): one visible-browser load of a fewo-direkt stay.

        Texts are two real loads from the 2026-12-30 trial, with this scenario's price and nights.
        """
        from page_reader_client import LoadResult

        parsed = urlsplit(url)
        self.hits.append(f"READER({browser}) {parsed.hostname}{parsed.path}")
        s = self.sites["fewo-direkt"]
        if s.down:
            return LoadResult("error", "timeout", None)
        if s.refuses:
            return LoadResult("refused", "", None)
        if not s.available:
            return LoadResult("ok", _trial_page("no_check_in.txt"), None)
        query = parse_qs(parsed.query)
        nights = (date.fromisoformat(query["chkout"][0]) - date.fromisoformat(query["chkin"][0])).days
        total = f"{s.total:,.0f}".replace(",", ".")
        text = _trial_page("free.txt").replace("für 1 Ferienhaus, 7 Nächte", f"für 1 Ferienhaus, {nights} Nächte")
        text = re.sub(r"Der aktuelle Preis beträgt 4\.228\s€", f"Der aktuelle Preis beträgt {total}\u00a0€", text)
        return LoadResult("ok", text, None)

    def _haus_am_see(self, url, path, query):
        s = self.sites["haus-am-see"]
        if s.down:
            return _response(url, 503, "Service Unavailable", "text/plain")
        rental = {
            "@context": "https://schema.org",
            "@type": "VacationRental",
            "name": s.title or "Haus am See mit Steg",
            "address": {"addressLocality": "Titisee-Neustadt", "addressRegion": "Baden-Württemberg",
                        "addressCountry": "DE"},
            "geo": {"latitude": 47.9000, "longitude": 8.1500},
            "aggregateRating": {"ratingValue": 4.8, "reviewCount": 37},
            "containsPlace": {"numberOfBedrooms": 4, "numberOfBathroomsTotal": 2},
            "occupancy": {"@type": "QuantitativeValue", "maxValue": 6},
            "offers": {"price": s.price, "priceCurrency": "EUR",
                       "availability": "https://schema.org/InStock" if s.available else "https://schema.org/SoldOut"},
        }
        page = (f"<html><head><title>{rental['name']} | Haus am See</title>"
                f'<script type="application/ld+json">{json.dumps(rental, ensure_ascii=False)}</script>'
                "</head><body><p>Sauna, Kamin, Hunde erlaubt, WLAN.</p></body></html>")
        return _response(url, 200, page, "text/html")

    def _nominatim(self, url, path, query):
        q = (query.get("q") or [""])[0].strip().lower()
        if q in TOWNS:
            lat, lon = TOWNS[q]
            return _response(url, 200, [{"lat": str(lat), "lon": str(lon), "display_name": q.title()}])
        return _response(url, 200, [])

    def _osrm(self, url, path, query):
        coords = path.rsplit("/", 1)[-1].split(";")
        (lon1, lat1), (lon2, lat2) = [tuple(map(float, c.split(","))) for c in coords]
        km = _haversine(lat1, lon1, lat2, lon2) * 1.3
        return _response(url, 200, {"code": "Ok", "routes": [{"duration": km / 80 * 3600, "distance": km * 1000}]})


def _haversine(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _trial_page(name: str) -> str:
    path = os.path.join(os.path.dirname(HERE), "testdata", "fewo_direkt", name)
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _response(url: str, status: int, body, content_type: str = "application/json") -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r.url = url
    r.encoding = "utf-8"
    r.headers["Content-Type"] = content_type
    text = body if isinstance(body, str) else json.dumps(copy.deepcopy(body), ensure_ascii=False)
    r._content = text.encode("utf-8")
    return r


def install(web: FakeWeb) -> None:
    """Route every request of this process through `web`."""
    original = requests.sessions.Session.request

    def patched(session, method, url, params=None, **kwargs):
        return web.request(original, session, method, url, params=params, **kwargs)

    requests.sessions.Session.request = patched
    import page_reader_client

    page_reader_client.load = lambda url, wait_for, browser, timeout=25: web.page_reader(url, wait_for, browser)
