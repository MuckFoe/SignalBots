# 011 – Rental watch for a rough period: notes

## Where it stands (2026-12-31)

- Tasks 1 and 2 are done. **Task 3 (the trial) is done: go** (see "Trial result"
  below). Tasks 4–20 are not started.
- fewo-direkt reading is live on `main` through spec 015 (page reading in
  tiers): the spec 007 watcher reads both watched rentals with the page reader
  on the Mac mini. Spec 015 tasks 10 and 11 wait for this spec's stays table.
- The festival bot (spec 010) is on the branch `feature/festival-bot`, pushed,
  not deployed.

## Pick up here

1. Look for a **booked** wording (FR8 needs it) and a minimum-stay wording: the
   trial found neither. "kein Check-in möglich" may mean booked or "no arrival
   that day"; a stay with an allowed arrival day inside a booked week would tell.
2. Wave 4 (tasks 4–7). Task 6 can use `HouseRentalTracker/testdata/fewo_direkt/`
   (`free.txt`, `no_check_in.txt`) instead of a new `fixtures/` folder.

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
