"""Speed test (2026-12-31): Patchright loads at shrinking gaps, outside the bot's 07-23 window.

Gaps in minutes from SPEED_GAPS (default 30,20,15,10,5), LOADS_PER_STEP loads each (default 4).
Stops at the first refusal and at STOP_AT (default 06:45 Berlin). Does not touch loads.json.
Results: ~/page-reader-speed/<start>/results.csv, one text per load, and speed.log.
"""
import csv, os, sys, time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path.home() / "page-reader"))
import reader  # noqa: E402

BERLIN = ZoneInfo("Europe/Berlin")
GAPS = [int(g) for g in os.getenv("SPEED_GAPS", "30,20,15,10,5").split(",")]
PER_STEP = int(os.getenv("LOADS_PER_STEP", "4"))
STOP_AT = os.getenv("STOP_AT", "06:45")
WORDINGS = ["Deine Daten sind verfügbar", "kein Check-in möglich", "Mindestaufenthalt", "nicht verfügbar"]


def stays():
    out = []
    for line in (Path.home() / "page-reader" / "stays.csv").read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            url, check_in, nights, guests = line.split(",")
            out.append((url, check_in, int(nights), int(guests)))
    return out


def link(url, check_in, nights, guests):
    from datetime import date, timedelta
    start = date.fromisoformat(check_in)
    return f"{url}?chkin={start}&chkout={start + timedelta(days=nights)}&adults={guests}"


def main():
    now = datetime.now(BERLIN)
    folder = Path.home() / "page-reader-speed" / now.strftime("%Y-%m-%d-%H%M%S")
    folder.mkdir(parents=True)
    log = (folder / "speed.log").open("a", buffering=1)
    stop_h, stop_m = map(int, STOP_AT.split(":"))
    plan = [g for g in GAPS for _ in range(PER_STEP)]
    pool = stays()
    with (folder / "results.csv").open("w", newline="", buffering=1) as f:
        w = csv.writer(f)
        w.writerow(["number", "time", "gap_min", "url", "check_in", "nights", "outcome", "refused_requests", "matched", "seconds"])
        for n, gap in enumerate(plan, 1):
            if n > 1:
                time.sleep(gap * 60)
            t = datetime.now(BERLIN)
            if (t.hour, t.minute) >= (stop_h, stop_m) and t.hour < 12:
                log.write(f"{t.isoformat(timespec='seconds')}  stop: {STOP_AT} reached\n")
                break
            url, check_in, nights, guests = pool[(n - 1) % len(pool)]
            r = reader.read_page(reader.open_patchright, link(url, check_in, nights, guests), WORDINGS, 25)
            text = r.get("text") or ""
            matched = next((x for x in WORDINGS if x in text), "")
            (folder / f"{n:02d}.txt").write_text(text)
            w.writerow([n, t.isoformat(timespec="seconds"), gap if n > 1 else 0, url, check_in, nights,
                        r["outcome"], r["refused_requests"], matched, r["seconds"]])
            log.write(f"{t.isoformat(timespec='seconds')}  {n}/{len(plan)}  gap {gap if n > 1 else 0} min  "
                      f"{r['outcome']}  refused {r['refused_requests']}  {matched or '-'}  {r['seconds']} s\n")
            if r["outcome"] == "refused" or r["refused_requests"]:
                log.write("stop: refused\n")
                break
            if r["outcome"] == "error":
                log.write("note: error (not a refusal), going on\n")
    log.write(f"{datetime.now(BERLIN).isoformat(timespec='seconds')}  done\n")


if __name__ == "__main__":
    main()
