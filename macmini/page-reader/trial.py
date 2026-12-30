"""One-day trial: does fewo-direkt keep answering at the planned pace? (spec 011, step 0)

    python trial.py stays.csv [output folder]

Reads every stay once through the page reader on this machine: at random times between 07:00 and
23:00, at least TRIAL_MIN_GAP_MINUTES apart (default 5), spread over what is left of the day; loads that
don't fit go on the next day. Stops at the first refusal.
stays.csv has one stay per line: link,check-in (YYYY-MM-DD),nights,guests. Lines with # are skipped.
Writes results.csv and one text file per stay to a new folder (default: ~/page-reader-trial).
"""

from __future__ import annotations

import csv
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Europe/Berlin")
FIRST_HOUR, LAST_HOUR = 7, 23
MIN_GAP = int(os.getenv("TRIAL_MIN_GAP_MINUTES", "") or 5) * 60
# Wordings known so far. A page without them is saved anyway: that is how we learn the others.
WORDINGS = ["Deine Daten sind verfügbar", "kein Check-in möglich", "Mindestaufenthalt"]
COLUMNS = ["number", "time", "url", "check_in", "nights", "guests", "outcome", "refused_requests", "matched", "seconds"]


@dataclass(frozen=True)
class Stay:
    url: str
    check_in: str
    nights: int
    guests: int

    def link(self) -> str:
        leave = date.fromisoformat(self.check_in) + timedelta(days=self.nights)
        return f"{self.url.split('?')[0]}?chkin={self.check_in}&chkout={leave.isoformat()}&adults={self.guests}"


def read_stays(path: Path) -> list[Stay]:
    stays = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            url, check_in, nights, guests = (part.strip() for part in line.split(","))
            stay = Stay(url, date.fromisoformat(check_in).isoformat(), int(nights), int(guests))
            if stay.nights < 1 or stay.guests < 1:
                raise ValueError("nights and guests must be at least 1")
        except ValueError as exc:
            raise SystemExit(f"{path}, line {number}: {exc}")
        stays.append(stay)
    if not stays:
        raise SystemExit(f"{path} has no stays.")
    return stays


def new_folder(base: Path) -> Path:
    base = base.expanduser().resolve()
    if any((folder / ".git").exists() for folder in (base, *base.parents)):
        raise SystemExit(f"{base} is inside a git repository. Choose a folder outside.")
    folder = base / datetime.now().strftime("%Y-%m-%d-%H%M%S")
    folder.mkdir(parents=True)
    return folder


def _at(day: date, hour: int) -> float:
    return datetime(day.year, day.month, day.day, hour, tzinfo=ZONE).timestamp()


def next_load(now: float, last: float | None, loads_left: int, rng: random.Random) -> float:
    """Time of the next load. Timestamps throughout, so clock changes can't shorten a gap."""
    when = now
    if last is not None:
        day_left = _at(datetime.fromtimestamp(now, ZONE).date(), LAST_HOUR) - now
        when = max(now + day_left / loads_left * rng.uniform(0.5, 1.5), last + MIN_GAP)
    local = datetime.fromtimestamp(when, ZONE)
    if local.hour < FIRST_HOUR:
        return _at(local.date(), FIRST_HOUR) + rng.uniform(0, MIN_GAP)
    if local.hour >= LAST_HOUR:
        return _at(local.date() + timedelta(days=1), FIRST_HOUR) + rng.uniform(0, MIN_GAP)
    return when


def run(stays: list[Stay], read, folder: Path, now, sleep, rng: random.Random) -> None:
    last = None
    outcomes: Counter = Counter()
    with open(folder / "results.csv", "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, COLUMNS)
        writer.writeheader()
        for number, stay in enumerate(stays, start=1):
            sleep(max(0.0, next_load(now(), last, len(stays) - number + 1, rng) - now()))
            last = now()
            answer = read(stay)
            matched = next((wording for wording in WORDINGS if wording in answer["text"]), "")
            when = datetime.fromtimestamp(last, ZONE).isoformat(timespec="seconds")
            writer.writerow({
                "number": number, "time": when, "url": stay.url, "check_in": stay.check_in, "nights": stay.nights,
                "guests": stay.guests, "outcome": answer["outcome"], "refused_requests": answer["refused_requests"],
                "matched": matched, "seconds": answer["seconds"],
            })
            file.flush()  # a stopped run keeps what it has
            (folder / f"{number:02}.txt").write_text(f"{stay.link()}\n\n{answer['text']}", encoding="utf-8")
            outcomes["known wording" if answer["outcome"] == "ok" and matched else answer["outcome"]] += 1
            print(f"{when}  {number}/{len(stays)}  {answer['outcome']}  {matched or 'no known wording'}", flush=True)
            if answer["outcome"] == "refused":
                print("The site refused. Stopping.", flush=True)
                break
    print(f"Done: {dict(outcomes)}. Results in {folder}", flush=True)


def reader_client(address: str, token: str):
    def read(stay: Stay) -> dict:
        body = json.dumps({"url": stay.link(), "wait_for": WORDINGS, "timeout": 25}).encode()
        request = urllib.request.Request(f"{address}/read", body, {"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 401):  # our mistake: every further load would fail the same way
                raise SystemExit(f"The page reader answered {exc.code}: check the token and stays.csv.")
            return {"outcome": "error", "refused_requests": 0, "text": f"page reader: HTTP {exc.code}", "seconds": 0}
        except OSError as exc:
            return {"outcome": "error", "refused_requests": 0, "text": f"page reader: {exc}", "seconds": 0}
    return read


def main() -> None:
    if len(sys.argv) not in (2, 3):
        raise SystemExit(__doc__)
    stays = read_stays(Path(sys.argv[1]))
    token_file = Path(os.getenv("PAGE_READER_TOKEN_FILE", "") or Path(__file__).with_name("token"))
    if not token_file.is_file():
        raise SystemExit(f"No token file at {token_file}. See README.md.")
    address = f"http://127.0.0.1:{os.getenv('PAGE_READER_PORT', '') or 8765}"
    try:
        urllib.request.urlopen(f"{address}/health", timeout=5).close()
    except OSError as exc:
        raise SystemExit(f"The page reader does not answer at {address}: {exc}")
    folder = new_folder(Path(sys.argv[2] if len(sys.argv) == 3 else "~/page-reader-trial"))
    run(stays, reader_client(address, token_file.read_text().strip()), folder, time.time, time.sleep, random.Random())


if __name__ == "__main__":
    main()
