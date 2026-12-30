# 011 – Rental watch for a rough period: plan

Plan for `spec.md` (approved 2026-12-28). Written 2026-12-28.

## Findings this plan rests on (2026-12-28)

| Check | Result |
|---|---|
| Bot's headless Chromium in the container, faked user agent | Page loads, its data requests get 429 |
| Real Chrome driven by a script on a Mac, visible window, nothing disguised, one load | 21 of 21 data requests OK; "Deine Daten sind verfügbar", 9.984 €; 5 s |
| fewo-direkt calendar | Does not mark booked days, so stays must be asked for one by one |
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
page reader (visible Chrome) <--- fewo_direkt.py  <--- stay_checker.py ---> storage.py
                                  HomeToGoAdapter <---      |
                                                            v
commands.py (add dialogue) --> period.py --> LLM       watch_messages.py --> chat
```

| Part | New / changed | Job |
|---|---|---|
| `macmini/page-reader/` | new | Small web service: opens one page in Chrome, returns its text. No parsing, so wording fixes ship with a normal bot deploy |
| `period.py` | new | Text to period, lengths or exact dates; list of stays. Rules first, then the LLM |
| `fewo_direkt.py` | new | Adapter: builds the dated link, calls the page reader, turns text into a stay answer |
| `stay_checker.py` | new | Background loop: picks the next stay, keeps pace and limits, stores the answer, records changes |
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
CREATE TABLE stays (
  listing_id INTEGER NOT NULL, check_in TEXT NOT NULL, nights INTEGER NOT NULL,
  state TEXT,                 -- 'free' | 'not_free' | NULL = never answered
  total_price REAL, currency TEXT NOT NULL DEFAULT 'EUR',
  tried_at TEXT, answered_at TEXT,
  PRIMARY KEY (listing_id, check_in, nights));
CREATE TABLE stay_changes (
  id INTEGER PRIMARY KEY, listing_id INTEGER NOT NULL,
  check_in TEXT NOT NULL, nights INTEGER NOT NULL,
  new_state TEXT NOT NULL, total_price REAL, seen_at TEXT NOT NULL, sent_at TEXT);
CREATE TABLE page_loads (
  site TEXT NOT NULL, loaded_at TEXT NOT NULL, outcome TEXT NOT NULL);
  -- 'answered' | 'unclear' | 'refused' | 'error'; rows older than 14 days are deleted
```

- `pending_listing_adds` gets `kind` and `lengths`.
- An exact fewo-direkt watch has one row in `stays`; its answer also goes
  through `apply_poll_result`, so history and change messages stay as in 007.
- `delete_listing` also deletes `stays` and `stay_changes`.
- On start, stored fewo-direkt rentals move from adapter `hometogo` to
  `fewo_direkt` and get their `stays` row (FR12). Safe to run twice.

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
about how many days a full check takes (stays on that site / the site's loads a
day under spec 015's caps, about 17, rounded up).
"No" returns to the dates question.

**Checking.** One loop per site, 07:00–23:00 `Europe/Berlin` (the container
clock is UTC; add `tzdata`). When a load may happen is decided by spec 015's
`page_tiers.next_slot` (one ordinary load per site an hour); the spec 007 watcher's
`browser_sites` loop already works this way. Order: stays never answered and exact
watches due today, then free stays, then the oldest. The daily count comes from
`page_loads`, so a restart does not reset it.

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
| FR12 | `test_fewo_direkt.py`: page texts saved in step 0. Live check of the October stay before release |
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
