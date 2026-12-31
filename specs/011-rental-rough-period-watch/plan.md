# 011 – Rental watch for a rough period: plan

Plan for `spec.md` (approved 2026-12-28). Written 2026-12-28.

## Findings this plan rests on (2026-12-28)

| Check | Result |
|---|---|
| Bot's headless Chromium in the container, faked user agent | Page loads, its data requests get 429 |
| Real Chrome driven by a script on a Mac, visible window, nothing disguised, one load | 21 of 21 data requests OK; "Deine Daten sind verfügbar", 9.984 €; 5 s |
| fewo-direkt calendar | ~~Does not mark booked days~~ Wrong: the date picker holds every day's state and price, and comes with the page load (probe 2026-12-31). One load per rental a day covers every stay |
| Mac mini | Never sleeps, user logged in automatically, `uv` present, Chrome **not** installed |

**Settled by the trial (2026-12-30):** fewo-direkt refuses twelve loads an hour
and answers one an hour, so the pace is spec 015's caps, not 100 a day; the user
accepted slow full checks (2026-12-31). **Not known yet:** its
wording for a booked stay and for a stay below the minimum length; whether
HomeToGo's API answers today. Step 0 settles these before anything is built.

## Step 0: go / no-go (before all other work)

On the Mac mini, with the page reader below and nothing else:

1. Read 30 stays of both watched rentals over one day at the planned pace. **Go**
   if at least 27 give a clear answer and none is refused.
2. Collect the wording for free, no check-in, booked and minimum stay as test
   fixtures. **A booked wording is required:** without it FR8 cannot fire.
3. Ask HomeToGo's availability and price API for one real rental, 3 stays.

On a refusal: stop, no disguises (FR14), and go back to the user. If only
HomeToGo fails, it is treated like a generic site (FR18) and the user is told.

## Architecture

```
Mac mini                          VM, rental-bot container
page reader (visible Chrome) <--- browser_sites.py (calendar) <--- stay_checker.py ---> storage.py
                                  HomeToGoAdapter (per stay)  <---        |
                                                            v
commands.py (add dialogue) --> period.py --> LLM       watch_messages.py --> chat
```

| Part | New / changed | Job |
|---|---|---|
| `macmini/page-reader/` | new | Small web service: opens one page in Chrome, returns its text and, on request, the date picker's days (`calendar_months`, `calendar_from`). Wordings are read in the bot, so their fixes ship with a normal bot deploy |
| `period.py` | new | Text to period, lengths or exact dates; list of stays. Rules first, then the LLM |
| `browser_sites.py` | changed | `FewoDirekt`: dated link with calendar, text and calendar to stay answers; `next_rental` picks the next load (replaces the planned `fewo_direkt.py`) |
| `stay_checker.py` | new | Records answers and changes for rough watches; picks the next HomeToGo stay |
| `watch_messages.py` | new | Texts (de/en) and bundling for change, summary, unreadable, ended |
| `scrapers.py` | changed | fewo-direkt leaves the HomeToGo host list; adapters get `check_stay` or `None` |
| `commands.py` | changed | Dates question takes a period; new `lengths` step; `overview`, `check` |
| `storage.py` | changed | Tables below |
| `poller.py` | changed | Nightly run skips rough watches and fewo-direkt |
| `llm_extract.py` | changed | `LlmClient` takes the schema as an argument |

**Why the Mac mini:** the working test used a normal Chrome in a logged-in
desktop session. The mini has that session; the VM has no screen. The reader
does not use the LLM, so chore replies are not slowed.

**Chrome rules:** visible window, own user agent, no stealth plugin, no proxy, a
fresh profile per load, optional cookies declined.

## Data model (`rentals.db`)

`listings`, new columns (rough watches reuse the row, so `remove`, unique names
and moving a group keep working):

| Column | Meaning |
|---|---|
| `kind` TEXT default `'exact'` | `exact` or `rough` |
| `lengths` TEXT default `''` | e.g. `4,7` |
| `baseline_at` TEXT | first full check done (FR11) |
| `failed_days` INTEGER default 0, `last_failed_day` TEXT | FR15 |
| `unreadable_told` INTEGER default 0 | FR15 |

For a rough watch `check_in` / `check_out` hold the first and last day of the
period.

```sql
CREATE TABLE calendars (               -- the last calendar per house (guests = 0: any)
  url TEXT NOT NULL, guests INTEGER NOT NULL, day TEXT NOT NULL,
  state TEXT NOT NULL,                 -- available | unavailable | am-unavailable | pm-unavailable
  selectable INTEGER NOT NULL, price REAL, read_at TEXT NOT NULL,
  PRIMARY KEY (url, guests, day));
CREATE TABLE stay_changes (
  id INTEGER PRIMARY KEY, listing_id INTEGER NOT NULL,
  check_in TEXT NOT NULL, nights INTEGER NOT NULL,
  new_state TEXT NOT NULL, total_price REAL, price_estimated INTEGER NOT NULL DEFAULT 0,
  seen_at TEXT NOT NULL, sent_at TEXT);
```

- A stay's state is its existing `page_answers` row (link, check-in, nights,
  guests), shared by every chat that watches it. New columns:
  `price_estimated` (0/1) and `tries` (FR11's "tried 3 times").
- No `stays` and no `page_loads` table (re-cut 2026-12-31): the stays of a watch
  come from `period.stays_for`, and spec 015's `reads` counts loads.
- `pending_listing_adds` gets `kind` and `lengths`.
- An exact fewo-direkt watch's answer also goes through `apply_poll_result`
  (already so through `browser_sites.apply_answer`), so history and change
  messages stay as in 007.
- `delete_listing` also deletes `stay_changes`; `page_answers` and `calendars`
  of a rental go when no listing watches it any more.
- On start, stored fewo-direkt rentals move from adapter `hometogo` to
  `fewo_direkt` and are due for a calendar load (FR12). Safe to run twice.

## Contracts

**Page reader** – `POST /read`, header `Authorization: Bearer <token>`

```json
{"url": "https://www.fewo-direkt.de/…?chkin=2027-10-02&chkout=2027-10-09&adults=10",
 "wait_for": ["Deine Daten sind verfügbar", "kein Check-in möglich"], "timeout": 25}
```

```json
{"outcome": "ok", "refused_requests": 0, "text": "…visible page text…", "seconds": 5.1}
```

- `outcome`: `ok`, `refused` (403 or 429 on the page or its data requests, or a
  bot check) or `error`. `GET /health` answers `{"status": "ok"}`.
- Only `https` links on `fewo-direkt.de` are opened; everything else gets 400.
  One load at a time; a second request gets 409.
- Runs as a LaunchAgent in the desktop session, restarts by itself.
- Bot settings: `PAGE_READER_URL`, `PAGE_READER_TOKEN` in the server's `.env`.
  Without them, fewo-direkt rentals count as unreadable.

**Python**

```python
# period.py
@dataclass(frozen=True)
class Wish:                      # what the member asked for
    start: date; end: date       # first and last day; exact: check-in and check-out
    lengths: tuple[int, ...]     # () = still to ask
    exact: bool
def read_wish(text: str, today: date, client=None) -> Wish | None
def read_lengths(text: str, client=None) -> tuple[int, ...] | None
def stays_for(start: date, end: date, lengths) -> list[tuple[date, int]]   # departure <= end

# scrapers.py: every adapter; None means "cannot answer for dates" (FR18)
@dataclass
class StayAnswer:
    state: str                   # 'free' | 'not_free' | 'unknown'
    total_price: float | None; currency: str; outcome: str
def check_stay(self, url, check_in: date, nights: int, guests: int) -> StayAnswer

# stay_checker.py (time and randomness are passed in, for tests)
def next_stay(storage, site: str, now) -> Row | None
def next_gap(now, loads_today: int, rng) -> timedelta
def record(storage, stay, answer: StayAnswer, now) -> None
def due_messages(storage, now) -> list[tuple[str, str]]    # (scope_id, text)
```

**LLM** (free text only): returns `{understood, year|null, month_from, month_to,
part: null|early|mid|late, lengths[], check_in|null, check_out|null}` in a fixed
schema. Python works out all dates and rejects anything outside the spec's
limits, so the model never decides a date range by itself. No thinking, 20 s
timeout, because the router waits 30 s. The model is woken in the background
when an add starts, since a cold start takes about 24 s.

## Behaviour

**Adding.** link → name → dates → (check-out, or lengths if missing) → guests →
confirm. ISO dates take today's path. A plain "Oktober", "10/2027", "Ende
Oktober", "Sept–Okt" or "Q3" is read by rules; everything else goes to the LLM.
The confirmation shows first and last day, lengths, guests, number of stays and
about how many days a full check takes (fewo-direkt: one day; per-stay sites:
stays on that site / the site's loads a day under spec 015's caps, about 17,
rounded up).
"No" returns to the dates question.

**Checking.** One loop per site, 07:00–23:00 `Europe/Berlin` (the container
clock is UTC; add `tzdata`). When a load may happen is decided by spec 015's
`page_tiers.next_slot` (one ordinary load per site an hour); the spec 007 watcher's
`browser_sites` loop already works this way, and spec 015's `reads` table keeps
the count across restarts.

- *fewo-direkt (calendar, re-cut 2026-12-31):* the unit is a rental, one house
  (`FewoDirekt.house`: the link by its house number, so dates, guests, www or a
  slash in the link don't matter), with every watch on it in every chat. The
  dated link uses the dated stay's guest count; other guest counts get the
  answer for their dates, their price marked estimated. It is due when its calendar is 20 hours old or a chat asked by
  hand; order: asked by hand, never read, oldest calendar. The load's link is
  dated for one stay: asked by hand, else just became free, else the cheapest
  free, else the earliest. The calendar runs from the first to the last month any
  watch on the rental wants (`calendar_from`, `calendar_months` ≤ 24). Every
  stay of every watch on it, rough or exact, gets its answer from that load:
  the dated stay from the page text (exact total; a not-free wording beats the
  calendar), the rest from the calendar (`FewoDirekt.read_calendar`: price
  estimated, "about" in messages). No calendar → only the dated stay is
  answered. A full check takes one load.
- *HomeToGo family (per stay):* order as before: never answered, free, oldest.

**Recording.** `free` ↔ `not_free` writes a `stay_changes` row, but only once
`baseline_at` is set. `unknown` only sets `tried_at`. The baseline is reached
when every stay has an answer, or has been tried 3 times. `refused` closes the
site until tomorrow. A day on which a rental was tried and never answered counts
as failed; one answer resets the count.

**Sending.** Every 5 minutes, 08:00–22:00. A rental's changes go out together 60
minutes after the first one, and not within 2 hours of its last message. If a
stay changed back before sending, both rows are dropped. `sent_at` is set when
the message is queued.

## Test strategy

Unit tests in `HouseRentalTracker`, with a fake page reader, fake LLM, fixed
clock and seeded randomness. No test touches a live site.

| Spec | Test |
|---|---|
| FR1, FR3, FR5, FR18 | `test_rough_add.py`: whole dialogues in German and English, yes, no, generic site, nothing fits |
| FR2, FR7 (stays) | `test_period.py`: table of texts and dates, year change, 24 and 54 stays |
| FR4, FR6 | `test_period.py` with fake LLM: good, invalid, silent. `evals/period_cases.jsonl`: about 30 real phrasings against the live model, by hand |
| FR7–FR11, FR13 | `test_stay_checker.py`: sequences of answers and the messages they cause |
| FR7, FR12 | `test_browser_sites.py`: page texts saved in step 0 and calendar views from the 2026-12-31 probe. Live check of the October stay before release |
| FR14, FR15, FR17 | `test_stay_checker.py`: stepped clock over several days |
| FR16 | `test_rough_overview.py`, plus `remove` leaves no stays |
| Gentle, Quiet hours | `test_stay_checker.py`: simulated day with 150 due stays; change at 22:30 |
| Page reader | `test_reader.py`: token, allowed host, one at a time, refused detection |
| Upgrade | Start on a copy of the present schema; both fewo-direkt rentals keep their data |

## Rollout

1. Operator: install Chrome on the Mac mini, start the reader, add the two
   settings to the server's `.env`.
2. Step 0. Only then build, test and deploy.
3. Update specs 007 (FR2, FR3, FR6, FR8) and 009 (page reader) in the same
   commit; `CHANGELOG.md` entry with `rentals-de` and `rentals-en`; broadcast.

## Rules check

There is no `memory/constitution.md`, so the plan is checked against `CLAUDE.md`:

| Rule | Plan |
|---|---|
| Announce every change to the chats using the bot | Rollout 3 |
| Specs change in the same commit | Rollout 3 |
| Tests per bot folder, Python 3.10 or newer | Test strategy |

## Risks

- **fewo-direkt may refuse at this volume, or its terms may not allow automated
  reading.** Step 0 tests the first; the second is the operator's decision.
- **Wording changes** turn answers into `unknown`: never a false "booked", and
  the chat hears about it after 3 days.
- **"Not free" is not always "booked"** (arrival days, owner blocks), hence
  "probably booked" in the message.
