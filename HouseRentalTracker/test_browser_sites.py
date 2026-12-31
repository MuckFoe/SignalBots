"""fewo-direkt prices through the page reader, at spec 015's pace (browser_sites)."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import browser_sites
import page_tiers
from page_reader_client import LoadResult
from poller import Poller
from scrape_types import ScrapeResult
from storage import Storage

HERE = Path(__file__).parent / "testdata" / "fewo_direkt"
FREE = (HERE / "free.txt").read_text()
NO_CHECK_IN = (HERE / "no_check_in.txt").read_text()
URL = "https://www.fewo-direkt.de/ferienwohnung-ferienhaus/p11203372"
VILLA = "https://www.fewo-direkt.de/ferienwohnung-ferienhaus/p5063037"
SCOPE = "group:g"
ENV = {"PAGE_READER_URL": "http://mini:8765", "PAGE_READER_TOKEN": "t"}


def berlin(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2027, 1, day, hour, minute, tzinfo=page_tiers.BERLIN).astimezone(timezone.utc)


class ParserTest(unittest.TestCase):
    site = browser_sites.FewoDirekt()

    def test_free_with_total(self):
        answer = self.site.read_text(FREE, date(2027, 7, 3), 7)
        self.assertEqual((answer.state, answer.outcome, answer.total_price), ("free", "answered", 4228))

    def test_no_check_in_is_not_free(self):
        answer = self.site.read_text(NO_CHECK_IN, date(2027, 8, 21), 14)
        self.assertEqual((answer.state, answer.outcome, answer.total_price), ("not_free", "answered", None))

    def test_price_for_other_nights_is_not_taken(self):
        answer = self.site.read_text(FREE, date(2027, 7, 3), 14)
        self.assertEqual((answer.state, answer.total_price), ("free", None))

    def test_page_without_wording_is_unclear(self):
        self.assertEqual(self.site.read_text("Zum Hauptinhalt springen\nAnmelden", date(2027, 7, 3), 7).outcome,
                         "unclear")

    def test_house_facts(self):
        self.assertEqual(self.site.facts(FREE), {"guests_max": 12, "bedrooms": 6, "bathrooms": 4})

    def test_dated_link(self):
        link, wait_for = self.site.page_request(URL + "?foo=1", date(2027, 7, 3), 7, 10)
        self.assertEqual(link, URL + "?chkin=2027-07-03&chkout=2027-07-10&adults=10")
        self.assertIn("Deine Daten sind verfügbar", wait_for)

    def test_only_fewo_direkt(self):
        self.assertIsNotNone(browser_sites.site_for(URL))
        self.assertIsNone(browser_sites.site_for("https://www.casamundo.de/rental/abc"))


class StaticRegistry:
    """The plain page read: name and nothing about price (as fewo-direkt's plain page)."""

    def scrape(self, url, check_in, check_out, guests, adapter_id=None, scope_id=None):
        return ScrapeResult(title="Almhütte mit Sauna", nights=(check_out - check_in).days)


class FakeReader:
    def __init__(self, text=FREE, outcome="ok", calendar=None):
        self.text, self.outcome, self.calendar, self.calls, self.windows = text, outcome, calendar, [], []

    def __call__(self, url, wait_for, browser, calendar_months=0, calendar_from=None):
        self.calls.append((url, browser))
        self.windows.append((calendar_from, calendar_months))
        ok = self.outcome == "ok"
        return LoadResult(self.outcome, self.text if ok else "", None, self.calendar if ok else None)


class LoaderTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, ENV)
        env.start()
        self.addCleanup(env.stop)
        self.storage = Storage(os.path.join(tmp.name, "r.db"))
        self.poller = Poller(self.storage, StaticRegistry(), today=lambda: date(2027, 1, 4))
        self.reports = []
        self.reader = FakeReader()

    def add(self, scope=SCOPE, label="Almhütte", check_in=date(2027, 7, 3), nights=7, guests=10, url=URL):
        result, dm, dk = self.poller.initial_scrape(scope, url, "json_ld", check_in,
                                                    check_in + timedelta(days=nights), guests)
        self.storage.add_listing(scope, label, url, "json_ld", check_in, check_in + timedelta(days=nights),
                                 guests, result, dm, dk)
        return result

    def add_rough(self, start, end, lengths, scope=SCOPE, label="Almhütte Sommer", url=URL, guests=10):
        self.storage.add_listing(scope, label, url, "json_ld", start, end, guests, ScrapeResult(title=label),
                                 None, None, lengths=lengths)

    def tick(self, now):
        return browser_sites.tick(self.storage, self.poller, now,
                                  lambda outcomes, asked, first: self.reports.append((outcomes, list(asked))),
                                  load=self.reader)

    def row(self, scope=SCOPE):
        return self.storage.list_listings(scope)[0]

    def test_add_has_no_price_yet(self):
        result = self.add()
        self.assertTrue(result.price_later)
        self.assertIsNone(result.total_price)

    def test_first_read_tells_the_price_once(self):
        self.add()
        self.assertEqual(self.tick(berlin(4, 10)), 1)
        self.assertEqual(self.reader.calls, [(URL + "?chkin=2027-07-03&chkout=2027-07-10&adults=10", "ordinary")])
        (outcomes, asked), = self.reports
        self.assertTrue(outcomes[0].changed)
        self.assertTrue(outcomes[0].first_read)
        row = self.row()
        self.assertEqual((row["total_price"], row["price_per_night"], row["available"]), (4228, 604, 1))
        self.assertEqual(row["guests_max"], 12)

    def test_at_most_one_load_an_hour_and_not_at_night(self):
        self.add()
        self.add(label="Villa", url=VILLA)
        self.tick(berlin(4, 10))
        self.assertEqual(self.tick(berlin(4, 10, 40)), 0)
        self.assertEqual(self.tick(berlin(4, 11, 0)), 1)
        self.assertEqual(len(self.reader.calls), 2)
        self.assertEqual(self.tick(berlin(5, 3)), 0)  # 03:00 is outside 07:00-23:00

    def test_fresh_answer_is_not_read_again_the_same_day(self):
        self.add()
        self.tick(berlin(4, 10))
        self.assertEqual(self.tick(berlin(4, 15)), 0)
        self.assertEqual(self.tick(berlin(5, 7)), 1)  # 21 h later: due again

    def test_two_chats_with_the_same_stay_share_one_load(self):
        self.add()
        self.add(scope="group:h")
        self.tick(berlin(4, 10))
        self.assertEqual(len(self.reader.calls), 1)
        self.assertEqual({o[0]["scope_id"] for o in self.reports[0][0] if o.changed}, {SCOPE, "group:h"})

    def test_nightly_check_keeps_the_answer_and_finds_no_change(self):
        self.add()
        self.tick(berlin(4, 10))
        changed, result = self.poller.poll_listing_row(self.row())
        self.assertFalse(changed)
        self.assertEqual(result.total_price, 4228)

    def test_booked_after_the_first_read_is_one_change(self):
        self.add()
        self.tick(berlin(4, 10))
        self.reader.text = NO_CHECK_IN.replace("p11203372", "p11203372")
        self.tick(berlin(5, 8))
        outcomes, _ = self.reports[-1]
        self.assertTrue(outcomes[0].changed)
        self.assertFalse(getattr(outcomes[0], "first_read", False))
        self.assertEqual(self.row()["available"], 0)

    def test_refused_switches_to_last_resort_at_the_next_check_and_keeps_values(self):
        self.add()
        self.tick(berlin(4, 10))
        self.reader.outcome = "refused"
        self.tick(berlin(5, 8))
        self.assertEqual(self.row()["total_price"], 4228)  # nothing changed for the chat
        self.assertEqual(len(self.reports), 1)
        self.reader.outcome = "ok"
        self.assertEqual(self.tick(berlin(5, 9)), 1)
        self.assertEqual(self.reader.calls[-1][1], "last_resort")

    def test_asked_stay_goes_first_and_the_chat_gets_the_answer(self):
        self.add()
        self.add(scope="group:h", label="Andere", check_in=date(2027, 7, 24))
        self.tick(berlin(4, 10))   # reads the first-added stay (both never read: earliest check-in)
        self.assertEqual(browser_sites.ask(self.storage, self.poller, self.row(SCOPE), SCOPE, berlin(4, 12)), "later")
        self.tick(berlin(4, 12))   # "Andere" was never read, but the asked stay goes first
        outcomes, asked = self.reports[-1]
        self.assertEqual(asked, [SCOPE])
        self.assertIn("chkin=2027-07-03", self.reader.calls[-1][0])

    def test_fresh_answer_needs_no_new_read_when_asked(self):
        self.add()
        self.tick(berlin(4, 10))
        self.assertIsNone(browser_sites.ask(self.storage, self.poller, self.row(), SCOPE, berlin(4, 10, 30)))

    def test_paused_site_loads_nothing_and_says_so(self):
        self.add()
        self.storage.update_site_state("fewo-direkt.de", paused_at=berlin(4, 9).isoformat())
        self.assertEqual(self.tick(berlin(4, 10)), 0)
        self.assertEqual(browser_sites.ask(self.storage, self.poller, self.row(), SCOPE, berlin(4, 10)), "paused")
        self.assertEqual(self.reader.calls, [])

    def test_stale_answer_is_a_failed_read(self):
        self.add()
        self.tick(berlin(4, 10))
        result = ScrapeResult()
        browser_sites.apply_answer(self.storage, URL, date(2027, 7, 3), date(2027, 7, 10), 10, result,
                                   berlin(7, 11))
        self.assertTrue(result.read_failed)

    def test_off_without_settings(self):
        self.add()
        with mock.patch.dict(os.environ, {"PAGE_READER_URL": ""}):
            self.assertEqual(self.tick(berlin(4, 10)), 0)
            result = ScrapeResult(total_price=5.0)
            browser_sites.apply_answer(self.storage, URL, date(2027, 7, 3), date(2027, 7, 10), 10, result,
                                       berlin(4, 10))
            self.assertEqual(result.total_price, 5.0)  # as before: the plain page read alone

    def test_past_stays_are_not_read(self):
        self.add(check_in=date(2027, 1, 2), nights=3)
        self.assertEqual(self.tick(berlin(4, 10)), 0)



def calendar(start, states, prices=None):
    """Days from `start`, one per character: f = free with a price, n = free, no arrival, s = free,
    selectable without a price, b = booked, a = am-unavailable, p = pm-unavailable."""
    days = []
    for n, code in enumerate(states):
        state = {"f": "available", "n": "available", "s": "available", "b": "unavailable",
                 "a": "am-unavailable", "p": "pm-unavailable"}[code]
        days.append({"date": (start + timedelta(days=n)).isoformat(), "state": state,
                     "selectable": code in "fsa", "price": (prices or 500) if code in "fa" else None})
    return days


class CalendarStayTest(unittest.TestCase):
    """browser_sites.FewoDirekt.read_calendar: a stay from the date picker (spec 011 calendar mode)."""

    START = date(2027, 10, 1)

    def read(self, states, nights=3, offset=0, **kwargs):
        days = calendar(self.START, states, **kwargs)
        return browser_sites.FewoDirekt.read_calendar(days, self.START + timedelta(days=offset), nights)

    def test_free_with_an_estimated_price(self):
        answer = self.read("ffff", prices=1065)
        self.assertEqual((answer.state, answer.outcome, answer.total_price, answer.price_estimated),
                         ("free", "answered", 3195.0, True))

    def test_nights_without_arrival_still_count_as_free(self):
        self.assertEqual(self.read("fnnf").state, "free")

    def test_a_booked_night_is_not_free(self):
        self.assertEqual(self.read("ffbf").state, "not_free")
        self.assertEqual(self.read("ffpf").state, "not_free")  # someone arrives on the third day

    def test_arrival_that_cannot_be_picked_is_not_free(self):
        self.assertEqual(self.read("nfff").state, "not_free")
        self.assertEqual(self.read("bfff").state, "not_free")

    def test_arrival_on_a_check_out_day_is_free(self):
        self.assertEqual(self.read("afff").state, "free")

    def test_departure_on_someone_s_arrival_day_is_free(self):
        self.assertEqual(self.read("fffp").state, "free")
        self.assertEqual(self.read("fffb").state, "not_free")

    def test_no_price_or_missing_days_are_unknown(self):
        self.assertEqual((self.read("sfff").state, self.read("sfff").outcome), ("unknown", "unclear"))
        self.assertEqual(self.read("fff").state, "unknown")
        self.assertEqual(browser_sites.FewoDirekt.read_calendar(None, self.START, 3).state, "unknown")

    def test_reads_the_stay_at_its_own_dates(self):
        self.assertEqual(self.read("bbffff", offset=2).state, "free")


class LiveCalendarTest(unittest.TestCase):
    """The Almhütte's calendar from the live load of 2026-12-31 11:51 (Saturday arrivals, bookings
    25-31 July and 8-28 August 2027; the page's exact total for 3-10 July was 4,203 €)."""

    def setUp(self):
        import json
        path = Path(__file__).with_name("testdata") / "fewo_direkt" / "calendar_almhuette_jul_dec_2027.json"
        self.days = json.loads(path.read_text())

    def read(self, y, m, d, nights):
        return browser_sites.FewoDirekt.read_calendar(self.days, date(y, m, d), nights)

    def test_saturday_week_is_free_at_about_the_page_s_total(self):
        answer = self.read(2027, 7, 3, 7)
        self.assertEqual((answer.state, answer.total_price, answer.price_estimated), ("free", 4200.0, True))

    def test_the_watched_august_stay_is_booked(self):
        self.assertEqual(self.read(2027, 8, 15, 14).state, "not_free")
        self.assertEqual(self.read(2027, 8, 14, 14).state, "not_free")

    def test_arrival_on_a_check_out_morning(self):
        self.assertEqual(self.read(2027, 7, 31, 7).state, "free")

    def test_two_weeks_into_a_booking_and_a_sunday_arrival_are_not_free(self):
        self.assertEqual(self.read(2027, 7, 17, 14).state, "not_free")
        self.assertEqual(self.read(2027, 10, 3, 7).state, "not_free")


class OneLoadTest(unittest.TestCase):
    """Spec 011 task 6: every stay's answer from one load (FewoDirekt.stay_answers, calendar_request)."""

    site = browser_sites.FewoDirekt()

    def october(self):
        import period
        states = "fffff" + "bbbbb" + "f" * 21 + "f"  # 1-5 free, 6-10 booked, 11 Oct - 1 Nov free
        return calendar(date(2027, 10, 1), states, prices=500), period.stays_for(date(2027, 10, 1),
                                                                               date(2027, 10, 31), (7,))

    def test_fr7_october_from_one_calendar(self):
        days, stays = self.october()
        self.assertEqual(len(stays), 24)
        answers = self.site.stay_answers(None, days, None, stays)
        not_free = [s[0].day for s, a in answers.items() if a.state == "not_free"]
        free = {s[0].day: a.total_price for s, a in answers.items() if a.state == "free"}
        self.assertEqual(not_free, list(range(1, 11)))
        self.assertEqual(sorted(free), list(range(11, 25)))
        self.assertEqual(set(free.values()), {3500.0})
        self.assertTrue(all(a.price_estimated for a in answers.values() if a.state == "free"))

    def test_fr12_dated_stay_gets_the_exact_total(self):
        stay = (date(2027, 7, 3), 7)
        days = calendar(date(2027, 7, 3), "ffffffff", prices=600)
        answer = self.site.stay_answers(FREE, days, stay, [stay, (date(2027, 7, 4), 3)])
        self.assertEqual((answer[stay].state, answer[stay].total_price, answer[stay].price_estimated),
                         ("free", 4228, False))

    def test_other_offers_and_old_price_are_never_the_total(self):
        self.assertIn("5.846\xa0€", FREE)  # "Der alte Preis war 5.846 €" and a discount line on the same page
        self.assertEqual(self.site.read_text(FREE, date(2027, 7, 3), 7).total_price, 4228)

    def test_text_not_free_beats_a_free_calendar(self):
        stay = (date(2027, 8, 21), 14)
        days = calendar(date(2027, 8, 21), "f" * 15)
        self.assertEqual(self.site.stay_answers(NO_CHECK_IN, days, stay, [stay])[stay].state, "not_free")
        minimum = "Deine Daten sind verfügbar\nMindestaufenthalt: 14 Nächte"
        self.assertEqual(self.site.stay_answers(minimum, days, stay, [stay])[stay].state, "not_free")

    def test_unclear_text_falls_back_to_the_calendar(self):
        stay = (date(2027, 7, 3), 7)
        days = calendar(date(2027, 7, 3), "ffffffff", prices=600)
        answer = self.site.stay_answers("Zum Hauptinhalt springen", days, stay, [stay])[stay]
        self.assertEqual((answer.state, answer.total_price, answer.price_estimated), ("free", 4200.0, True))

    def test_free_text_without_a_price_takes_the_calendar_estimate(self):
        stay = (date(2027, 7, 3), 7)
        days = calendar(date(2027, 7, 3), "ffffffff", prices=600)
        answer = self.site.stay_answers("Deine Daten sind verfügbar", days, stay, [stay])[stay]
        self.assertEqual((answer.state, answer.total_price, answer.price_estimated), ("free", 4200.0, True))

    def test_fr13_no_calendar_answers_only_the_dated_stay(self):
        stay, other = (date(2027, 7, 3), 7), (date(2027, 7, 10), 7)
        answers = self.site.stay_answers(FREE, None, stay, [stay, other])
        self.assertEqual((answers[stay].state, answers[other].state, answers[other].outcome),
                         ("free", "unknown", "unclear"))

    def test_calendar_request_covers_every_stay(self):
        stays = [(date(2027, 7, 3), 7), (date(2027, 9, 25), 14)]  # the last one leaves on 9 October
        self.assertEqual(self.site.calendar_request(stays), ("2027-07", 4))
        self.assertEqual(self.site.calendar_request([(date(2027, 1, 30), 7), (date(2029, 6, 1), 7)]), ("2027-01", 24))
        self.assertIsNone(self.site.calendar_request([]))



class RentalLoaderTest(LoaderTest):
    """Spec 011 task 10: fewo-direkt loads a rental, not a stay; one load answers every watch on it."""

    def setUp(self):
        super().setUp()
        self.reader.calendar = json.loads((HERE / "calendar_almhuette_jul_dec_2027.json").read_text())

    def answer(self, check_in, nights, url=URL):
        return self.storage.get_page_answer(url, check_in.isoformat(), nights, 10)

    def test_gentle_two_rentals_two_loads_a_day(self):
        self.add_rough(date(2027, 7, 1), date(2027, 9, 30), (7, 14))
        self.add_rough(date(2027, 7, 1), date(2027, 9, 30), (7, 14), label="Villa Sommer", url=VILLA)
        loads = [self.tick(berlin(4, hour)) for hour in range(7, 23)]
        self.assertEqual(sum(loads), 2)
        self.assertEqual(sum(self.tick(berlin(5, hour)) for hour in range(7, 23)), 2)  # again the next day

    def test_gentle_many_stays_one_load_no_two_within_an_hour(self):
        self.add_rough(date(2027, 7, 1), date(2027, 12, 31), (7, 14))  # about 330 stays
        self.add(label="Villa", url=VILLA)
        times = [berlin(4, 7, m) for m in range(0, 60, 5)] + [berlin(4, 8, m) for m in range(0, 60, 5)]
        loads = [(t, self.tick(t)) for t in times]
        done = [t for t, n in loads if n]
        self.assertEqual(len(done), 2)
        self.assertGreaterEqual(done[1] - done[0], timedelta(hours=1))
        self.assertEqual(self.tick(berlin(4, 23, 30)), 0)

    def test_fr7_every_stay_of_the_watch_answered_from_one_load(self):
        self.add_rough(date(2027, 7, 1), date(2027, 8, 31), (7, 14))
        self.assertEqual(self.tick(berlin(4, 10)), 1)
        self.assertEqual(len(self.reader.calls), 1)
        self.assertEqual(self.reader.windows, [("2027-07", 2)])
        self.assertEqual(self.answer(date(2027, 7, 3), 7)["state"], "free")
        self.assertEqual(self.answer(date(2027, 8, 15), 14)["state"], "not_free")  # booked 8-28 August
        self.assertEqual(self.answer(date(2027, 7, 4), 7)["state"], "not_free")    # no arrival on a Sunday
        estimated = self.answer(date(2027, 7, 31), 7)
        self.assertEqual((estimated["state"], estimated["price_estimated"]), ("free", 1))
        self.assertEqual(self.storage.get_calendar(URL, browser_sites.ANY_GUESTS)[1],
                         berlin(4, 10).isoformat(timespec="seconds"))

    def test_one_watcher_per_house_across_groups_guests_and_links(self):
        """2026-12-31 (user): one load per house a day, whatever groups, trips, guest counts and
        link spellings watch it."""
        self.add()                                                      # group 1: 3-10 July, 10 guests
        self.add(scope="group:h", check_in=date(2027, 10, 2), guests=8,
                 url=URL + "?chkin=2027-10-02&chkout=2027-10-09&adults=8")  # group 2: October, 8 guests
        self.add_rough(date(2027, 9, 1), date(2027, 9, 30), (7,), scope="group:r", guests=6,
                       url=URL.replace("https://www.", "https://") + "/")
        self.assertEqual(sum(self.tick(berlin(4, hour)) for hour in range(7, 23)), 1)
        self.assertEqual(len(self.reader.calls), 1)
        self.assertEqual(self.reader.windows, [("2027-07", 4)])         # July to October, every watch
        self.assertIn("chkin=2027-07-03&chkout=2027-07-10&adults=10", self.reader.calls[0][0])
        self.assertEqual(self.answer(date(2027, 7, 3), 7)["price_estimated"], 0)   # the dated stay: exact
        october = self.storage.get_page_answer(URL + "?chkin=2027-10-02&chkout=2027-10-09&adults=8",
                                               "2027-10-02", 7, 8)
        self.assertEqual((october["state"], october["price_estimated"]), ("free", 1))
        september = self.storage.get_page_answer(URL.replace("https://www.", "https://") + "/", "2027-09-04", 7, 6)
        self.assertEqual(september["state"], "free")
        self.assertEqual(self.tick(berlin(5, 7)), 1)                    # again once the next day

    def test_house_key_ignores_link_spelling(self):
        site = browser_sites.FewoDirekt()
        keys = {site.house(u) for u in (URL, URL + "?adults=2", URL + "/", URL.replace("www.", ""),
                                        URL.replace("ferienwohnung-ferienhaus", "de-de/ferienwohnung"))}
        self.assertEqual(len(keys), 1)
        self.assertNotEqual(site.house(URL), site.house(VILLA))

    def test_fr12_exact_and_rough_on_one_rental_share_the_load(self):
        self.add()  # exact 3-10 July
        self.add_rough(date(2027, 7, 1), date(2027, 8, 31), (7,), scope="group:h")
        self.tick(berlin(4, 10))
        self.assertEqual(len(self.reader.calls), 1)
        self.assertIn("chkin=2027-07-03&chkout=2027-07-10", self.reader.calls[0][0])  # never answered, earliest
        row = self.row()
        self.assertEqual((row["total_price"], row["available"]), (4228, 1))  # exact total from the text
        self.assertEqual(self.tick(berlin(4, 15)), 0)
        self.assertEqual(self.tick(berlin(5, 7)), 1)  # once a day

    def test_watch_added_after_today_s_load_needs_no_load(self):
        self.add()
        self.tick(berlin(4, 10))
        self.add_rough(date(2027, 9, 1), date(2027, 9, 30), (7,), scope="group:h")
        self.assertEqual(self.tick(berlin(4, 12)), 0)
        self.assertEqual(len(self.reader.calls), 1)
        self.assertEqual(self.answer(date(2027, 9, 4), 7)["state"], "free")   # a Saturday in September
        self.assertEqual(self.answer(date(2027, 9, 5), 7)["state"], "not_free")

    def test_asked_rental_first_then_never_read_then_oldest(self):
        self.add()
        self.tick(berlin(4, 10))
        self.add(label="Villa", url=VILLA, scope="group:h")
        self.assertEqual(browser_sites.ask(self.storage, self.poller, self.row(), SCOPE, berlin(4, 12)), "later")
        self.tick(berlin(4, 12))
        self.assertIn("p11203372", self.reader.calls[-1][0])  # asked beats never read
        self.tick(berlin(4, 13))
        self.assertIn("p5063037", self.reader.calls[-1][0])

    def test_dated_stay_order(self):
        self.add_rough(date(2027, 7, 1), date(2027, 8, 31), (7,))
        rental = next(iter(browser_sites.rentals_of(self.storage, self.poller, browser_sites.FewoDirekt(),
                                                    date(2027, 1, 4)).values()))
        july3, july31, july4 = (rental.stays[(URL, d, 7, 10)] for d in ("2027-07-03", "2027-07-31", "2027-07-04"))
        free = lambda price: {"read_at": "x", "state": "free", "price_estimated": 1, "total_price": price}  # noqa
        answers = {key: {"read_at": "x", "state": "not_free"} for key in rental.stays}
        pick = lambda: browser_sites.dated_stay(self.storage, rental, answers, berlin(4, 10))  # noqa: E731
        self.assertEqual(pick().check_in, date(2027, 7, 1))  # nothing known: the earliest
        self.storage.save_calendar(URL, browser_sites.ANY_GUESTS, self.reader.calendar, berlin(4, 9))
        self.assertEqual(pick(), july3)  # the earliest the calendar allows an arrival on
        answers[july31.key], answers[july3.key] = free(4375.0), free(4200.0)
        self.assertEqual(pick(), july3)  # the cheapest free one
        self.storage.add_stay_change(rental.rows[0]["id"], "2027-07-31", 7, "free", 4375.0, True, berlin(4, 9))
        self.assertEqual(pick(), july31)  # just became free
        answers[july4.key] = {}
        self.assertEqual(pick(), july4)  # never answered
        answers[july3.key] = {**answers[july3.key], "asked_scope": SCOPE, "asked_at": "y"}
        self.assertEqual(pick(), july3)  # asked by hand

    def test_no_calendar_answers_the_dated_stay_and_counts_tries(self):
        self.reader.calendar = None
        self.add()  # exact 3-10 July goes first among the never answered
        self.add_rough(date(2027, 7, 1), date(2027, 7, 31), (7,), scope="group:h")
        self.tick(berlin(4, 10))
        self.assertEqual(self.answer(date(2027, 7, 3), 7)["total_price"], 4228)
        other = self.answer(date(2027, 7, 10), 7)
        self.assertEqual((other["read_at"], other["tries"]), (None, 1))

    def test_fr14_refused_load_answers_nothing(self):
        self.add_rough(date(2027, 7, 1), date(2027, 7, 31), (7,))
        self.reader.outcome = "refused"
        self.tick(berlin(4, 10))
        self.assertIsNone(self.answer(date(2027, 7, 3), 7))
        self.assertEqual(self.storage.get_calendar(URL, 10), ([], None))


if __name__ == "__main__":
    unittest.main()
