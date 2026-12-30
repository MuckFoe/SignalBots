# 014 – Trip settings and requirements: plan

Input: `spec.md` (no open questions). Stand-in constitution: `CLAUDE.md` (there is no
`memory/constitution.md` yet). All code lives in `HouseRentalTracker/`.

## Architecture

Six new modules, plus small hooks into existing ones. No new service, no new
dependency.

| Module | Role | Spec |
|---|---|---|
| `requirement_store.py` (new) | Tables, CRUD for requirements, stored last result per house | FR2–FR6, NFR Durable/Per chat |
| `requirement_parse.py` (new) | Deterministic condition reader: text → `Condition`, `Unreadable` or `FlightTime` | FR2, FR5, FR18, FR16 |
| `requirement_check.py` (new) | `decide()` (pure) and the check flows: on add, on change, on request, after the nightly poll | FR7–FR15, FR17–FR19 |
| `requirement_render.py` (new) | de/en texts: settings, confirmations, result lines, list summary, change alert, trip-change alert | FR1, FR9, FR11–FR16, FR20 |
| `page_store.py` (new) | Keeps the last read page text per listing (no HTML) and its hash | FR21 |
| `requirement_llm.py` (new) | Asks the local LLM whether the kept text states a requirement; checks the quote is in the text word for word; caches the answer per text hash | FR22 |
| `page_facts.py` | The LLM prompt asks for every amenity and house rule the page names (open `amenity:` / `rule:` families), not only the common ones | FR21 |
| `poller.py` | `record_page_facts` also calls `page_store.keep(...)`, on add and on every nightly read | FR21 |
| `trip_parse.py` | Short commands: `settings <trip>`, `check <trip>`, `trip <trip> need <req>`, `trip <trip> drop <req>` | FR1–FR4, FR13, FR16 |
| `free_text.py` | New kinds `trip_settings`, `trip_require`, `trip_unrequire`, `trip_check`; new `Intent` fields `requirement`, `condition` | FR16 |
| `trip_free_text.py` | Map the new kinds to the new parse intents; trip/house references resolve as today (`Clarify` when ambiguous) | FR16, NFR Clear on doubt |
| `trip_handlers.py` | Dispatch new intents; `finish_add`, `_assign`, `trip_answer`, `_move` add the result lines; `_update` (guests/address/dates/window) re-checks and adds the not-met/unknown message | FR6, FR8, FR11, FR20 |
| `trip_render.py` | `section()` adds one summary line under each house of a trip that has requirements | FR14 |
| `listing_questions.py` | `_note_key` maps a note to a requirement's fact key; `_save_note` then re-decides that house | FR10 |
| `listing_facts.py` | New key `crow_distance_key(start)`, kept apart from the road `distance_key` | FR18 |
| `app.py` | `_run_poll` passes the outcomes to `requirement_check.after_poll` and sends the messages it returns | FR15 |
| `storage.py` | Add the four new tables to `MIGRATION.scope_tables` | NFR Durable (moves with the group, spec 002) |
| `trip_store.delete_trip` | Also deletes the trip's requirement and result rows (as it already does for `trip_check_state`) | NFR Per chat |

How the parts connect:

```
message ─► trip_parse / free_text ─► trip_free_text ─► trip_handlers
                                                         │
             requirement_parse ◄─ add/change ────────────┤
             requirement_store ◄─────────────────────────┤
                                                         ▼
 listing_fact file ─┐                            requirement_check.decide
 trip_check_state  ─┼─► FactView ───────────────►   (met / not met / unknown + fact)
 coords, trip geo  ─┘                                    │
                                                         ▼
                                               requirement_render (de/en)
nightly: poller.poll_all ─► app._run_poll ─► requirement_check.after_poll ─► _notify_scope
```

The model only *classifies* the message and copies out the trip, the requirement
name and the condition as written. `requirement_parse` reads the condition
deterministically, so a condition the parser cannot read is never stored (FR5).

## Data model

Two tables, created by `requirement_store.ensure_schema(conn)` (idempotent,
called where `trip_store.ensure_schema` already is).

```sql
CREATE TABLE IF NOT EXISTS trip_requirement (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope_id TEXT NOT NULL,
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    name TEXT NOT NULL,            -- as the member wrote it (FR16)
    name_key TEXT NOT NULL,        -- trip_store.name_key(name)
    kind TEXT NOT NULL CHECK (kind IN ('yes_no','number','text')),
    subject TEXT NOT NULL,         -- see subjects below
    op TEXT,                       -- number: '>=','>','<=','<','='
    number REAL,                   -- number: threshold in the subject's base unit
    unit TEXT,                     -- as shown back: 'h', 'km', '€', ...
    wanted INTEGER,                -- yes_no: 1 = must have, 0 = must not have
    text TEXT,                     -- text: the words that must appear
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (trip_id, name_key)     -- FR3: same name replaces
);
CREATE TABLE IF NOT EXISTS trip_requirement_result (
    scope_id TEXT NOT NULL,
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    listing_id INTEGER NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
    req_key TEXT NOT NULL,         -- 'req:<id>' or 'guests' (built-in, FR6)
    result TEXT NOT NULL CHECK (result IN ('met','not_met','unknown')),
    fact_value TEXT,               -- the deciding value, for the FR15 "380 € → 420 €" text
    checked_at TEXT NOT NULL,
    PRIMARY KEY (trip_id, listing_id, req_key)
);
```

Two more tables for FR21 and FR22, created by `page_store.ensure_schema` and
`requirement_llm.ensure_schema`:

```sql
CREATE TABLE IF NOT EXISTS listing_page (
    scope_id TEXT NOT NULL,
    listing_id INTEGER PRIMARY KEY REFERENCES listings(id) ON DELETE CASCADE,
    page_text TEXT NOT NULL,       -- llm_extract.page_text output, as read
    text_hash TEXT NOT NULL,       -- sha256 of page_text
    read_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS requirement_page_answer (
    scope_id TEXT NOT NULL,
    listing_id INTEGER NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
    question_key TEXT NOT NULL,    -- normalized requirement name + condition, so two trips asking the same share it
    text_hash TEXT NOT NULL,       -- the kept text it was asked against
    verdict TEXT NOT NULL CHECK (verdict IN ('has','has_not','not_stated')),
    quote TEXT,                    -- passage found word for word in page_text
    asked_at TEXT NOT NULL,
    PRIMARY KEY (listing_id, question_key)
);
```

One row per listing: a new read replaces the old one (FR21). An answer whose
`text_hash` differs from the current `listing_page.text_hash` is stale and is
asked again.

The guest requirement (FR6) is not stored as a row. It is derived from
`trips.guests` every time, so it follows the guest count and cannot be removed
on its own.

**Subjects**, and where `decide` reads each one:

| subject | condition kind | read from | trip-dependent |
|---|---|---|---|
| `guests` (built-in) | number ≥ trips.guests | fact `max_guests` | yes (FR6) |
| `bedrooms`, `beds`, `bathrooms` | number | facts of the same key | no |
| `price_per_night`, `total_price` | number (€) | `trip_check_state` snapshot of that trip; snapshot `currency` must match the unit, otherwise unknown | yes (FR8) |
| `available` | yes_no | `trip_check_state` snapshot `available` | yes |
| `drive_time` | number (min, written as h/min) | `trip_check_state.drive_minutes`, then derived `drive_time_key(start_address)`, then a routing lookup | yes (FR8, FR19) |
| `crow_distance` | number (km) | haversine(trip `start_geo`, listing coords), stored as derived fact `crow_distance_key(start)`, mark `computed` | yes (FR18) |
| `amenity:<slug>` / `rule:<slug>` | yes_no | page fact or note of that key (`pets` → `rule:pets`, etc.); with neither, `requirement_llm` on the kept text (FR22) | no |
| `text` | text | a note naming it, then `requirement_llm` on the kept text (FR22) | no |

Order for a yes/no or text requirement: a group note, then a page fact, then
the LLM answer. The first source that decides it wins, so a member's note
overrides the page.

A window-only trip (FR17) with a price or `available` subject asks the seam
`requirement_check.window_search(trip, listing_row, condition) -> WindowAnswer | None`.
Until spec 011 is merged, the seam returns `None`, which gives *unknown* with
the reason "search inside a window not available yet".

## Contracts

```python
# requirement_parse.py
@dataclass(frozen=True)
class Condition:
    kind: str                 # 'yes_no' | 'number' | 'text'
    subject: str              # see subjects
    op: str | None = None
    number: float | None = None
    unit: str | None = None
    wanted: bool | None = None
    text: str | None = None
class Unreadable: ...         # FR5: ask how it is meant
class FlightTime: ...         # FR18: offer a straight-line distance

def parse_condition(name: str, condition: str | None, lang: str) -> Condition | Unreadable | FlightTime
def describe(cond: Condition, name: str, lang: str) -> str   # "bedrooms: at least 5" (FR2 echo)

# requirement_store.py
@dataclass(frozen=True)
class Requirement:
    id: int; trip_id: int; name: str; cond: Condition
def ensure_schema(conn) -> None
def put(conn, scope_id, trip_id, name, cond) -> tuple[Requirement, Requirement | None]   # (new, replaced) FR3
def remove(conn, scope_id, trip_id, name) -> bool                                       # FR4
def of_trip(conn, scope_id, trip_id) -> list[Requirement]
def effective(conn, scope_id, trip) -> list[Requirement]      # with the built-in guests one first (FR6)
def get_results(conn, scope_id, trip_id, listing_id) -> dict[str, tuple[str, str | None]]
def save_results(conn, scope_id, trip_id, listing_id, results: dict[str, tuple[str, str | None]], at: str) -> None

# requirement_check.py
@dataclass(frozen=True)
class Result:
    status: str                       # 'met' | 'not_met' | 'unknown'
    value: str | None = None          # deciding value as shown ("6", "380 €", "1900 km")
    fact: listing_facts.Fact | None = None   # for mark wording (FR9); None when from a snapshot
    source: str | None = None         # 'page'|'note'|'looked_up'|'computed'|'check' (trip snapshot)
    reason: str | None = None         # unknown: 'no_fact'|'no_route'|'routing_down'|'no_start'|'currency'|'no_window_search'|'no_text'|'llm_down'
    quote: str | None = None          # FR22: the passage from the kept text
    period: tuple[date, date] | None = None  # FR17

@dataclass(frozen=True)
class FactView:                       # everything known about one listing for one trip; no fetch
    file: list[listing_facts.Fact]
    snapshot: dict | None             # trip_check_state of (listing, trip)
    page_answers: dict[str, PageAnswer | None]   # by requirement id, filled before decide()
    drive_minutes: int | None
    coords: tuple[float, float] | None
    start_geo: tuple[float, float] | None

def decide(cond: Condition, view: FactView, trip) -> Result          # pure, no I/O (FR7, FR8)
def check_house(storage, conn, scope_id, trip, listing_row, *, lookups_ok: bool, ask_ok: bool = True) -> list[tuple[Requirement, Result]]
    # builds the FactView. lookups_ok=False (nightly, list) uses only stored values; True also allows
    # a geocode or routing call. ask_ok lets requirement_llm ask the LLM when no fresh answer exists
    # (False only for the list, FR14). Never a page fetch (NFR). Saves the results.
def recheck_after_trip_change(storage, scope_id, trip) -> str
    # FR20: re-decides every house; '' when all met, else the not-met/unknown message
def check_trip(storage, scope_id, trip) -> list[tuple[row, list[tuple[Requirement, Result]], bool]]
    # every house, with a flag for "changed against the stored result" (FR12, FR13)
def after_poll(storage, outcomes) -> list[tuple[str, str]]   # (scope_id, message) per house+trip with changes (FR15)
def window_search(trip, listing_row, cond) -> object | None   # FR17 seam, None for now

# page_store.py
@dataclass(frozen=True)
class KeptPage:
    listing_id: int; text: str; text_hash: str; read_at: str
def ensure_schema(conn) -> None
def keep(conn, scope_id, listing_id, page_text: str, at: str) -> bool  # True when the text changed; never stores HTML
def get(conn, scope_id, listing_id) -> KeptPage | None

# requirement_llm.py
@dataclass(frozen=True)
class PageAnswer:
    verdict: str          # 'has' | 'has_not' | 'not_stated'
    quote: str | None
def ensure_schema(conn) -> None
def question_key(name: str, cond: Condition) -> str
def answer(conn, scope_id, listing_id, name: str, cond: Condition, *, ask_ok: bool) -> PageAnswer | None
    # cached answer for the current text hash; otherwise, if ask_ok, one llm_extract.complete_json call.
    # A quote not found in the text (llm_extract._norm containment) becomes 'not_stated'.
    # None: no kept text, or ask_ok False with no fresh answer, or the LLM is off or unreachable.

# trip_parse.py (new intents)
@dataclass class TripSettings: trip: str
@dataclass class TripCheck:    trip: str; listing: str | None = None; requirement: str | None = None  # "why" = listing+requirement (FR9)
@dataclass class TripRequire:  trip: str; name: str; condition: str | None
@dataclass class TripUnrequire: trip: str; name: str

# free_text.Intent: new optional fields
requirement: str | None = None   # name as written
condition: str | None = None     # condition as written, untouched
```

Short-command grammar (both languages): `settings|einstellungen <trip>`,
`check|prüfe <trip>` (with no trip name, `check` stays the existing command),
`trip <trip> need|braucht <name>[: <condition>]`,
`trip <trip> drop|ohne <name>`.

## Behaviour notes per flow

- **Add / replace / remove (FR2–FR5, FR18):** parse, then store, then
  `check_trip(lookups_ok=True)`, and reply with the confirmation (with
  `describe()`, plus "replaced" for FR3) followed by the FR12 block. Houses
  whose result did not change are summed up in one line. `Unreadable` and
  `FlightTime` store nothing.
- **Guest count, start address, dates or window changed (FR6, FR8, FR20):**
  after `update_trip`, `_update` calls `recheck_after_trip_change` with
  `lookups_ok=True`. When any house is *not met* or *unknown* on any
  requirement, one message follows the confirmation, grouped by house. When
  everything is met, only the confirmation goes out. A rename alone does not
  re-check.
- **Page kept (FR21):** `record_page_facts` already runs on add and on each
  nightly read. It now also calls `page_store.keep`, even when no facts were
  read, as long as the page text is not empty. A failed read keeps the old
  page. The `page_facts` prompt lists the open `amenity:` / `rule:` families
  with examples, so the model names everything it finds. The existing
  `_on_page` check still drops anything not on the page.
- **LLM on the kept text (FR22):** one call per (listing, requirement), in the
  same JSON style as `page_facts`: `{"verdict": "has|has_not|not_stated",
  "quote": "..."}`. It only runs when no answer exists for the current text
  hash. At night it only runs for houses whose text changed and whose trips
  have such requirements, so the number of LLM calls stays small.
- **House into trip (FR11):** after `add_to_trips` in `finish_add`, `_assign`,
  `trip_answer` and `_move`, the result lines are appended to the same reply,
  but only for trips that have requirements (a guest count counts). A trip with
  none replies byte-for-byte as before. A failing house is still added and the
  bot asks nothing.
- **Check / why (FR9, FR13):** one block per house with every requirement:
  ✓ / ✗ / ? plus the deciding value and its mark, in `listing_render`'s mark
  words. Unknown shows its reason (FR19).
- **List (FR14):** `trip_render.section` reads the stored results (no lookups)
  and adds "3 met, 1 not met: sauna" under each house. A chat whose trips have
  no requirements and no guest count gets the same output as before (golden
  files `testdata/overview_golden_*.txt` unchanged).
- **Note answers an unknown (FR10):** `_note_key(note, requirement_names)`
  returns the requirement's fact key when the note names it ("Haus 2 hat eine
  Sauna" → `amenity:sauna`, value yes). After `_save_note`, the house is
  re-decided for its trips and the changed lines are added to the reply.
- **Nightly (FR15):** `after_poll` runs after page facts and `trip_check_state`
  are written. For each polled house in a trip with requirements it re-decides
  with `lookups_ok=False`, compares with `trip_requirement_result`, and sends
  one message per (house, trip) that lists each requirement whose result
  changed, old → new with values. It then saves the new results, so the same
  reading again sends nothing.

## Test strategy

Unit tests use the existing patterns: in-memory or temp sqlite `Storage`,
`llm_extract.set_client(FakeLlm(...))` for the classifier, and patched
`lookups` / `Poller.initial_scrape`, so no test touches the network. All new
test files follow `test_*.py` and run under Python 3.10.

| Test file | Level | Covers |
|---|---|---|
| `test_requirement_parse.py` | unit | condition kinds, units, ops, de/en wording, `Unreadable`, `FlightTime` |
| `test_requirement_store.py` | unit | put/replace/remove, per-chat isolation, cascade on trip delete, scope move includes both tables |
| `test_requirement_decide.py` | unit, pure | `decide` for every subject and every reason for unknown |
| `test_requirement_flows.py` | integration (handlers + store + fake LLM) | settings, add/change/remove replies, re-check block, add-house lines, check, why, note answer |
| `test_requirement_poll.py` | integration (poller outcomes → `after_poll`) | change alerts, no repeat |
| `test_page_store.py` | unit | keep/replace, hash, no HTML stored, scope move, cascade |
| `test_requirement_llm.py` | unit, FakeLlm | verdicts, quote must be on the page, cache per text hash, LLM off |
| `test_trip_render.py`, `test_listing_render.py` golden | regression | list summary lines; unchanged output without requirements |

Acceptance criteria → tests:

| AC | Test |
|---|---|
| FR1 | flows: `settings skiing` shows guests, dates or window, address, requirements; unset values shown as not set |
| FR2 | parse: the three example sentences give `bedrooms ≥ 5`, `drive_time < 360 min`, text "lake view"; flows: confirmation echoes "bedrooms: at least 5" |
| FR3 | store + flows: second `bedrooms` replaces, reply says replaced |
| FR4 | flows: remove sauna confirmed; remove pool says unknown, nothing changes |
| FR5 | parse `Unreadable` for "bedrooms nice"; flows: nothing stored, asks |
| FR6 | decide: 10 guests vs max_guests 8 is not met; after `trip_update(guests=8)` the stored result is met; `remove` of the guest requirement refused |
| FR7 | decide: no sauna fact and no note gives unknown (reason `no_fact`), never not met |
| FR8 | decide with two trips' views (Munich 180 min, Stuttgart 300 min) gives met / not met |
| FR9 | flows: "why" names "6" and the page mark |
| FR10 | flows: "Haus 2 hat eine Sauna" stores note `amenity:sauna` and the result becomes met |
| FR11 | flows: add a listing to Skiing shows sauna met, bedrooms not met, no question; add to Summer gives the old reply exactly |
| FR12 | flows: adding "pets allowed" gives one message with three houses; unchanged houses in one line |
| FR13 | flows: `check skiing` gives 2 houses × 3 results |
| FR14 | trip_render: "3 met, 1 not met: sauna"; golden unchanged without requirements |
| FR15 | poll: 380 → 420 € gives one alert, repeat gives none; sauna page fact gone gives met → unknown alert |
| FR16 | flows (FakeLlm, chat en): "Skifahren braucht eine Sauna" stores "Sauna: yes" on Skifahren, reply in English; short command `trip skifahren need sauna` does the same |
| FR17 | decide: window-only trip with a price or availability requirement → unknown, reason `no_window_search` (the period cases come with spec 011) |
| FR18 | decide: Stuttgart → Lisbon about 1900 km ≤ 3000 is met, mark computed, stored under `crow_distance_key`; parse "max 24 h flight" gives `FlightTime` and the offer reply |
| FR19 | decide: routing gives `None` (no route) → drive unknown `no_route`; `LookupUnavailable` → `routing_down`; the distance is still decided |
| FR20 | flows: guests 8 → 10 gives confirmation plus one message about house 2; back to 8 gives the confirmation only; an address with no route gives a drive-time *unknown* message |
| FR21 | poll: add, then a nightly read with new text, then `page_store.get` holds the new text; page_facts with FakeLlm keeps `amenity:sauna`, `amenity:ski_room`, `rule:pets`=no |
| FR22 | requirement_llm + flows: "Panoramablick auf den See" gives met with a quote in the why answer; no lake gives unknown; "kein Skikeller" gives not met; a quote not in the text gives unknown; LLM off gives unknown; a second check makes 0 FakeLlm calls |
| NFR No extra page loads | poll + flows: the scraper registry mock records no extra `scrape` call from any check |

## Constitution compliance (`CLAUDE.md` stand-in)

1. **Every deployed change is announced in each chat's language:** users will
   notice this change, so the release adds a `CHANGELOG.md` entry with
   ` ```rentals-de``` ` and ` ```rentals-en``` ` blocks, describing what members
   type (`settings`, `need`, `check`) and what they will see. The chores and
   expenses bots get no block. Then commit, push, deploy, verify, broadcast dry
   run, `--send`. This plan does not do the release itself; it becomes the last
   task in `tasks.md`.
2. **Spec updated in the same commit as the behaviour change:** spec 014 is the
   spec. Spec 013's FR11/FR13/FR14 (add reply, trip list) and spec 012 (new
   `crow_distance` key, `_note_key` mapping) change behaviour, so each commit
   that touches them adds a cross-reference line to those specs.
   `specs/README.md` lists 014.
3. **Tests per bot folder, Python 3.10 or newer:** all tests sit in
   `HouseRentalTracker/` and run with `python -m unittest discover -p 'test_*.py'`.
   No 3.11-only features (`Self`, `StrEnum`, `tomllib`, `except*`).
4. **Scripts need paramiko and `.env` through `ssh_config.py`:** this plan does
   not change any script. Deploy uses the existing scripts as they are.

**Flagged for you:**

- FR17 is out of this release (decided 2026-12-29): spec 011 is not ready.
  Price and availability requirements on a window-only trip give *unknown*
  (reason `no_window_search`) behind the `window_search` seam, which returns
  `None`. Only that path is built and tested; the met / not met by period path
  comes with spec 011.
- FR21 keeps only the page text (the reader's cleaned text, not the HTML) and
  the facts the LLM extracts from it, one copy per listing, replaced on each
  read.
