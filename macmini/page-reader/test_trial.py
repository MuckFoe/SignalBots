"""Tests for the trial script (spec 011, task 2). Fake clock, fake reader."""

import csv
import random
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import trial

URL = "https://www.fewo-direkt.de/ferienwohnung-ferienhaus/p1"


class Clock:
    def __init__(self, *when):
        self.time = datetime(*when, tzinfo=trial.ZONE).timestamp()

    def now(self):
        return self.time

    def sleep(self, seconds):
        assert seconds >= 0
        self.time += seconds

    def local(self, stamp):
        return datetime.fromtimestamp(stamp, trial.ZONE)


def stays(count):
    return [trial.Stay(URL, "2027-10-02", 7, 10) for _ in range(count)]


class TrialTest(unittest.TestCase):
    def run_trial(self, clock, count, outcomes=None, seed=1):
        loads = []

        def read(stay):
            loads.append(clock.now())
            clock.sleep(6)
            outcome = outcomes[len(loads) - 1] if outcomes else "ok"
            return {"outcome": outcome, "refused_requests": 0, "text": "Deine Daten sind verfügbar", "seconds": 6}

        with tempfile.TemporaryDirectory() as folder:
            trial.run(stays(count), read, Path(folder), clock.now, clock.sleep, random.Random(seed))
            with open(Path(folder) / "results.csv", encoding="utf-8") as file:
                rows = list(csv.DictReader(file))
            texts = sorted(path.name for path in Path(folder).glob("*.txt"))
        return loads, rows, texts

    def test_pace_and_hours(self):
        starts = [(2027, 1, 11, 7, 0), (2027, 1, 11, 5, 0), (2027, 1, 11, 22, 30), (2027, 3, 27, 20, 0), (2027, 10, 30, 20, 0)]
        for start in starts:  # the last two run into the clock changes
            for seed in range(20):
                clock = Clock(*start)
                loads, rows, texts = self.run_trial(clock, 30, seed=seed)
                self.assertEqual((len(loads), len(rows), len(texts)), (30, 30, 30))
                for before, after in zip(loads, loads[1:]):
                    self.assertGreaterEqual(after - before, 300)
                for load in loads:
                    self.assertTrue(7 <= clock.local(load).hour < 23, clock.local(load))

    def test_a_morning_start_is_spread_over_the_day(self):
        clock = Clock(2027, 1, 11, 7, 0)
        loads, _, _ = self.run_trial(clock, 30)
        self.assertGreater(loads[-1] - loads[0], timedelta(hours=8).total_seconds())
        self.assertGreater(len({round(b - a) for a, b in zip(loads, loads[1:])}), 20)

    def test_stops_at_the_first_refusal(self):
        loads, rows, _ = self.run_trial(Clock(2027, 1, 11, 9, 0), 30, ["ok", "error", "refused"])
        self.assertEqual(len(loads), 3)
        self.assertEqual([row["outcome"] for row in rows], ["ok", "error", "refused"])

    def test_row_says_which_wording_matched(self):
        _, rows, _ = self.run_trial(Clock(2027, 1, 11, 9, 0), 1)
        self.assertEqual(rows[0]["matched"], "Deine Daten sind verfügbar")
        self.assertEqual((rows[0]["check_in"], rows[0]["nights"], rows[0]["guests"]), ("2027-10-02", "7", "10"))


class InputTest(unittest.TestCase):
    def test_dated_link(self):
        self.assertEqual(trial.Stay(URL + "?old=1", "2027-10-28", 7, 10).link(), URL + "?chkin=2027-10-28&chkout=2027-11-04&adults=10")

    def test_reads_stays_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "stays.csv"
            path.write_text(f"# comment\n\n{URL},2027-10-02,7,10\n")
            self.assertEqual(trial.read_stays(path), [trial.Stay(URL, "2027-10-02", 7, 10)])
            for bad in ("", f"{URL},2.10.2027,7,10\n", f"{URL},2027-10-02,7\n", f"{URL},2027-10-02,0,10\n"):
                path.write_text(bad)
                with self.assertRaises(SystemExit):
                    trial.read_stays(path)

    def test_results_never_go_into_a_git_folder(self):
        with self.assertRaises(SystemExit):
            trial.new_folder(Path(__file__).parent)


if __name__ == "__main__":
    unittest.main()
