"""Tests for the page reader (spec 011, task 1). Chrome is replaced by a fake page."""

import http.client
import json
import sys
import tempfile
import threading
import types
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import reader

TOKEN = "test-token-0123456789abcdef"
URL = "https://www.fewo-direkt.de/ferienwohnung-ferienhaus/p1?chkin=2027-10-02&chkout=2027-10-09&adults=10"
FREE = "Deine Daten sind verfügbar"
BERLIN = ZoneInfo("Europe/Berlin")


def at(hour, minute=0, day=30):
    return datetime(2026, 12, day, hour, minute, tzinfo=BERLIN)


class Clock:
    """Fixed time; each call moves on by `step`, so tests that don't care about caps never meet one."""

    def __init__(self, now, step=timedelta(0)):
        self.now, self.step = now, step

    def __call__(self):
        now = self.now
        self.now += self.step
        return now


def temp_ledger(test):
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    return Path(folder.name) / "page-reader" / "loads.json"


class FakePage:
    def __init__(self, texts=("",), status=200, title="Villa", refused_after=None, final_url=URL, on_open=None):
        self.texts, self.status, self._title = list(texts), status, title
        self.refused_after, self.url, self.on_open = refused_after, final_url, on_open
        self.refused = 0
        self.opened, self.declined, self.waited = [], 0, 0.0

    def open(self, url, timeout):
        self.opened.append(url)
        if self.on_open:
            self.on_open()
        return self.status

    def decline_cookies(self):
        self.declined += 1

    def text(self):
        if self.refused_after == 0:
            self.refused = 1
        elif self.refused_after is not None:
            self.refused_after -= 1
        return self.texts.pop(0) if len(self.texts) > 1 else self.texts[0]

    def title(self):
        return self._title

    def wait(self, seconds):
        self.waited += seconds

    def open_picker(self):
        return False


def opener(page):
    @contextmanager
    def open_chrome():
        yield page
    return open_chrome


class ReadPageTest(unittest.TestCase):
    def read(self, page, wait_for=(FREE,), timeout=10):
        return reader.read_page(opener(page), URL, list(wait_for), timeout)

    def test_returns_text_once_a_phrase_shows(self):
        page = FakePage(["lädt", "lädt", f"{FREE}\n9.984 €"])
        answer = self.read(page)
        self.assertEqual(answer["outcome"], "ok")
        self.assertIn("9.984 €", answer["text"])
        self.assertEqual(page.opened, [URL])
        self.assertLess(page.waited, 10)

    def test_fast_page_still_declines_cookies(self):
        page = FakePage([FREE])
        self.assertEqual(self.read(page)["outcome"], "ok")
        self.assertEqual(page.declined, 1)

    def test_unknown_wording_still_returns_the_text(self):
        page = FakePage(["Etwas ganz anderes"])
        answer = self.read(page)
        self.assertEqual((answer["outcome"], answer["text"]), ("ok", "Etwas ganz anderes"))
        self.assertGreaterEqual(page.waited, 9)

    def test_refused_page_is_not_clicked_or_retried(self):
        for status in (403, 429):
            page = FakePage([FREE], status=status)
            self.assertEqual(self.read(page)["outcome"], "refused")
            self.assertEqual((len(page.opened), page.declined), (1, 0))

    def test_refused_data_request(self):
        page = FakePage(["lädt"], refused_after=1)
        answer = self.read(page)
        self.assertEqual((answer["outcome"], answer["refused_requests"]), ("refused", 1))
        self.assertLess(page.waited, 9)  # gives up at once

    def test_bot_check_is_refused_and_left_alone(self):
        page = FakePage(["Zeig uns, dass du ein Mensch bist"], title="Bot or Not?")
        self.assertEqual(self.read(page)["outcome"], "refused")
        self.assertEqual(page.declined, 0)

    def test_long_page_mentioning_a_robot_is_no_bot_check(self):
        page = FakePage(["Staubsauger-Roboter, captcha " + "x " * 3000 + FREE])
        self.assertEqual(self.read(page)["outcome"], "ok")

    def test_other_http_error_or_redirect_elsewhere_is_an_error(self):
        self.assertEqual(self.read(FakePage([FREE], status=500))["outcome"], "error")
        self.assertEqual(self.read(FakePage([FREE], final_url="https://example.com/"))["outcome"], "error")

    def test_crash_is_an_error(self):
        def boom():
            raise RuntimeError("chrome is gone")
        self.assertEqual(self.read(FakePage(on_open=boom))["outcome"], "error")


class RefusalCountTest(unittest.TestCase):
    def test_only_the_site_s_own_data_requests_count(self):
        own = "https://www.fewo-direkt.de/graphql"
        self.assertTrue(reader.is_refusal(own, "fetch", 429))
        self.assertTrue(reader.is_refusal(own, "xhr", 403))
        self.assertFalse(reader.is_refusal(own, "fetch", 200))
        self.assertFalse(reader.is_refusal(own, "image", 403))
        self.assertFalse(reader.is_refusal("https://ads.example.com/x", "fetch", 403))

    def test_log_names_the_graphql_operation(self):
        self.assertEqual(reader.operation_name('{"operationName": "PropertyRatesDateSelector"}'), " (PropertyRatesDateSelector)")
        self.assertEqual(reader.operation_name('[{"operationName": "A"}, {"operationName": "B"}, 3]'), " (A, B)")
        for body in (None, "", "not json", "{}", '{"operationName": 5}'):
            self.assertEqual(reader.operation_name(body), "")


class AllowedUrlTest(unittest.TestCase):
    def test_allowed(self):
        for url in (URL, "https://fewo-direkt.de/x"):
            self.assertTrue(reader.allowed_url(url), url)

    def test_not_allowed(self):
        for url in ("http://www.fewo-direkt.de/x", "https://fewo-direkt.de.example.com/x", "https://notfewo-direkt.de/x",
                    "https://example.com/?u=fewo-direkt.de", "https://fewo-direkt.de@example.com/", "file:///etc/passwd",
                    "https://example.com\\@fewo-direkt.de/", "https://www.fewo-direkt.de:8443/", "https://a b.fewo-direkt.de/",
                    "https://[bad", "", None, 5):
            self.assertFalse(reader.allowed_url(url), url)


TESTDATA = Path(__file__).with_name("testdata") / "calendar"


def view(name):
    return (TESTDATA / name).read_text()


class CalendarDaysTest(unittest.TestCase):
    """The date picker's HTML as saved by the probe load of p5063037 on 2026-12-31."""

    def test_free_days_with_a_price(self):
        days = reader.calendar_days(view("oct-nov-2027.html"))
        self.assertEqual(len(days), 61)
        self.assertEqual((days[0]["date"], days[-1]["date"]), ("2027-10-01", "2027-11-30"))
        self.assertEqual(days[0], {"date": "2027-10-01", "state": "available", "selectable": True, "price": 1065})
        by_date = {day["date"]: day for day in days}
        self.assertEqual(by_date["2027-11-08"]["price"], 926)

    def test_unavailable_half_day_and_no_arrival(self):
        by_date = {day["date"]: day for day in reader.calendar_days(view("jun-jul-2028.html"))}
        self.assertEqual(by_date["2028-07-02"], {"date": "2028-07-02", "state": "available", "selectable": False,
                                                 "price": None})
        self.assertEqual(by_date["2028-07-03"]["state"], "pm-unavailable")
        self.assertEqual((by_date["2028-07-04"]["state"], by_date["2028-07-04"]["selectable"]), ("unavailable", False))
        self.assertEqual(by_date["2028-06-01"]["price"], None)  # selectable, no rates set yet

    def test_unknown_or_missing_parts_are_left_out(self):
        html = ('<td class="uitk-day"><div class="uitk-day-button" aria-disabled="true">'
                '<div class="uitk-day-aria-label" aria-label="Montag, 3. Juli 2028"></div>'
                '<div class="uitk-availability-background uitk-background-booked-ish">3</div></div></td>'
                '<td class="uitk-day"><div class="uitk-day-aria-label" aria-label="Tag"></div>'
                '<div class="uitk-availability-background uitk-background-available"></div></td>'
                '<td class="uitk-day" aria-hidden="true"></td>')
        self.assertEqual(reader.calendar_days(html), [])

    def test_merge_keeps_one_day_each_in_order(self):
        first = reader.calendar_days(view("jun-jul-2028.html"))
        merged = reader.merge_calendar([first, reader.calendar_days(view("oct-nov-2027.html")), first])
        self.assertEqual(len(merged), 61 + 61)
        self.assertEqual(merged[0]["date"], "2027-10-01")


class FakeCalendarPage(FakePage):
    def __init__(self, views, opens=True, refuse_on_click=None, shown=0, **kwargs):
        super().__init__([FREE], **kwargs)
        self.views, self.opens, self.refuse_on_click = list(views), opens, refuse_on_click
        self.shown, self.clicks, self.back = shown, 0, 0

    def open_picker(self):
        return self.opens

    def picker_html(self):
        return self.views[self.shown]

    def next_month(self):
        if self.shown + 1 >= len(self.views):
            return False
        self.clicks += 1
        self.shown += 1
        if self.refuse_on_click == self.clicks:
            self.refused += 1
        return True

    def previous_month(self):
        if self.shown == 0:
            return False
        self.back += 1
        self.shown -= 1
        if self.refuse_on_click == -self.back:
            self.refused += 1
        return True


def two_months(year, first):
    """A view of months first and first + 1 with one free day each."""
    cells = "".join(
        f'<td class="uitk-day"><div class="uitk-day-button uitk-day-selectable" aria-disabled="false">'
        f'<div class="uitk-day-aria-label" aria-label="Freitag, 1. {name} {year}"></div>'
        f'<div class="uitk-availability-background uitk-background-available">1</div>500&nbsp;€</div></td>'
        for name in list(reader.MONTHS_DE)[first - 1:first + 1])
    return cells


class ReadCalendarTest(unittest.TestCase):
    VIEWS = [two_months(2027, month) for month in range(1, 12)]  # Jan+Feb ... Nov+Dec

    def read(self, page, months):
        return reader.read_page(opener(page), URL, [FREE], 10, calendar_months=months)

    def test_pages_until_enough_months(self):
        page = FakeCalendarPage(self.VIEWS)
        answer = self.read(page, 6)
        self.assertEqual(answer["outcome"], "ok")
        self.assertEqual([day["date"] for day in answer["calendar"]],
                         [f"2027-{month:02d}-01" for month in range(1, 7)])
        self.assertEqual(page.clicks, 4)
        self.assertEqual(answer["calendar"][0]["price"], 500)

    def test_stops_at_the_last_month(self):
        page = FakeCalendarPage(self.VIEWS)
        self.assertEqual(len(self.read(page, 24)["calendar"]), 12)
        self.assertEqual(page.clicks, 10)

    def test_no_calendar_unless_asked(self):
        page = FakeCalendarPage(self.VIEWS)
        self.assertNotIn("calendar", reader.read_page(opener(page), URL, [FREE], 10))
        self.assertEqual(page.clicks, 0)

    def test_cookies_are_declined_before_the_picker_opens(self):
        page = FakeCalendarPage(self.VIEWS)
        declined_at_open = []
        page.open_picker = lambda: declined_at_open.append(page.declined) or True
        self.read(page, 2)
        self.assertGreaterEqual(declined_at_open[0], 1)

    def test_picker_that_does_not_open_gives_no_calendar(self):
        answer = self.read(FakeCalendarPage(self.VIEWS, opens=False), 6)
        self.assertEqual((answer["outcome"], answer["calendar"]), ("ok", None))

    def test_refusal_while_paging_stops_and_refuses(self):
        page = FakeCalendarPage(self.VIEWS, refuse_on_click=2)
        answer = self.read(page, 12)
        self.assertEqual((answer["outcome"], answer["calendar"], page.clicks), ("refused", None, 2))

    def test_pages_back_to_calendar_from(self):
        page = FakeCalendarPage(self.VIEWS, shown=6)  # the link opened at July
        answer = reader.read_page(opener(page), URL, [FREE], 10, calendar_months=4, calendar_from="2027-04")
        self.assertEqual(page.back, 3)
        self.assertEqual([day["date"] for day in answer["calendar"]],
                         ["2027-04-01", "2027-05-01", "2027-06-01", "2027-07-01"])

    def test_calendar_from_before_the_first_month_stops_there(self):
        page = FakeCalendarPage(self.VIEWS, shown=2)
        answer = reader.read_page(opener(page), URL, [FREE], 10, calendar_months=3, calendar_from="2026-11")
        self.assertEqual((page.back, answer["calendar"][0]["date"], len(answer["calendar"])), (2, "2027-01-01", 3))

    def test_calendar_from_already_shown_needs_no_paging_back(self):
        page = FakeCalendarPage(self.VIEWS, shown=3)
        answer = reader.read_page(opener(page), URL, [FREE], 10, calendar_months=2, calendar_from="2027-05")
        self.assertEqual((page.back, page.clicks), (0, 1))  # the view shows April and May; June is one click on
        self.assertEqual([day["date"] for day in answer["calendar"]], ["2027-05-01", "2027-06-01"])

    def test_refusal_while_paging_back_refuses(self):
        page = FakeCalendarPage(self.VIEWS, shown=6, refuse_on_click=-1)
        answer = reader.read_page(opener(page), URL, [FREE], 10, calendar_months=4, calendar_from="2027-01")
        self.assertEqual((answer["outcome"], answer["calendar"], page.back), ("refused", None, 1))

    def test_refused_load_opens_no_picker(self):
        page = FakeCalendarPage(self.VIEWS, status=429)
        answer = self.read(page, 6)
        self.assertEqual((answer["outcome"], answer["calendar"], page.clicks), ("refused", None, 0))


class FakeButton:
    def __init__(self, page, name):
        self.page, self.name, self.first = page, name, self

    def is_visible(self):
        return self.name in self.page.visible

    def click(self, timeout=None):
        self.page.clicked.append(self.name)


class FakeBannerPage:
    def __init__(self, *visible):
        self.visible, self.clicked = visible, []

    def locator(self, selector):
        return FakeButton(self, selector)

    def get_by_role(self, role, name):
        hit = next((v for v in self.visible if name.search(v)), "-")
        return FakeButton(self, hit)


class CookieTest(unittest.TestCase):
    def test_declines(self):
        for button in ("#onetrust-reject-all-handler", "Alle ablehnen"):
            page = FakeBannerPage(button, "Akzeptieren", "#onetrust-accept-btn-handler")
            reader.decline_cookies(page)
            self.assertEqual(page.clicked, [button])

    def test_never_accepts(self):
        page = FakeBannerPage("Akzeptieren", "Alle akzeptieren", "#onetrust-accept-btn-handler", "Zwecke anzeigen")
        reader.decline_cookies(page)
        self.assertEqual(page.clicked, [])


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.started, self.go = threading.Event(), threading.Event()
        self.go.set()

        def slow():
            self.started.set()
            self.go.wait(5)
        self.page = FakePage([FREE], on_open=slow)
        self.server = reader.make_server("127.0.0.1", 0, TOKEN, opener(self.page), ledger_path=temp_ledger(self),
                                         clock=Clock(at(8), step=timedelta(hours=3)))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.go.set()
        self.server.shutdown()
        self.server.server_close()

    def call(self, method="POST", path="/read", body=None, token=TOKEN):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        body = {"url": URL, "wait_for": [FREE], "timeout": 10} if body is None else body
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
        connection.request(method, path, raw if method == "POST" else None, headers)
        response = connection.getresponse()
        data = json.loads(response.read())
        connection.close()
        return response.status, data

    def test_health_needs_no_token(self):
        self.assertEqual(self.call("GET", "/health", token=None), (200, {"status": "ok"}))

    def test_read(self):
        status, data = self.call()
        self.assertEqual((status, data["outcome"], data["text"]), (200, "ok", FREE))

    def test_missing_or_wrong_token(self):
        for token in (None, "", "wrong", "wröng"):
            self.assertEqual(self.call(token=token.encode().decode("latin-1") if token else token)[0], 401)
        self.assertEqual(self.page.opened, [])

    def test_bad_requests(self):
        for body in ({"url": "https://fewo-direkt.de.example.com/"}, {}, [], b"not json",
                     {"url": URL, "wait_for": "text"}, {"url": URL, "timeout": "long"}, {"url": URL, "timeout": True}):
            self.assertEqual(self.call(body=body)[0], 400, body)
        self.assertEqual(self.page.opened, [])

    def test_calendar_months_must_be_0_to_24(self):
        for months in (-1, 25, "6", True, 1.5):
            body = {"url": URL, "wait_for": [FREE], "timeout": 10, "calendar_months": months}
            self.assertEqual(self.call(body=body)[0], 400, months)
        self.assertEqual(self.page.opened, [])

    def test_calendar_from_must_be_a_month(self):
        for start in ("2027-13", "2027-7", "July", 202707, ""):
            body = {"url": URL, "wait_for": [FREE], "timeout": 10, "calendar_months": 3, "calendar_from": start}
            self.assertEqual(self.call(body=body)[0], 400, start)
        self.assertEqual(self.page.opened, [])

    def test_calendar_is_in_the_answer_when_asked(self):
        status, data = self.call(body={"url": URL, "wait_for": [FREE], "timeout": 10, "calendar_months": 3})
        self.assertEqual((status, data["outcome"]), (200, "ok"))
        self.assertIn("calendar", data)

    def test_unknown_path(self):
        self.assertEqual(self.call("GET", "/")[0], 404)
        self.assertEqual(self.call("POST", "/other")[0], 404)

    def test_second_request_during_a_load(self):
        self.go.clear()
        results = []
        first = threading.Thread(target=lambda: results.append(self.call()[0]))
        first.start()
        self.assertTrue(self.started.wait(5))
        self.assertEqual(self.call()[0], 409)
        self.go.set()
        first.join(5)
        self.assertEqual(results, [200])
        self.assertEqual(self.call()[0], 200)  # free again


class BrowserChoiceTest(unittest.TestCase):
    """Spec 015 FR2, FR4: the bot names the browser; only the opener differs."""

    def setUp(self):
        self.calls = []

        def counting(name):
            @contextmanager
            def open_browser():
                self.calls.append(name)
                yield FakePage([FREE])
            return open_browser
        self.server = reader.make_server("127.0.0.1", 0, TOKEN, counting("ordinary"), counting("last_resort"),
                                         ledger_path=temp_ledger(self), clock=Clock(at(8), step=timedelta(hours=3)))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, **extra):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        connection.request("POST", "/read", json.dumps({"url": URL, "wait_for": [FREE], "timeout": 10, **extra}),
                           {"Authorization": f"Bearer {TOKEN}"})
        response = connection.getresponse()
        data = json.loads(response.read())
        connection.close()
        return response.status, data

    def test_default_and_ordinary_use_the_ordinary_browser(self):
        for extra in ({}, {"browser": "ordinary"}):
            status, data = self.call(**extra)
            self.assertEqual(status, 200)
            self.assertEqual(set(data), {"outcome", "refused_requests", "text", "seconds"})
        self.assertEqual(self.calls, ["ordinary", "ordinary"])

    def test_last_resort_uses_the_last_resort_browser(self):
        status, data = self.call(browser="last_resort")
        self.assertEqual((status, data["outcome"]), (200, "ok"))
        self.assertEqual(set(data), {"outcome", "refused_requests", "text", "seconds"})
        self.assertEqual(self.calls, ["last_resort"])

    def test_other_browsers_are_refused_and_nothing_opens(self):
        for value in ("stealth", "", None, 1, ["last_resort"], "Last_Resort"):
            self.assertEqual(self.call(browser=value)[0], 400, value)
        self.assertEqual(self.calls, [])


class CapLedgerTest(unittest.TestCase):
    """Spec 015 FR7, FR8, NFR "Home connection": the reader's own cap ledger, a second guard."""

    def setUp(self):
        self.ledger = temp_ledger(self)
        self.clock = Clock(at(10))
        self.calls = []
        self.servers = []

    def start(self):
        def counting(name):
            @contextmanager
            def open_browser():
                self.calls.append(name)
                yield FakePage([FREE])
            return open_browser
        server = reader.make_server("127.0.0.1", 0, TOKEN, counting("ordinary"), counting("last_resort"),
                                    ledger_path=self.ledger, clock=self.clock)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.servers.append(server)
        return server

    def tearDown(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()

    def call(self, when, browser="ordinary", url=URL, server=None):
        self.clock.now = when
        server = server or (self.servers[-1] if self.servers else self.start())
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        connection.request("POST", "/read", json.dumps({"url": url, "wait_for": [FREE], "timeout": 10, "browser": browser}),
                           {"Authorization": f"Bearer {TOKEN}"})
        response = connection.getresponse()
        data = json.loads(response.read())
        connection.close()
        return response.status, data

    def assert_capped(self, answer, next_at=None):
        status, data = answer
        self.assertEqual((status, data["error"]), (429, "cap"), data)
        if next_at is not None:
            self.assertEqual(datetime.fromisoformat(data["next_at"]), next_at)

    def test_fr7_one_ordinary_load_per_site_per_hour(self):
        self.assertEqual(self.call(at(10))[0], 200)
        self.assert_capped(self.call(at(10, 20)), next_at=at(11))
        self.assertEqual(self.calls, ["ordinary"])  # nothing opened for the capped one
        self.assertEqual(self.call(at(11))[0], 200)
        self.assertEqual(self.calls, ["ordinary", "ordinary"])

    def test_fr7_counts_per_site(self):
        self.assertEqual(self.call(at(10))[0], 200)
        self.assertEqual(self.call(at(10, 5), url="https://fewo-direkt.de/x")[0], 200)  # another host

    def test_fr7_and_fr8_count_separately(self):
        self.assertEqual(self.call(at(10))[0], 200)
        self.assertEqual(self.call(at(10, 5), browser="last_resort")[0], 200)
        self.assertEqual(self.calls, ["ordinary", "last_resort"])

    def test_fr8_last_resort_two_hours_apart(self):
        self.assertEqual(self.call(at(8), browser="last_resort")[0], 200)
        self.assert_capped(self.call(at(9, 30), browser="last_resort"), next_at=at(10))
        self.assertEqual(self.calls, ["last_resort"])
        self.assertEqual(self.call(at(10), browser="last_resort")[0], 200)

    def test_fr8_six_last_resort_loads_per_berlin_day(self):
        for hour in (0, 2, 4, 6, 8, 10):
            self.assertEqual(self.call(at(hour), browser="last_resort")[0], 200, hour)
        self.assert_capped(self.call(at(20), browser="last_resort"), next_at=at(0, day=31))
        self.assertEqual(len(self.calls), 6)
        self.assertEqual(self.call(at(0, day=31), browser="last_resort")[0], 200)  # a new Berlin day

    def test_berlin_day_not_utc_day(self):
        for hour in (0, 2, 4, 6, 8, 10):
            self.call(at(hour), browser="last_resort")
        # 00:30 in Berlin on the 31st is still the 30th in UTC: a new day all the same.
        self.assertEqual(self.call(at(0, 30, day=31).astimezone(ZoneInfo("UTC")), browser="last_resort")[0], 200)

    def test_caps_hold_across_restarts(self):
        self.start()
        self.assertEqual(self.call(at(10))[0], 200)
        self.servers[-1].shutdown()
        self.servers.pop().server_close()
        self.start()  # a new reader on the same file
        self.assert_capped(self.call(at(10, 20)), next_at=at(11))
        self.assertEqual(self.calls, ["ordinary"])

    def test_entry_written_before_the_load(self):
        seen = []

        @contextmanager
        def peek():
            seen.append(json.loads(self.ledger.read_text()))
            yield FakePage([FREE])
        server = reader.make_server("127.0.0.1", 0, TOKEN, peek, ledger_path=self.ledger, clock=self.clock)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.servers.append(server)
        self.call(at(10))
        self.assertEqual(seen, [{"www.fewo-direkt.de": [{"at": at(10).isoformat(), "browser": "ordinary"}]}])

    def test_failed_load_still_counts(self):
        @contextmanager
        def boom():
            raise RuntimeError("chrome is gone")
            yield
        server = reader.make_server("127.0.0.1", 0, TOKEN, boom, ledger_path=self.ledger, clock=self.clock)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.servers.append(server)
        self.assertEqual(self.call(at(10))[1]["outcome"], "error")
        self.assert_capped(self.call(at(10, 30)), next_at=at(11))

    def test_only_the_last_two_days_are_kept(self):
        self.call(at(10, day=27))
        self.call(at(10, day=30))
        entries = json.loads(self.ledger.read_text())["www.fewo-direkt.de"]
        self.assertEqual([entry["at"] for entry in entries], [at(10, day=30).isoformat()])

    def test_written_atomically_without_leftovers(self):
        self.call(at(10))
        self.assertEqual(sorted(p.name for p in self.ledger.parent.iterdir()), ["loads.json"])
        with mock.patch.object(reader.os, "replace", side_effect=OSError("disk full")):
            self.call(at(12))
        self.assertEqual(json.loads(self.ledger.read_text())["www.fewo-direkt.de"],
                         [{"at": at(10).isoformat(), "browser": "ordinary"}])  # the old file is whole
        self.assertEqual(sorted(p.name for p in self.ledger.parent.iterdir()), ["loads.json"])

    def test_ledger_that_cannot_be_written_opens_nothing(self):
        with mock.patch.object(reader.os, "replace", side_effect=OSError("disk full")):
            status, _ = self.call(at(10))
        self.assertEqual(status, 503)
        self.assertEqual(self.calls, [])

    def test_unreadable_ledger_opens_nothing(self):
        self.ledger.parent.mkdir(parents=True)
        self.ledger.write_text("{not json")
        self.assertEqual(self.call(at(10))[0], 503)
        self.assertEqual(self.calls, [])

    def test_default_ledger_path(self):
        self.assertEqual(reader.LEDGER_PATH, Path.home() / "page-reader" / "loads.json")


class FakeLib:
    """Stands in for playwright.sync_api / patchright.sync_api and records how the browser is launched."""

    def __init__(self):
        self.launched, self.contexts, self.closed = [], [], 0
        lib = self

        class Page:
            url = URL

            def on(self, event, handler):
                pass

        class Context:
            def new_page(self):
                return Page()

        class Browser:
            def new_context(self, **options):
                lib.contexts.append(options)
                return Context()

            def close(self):
                lib.closed += 1

        class Chromium:
            def launch(self, **options):
                lib.launched.append(options)
                return Browser()

        @contextmanager
        def sync_playwright():
            yield types.SimpleNamespace(chromium=Chromium())
        self.module = types.SimpleNamespace(sync_playwright=sync_playwright)


class OpenerTest(unittest.TestCase):
    def open_with(self, package, opener):
        lib = FakeLib()
        with mock.patch.dict(sys.modules, {package: types.ModuleType(package), f"{package}.sync_api": lib.module}):
            for _ in range(2):
                with opener() as page:
                    self.assertIsInstance(page, reader.ChromePage)
        return lib

    def test_ordinary_opener_is_playwright_chrome(self):
        lib = self.open_with("playwright", reader.open_chrome)
        self.assertEqual(lib.launched, [{"channel": "chrome", "headless": False}] * 2)
        self.assertEqual(lib.contexts, [{"locale": "de-DE"}] * 2)

    def test_last_resort_opener_is_patchright_chrome(self):
        lib = self.open_with("patchright", reader.open_patchright)
        self.assertEqual(lib.launched, [{"channel": "chrome", "headless": False}] * 2)  # no proxy, nothing else
        self.assertEqual(lib.contexts, [{"locale": "de-DE"}] * 2)  # no user agent; a new context each load
        self.assertEqual(lib.closed, 2)

    def test_patchright_is_imported_only_when_used(self):
        self.assertNotIn("patchright", sys.modules)


class TokenTest(unittest.TestCase):
    def test_short_token_is_rejected(self):
        with self.assertRaises(SystemExit):
            reader.checked_token("short\n")
        self.assertEqual(reader.checked_token(TOKEN + "\n"), TOKEN)


if __name__ == "__main__":
    unittest.main()
