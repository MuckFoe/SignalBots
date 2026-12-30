# 011 – Rental watch for a rough period: notes

## Where it stands (2026-12-31)

- Tasks 1 and 2 are done. **Task 3 (the trial) is done: go** (see "Trial result"
  below). Tasks 4–20: see "What is left".
- fewo-direkt reading is live on `main` through spec 015 (page reading in
  tiers): the spec 007 watcher reads both watched rentals with the page reader
  on the Mac mini. Spec 015 tasks 10 and 11 wait for this spec's stays table.
- The festival bot (spec 010) is on the branch `feature/festival-bot`, pushed,
  not deployed.

## What is left (2026-12-31)

tasks.md was written before spec 015 and the spec 007 watcher read fewo-direkt.
Since then some tasks are partly done, and the trial changed the pace.

**Questions for the user (no answer yet):**

- ~~**Pace.**~~ **Decided 2026-12-31: the user accepts the slow full check.**
  Spec "Gentle", plan and task 10 now follow spec 015's caps. Was: the spec's
  "Gentle" rule (100 loads a day, at least 5 minutes apart) is refused by fewo-direkt. Twelve loads an hour got 429s, and one an hour worked.
  Spec 015 caps an ordinary load at one per site an hour, 07:00–23:00, so about
  17 a day, plus at most 6 last-resort loads. That changes how long a full check takes:
  October, 7 nights, both rentals = 48 stays, about 3 days. The third quarter
  with 7 and 14 nights, both rentals = about 330 stays, about 3 weeks. Decide:
  accept the slow full check, limit how long a period may be, or check fewer
  arrival days (e.g. only the house's arrival weekday). FR7, "Gentle" and task
  10 change with the answer.
- **Booked wording.** FR8 ("probably booked") needs one, and the trial found none.
  "kein Check-in möglich" may mean booked, or only "no arrival that day". A
  minimum-stay wording is missing too. Find them with a few loads on other
  dates (within the reader's caps) before task 6 is finished.
- **`RENTAL_OPERATOR_NUMBER`** is not set on the server, so pause alerts (spec
  015 FR11) only go to the log. The user names the number.

**Tasks, with what already exists:**

| Task | State |
|---|---|
| 4 period rules, stays | open, no overlap — **started 2026-12-31** |
| 5 tables, storage | open. Spec 015's `reads` table replaces the planned `page_loads`; `page_answers` holds answers per stay and may become or feed `stays` |
| 6 fewo-direkt adapter | mostly done: `browser_sites.FewoDirekt` (dated link, free/not free, price, facts) with `testdata/fewo_direkt/`. Open: booked and minimum-stay texts, the "price in other offers" check |
| 7 LLM any schema | open |
| 8 free text by LLM | open, after 4 and 7 |
| 9 any site for one stay | partly: fewo-direkt goes through `browser_sites`; HomeToGo `check_stay` and the FR18 registry flag still open |
| 10 next stay, pace | partly: `browser_sites.next_stay` and spec 015's caps. Open: rough watches, never-answered first, the pace question above |
| 11 move stored rentals | partly: the watcher reads them already; the adapter id is still `hometogo` with "Could not detect rental id" from the nightly run |
| 12–18 | open |
| 19 specs, changelog | open; also spec 015 tasks 10–12 |
| 20 deploy | `PAGE_READER_URL`/`TOKEN` are already in the server's `.env` |

Spec 015 tasks 10 and 11 wait for this spec's stays (task 5 and 10).
Task 6 uses `HouseRentalTracker/testdata/fewo_direkt/` instead of a new
`fixtures/` folder.

## Trial result (runs 1–4, 2026-12-29 and 2026-12-30)

- **Runs 1–3 (2026-12-29):** loads 5 minutes apart. Each was refused (HTTP 429)
  within 2–3 loads. Twelve loads an hour is too fast for fewo-direkt.
- **Run 4 (2026-12-30):** one load an hour from 09:16 (`TRIAL_MIN_GAP_MINUTES=60`),
  stays of 7 or 14 nights, 10 guests, both rentals. The user shortened it to end
  at 21:00: **12 of 30 loads, all 12 clear, no refusal**, 3.7–4.4 s each.
  - 7 × "Deine Daten sind verfügbar" with "Der aktuelle Preis beträgt … €" (free).
  - 5 × "An diesem Tag ist in der Unterkunft kein Check-in möglich" (not free).
  - No booked or minimum-stay wording turned up.
- **Go rule as applied:** the user's shortening replaces "27 of 30" with "every
  load clear and no refusal", met by 12 of 12. The pace that works is one
  ordinary load per site an hour, which spec 015 caps; the planned 100 loads a
  day are not possible.
- **After the switch to the spec 015 reader (2026-12-30 21:02):** the rental bot's
  first read, 21:59, Almhütte 15–29 August 2027, answered "not free". The
  tier-3 test (spec 015 task 13) at 22:35, p11203372 2027-07-03, 7 nights, 10
  adults: `ok`, free at 4.203 € (the trial saw 4.228 € that morning), 9 s; a
  request without the token got HTTP 401.
- Raw texts on the mini: `~/page-reader-trial/2026-12-30-091642/`, tier-3 reply
  `~/page-reader/next/tier3_reply.txt`.

## What was found on 2026-12-28

- **Both live rentals were never read.** Almhütte Bellamonte (`p11203372`) and
  Villa Baronessa (`p5063037`), 15–29 August 2027, 10 guests, are stored with
  the HomeToGo adapter and the error "Could not detect rental id in URL".
  fewo-direkt is wrongly in that adapter's host list. Task 11 repairs this.
- **The plain page and the bot's headless Chromium give no booking data.** With
  the headless one, the three data requests seen were answered with 429.
- **A normal visible Chrome works**, driven by a script, without any disguise:
  one load from the MacBook, one through the reader there, one on the mini.
- **The calendar does not mark booked days.** Only a link with dates gets an
  answer: `?chkin=2027-10-02&chkout=2027-10-09&adults=10`.
- Wordings known so far:

  | Page says | Meaning |
  |---|---|
  | "Deine Daten sind verfügbar", then "Der aktuelle Preis beträgt 9.984 €." | free, total price |
  | "An diesem Tag ist in der Unterkunft kein Check-in möglich. …" | not free; seen for 14–28 and 15–29 August 2027. Unclear whether booked or no arrival day |

## HomeToGo check (2026-12-28)

Casamundo rental `950127ede8c77b30` (link from the user), 14 nights, 8 persons,
`/booking/checkout/availabilityCheck/<id>?arrival=…&duration=14&persons=8&_format=json`,
7 seconds between calls:

| Arrival | HTTP | `isAvailable` | `ppnEur` |
|---|---|---|---|
| 2027-08-07 | 200 | true | 364 |
| 2027-08-14 | 200 | true | 374 |
| 2027-08-21 | 200 | true | 386 |

- Clear answers, no refusal, no rate limit. The API still works as the bot uses it.
- `priceDetails` answers `price_not_available` (`hasErrors: true`) for these
  dates. The price must come from `ppnEur` in the availability answer (times
  nights); the total on the site (5.228 €) includes fees. Task 9 should not rely
  on `priceDetails`.
- Not seen: a "not free" answer. None of the three stays was booked. Look for one
  on other dates before task 9.

## Decisions by the user

- Alerts both when a stay is gone and when it is free again.
- Stay length is always asked; several lengths are allowed.
- Months, parts of months, several months and quarters. The AI reads free text,
  and the bot asks whether it understood correctly.
- Arrival and departure both fall in the period.
- Pages are read all day at random times.
- Every site is asked for exact stays worked out from period and lengths.
- fewo-direkt must work, with a real browser.
- fewo-direkt's terms: Claude has not read them and said so; the user said to
  start the trial.

**Fixed limit:** no solving or evading of bot checks, no stealth. On a refusal
the reading stops and the user decides (FR14).

## Set up on the Mac mini

- Chrome 159, installed from dl.google.com; signature and notarization checked.
- `~/page-reader`: reader, trial script, `.venv`, `token` (never in git),
  `stays.csv` with the 30 trial stays. LaunchAgent `local.page-reader`. Since
  2026-12-30 21:02 it runs the spec 015 reader on `192.168.178.109:8765` (token
  required); the trial's files are in `before-015/`.
- About 12 GB of disk space were free.

## Small differences from tasks.md

- Task 2 also has a test file, `macmini/page-reader/test_trial.py`.
- The trial spreads its 30 loads over what is left of the day, so it does not
  test the full pace of 100 loads a day. Watch for refusals in the first days
  after the release.

## Running the tests

Python 3.10 or newer with `HouseRentalTracker/requirements.txt` installed (the
system Python on the MacBook is 3.9). On 2026-12-28 the reader and trial had 27
passing tests, the rental bot 41 (1 skipped).
