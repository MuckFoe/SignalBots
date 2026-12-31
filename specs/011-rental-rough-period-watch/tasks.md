# 011 — Rental watch for a rough period: tasks

From `plan.md` (approved 2026-12-28). Bot tests run in `HouseRentalTracker` with
`python -m unittest discover -p 'test_*.py'` (Python 3.10 or newer). No test
touches a live site or the live model.

**Nothing after task 3 starts unless the trial says go.**

## Waves

| Wave | Tasks | Why this order |
|---|---|---|
| 1 | 1 | The trial needs the page reader |
| 2 | 2 | The trial needs its script and the installed service |
| 3 | 3 | Go or no-go; gives the page texts task 6 is tested with |
| 4 | 4, 5, 6, 7 — all `[P]` | Independent building blocks, separate files |
| 5 | 8, 9, 10, 11 — all `[P]` | Each builds on wave 4 only, separate files |
| 6 | 12, 13 — all `[P]` | Recording needs the picker; the dialogue needs the period reader |
| 7 | 14, 15 — all `[P]` | Saving needs the dialogue; messages need recorded changes |
| 8 | 16, 17 — all `[P]` | Commands on saved watches; loops tie the parts together |
| 9 | 18 | Checks the whole bot over simulated days |
| 10 | 19 | Specs and changelog describe what was built |
| 11 | 20 | Deploy, live check, broadcast |

## Checklist

- [x] **1** — Page reader service
- [x] **2** — Trial script and Mac mini setup
- [x] **3** — Run the one-day trial: go or no-go (go, 2026-12-30; see notes)
- [x] **4** — `[P]` Read periods and lengths by rules, list the stays
- [x] **5** — `[P]` Tables and storage functions
- [ ] **6** — `[P]` fewo-direkt adapter
- [x] **7** — `[P]` LLM client takes any schema
- [ ] **8** — `[P]` Read free text with the LLM
- [ ] **9** — `[P]` Ask any site for one stay
- [x] **10** — `[P]` Pick the next load and keep the pace
- [ ] **11** — `[P]` Move the stored fewo-direkt rentals over
- [ ] **12** — `[P]` Record answers, changes and failed days
- [ ] **13** — `[P]` Add dialogue: period and lengths
- [ ] **14** — `[P]` Confirm and save a rough watch
- [ ] **15** — `[P]` Messages: changes, summary, unreadable, ended
- [ ] **16** — `[P]` overview, check and remove
- [ ] **17** — `[P]` Run the loops, take these rentals out of the nightly run
- [ ] **18** — Simulated days and phrasing eval
- [ ] **19** — Specs, changelog and settings
- [ ] **20** — Deploy, live check, broadcast

## Tasks

### 1. Page reader service

- **Plan:** Architecture (`macmini/page-reader/`), Contracts (page reader). **Spec:** FR12, FR14, Privacy.
- **Files:** `macmini/page-reader/reader.py`, `macmini/page-reader/test_reader.py`, `macmini/page-reader/requirements.txt`
- **Depends on:** nothing
- **Do:** `POST /read` and `GET /health` as in the plan. Opens the link in a visible Chrome with a fresh profile and its own user agent, declines optional cookies, waits for one of `wait_for` or the timeout, returns the visible text. No disguise of any kind.
- **Acceptance** (Chrome replaced by a fake):
  - A missing or wrong token gets 401; a link that is not `https` on `fewo-direkt.de` or a subdomain gets 400, also for `fewo-direkt.de.example.com`.
  - A second request during a load gets 409.
  - *FR14* — a 403 or 429 on the page or its data requests, or a bot check, gives `refused`; nothing is clicked or retried.
  - *Privacy* — the cookie banner is declined, never accepted; if it cannot be declined it is left alone.

### 2. Trial script and Mac mini setup

- **Plan:** Step 0, Rollout 1. **Spec:** FR12, Gentle.
- **Files:** `macmini/page-reader/trial.py`, `macmini/page-reader/local.page-reader.plist`, `macmini/page-reader/README.md`
- **Depends on:** 1
- **Do:** the script reads a list of stays through the reader at the planned pace and writes one line per stay plus the page text to a folder outside git. It stops at the first `refused`. The README lists the operator's steps: install Chrome, create the environment with `uv`, make a token, start the LaunchAgent.
- **Acceptance:**
  - *Gentle* — with a fake clock, 30 stays are never less than 5 minutes apart and stay between 07:00 and 23:00.
  - A `refused` on the third stay ends the run with no fourth load.
  - After a restart of the Mac mini, `/health` answers without anyone doing anything.

### 3. Run the one-day trial: go or no-go

- **Plan:** Step 0. **Spec:** FR8, FR12, FR14.
- **Files:** `specs/011-rental-rough-period-watch/notes.md`, `HouseRentalTracker/fixtures/fewo_direkt/*.txt`
- **Depends on:** 2, and the operator's setup on the Mac mini
- **Do:** 30 stays of the two watched rentals over one day, including dates that are likely booked. Three stays of one real HomeToGo rental through its API. Save one shortened page text per kind of answer.
- **Acceptance:**
  - **Go** needs at least 27 of 30 clear answers and no refusal. (The user shortened the trial on 2026-12-30: every load clear and no refusal; 12 of 12 met it.)
  - Texts exist for free, no check-in, booked and minimum stay. *FR8* needs the booked one; if none turned up, look for it on other dates before going on.
  - The notes hold the counts, the wordings, the HomeToGo result and the decision. On no-go or a HomeToGo failure, the user decides how to go on.

### 4. `[P]` Read periods and lengths by rules, list the stays

- **Plan:** `period.py` (`Wish`, `read_wish` without LLM, `read_lengths`, `stays_for`). **Spec:** FR2, FR3, FR7.
- **Files:** `HouseRentalTracker/period.py`, `HouseRentalTracker/test_period.py`
- **Depends on:** 3 (go)
- **Do:** German and English month names and short forms, `10/2027`, ranges, early/mid/late, quarters, ISO dates; lengths in nights and weeks. Anything else returns `None`.
- **Acceptance:**
  - *FR2 — Given today is 2026-12-28, then "Oktober" is 1–31 October 2027, "Ende Oktober" 21–31 October 2027, "September-Oktober" 1 September to 31 October 2027, "drittes Quartal" 1 July to 30 September 2027.*
  - "Dezember" on 2026-12-28 has no stay left this year for 7 nights, so it means December 2027.
  - *FR3* — "4 oder 7 Nächte" gives 4 and 7; "ein bis zwei Wochen" gives 7 and 14; 0, 31 or four lengths are rejected.
  - *FR7 — Given an October watch for 7 nights, then it has 24 stays (arrival 1 to 24 October); for September–October it has 54, including 28 September to 5 October.* 1–10 October with 14 nights has none.

### 5. `[P]` Tables and storage functions

*Re-cut 2026-12-31 for the calendar (notes, "Decision: one calendar load per house a day").*

- **Plan:** Data model. **Spec:** FR7, FR16.
- **Files:** `HouseRentalTracker/storage.py`, `HouseRentalTracker/test_stays_storage.py`
- **Depends on:** 3 (go)
- **Do:** the new `listings` and `pending_listing_adds` columns; `calendars` (the last calendar per rental and guest count); `page_answers` gets `price_estimated` and `tries`; `stay_changes`; the functions later tasks need, including adding a rough watch. No `stays` table: a stay's state is its `page_answers` row, shared by every chat that watches it. No `page_loads`: spec 015's `reads` counts loads.
- **Acceptance:**
  - A database with today's schema and two rentals opens with all rows unchanged and `kind = 'exact'`; existing `page_answers` rows keep their values with `price_estimated = 0`; opening it again changes nothing.
  - Saving a calendar replaces the rental's earlier one for that guest count; reading it back gives the same days in date order.
  - *FR16* — `remove` on a rough watch leaves no row in `stay_changes`; `page_answers` and `calendars` stay while another chat still watches the rental, and go when none does.
  - A rough watch survives moving the group to another chat id.

### 6. `[P]` fewo-direkt adapter

*Re-cut 2026-12-31 for the calendar. Started: `browser_sites.FewoDirekt.read_text`, `read_calendar` (e5c0025) and the reader's `calendar_months`.*

- **Plan:** `browser_sites.py` (`FewoDirekt`), Contracts (page reader). **Spec:** FR7, FR9, FR12, FR13.
- **Files:** `HouseRentalTracker/browser_sites.py`, `HouseRentalTracker/page_reader_client.py`, their tests; `macmini/page-reader/reader.py`, `test_reader.py`
- **Depends on:** 3 (page texts)
- **Do:** the dated link asks for the calendar (`calendar_months`, `calendar_from`); the client passes the calendar on; the reader pages *back* to `calendar_from` when the link's month is later. `stay_answers(text, calendar, dated, stays)` gives every stay its answer from one load.
- **Acceptance:**
  - *FR12* — the saved text for 2–9 October 2027 gives free and 9,984 € in total, not estimated.
  - *FR7* — a calendar with 6–10 October booked and 500 € a night gives, for October and 7 nights, arrivals 1–10 not free and 11–24 free at an estimated 3,500 €.
  - The dated stay's text wins over the calendar: its exact total replaces the estimate, and "kein Check-in möglich" or a minimum-stay wording makes it not free although the calendar says free.
  - *FR13* — no calendar (picker did not open), a missing day, an arrival without a price, unknown wording, a timeout, a 409 or missing settings give `unknown` for the stays concerned, never `not_free`.
  - A price in the page's other offers or reviews is never taken as the total.
  - Reader: with `calendar_from` two months before the link's month it clicks back twice, then forward; a refusal while paging makes the load `refused`. One live load confirms that paging back sends no data request before task 10 relies on it.

### 7. `[P]` LLM client takes any schema

- **Plan:** `llm_extract.py`. **Spec:** FR4.
- **Files:** `HouseRentalTracker/llm_extract.py`, `HouseRentalTracker/test_llm_extract.py`
- **Depends on:** 3 (go)
- **Do:** schema, its name, timeout and reasoning setting become arguments; the defaults keep today's behaviour.
- **Acceptance:**
  - All existing tests pass unchanged.
  - A call with another schema sends that schema in all three modes (`json_schema`, `json_object`, `plain`).

### 8. `[P]` Read free text with the LLM

- **Plan:** Contracts (LLM). **Spec:** FR1, FR4, FR6.
- **Files:** `HouseRentalTracker/period.py`, `HouseRentalTracker/test_period.py`
- **Depends on:** 4, 7
- **Do:** when the rules return `None`, ask the model in the fixed schema; Python works out and checks the dates. A function wakes the model in the background.
- **Acceptance** (fake LLM):
  - *FR4* — "irgendwann im dritten Quartal, ein bis zwei Wochen" gives 1 July to 30 September and 7 and 14 nights.
  - *FR1* — "2. Oktober für eine Woche" gives an exact wish, 2 to 9 October.
  - *FR6* — no answer, broken JSON, month 13, 45 nights or a past year give `None`.
  - "Oktober" never calls the model.

### 9. `[P]` Ask any site for one stay

*Re-cut 2026-12-31: fewo-direkt is no longer asked per stay (task 6), so this task is the HomeToGo family and the registry.*

- **Plan:** `scrapers.py` (`check_stay`, `StayAnswer`). **Spec:** FR7, FR18.
- **Files:** `HouseRentalTracker/scrapers.py`, `HouseRentalTracker/test_check_stay.py`
- **Depends on:** 6
- **Do:** fewo-direkt leaves the HomeToGo host list (it is read by `browser_sites`). HomeToGo's `check_stay` uses only the availability call and takes the price from `ppnEur` × nights (notes, "HomeToGo check"). The registry says for each link how it is read: by calendar, per stay, or not for dates.
- **Acceptance:**
  - A fewo-direkt link is no longer `hometogo`; a Casamundo link still is.
  - HomeToGo answers `free` with a price, `not_free`, and `unknown` on an error; `priceDetails` is never called.
  - *FR18* — for a generic page the registry says it cannot answer for dates.

### 10. `[P]` Pick the next load and keep the pace

*Re-cut 2026-12-31 for the calendar: fewo-direkt picks the next rental, not the next stay.*

- **Plan:** `browser_sites.py` (`next_rental`, `tick`), Behaviour (Checking). **Spec:** FR7, FR12, FR14, Gentle.
- **Files:** `HouseRentalTracker/browser_sites.py`, `HouseRentalTracker/test_browser_sites.py`
- **Depends on:** 5, 6
- **Do:** fewo-direkt: a rental (link and guest count) is due when its calendar is 20 hours old or a chat asked by hand. One load reads it: the link is dated for one stay (asked by hand, else one that just became free, else the cheapest free, else the earliest), the calendar runs from the first to the last month any watch wants (at most 24), and every stay of every watch on that rental, rough or exact, gets its answer from it (task 6). Pace through spec 015's `page_tiers` caps. HomeToGo keeps one stay per check, through `check_stay`.
- **Acceptance** (fixed clock):
  - *Gentle — Given two fewo-direkt rentals with rough watches, then there are two loads a day*; 150 stays on one rental need one load. No two ordinary loads are less than an hour apart (spec 015's caps), none outside 07:00–23:00, also after a restart at noon.
  - Rentals asked by hand come first, then never read, then the oldest calendar; a stay with an arrival in the past is never asked for.
  - The dated stay is picked in the order above, and a stay outside the calendar's months is never picked.
  - *FR12* — an exact fewo-direkt rental is read once a day, from the same load as the rough watches on that rental.
  - A rough watch added to a rental whose calendar is from today gets its answers without a load.
  - *FR14 — Given the site refuses the third load of a day, then there is no fourth load that day*; other sites go on.

### 11. `[P]` Move the stored fewo-direkt rentals over

- **Plan:** Data model (on start). **Spec:** FR12.
- **Files:** `HouseRentalTracker/storage.py`, `HouseRentalTracker/test_stays_storage.py`
- **Depends on:** 5, 6
- **Do:** on start, stored fewo-direkt rentals change from adapter `hometogo` to `fewo_direkt` and are due for a calendar load.
- **Acceptance:**
  - *FR12* — two rentals like the live ones (15–29 August 2027, 10 guests) keep name, dates and details, and are due for a check.
  - A Casamundo rental is untouched; a second start changes nothing.

### 12. `[P]` Record answers, changes and failed days

- **Plan:** `stay_checker.py` (`record`), Behaviour (Recording). **Spec:** FR7, FR8, FR9, FR11, FR13, FR15, FR17.
- **Files:** `HouseRentalTracker/stay_checker.py`, `HouseRentalTracker/test_stay_checker.py`
- **Depends on:** 10
- **Acceptance:**
  - *FR8, FR9* — free to not free, and back, each write one change; the same answer twice writes none.
  - *FR11* — before the first full check is done no change is written; a stay tried 3 times without an answer does not hold it up.
  - *FR13 — Given a stay was free, when the page shows no booking answer, then it stays free* and no change is written.
  - *FR15* — three days with tries but no answer mark the rental unreadable once; one answer clears it. A day without a try does not count.
  - *FR17* — a rough watch with no future arrival left is marked ended and never picked again.
  - An exact fewo-direkt rental also updates its price, availability and history as in spec 007; its other details are kept.

### 13. `[P]` Add dialogue: period and lengths

- **Plan:** `commands.py`, Behaviour (Adding). **Spec:** FR1, FR3, FR4, FR6, FR18.
- **Files:** `HouseRentalTracker/commands.py`, `HouseRentalTracker/test_rough_add.py`
- **Depends on:** 5, 8, 9
- **Do:** the dates question names both ways to answer. Wakes the model when an add starts. New `lengths` step. `add <link> <period>` works too.
- **Acceptance** (German and English):
  - *FR1 — Given an add at the date question, when a member answers "Oktober", then the bot goes on with a rough watch; when they answer 2027-10-02, then it asks for the check-out as before.*
  - *FR3 — Given "Oktober", then the bot asks for the nights; given "Oktober, 4 oder 7 Nächte", then it does not ask and stores 4 and 7. Given "Anfang Oktober, 14 Nächte", then it says that nothing fits.*
  - *FR6 — Given the AI is off, when a member writes free text, then nothing is saved and the reply contains an example; "10/2027" still works.*
  - *FR18 — Given a link to an owner's own website, when a member answers "Oktober", then the bot says it needs exact dates for this site.*

### 14. `[P]` Confirm and save a rough watch

- **Plan:** Behaviour (Adding: confirmation). **Spec:** FR5, FR7, FR12.
- **Files:** `HouseRentalTracker/commands.py`, `HouseRentalTracker/poller.py`, `HouseRentalTracker/test_rough_add.py`
- **Depends on:** 13
- **Do:** the confirmation, saving with all stays, and title and details from the plain page. The reply to the yes does not wait for the page reader.
- **Acceptance:**
  - *FR4 — Given "irgendwann im dritten Quartal, ein bis zwei Wochen", then the confirmation shows 1 July to 30 September and 7 and 14 nights*, plus guests, the number of stays and about how many days a full check takes.
  - *FR5 — Given a confirmation, when the answer is no, then nothing is saved and the bot asks for the period again.*
  - *FR7* — a yes for October and 7 nights saves a watch with 24 stays, answered by the rental's next calendar load.
  - An exact add still ends after a no, as today; a fewo-direkt add with exact dates is saved and due for a check.

### 15. `[P]` Messages: changes, summary, unreadable, ended

- **Plan:** `watch_messages.py`, `due_messages`, Behaviour (Sending). **Spec:** FR8, FR9, FR10, FR11, FR15, FR17, Quiet hours.
- **Files:** `HouseRentalTracker/watch_messages.py`, `HouseRentalTracker/stay_checker.py`, `HouseRentalTracker/test_watch_messages.py`
- **Depends on:** 12
- **Acceptance** (German and English):
  - *FR8 — Given 2 October for 7 nights was free, when the site now refuses it, then the chat gets one message naming that stay*, saying "probably booked".
  - *FR9 — Given a stay was not free, when it is offered for 9,984 €, then the message names the stay and that price.*
  - *FR10 — Given five stays of one rental change within an hour, then the chat gets one message, at most 2 hours after the first*, with the free stays left per length. A stay that changed back before sending is not mentioned.
  - *FR11 — Given a new watch, then the first full check sends one summary and no change message.*
  - *FR15 — Given 3 failed days, then one message is sent; a fourth failed day sends none*; the next answer sends "readable again" once.
  - *FR17 — Given a period that ended yesterday, then one message is sent.*
  - *Quiet hours — Given a change seen at 22:30, then its message goes out at 08:00.*
  - More than 10 changed stays are shortened to consecutive arrival days, so the message stays readable.

### 16. `[P]` overview, check and remove

- **Plan:** `commands.py` (`overview`, `check`). **Spec:** FR12, FR16.
- **Files:** `HouseRentalTracker/commands.py`, `HouseRentalTracker/test_rough_overview.py`
- **Depends on:** 9, 14
- **Do:** as specified; charts and `history` leave rough watches out with a clear reply; `help` explains rough periods.
- **Acceptance:**
  - *FR16 — Given a rough watch, then `overview` shows its period and lengths*, guests, free stays, lowest price per length and last check; before the first full check it says how far it is.
  - *FR12* — `check` answers for fewo-direkt and rough watches with the last reading and its time, and loads no page for them.
  - `remove <name>` removes a rough watch; `overview chart` with only rough watches does not fail.

### 17. `[P]` Run the loops, take these rentals out of the nightly run

- **Plan:** Architecture, `poller.py`. **Spec:** FR7, FR10, FR12, Other bots.
- **Files:** `HouseRentalTracker/app.py`, `HouseRentalTracker/poller.py`, `HouseRentalTracker/test_loops.py`
- **Depends on:** 9, 11, 12, 15
- **Do:** one check loop per site and one send loop, each a background thread. `tzdata` goes into `requirements.txt`.
- **Acceptance:**
  - *FR12* — the nightly run reads no rough watch and no fewo-direkt rental, and all others as before.
  - *Other bots* — while a page load hangs for 25 s, `/internal/handle` still answers at once.
  - An error in one check is logged and the loop goes on.
  - A message is marked sent only when it was queued, and is not sent twice after a restart.

### 18. Simulated days and phrasing eval

- **Plan:** Test strategy. **Spec:** FR4, FR7, FR8, FR9, FR10, FR11, FR13, FR14, FR15, FR17, Gentle, Quiet hours.
- **Files:** `HouseRentalTracker/test_simulated_days.py`, `HouseRentalTracker/evals/period_cases.jsonl`, `HouseRentalTracker/evals/run_period_eval.py`
- **Depends on:** 16, 17
- **Acceptance:**
  - Two rentals added by chat, then 5 simulated days with a fake site: summary, one booking, one stay free again, one refusal, a restart in between. The chat gets exactly the expected messages.
  - *FR4* — about 30 real phrasings in German and English against the live model: at least 27 right, and no wrong reading that breaks the spec's limits. Result in `notes.md`.
  - All tests of the bot pass.

### 19. Specs, changelog and settings

- **Plan:** Rollout 3. **Spec:** FR1, FR7, FR12.
- **Files:** `specs/007-rental-watcher/spec.md`, `specs/009-operations/spec.md`, `CHANGELOG.md`
- **Depends on:** 18
- **Acceptance:**
  - Spec 007 FR2, FR3, FR6 and FR8 and spec 009 (page reader, its settings) match the code.
  - The changelog's newest entry has `rentals-de` and `rentals-en`, says what to type, and tells chats that fewo-direkt rentals were never read before and now are. No other bot has a block.

### 20. Deploy, live check, broadcast

- **Plan:** Rollout. **Spec:** FR12.
- **Files:** none, except `specs/011-rental-rough-period-watch/notes.md`
- **Depends on:** 19, and the user's go-ahead for commit, deploy and broadcast
- **Do:** the operator adds `PAGE_READER_URL` and `PAGE_READER_TOKEN` to the server's `.env`. Commit and push, deploy, verify, broadcast dry run, then send.
- **Acceptance:**
  - *FR12 — Given Villa Baronessa, 2–9 October 2027, 10 guests, then the bot reads free and a total price from the live page* (or matches what the page shows that day).
  - Both watched fewo-direkt rentals have an answer within a day.
  - The broadcast reaches the rental chats only.
