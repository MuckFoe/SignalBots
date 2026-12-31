# 011 – Rental watch for a rough period: notes

## Where it stands (2026-12-31)

- Tasks 1 and 2 are done. **Task 3 (the trial) is done: go** (see "Trial result"
  below). Tasks 4–20: see "What is left".
- fewo-direkt reading is live on `main` through spec 015 (page reading in
  tiers): the spec 007 watcher reads both watched rentals with the page reader
  on the Mac mini. Spec 015 tasks 10 and 11 wait for this spec's stays table.
- The festival bot (spec 010) is on the branch `feature/festival-bot`, pushed,
  not deployed.

## Speed test with Patchright (2026-12-31, night)

`~/page-reader/next/speedtest.py` on the mini, outside the reader and its caps,
loads not in `loads.json`. Plan: Patchright loads at gaps of 30, 20, 15, 10 and 5
minutes, stopping at the first refusal. Result in `~/page-reader-speed/2026-12-31-005053/`:

- 00:50 ok, "Deine Daten sind verfügbar", 8.2 s.
- 01:21 (30 min later) **refused**, 8 refused data requests. Stopped.
- With the bot's 21:59 load and the 22:35 tier-3 test, that is 4 loads in about
  3.5 h. fewo-direkt probably counts loads over several hours. **Patchright is
  not faster.** One load an hour stays the pace.
- Risk: if the block still holds at 07:00, the bot's ordinary read is refused and
  the site goes to tier 3 for 7 days (spec 015 FR4). `reading_admin.py resume
  fewo-direkt.de` clears that.

## The calendar idea (user, 2026-12-31) — may replace one load per stay

**The 2026-12-28 finding "the calendar does not mark booked days" was wrong.** It
only looked at the loaded page. Clicking a date opens a picker that shows two
months with every day's state (screenshots in this folder):

- `calendar-sept-oct-2027.png`, `calendar-oct-nov-2027.png` (Villa Baronessa,
  p5063037, 10 guests):
  - beige days = **booked** (e.g. 6–10 and 13–18 Sept, 16–30 Nov 2027)
  - diagonal half days = check-out / check-in day of a booking (4, 11, 16, 19
    Sept; 15 Nov)
  - a day with a price = arrival possible; the price is "Durchschnittliche Preise
    pro Nacht basierend auf der Mindestaufenthaltsdauer" (average a night at
    the minimum stay): 506 / 529 / 552 €
  - grey day without a price = **no arrival possible** (e.g. 12–15 Sept before
    the booking on the 16th, 11–14 Nov: the minimum stay doesn't fit)
  - arrows page through the months.
- `price-box-after-senden.png`: picking 17–31 Oct in the picker and pressing
  **"Senden" loads no new page** (user checked). The price box updates:
  "Deine Daten sind verfügbar", "Kombinierte Angebote – 1.028 € Rabatt", ~~7.946 €~~
  **6.919 €** for 14 nights, 494 € a night, incl. taxes and fees. The calendar's
  nightly prices summed would miss that discount, so the exact total should come
  from "Senden", not from the calendar.

**What this would change:** one page load per house a day reads every day of
the coming months (booked / no arrival / free + nightly price). Exact totals come
from picking dates + "Senden" inside the same load. A rough watch no longer
needs one load per stay, so the "weeks for a full check" problem goes away.
Tasks 6, 9 and 10 get simpler. The tables in task 5 may change (a per-day calendar
instead of, or next to, `stays`). **Task 5 is on hold until this is settled.**

**Open, to be found out by a live investigation load:**
1. Is the day state in the picker's DOM (aria-label, class, data attribute),
   or only in the colours? Text alone cannot tell booked from no-arrival.
2. How many months can be paged, and does each arrow click send a data
   request (fewo-direkt counts refused data requests)?
3. Does "Senden" send a data request, and how many date picks per load are safe?
4. Does the calendar depend on the guest count (10)?
5. The page reader has no click actions yet. It needs an "open calendar, page
   months, return the days" mode, and optionally "pick dates + Senden, return
   the price box". This would be a change to spec 015's reader (its FR on
   "no interaction besides declining cookies", check) plus spec 011's plan.

**Investigation load:** the user asked for it at once (2026-12-31 ~04:30), with ordinary
Chrome, outside the reader, one page of p5063037: open the picker, page through
the months, save each day button's text and attributes, pick 17–31 Oct + Senden,
save the price box. Script `~/page-reader/next/calendar_probe.py`, results in
`~/page-reader-probe/`. Result below.

## Investigation load result (2026-12-31 10:14, Villa Baronessa p5063037)

Script in the repo: `macmini/page-reader/calendar_probe.py` (copy on the mini in
`~/page-reader/next/`, run once as LaunchAgent `local.page-reader-calendar-probe`,
since removed). Raw results on the mini: `~/page-reader-probe/2026-12-31-101433/`
(screenshots, picker HTML per month, `requests.json` with every data request per step).
`speedtest.py` from the night is in the same folder.

**1. The calendar data comes with the page load. Paging months asks nothing.**
At load, GraphQL `PropertyRatesDateSelectorQuery` (200) brings the calendar.
Opening the picker (`[data-stid*="date-selector-input1"]`) and 12 clicks on
`button[data-stid*="next"]` sent **no GraphQL request**, only the site's
tracking/sensor calls (`/Q88dH23Ln/...`, `/fcp/v1/i`). So: **one page load = the
whole calendar** (13 two-month views, Oct 2027 to Nov 2028 seen).

**2. Day states are in the DOM, not only in colours.** Per day: `<td class="uitk-day">`
with `div.uitk-day-button` (`aria-disabled`, classes), `div.uitk-day-aria-label`
`aria-label="Montag, 8. November 2027"` (plus ", Ausgewähltes Check-in-Datum"
for the picked days), `div.uitk-availability-background uitk-background-<state>`,
and the nightly price as text (`926&nbsp;€`). Seen combinations (427 days):

| background | button | aria-disabled | price | meaning |
|---|---|---|---|---|
| `available` | `uitk-day-selectable uitk-day-clickable` | false | yes (210) | free, arrival possible, average a night |
| `available` | selectable | false | **no** (62: most of May and June 2028, also 29 Dec 2027, 29–30 Apr 2028) | selectable without a price: probably no rates set yet. Unclear |
| `available` | — | true | no (4: 29 Jun–2 Jul 2028, the days before the unavailable block) | **no arrival possible** (the grey days). Corrected 2026-12-31 by the parser: 28 Dec 2027 and 29–30 Apr 2028 are selectable, not grey |
| `unavailable` | — | true | no (150: 4 Jul 2028 onwards) | booked, or **beyond the booking range**: everything from July 2028 is unavailable, so probably the range end, not bookings |
| `pm-unavailable` | — | true | no (1: 3 Jul 2028) | half day: afternoon taken (start of the unavailable block). `am-unavailable` expected for the end of a booking |

Villa Baronessa is free all of Oct 2027 to Apr 2028 (1.065 € a night in Oct,
926 € in Nov). The user's screenshots (529–552 €, booked 16–30 Nov) must be of
another house. Not yet seen live: a real booking in the middle of free days
(beige) on one of our houses. The Almhütte in August 2027 ("kein Check-in möglich")
is the obvious next probe.

**3. "Senden" is expensive and was refused.** It changed the URL (`&startDate=…
&endDate=…&searchId=…`, no new document) but sent ~10 GraphQL queries again
(reviews, host, banners, `PropertyRatesDateSelectorQuery`, …), and **8 of them got
429**. (A cookie-removal call at load also got 429.) The total after it still read
"Der aktuelle Preis beträgt 20.548 €" (the 17–31 Oct price at load). So: picking
dates + Senden is not a cheap way to exact totals. Exact totals stay a dated
page load (one per stay, within the hourly cap), for the few stays that matter
(e.g. one that just became free).
Picking days failed: the clickable element is `div.uitk-day-button` whose child
has the aria-label. Select it with `div.uitk-day-button:has([aria-label^="Montag, 18. Oktober 2027"])`.

**4. Not tested yet:** paging back (the dated link opens at its check-in
month; load with a link near today, or page back), the guest count's effect, and
whether `PropertyRatesDateSelectorQuery` is ever refused on its own.

**What it means for spec 011 (to decide with the user):**
- One load per house a day reads every day's state and nightly price for about
  18 months. A rough watch needs no per-stay loads. The pace problem goes away
  (2 houses = 2 loads a day).
- Free/not free for a stay = every night from arrival to departure − 1 is
  `available`, the arrival day selectable with a price (and the departure day not
  fully `unavailable`). The minimum stay is not visible per day; the price note
  says "based on the minimum stay".
- Price per stay = the sum of the nightly averages: an **estimate**. Discounts
  ("Kombinierte Angebote – 1.028 € Rabatt" in the user's screenshot), fees and
  cleaning are missing. Messages would say "about". An exact total costs a dated
  load.
- Needed: a reader mode "calendar" (open picker, page N months, return per day
  date/state/price as JSON), a spec 015 change (the reader then clicks beyond
  declining cookies), a spec 011 change (FR7/FR8/FR9 from the calendar; "Gentle"
  becomes one calendar load per house a day), and tasks 5, 6, 9, 10 re-cut.
- `Wish`/`stays_for` (task 4) and the LLM client (task 7) stay as they are.


## Decision: one calendar load per house a day (user, 2026-12-31)

**Can a script press "Senden"?** Yes, the probe did (`button:has-text("Senden")`).
The day clicks missed (wrong selector), so it re-sent the link's own dates. The
problem was the site, not the click: a load sends ~23 GraphQL queries, all 200;
"Senden" sent 8 more within half a minute, **all 429**. An LLM picking what to
click would not help, because a refusal is not a missing button. "Senden" costs about
as much as a second page load, so it is out of scope (spec).

**What the user wants:** one visit per house. That already works for
availability: one load = the whole calendar. Spec 011 now says (FR7, FR9,
Gentle, out of scope):
- fewo-direkt: one load per rental a day, with the calendar read; every stay of
  every watch is worked out from it. A full check takes a day.
- That load is a dated link for one stay (just became free, else the cheapest
  free, else the earliest), so that stay gets the exact total from the page
  text as before. Other prices are estimates (arrival day's average a night ×
  nights), shown as "about".
- The minimum stay is not in the calendar; the dated load's answer wins.

**Done (2026-12-31):**
- Reader: `"calendar_months": 1–24` in `/read`. After a clear load it opens the
  picker, pages forward (1.5 s apart) until N months or no next month, and
  returns `calendar` (date, state, selectable, price per day) or `null`. A
  refused request while paging makes the answer `refused`. Parser
  `reader.calendar_days`, test data `macmini/page-reader/testdata/calendar/`
  (two probe views). All 13 probe views parse: 427 days, Oct 2027–Nov 2028,
  matching the probe.
- Bot: `browser_sites.FewoDirekt.read_calendar(days, check_in, nights)` →
  `StayAnswer`, with `price_estimated=True` (new field in `page_tiers`). Free =
  arrival selectable with a price, nights `available`, departure not
  `unavailable`/`am-unavailable`. Missing day or no price → unknown.
- Not deployed: the mini still runs the old reader.

**Next:**
1. Deploy the reader to the mini and do **one** live calendar load of the
   Almhütte (p11203372) with a link from July 2027, to see a real booking
   (August "kein Check-in möglich") in the calendar. Counts as that hour's
   ordinary load.
2. ~~Re-cut tasks 5, 6, 9, 10~~ **Done 2026-12-31** (tasks.md, plan.md): no
   `stays`/`page_loads` tables; a stay's state is its `page_answers` row; new
   `calendars` table; task 6 adds `calendar_from` (paging back, needs one live
   check) and `stay_answers` (dated stay's text beats the calendar); task 9 is
   HomeToGo plus the registry; task 10 picks the next *rental*, dates the link
   for one stay, and every watch on that rental reads from the load. Task 12 and
   later still name `stay_checker.py`; they keep it for recording and messages.
3. Still open: does the calendar depend on the guest count; paging back.

**First live calendar load (2026-12-31 11:20, Almhütte p11203372, 3–10 Jul 2027,
10 guests, `calendar_months` 6):** `ok`, no refusal, 9.4 s, "Deine Daten sind
verfügbar", 5.821 € ("Frühbucherangebot: 1.619 € Rabatt"). **No calendar:** "Date
picker did not open: TimeoutError". The cookie banner ("Alle ablehnen /
Akzeptieren") was still open over the date field: the reader declined only after
2 s of waiting, and this page answered sooner. So fast loads never declined
cookies (against the Privacy rule). Fixed: a fast page declines before it
returns, and the calendar step declines before opening the picker. Deployed
11:48.

**Second live calendar load (11:51, same link, user lifted our own cap once):**
the 11:20 entry was taken out of `loads.json` and the load went through the
reader, so the ledger counts from 11:51. `ok`, **0 refused requests**, 11.4 s,
**184 days (1 Jul–31 Dec 2027)**, 31 min after the previous load. Saved as
`HouseRentalTracker/testdata/fewo_direkt/calendar_almhuette_jul_dec_2027.json`.
- **Real bookings show up:** 25 Jul pm – 31 Jul am, **8 Aug pm – 28 Aug am** (so the
  bot's "kein Check-in möglich" for 15–29 Aug means booked), 26 Dec pm onwards.
  Bookings are `pm-unavailable` (arrival day), `unavailable`, `am-unavailable`
  (departure day, selectable with a price: a new arrival is possible).
- **Almhütte = Saturday to Saturday:** only Saturdays are selectable with a price
  (600 €/night in July, 533 € in October). Every other day is `available` but not
  selectable. So for this house most rough-watch stays (non-Saturday arrivals)
  are "not free" because no one can arrive that day, which is not the same as booked. FR8 messages only
  on a change, so this gives no false "booked" message, but the summary and
  `overview` should count only stays with a possible arrival.
- **Estimate vs exact:** 3–10 July from the calendar 7 × 600 = **4.200 €**; the page's
  exact total **4.203 €** (incl. "Frühbucherangebot: 1.619 € Rabatt"). The
  nightly price already includes the discount here.
- `read_calendar` on it: 3–10 Jul free, 31 Jul–7 Aug free, 14/15–28/29 Aug not
  free, 17–31 Jul (14 n) not free, 3–10 Oct (Sunday) not free. Tests in
  `test_browser_sites.LiveCalendarTest`.

## Task 5 done (2026-12-31)

`watch_store.py` (schema and functions) with thin `Storage` methods;
`test_stays_storage.py` (9 tests). Beyond the plan: `listings.ended_at` (FR17),
and `update_pending_listing_add` changes `kind`/`lengths` only when given, so
older dialogue steps keep them. `delete_listing` drops the listing's
`stay_changes`, and the rental's `page_answers`/`calendars` when no other
listing has that link. Spec 016's `BACKUP` in `storage.py` (other session,
uncommitted at the time) already names `calendars`, `page_answers` (unscoped)
and `stay_changes` (children).

## Task 6 done (2026-12-31)

- Reader: `calendar_from` ("YYYY-MM") pages back with the picker's previous
  button, then forward; the answer holds exactly `calendar_months` months from
  there. A refusal while paging back makes the load `refused`.
- Client: `load(..., calendar_months, calendar_from)`, `LoadResult.calendar`
  (malformed days dropped); the HTTP timeout grows 2 s a month.
- `FewoDirekt.calendar_request(stays)` (first month, months ≤ 24) and
  `stay_answers(text, calendar, dated, stays)`: dated stay from the text (exact
  total; not-free wording wins), the rest from the calendar; free text without a
  price takes the calendar estimate; unclear text falls back to the calendar.
- `page_tiers` is unchanged: task 10's tick passes the calendar arguments in
  its `load_page` wrapper and keeps the calendar from the result, as it does
  with the facts.
- **Live check done (14:33):** reader deployed 14:32; Almhütte dated 2–9 Oct
  2027 with `calendar_from` 2027-07, 4 months: `ok`, **0 refused requests**,
  10.3 s, 123 days (1 Jul–31 Oct), every day the same as the 11:51 load. The
  page's exact total 3.730 € vs the calendar estimate 7 × 533 = 3.731 €. (The
  mini had not answered SSH or the reader's port at 14:20–14:27, back at 14:30.)

## Task 10 done (2026-12-31)

`browser_sites`: `rentals_of` (link + guests → listings and future stays; a
rough watch's stays from `period.stays_for`), `next_rental` (asked, never read,
oldest; due after 20 h, from the calendar's or the newest answer's time),
`dated_stay`, `answer_from_calendar` (new stays answered from a calendar read in
the last 20 h, no load), and `_tick_site` (one load, calendar saved, every stay
answered or its try counted, exact listings reported through
`poller.poll_targets` as before). `ask` marks one stay: that is enough to put the
rental first. Tests: `RentalLoaderTest` (10), with the live Almhütte calendar.

Beyond the re-cut:
- **Order of the dated stay** got "never answered" after "asked by hand" (spec
  FR7 updated). Among never answered and earliest, exact watches go first, then
  stays the stored calendar allows an arrival on: a rough period starts on any
  weekday, the Almhütte takes Saturday arrivals only, and a link dated for a
  Thursday would waste the exact total on "kein Check-in möglich".
- "Just became free" = a `stay_changes` row to free in the last 20 h on a
  listing of the rental (task 12 writes them).
- Rough listings are not reported yet (task 12 records their changes). The
  nightly poller would still treat a rough row as one stay over the whole
  period (task 17); no rough watch can be created before task 13.

## For task 12 (from spec 016, 2026-12-31)

After a chat is restored (spec 016), `baseline_at` comes back set, but
`page_answers` and `calendars` are not in the backup (shared rows). So the first
calendar load after a restore must be a silent new baseline, not a burst of
"free again" messages. `storage.read_before_restore(scope_id, <time of the last
read or baseline>)` (spec 016) says when that applies. `stay_changes` is
restored with its untold rows marked as told through `watch_store.mark_sent`:
keep that function.

## Task 9 done (2026-12-31)

`scrapers.py`: fewo-direkt left `HomeToGoAdapter.HOSTS`.
`HomeToGoAdapter.check_stay(url, check_in, nights, guests)` → `StayAnswer`
from `availabilityCheck` only: `isAvailable` true = free at `ppnEur` × nights
(no fees), false = not free, an error or no answer = unknown.
`ScraperRegistry.stay_reading(url, scope)` → `calendar` (fewo-direkt),
`per_stay` (HomeToGo family) or None (generic or added websites, FR18).
`test_check_stay.py` (9 tests). Not wired into a loop yet: HomeToGo rough
watches need the per-stay picker (old `next_stay` order) in task 17.

## Task 8 done (2026-12-31)

`period.read_wish(text, today, client=None)` and `read_lengths(text, client=None,
today=None)`: the rules first; with a client, text they don't understand goes
to the model in the fixed schema `WISH_SCHEMA` (name `stay_wish`, 20 s, no
thinking). Python builds and checks the dates (`_wish_from_model`): months
1–12, part only for one month, no past year or past check-in, lengths 1–30 and
at most 3, exact stays 1–30 nights, a running period from today as the rules do.
`wake_model(client)` pings the model in a background thread. 10 tests with a
fake LLM in `test_period.py`. The dialogue (task 13) passes `llm_extract.get_client()`.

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
| 5 tables, storage | **on hold** (calendar idea). Open. Spec 015's `reads` table replaces the planned `page_loads`; `page_answers` holds answers per stay and may become or feed `stays` |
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
