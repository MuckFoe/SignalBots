# 011 – Rental watch for a rough period: notes

## Where it stands (2026-12-28, evening)

- Spec and plan are approved by the user. Tasks 1 and 2 are done, **task 3 (the
  trial) is waiting to run**, tasks 4–20 are not started.
- The rental bot itself is unchanged. Nothing is deployed.
- On the branch `feature/rental-rough-period`, not on `main`: this folder, `macmini/page-reader/`, one row in
  `specs/README.md`. The six `sdd-*` skills in `.claude/skills/` are untracked
  too and belong to no feature.
- The festival bot (spec 010) is on the branch `feature/festival-bot`, pushed,
  not deployed. `main` no longer contains it, so a rental deploy leaves it out.

## Pick up here

1. **Read the trial.** On the Mac mini: `~/page-reader/trial.log`, results in the
   newest folder in `~/page-reader-trial/` (`results.csv`, one text file per
   stay). The folder `2026-12-28-163930` is only a one-load test. The trial was
   set for 2026-12-29 07:00 and ends by 23:00. If the log still says "waiting",
   or the mini was restarted, it has to be started again (README there).
2. **Decide go or no-go** by task 3: at least 27 of 30 clear answers, no refusal,
   and a known wording for a booked stay. `matched` in `results.csv` only knows
   two wordings, so count by reading the texts, not that column.
3. ~~Check HomeToGo~~ Done 2026-12-28, see "HomeToGo check" below. Still open:
   one "not free" answer from HomeToGo, for task 9.
4. Save the shortened page texts as fixtures, write the result here, tick task 3.
5. On go, continue with wave 4 (tasks 4–7).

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
  `stays.csv` with the 30 trial stays. LaunchAgent `local.page-reader`, answers
  on `127.0.0.1:8765` only. It came back by itself after a restart.
- For the bot, `PAGE_READER_HOST` must become the mini's home network address.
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
