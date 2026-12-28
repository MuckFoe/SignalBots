import unittest

import requests

import lookups
from lookups import LookupClient, LookupUnavailable, PoiResult


class FakeResponse:
    def __init__(self, payload=None, status=200):
        self.payload = payload
        self.status_code = status

    def json(self):
        return self.payload


class FakeClock:
    def __init__(self):
        self.t = 1000.0
        self.sleeps = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


class FakeHttp:
    def __init__(self, responder):
        self.responder = responder
        self.calls = []

    def __call__(self, url, params=None, headers=None, data=None, timeout=None):
        self.calls.append(
            {"url": url, "params": params, "headers": headers, "data": data, "timeout": timeout, "at": clock_ref[0].now()}
        )
        r = self.responder(url, params, data)
        if isinstance(r, Exception):
            raise r
        return r


clock_ref = [None]


def make(responder):
    clock = FakeClock()
    clock_ref[0] = clock
    http = FakeHttp(responder)
    return LookupClient(http_get=http, clock=clock), http, clock


NOM = [{"lat": "47.5", "lon": "10.2"}]
OSRM = {"code": "Ok", "routes": [{"duration": 3600.4, "distance": 123456.7}]}
OVERPASS = {
    "elements": [
        {"type": "node", "lat": 47.51, "lon": 10.2, "tags": {"name": "Sessellift A"}},
        {"type": "node", "lat": 47.502, "lon": 10.2, "tags": {"name": "Schlepplift B"}},
    ]
}
WIKI = {"extract": "Oberstdorf is a town."}


def router(url, params, data):
    if "nominatim" in url:
        return FakeResponse(NOM)
    if "osrm" in url:
        return FakeResponse(OSRM)
    if "overpass" in url:
        return FakeResponse(OVERPASS)
    if "wikipedia" in url:
        return FakeResponse(WIKI)
    return FakeResponse({}, 404)


class Basics(unittest.TestCase):
    def test_geocode(self):
        c, http, _ = make(router)
        self.assertEqual(c.geocode("Oberstdorf"), (47.5, 10.2))

    def test_geocode_nothing_found(self):
        c, _, _ = make(lambda u, p, d: FakeResponse([]))
        self.assertIsNone(c.geocode("zzzz"))

    def test_drive(self):
        c, http, _ = make(router)
        self.assertEqual(c.drive((48.0, 9.0), (47.5, 10.2)), (3600, 123457))
        self.assertIn("9.0,48.0;10.2,47.5", http.calls[0]["url"])

    def test_drive_no_route(self):
        c, _, _ = make(lambda u, p, d: FakeResponse({"code": "NoRoute", "routes": []}))
        self.assertIsNone(c.drive((1, 1), (2, 2)))

    def test_nearest_poi_picks_closest(self):
        c, http, _ = make(router)
        poi = c.nearest_poi((47.5, 10.2), "ski_lift")
        self.assertIsInstance(poi, PoiResult)
        self.assertEqual(poi.name, "Schlepplift B")
        self.assertTrue(200 < poi.metres < 250)
        blob = repr(http.calls[0])
        self.assertIn("aerialway", blob)

    def test_nearest_poi_nothing(self):
        c, _, _ = make(lambda u, p, d: FakeResponse({"elements": []}))
        self.assertIsNone(c.nearest_poi((47.5, 10.2), "lake"))

    def test_nearest_poi_unknown_category(self):
        c, http, _ = make(router)
        self.assertIsNone(c.nearest_poi((47.5, 10.2), "unicorn"))
        self.assertEqual(http.calls, [])

    def test_place_summary_language(self):
        c, http, _ = make(router)
        self.assertEqual(c.place_summary("Oberstdorf", "de"), "Oberstdorf is a town.")
        self.assertIn("de.wikipedia.org", http.calls[0]["url"])
        c.place_summary("Oberstdorf", "en")
        self.assertIn("en.wikipedia.org", http.calls[1]["url"])

    def test_place_summary_404_is_nothing(self):
        c, _, _ = make(lambda u, p, d: FakeResponse({}, 404))
        self.assertIsNone(c.place_summary("Nowhere", "en"))


class Unavailable(unittest.TestCase):
    def test_failures_raise_for_every_call(self):
        failures = [
            requests.ConnectionError("down"),
            requests.Timeout("slow"),
            FakeResponse({}, 429),
            FakeResponse({}, 503),
        ]
        calls = [
            lambda c: c.geocode("x"),
            lambda c: c.drive((1, 1), (2, 2)),
            lambda c: c.nearest_poi((1, 1), "lake"),
            lambda c: c.place_summary("x", "en"),
        ]
        for f in failures:
            for call in calls:
                c, _, _ = make(lambda u, p, d, f=f: f)
                with self.assertRaises(LookupUnavailable):
                    call(c)


class Polite(unittest.TestCase):
    def test_geocode_spaced_one_second(self):
        c, http, _ = make(router)
        c.geocode("a")
        c.geocode("b")
        self.assertGreaterEqual(http.calls[1]["at"] - http.calls[0]["at"], 1.0)

    def test_user_agent_and_timeout(self):
        c, http, _ = make(router)
        c.geocode("a")
        c.drive((1, 1), (2, 2))
        c.nearest_poi((1, 1), "lake")
        c.place_summary("a", "en")
        for call in http.calls:
            self.assertEqual(call["headers"]["User-Agent"], "HouseRentalTracker/1.0")
            self.assertLessEqual(call["timeout"], 20)
            self.assertNotIn("Authorization", call["headers"])

    def test_other_services_have_minimum_gap(self):
        c, http, _ = make(router)
        c.drive((1, 1), (2, 2))
        c.drive((1, 1), (2, 2))
        self.assertGreater(http.calls[1]["at"] - http.calls[0]["at"], 0)


class Privacy(unittest.TestCase):
    def test_no_chat_context_in_requests(self):
        chat = {"member": "Anna Beispiel", "phone": "+491701234567", "text": "wie weit ist der Lift von unserem Haus?"}
        c, http, _ = make(router)
        c.geocode("Oberstdorf")
        c.drive((48.0, 9.0), (47.5, 10.2))
        c.nearest_poi((47.5, 10.2), "ski_lift")
        c.place_summary("Oberstdorf", "de")
        blob = repr(http.calls)
        for v in chat.values():
            self.assertNotIn(v, blob)

    def test_no_api_key(self):
        import inspect

        src = inspect.getsource(lookups).lower()
        for word in ("api_key", "apikey", "api-key", "os.environ", "getenv"):
            self.assertNotIn(word, src)


if __name__ == "__main__":
    unittest.main()
