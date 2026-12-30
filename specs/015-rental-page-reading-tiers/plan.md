# 015 – Reading rental pages in tiers: plan

Plan for `spec.md` (approved 2026-12-30). Written 2026-12-30.

## Where this sits

Spec 011 is paused at task 3. Its page reader (task 1) and trial script
(task 2) exist. Everything that would call the reader (`fewo_direkt.py`,
`stay_checker.py`, the `page_loads` table, `check`) is still unbuilt
(tasks 4–20). 015 adds one module between those parts and the reader, plus a
second browser in the reader. When 011's unbuilt tasks are built, they call
that module instead of the reader directly. So **015's tasks go before 011's
tasks 5, 6, 10 and 16**, and those 011 tasks are changed to match (see
"Conflicts with 011").

## Architecture

```
VM, rental-bot container                               Mac mini
stay_checker.py ──> page_tiers.py ──> tier 1: adapter.api_reader (none today)
   (011)              │   │       └─> page_reader_client.py ──HTTP──> reader.py
commands.py ──────────┘   │              "browser": ordinary | last_resort      ├─ Chrome via Playwright  (tier 2)
   (check, 011)           v                                                     └─ Chrome via Patchright  (tier 3)
                      storage.py: reads, site_state                             loads.json (cap ledger)
                          │
reading_admin.py (CLI: log, status, resume)     operator_alert.py ──> SignalClient.send_message
```

| Part | New / changed | Job | Spec |
|---|---|---|---|
| `HouseRentalTracker/page_tiers.py` | new | Chooses the tier for a site, enforces caps, records every check, moves sites between tiers, pauses | FR1–FR11, FR13, FR14 |
| `HouseRentalTracker/page_reader_client.py` | new | One `POST /read` to the Mac mini, maps the reply to a `LoadResult` | FR2, FR4 |
| `HouseRentalTracker/operator_alert.py` | new | Sends the pause message to the operator by Signal and writes it to the log | FR11 |
| `HouseRentalTracker/reading_admin.py` | new | Operator CLI run with `docker compose exec`: read the record, see site states, lift a pause | FR10, FR13 |
| `HouseRentalTracker/storage.py` | changed | Tables `reads` (replaces 011's `page_loads`), `site_state`; two columns on `stays` | FR4–FR11 |
| `HouseRentalTracker/commands.py` | changed | `check` answers "comes later" or "can't check right now" plus link | FR9, FR12 |
| `macmini/page-reader/reader.py` | changed | Second opener with Patchright; `browser` field; own cap ledger | FR7, FR8, NFR home connection |
| `macmini/page-reader/requirements.txt`, `README.md` | changed | `patchright`; how tier 3 is installed | — |

**Who decides what.** The bot (`page_tiers.py`) decides tiers, caps, periods
and pauses, because it holds the database, survives restarts and knows which
check is due. The reader only opens what it is told to. It also keeps its own
cap ledger as a second guard, because it is the part that uses the home
connection (NFR "Home connection"). The two use the same numbers, so the
reader's guard should never trigger in normal running. If it does, that's a bug,
and it shows up in the log.

**Tier 3 browser rules.** Patchright with `channel="chrome"` (the installed
Chrome), `headless=False`, no custom user agent, `locale="de-DE"`, a fresh
profile per load, optional cookies declined. Same page logic as tier 2
(`_load`), only the opener differs. No proxy, no account, no CAPTCHA solving
(Out of scope).

**Tier 1.** Every adapter gets an optional `api_reader` (an object with
`read(url, check_in, nights, guests) -> StayAnswer`). It is set only when the
site's API access is configured. No site has API access today (Vrbo's API is
partner-only), so it is `None` for fewo-direkt. The code path exists and is
tested with a fake API (AC1, AC3). HomeToGo keeps its own adapter as in 011. It
reads no pages, so no browser tier or cap applies to it, and 015 doesn't change
it.

**Time.** All "day" rules use the `Europe/Berlin` calendar day, and the reading
window stays 07:00–23:00 (011). "7 days" means 7 × 24 h from the moment of the
switch.

## Data model (`rentals.db`)

011's planned `page_loads` table is replaced by `reads`. It is not built yet,
so nothing has to be migrated. 011 task 5 creates `reads` instead.

```sql
CREATE TABLE reads (                  -- one row per check (FR10); also the cap ledger
  id INTEGER PRIMARY KEY,
  at TEXT NOT NULL,                   -- UTC ISO
  site TEXT NOT NULL,                 -- e.g. 'fewo-direkt.de'
  listing_id INTEGER, check_in TEXT, nights INTEGER,
  tier INTEGER,                       -- 1, 2, 3; NULL when nothing was tried
  loaded INTEGER NOT NULL DEFAULT 0,  -- 1 = a browser page was opened (counts for FR7/FR8)
  outcome TEXT NOT NULL,              -- 'answered' | 'unclear' | 'refused' | 'failed' | 'postponed' | 'paused'
  not_before TEXT,                    -- for 'postponed': next allowed time
  on_demand INTEGER NOT NULL DEFAULT 0);
CREATE INDEX reads_site_at ON reads (site, at);

CREATE TABLE site_state (
  site TEXT PRIMARY KEY,
  tier3_until TEXT,                   -- FR4/FR5: last-resort browser until then
  stopped_day TEXT,                   -- FR6: Berlin date with no more loads
  paused_at TEXT, paused_note TEXT,   -- FR11/FR12
  resumed_at TEXT);                   -- FR13: refusals before this don't count for FR11
```

- `stays` (011) gets `asked_scope TEXT, asked_at TEXT`. Set when a person asks
  for a check that has to wait (FR9). Cleared when the answer has been sent.
- `reads` rows older than 30 days are deleted. FR11 looks back 7 days, and the
  operator gets a month of record.
- Caps are counted from `reads` (`loaded = 1`), so a restart doesn't reset them
  (NFR "Home connection").

## Contracts

**`page_tiers.py`** (clock passed in, for tests)

```python
@dataclass(frozen=True)
class Plan:                    # what to do for one check now
    action: str                # 'api' | 'ordinary' | 'last_resort' | 'wait' | 'paused'
    not_before: datetime | None   # for 'wait'

def plan_check(storage, site: str, has_api: bool, now: datetime) -> Plan
    # paused → 'paused'; has_api → 'api'; stopped today → 'wait' (next day 07:00)
    # tier3_until > now → 'last_resort' if FR8 allows, else 'wait'
    # else → 'ordinary' if FR7 allows, else 'wait'

def read_stay(storage, adapter, listing, check_in: date, nights: int,
              now: datetime, on_demand: bool = False) -> StayAnswer
    # runs plan_check, does at most one API call or one load, records one `reads` row,
    # applies the state changes below, returns the tier-free answer (FR14)

def next_slot(storage, site: str, now: datetime) -> datetime
    # earliest time the site's current tier may load again (used by stay_checker's gap)

def resume(storage, site: str, now: datetime) -> None   # FR13
```

`StayAnswer` (011) gains outcomes so the rest of the bot sees only these
(FR14): `state` is `'free' | 'not_free' | 'unknown'`, `outcome` is
`'answered' | 'unclear' | 'refused' | 'failed' | 'postponed' | 'paused'`, plus
`not_before` for `postponed`. No field names the tier.

**State changes in `read_stay`**

| Result | Effect |
|---|---|
| tier 1 error / no answer | `failed`; no browser (FR3) |
| tier 2 refused | `tier3_until = now + 7 d`; this check `refused`, no retry (FR4) |
| tier 2 load on a site whose `tier3_until` has passed | `tier3_until` cleared (FR5) |
| tier 3 refused | `stopped_day = today`; then FR11 check: distinct Berlin days with a tier-3 refusal since `max(now − 7 d, resumed_at)` ≥ 3 → `paused_at`, `operator_alert.site_paused(...)` |
| `wait` | `postponed` row with `not_before` (FR9) |
| paused | `paused` row, no load (FR12) |

**FR7/FR8 rules**: ordinary means the last ordinary load on the site is ≥ 60 min
ago. Last resort means fewer than 6 last-resort loads today and the last one
≥ 120 min ago. `next_slot` gives the earliest time those allow, inside
07:00–23:00. When nothing fits today, it gives the next day at 07:00.

**`page_reader_client.py`**

```python
@dataclass(frozen=True)
class LoadResult:
    outcome: str               # 'ok' | 'refused' | 'error' | 'capped'
    text: str
    next_at: datetime | None   # for 'capped'
def load(url: str, wait_for: list[str], browser: str, timeout: float = 25) -> LoadResult
```

**Page reader**: `POST /read` gets one new field. Old callers (`trial.py`) keep
working.

```json
{"url": "…", "wait_for": ["…"], "timeout": 25, "browser": "ordinary"}
```

- `browser`: `"ordinary"` (default, Playwright, as today) or `"last_resort"`
  (Patchright). Anything else gets 400.
- Before opening, the reader checks its ledger `~/page-reader/loads.json`
  (site → list of `{at, browser}` for the last 2 days, written before each load).
  Over FR7/FR8 → HTTP 429 `{"error": "cap", "next_at": "<ISO>"}`, nothing opened.
  The bot records this as `postponed`. It is never counted as a refusal by the
  site.
- The reply is unchanged: `{"outcome", "refused_requests", "text", "seconds"}`.

**`operator_alert.py`**

```python
def site_paused(site: str, refusal_days: list[date], client, now) -> None
```

Message to `RENTAL_OPERATOR_NUMBER` (new `.env` setting) through the existing
`SignalClient.send_message`, in German. It names the site, the three days, and
the resume command. The same text goes to the log at `WARNING`. Without the
setting, it only logs, and the bot warns once at start.

**`reading_admin.py`** (in the container:
`docker compose exec rentals python reading_admin.py …`)

- `log [--site S] [--days N]`: one line per `reads` row: time (Berlin), listing
  name, stay, tier, outcome, `not_before` (FR10, AC10).
- `status`: per site, the tier in use, `tier3_until`, loads today per tier,
  stopped or paused.
- `resume <site>`: calls `page_tiers.resume` (FR13). This clears `paused_at`,
  `tier3_until` and `stopped_day`, and sets `resumed_at`.

**Chat texts** (de/en, in `commands.py`). FR9: "I can't load that page right
now. I'll send you the answer around HH:MM." FR12: "I can't check <site> right
now. Here is the link: <url>." Neither mentions the tier (FR14). The on-demand
answer itself reuses 011's check reply.

## Behaviour on top of 011

- **stay_checker's gap** (011): `max(next_slot(site, now), 011 gap)`. 011's
  random 0.5–1.5 spread stays, but it never undercuts a cap.
- **On-demand `check`**: `read_stay(..., on_demand=True)`. If `postponed`, set
  `stays.asked_scope/asked_at`, reply with the FR9 text, and let stay_checker
  put that stay first at `not_before`. It sends the answer to `asked_scope` when
  it comes. If `paused`, reply with the FR12 text.
- **Exact watches due today** that hit `stopped_day` get a `refused` row and
  move to tomorrow (AC6). Rough-watch stays aren't "due" at a fixed time, so
  their loop just waits.

## Test strategy

Unit tests only, fixed clock, fake reader client, fake API adapter, fake Signal
client. No test touches a live site. Files: `HouseRentalTracker/test_page_tiers.py`,
`test_reading_admin.py`, `test_operator_alert.py`, additions to
`macmini/page-reader/test_reader.py`.

| AC | Test |
|---|---|
| AC1 | `test_page_tiers`: fake API answers → answer from API, reader client never called |
| AC2 | no API, empty `site_state` → `ordinary` load |
| AC3 | fake API raises → `failed`, no load; next call uses the API again |
| AC4 | ordinary refused at 10:00 → `tier3_until` = +7 d, no second load in that call; the next check and one on day 6 use `last_resort` |
| AC5 | stepped clock to day 8 → `ordinary`; refused again → new 7 days |
| AC6 | last resort refused at 14:00 → later checks that day: no load, `refused`, `next_slot` = next day 07:00 |
| AC7 | ordinary load 10:00, check at 10:20 → `postponed`, `not_before` 11:00 |
| AC8 | 6 last-resort loads today → 7th goes to next day; load at 08:00 → next not before 10:00; caps hold after a new `Storage` on the same file (restart) |
| AC9 | `check` command with slot in 40 min → FR9 text; stepped clock + stay_checker tick → answer sent to the asking chat |
| AC10 | `reading_admin log` after an API, ordinary and last-resort answer plus one postponed → lines show time, listing, tier, outcome |
| AC11 | refusals Mon/Wed/Fri → paused on Fri, fake Signal got one message naming site and the 3 days, log has the same text; Mon/Wed only → not paused |
| AC12 | paused → `check` makes no load, replies with the FR12 text and the link |
| AC13 | `resume` → next check `ordinary`; one refusal right after does not re-pause |
| AC14 | same listing answered by API and by last resort → identical chat text, no tier word (de and en) |
| NFR caps on the mini | `test_reader.py`: ledger refuses the 2nd ordinary load within 60 min and the 7th last-resort load in a day, with 429 `cap`, and the opener is not called; `browser` validation |

Live check before release (by hand, on the mini): one `last_resort` load of a
fewo-direkt stay through the reader, and the window shows a normal Chrome.

## Rollout

1. Operator: `uv pip install patchright` in the reader's env on the mini,
   restart the LaunchAgent, add `RENTAL_OPERATOR_NUMBER` to the server's `.env`.
2. Build, test, deploy together with 011 (015 has nothing to deploy alone,
   because no chat-facing reading exists without 011).
3. Update specs 011 (the "no stealth" rule now covers tiers 1–2 only; refusal
   handling and pace per 015) and 009 (page reader: `browser` field, ledger,
   operator alert) in the same commit. `CHANGELOG.md` entry with `rentals-de`
   and `rentals-en` (the "answer later" and "can't check right now" replies).
   Broadcast.

## Conflicts with 011, for the operator

- **Pace.** 011 planned about 100 loads per site per day, at least 5 minutes
  apart. FR7 allows at most 16 ordinary loads (07:00–23:00, one per hour), and
  FR8 at most 6 last-resort loads. So a rough watch with 54 stays needs about 4
  days for a full check on tier 2, or about 9 days on tier 3. The plan follows
  015. 011's confirmation text ("about N days for a full check") then divides
  by 16, or by 6 while on tier 3, instead of 100. **Please confirm that this
  slower full check is acceptable.** If not, the spec (FR7/FR8) needs changing,
  not the plan.
- **Refusal rule.** 011 says "`refused` closes the site until tomorrow". 015
  replaces that: a tier-2 refusal switches the site to tier 3 at the next check
  (FR4), and only a tier-3 refusal stops the day (FR6).
- **Trial go rule.** 011 task 3's "no refusal in 30 loads" was a go/no-go for
  building at all. With tiers, a tier-2 refusal is handled, not fatal. The
  fourth trial's result goes into notes.md as evidence for tier 2, as the spec
  says. Task 3's go rule should be reworded when it is written up.

## Rules check

There is no `memory/constitution.md`, so the plan is checked against `CLAUDE.md`:

| Rule | Plan |
|---|---|
| Announce every noticeable change to the chats, de and en | Rollout 3: `rentals-de` / `rentals-en` blocks for the two new replies |
| Spec changes in the same commit | Rollout 3: 011 and 009 updated with the code |
| Use `.venv`; new dependency in the bot's own `requirements.txt` | `patchright` goes into `macmini/page-reader/requirements.txt` (the mini's own env, as `playwright` today); no new dependency in the bot |
| Tests per bot folder, Python 3.10 or newer | Test strategy; all in `HouseRentalTracker/` and `macmini/page-reader/` |
| Deploy and verify, then broadcast | Rollout 2–3 |

## Risks

- **Home IP blocked** for fewo-direkt and its group, including booking by hand.
  The operator accepted this. The caps and the FR11 pause keep it small.
- **Patchright stops getting through** after a site update. Then FR6/FR11 pause
  the site and tell the operator, with no loop.
- **The site's terms** may not allow automated reading. That's the operator's
  decision, as in 011.
