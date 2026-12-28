# 010 – Festival shift reminders: plan

Plan for [spec.md](spec.md) (approved 2026-11-25). HOW only; the spec says what and why.

**Rules used in place of a constitution.** The repository has no
`memory/constitution.md`. As decided on 2026-11-25, this plan is checked against
`CLAUDE.md` and `specs/README.md`, and fitted to how the router and the rental
bot work today (`HouseBotRouter/`, `HouseRentalTracker/app.py`,
`HouseChoreTracker/llm_assist.py`, `deploy_stack.py`, `broadcast_changelog.py`,
`docker-compose.yml`).

## Architecture

### Overview

```
Signal / WhatsApp ──► bot-router ──(job "marstallwache")──► marstallwache-bot ──► Google Sheets API
                         │  keyword / picker               │  ▲             (read, write swaps)
                         │                                 │  └── local LLM (Ollama, Mac mini)
                         ◄──────── reply to the message ───┘
marstallwache-bot ──(outbox: reminders, notices, swap requests)──► signal-api / whatsapp-api
```

One new service, **`marstallwache-bot`**, built from a new folder
**`MarstallwacheBot/`**. It follows the other bots' pattern: a flat folder
of modules, Flask, `CMD ["python", "app.py"]`, its own SQLite volume, the
three-endpoint contract to the router, and its own sending to Signal and
WhatsApp for messages it starts itself. It shares no code with the other bots
(`signal_client.py` and `whatsapp_client.py` are copied from
`HouseRentalTracker/`, as the other bots do). Separate bot NFR.

The router learns a fourth job, `marstallwache`. No other bot changes.

### Router changes (`HouseBotRouter/`)

| Where | Change | Spec |
|---|---|---|
| `group_router.py` `Job` | add `"marstallwache"`; `GroupRouter.__init__` takes `marstallwache_bot_url` | FR5, FR6 |
| `group_router.py` | `contains_keyword(text) -> bool`: lower-case, drop spaces and hyphens, then substring test for the normalised `FESTIVAL_KEYWORD` (default `marstallwache`) | FR5, FR7 |
| `group_router.py` | `pickable_jobs(is_group: bool)`: `("chores","rentals")` in groups, `("chores","rentals","marstallwache")` in direct chats. `PICKABLE_JOBS` stays for groups | FR6, Out of scope: groups |
| `group_router.py` | `_MARSTALLWACHE_ALIASES = {"marstallwachebot","festival","fest","schichten","shifts","marstall"}` in `_parse_job_token`; a line `festival – MarstallwacheBot: Schichten beim Fest` in `JOB_TEXT` (direct-chat picker only) and in `JOB_SELECTED`. The job id `marstallwache` is the keyword itself, so no text the router shows (picker, `JOB_SELECTED`, switch menu) may contain it: they say `festival` and `MarstallwacheBot`. Typing the bare keyword takes the keyword route (accepted at once), never the picker route | FR6 |
| `group_router.py` | `new_chat_route(text, is_group) -> NewChatRoute` (pure; see Contracts), used by `app.py` for a chat with no job | FR5, FR6 |
| `app.py` `_process_incoming`, `job is None` branch | uses `new_chat_route`. **keyword** → `set_job(scope,"marstallwache")`, forward the message as it is. **picked marstallwache** → `set_job`, forward `language_command_for(lang or "de")`; the bot's reply (greeting + keyword question) replaces `job_set_ack`. Other picks are unchanged | FR5, FR6, FR30 |
| `app.py` | `MARSTALLWACHE_BOT_URL` env (default `http://marstallwache-bot:5003`) | — |
| `job_switch.py` | job names for `marstallwache`; `_handle_job_switch` offers `pickable_jobs(bool(group_id))` | FR6 |

`resolve_job` does **not** probe `marstallwache`: every festival chat gets an
explicit `group_jobs` row. After the purge (FR33) that row stays, so the chat
still reaches MarstallwacheBot, which now treats it as new and asks for the
keyword.

### MarstallwacheBot modules (`MarstallwacheBot/`)

| Module | Job | Spec |
|---|---|---|
| `app.py` | Flask endpoints; starts three daemon threads: send loop, plan loop, reminder loop | all |
| `config.py` | reads env once into a frozen `Config` | — |
| `clock.py` | `now() -> datetime` (aware, `FESTIVAL_TZ`, default `Europe/Berlin`); tests replace it | Time zone NFR |
| `storage.py` | SQLite access, all tables below, one `threading.RLock` around writes | Reliability NFR |
| `sheets.py` | `SheetClient`: Google Sheets REST v4, signed in as the operator's Google account (OAuth refresh token) | FR1, FR27 |
| `google_login.py` | run once on the operator's machine: browser login, writes the token file (not part of the container) | FR1, FR27 |
| `layout.py` | asks the LLM (thinking on) for a **layout map** of the sheet, one correction round, and checks it | FR1 |
| `plan_parse.py` | applies a layout map to the cell values (no LLM): shifts with cell references, plus unreadable rows | FR1, FR2 |
| `plan_sync.py` | one reading: fetch, layout, parse, diff, replace, notices; festival-over check and purge | FR1–FR4, FR33 |
| `names.py` | fuzzy matching of plan names (no LLM) | FR8, FR11, FR25 |
| `llm.py` | `LlmClient` for an OpenAI-compatible `/chat/completions` with strict `json_schema`, `temperature 0`; thinking off by default (intents), on for layout detection (own client, own timeout); fails open (`None`) | FR1, FR15, FR24 |
| `intents.py` | short commands first, then the LLM; returns a checked `Intent` | FR24, FR15, FR16 |
| `schedule.py` | reminder rules: check, describe in plain words, due times | FR15–FR19 |
| `reminders.py` | the reminder loop: what is due, write to the outbox, mark as sent | FR13, FR17, FR18, FR20 |
| `swaps.py` | draft, request, answer, expire, write to the sheet | FR25–FR29, FR14 |
| `dialogue.py` | `handle_message`: the per-chat state machine and the replies | FR5–FR32 |
| `texts.py` | every user-facing text, `de` and `en`, one key each | FR30, FR31, Ease of use NFR |
| `signal_client.py`, `whatsapp_client.py` | copied from `HouseRentalTracker/` | — |

### Threads and timing

- **Send loop**: takes the oldest `pending` outbox row, sends it (WhatsApp if
  the target has `@`, otherwise Signal direct), marks it `sent`, or `failed`
  after 3 attempts. The outbox is in SQLite, so a restart loses nothing
  (Reliability NFR).
- **Plan loop**: one reading at start, then every `PLAN_POLL_MINUTES`
  (default 10, fits the 15-minute NFR). It also runs the festival-over check
  (FR33).
- **Reminder loop**: every 30 s (fits the 2-minute NFR). It works out due
  reminders and lets unanswered swap requests run out (FR28).
- A module-level `plan_lock` keeps a plan reading and a swap write-back from
  running at the same time.

### Reading the plan

1. `SheetClient.read_all()` gets every tab's values (formatted values).
2. **Fingerprint** = hash of the tab titles plus each tab's first 3 rows and
   first 2 columns. If it matches `meta.layout_fingerprint`, the stored layout
   map is used again and the LLM is not called. Otherwise `layout.detect()`
   sends the LLM a compact preview (tab titles plus the first 15 rows of each
   tab, as `A1: value` lines) and gets a layout map back (schema below).
   Layout detection runs with thinking on (`FESTIVAL_LAYOUT_REASONING`) and
   its own long timeout (`FESTIVAL_LAYOUT_TIMEOUT_SECONDS`): it is slow, but it
   only runs when the fingerprint changes. If `layout.validate` finds problems,
   `detect` asks once more with its previous answer and the problems listed,
   and returns that answer (one correction round; step 3 checks it again).
3. `layout.validate(map, values)` rejects any column or row index outside the
   data, any unknown `kind`, and any `weekday_dates` or `year` that does not
   appear in the sheet's text (the date strings must occur in some cell or tab
   title, so the AI cannot invent dates). A rejected map means the reading has
   failed (FR4 path).
4. `plan_parse.parse(values, map)` → `ParseResult(shifts, unreadable)`. Rows
   layout: chore and date cells left empty below a filled one take the value
   above (merged cells). Grid layout: the slot label (`"Sa 14–16"`,
   `"10.07. 14:00-16:00"`) is parsed into date, start and end. Names in a cell
   are split on `, ; / + & \n`, ` und ` and ` and `. A shift that ends at or
   before its start ends on the next day.
5. `plan_sync` compares against the stored shifts (diff below), replaces them
   in one transaction, and writes notices to the outbox.

The supported layouts are the three named in the spec's *Open questions*:
`rows`, `grid` (chores on columns or on rows), and either one spread over
several tabs (one entry per tab in the map).

### Diff for change notices (FR3)

Per plan name: the old and new sets of `(chore, start, end)`. Equal items are
left out. A removed item and an added item with the **same chore and the same
date** are a *move*. What remains is *added* or *removed*. Each of them is one
notice, sent to every chat that follows that name (FR13). Names and shifts
whose content did not change get nothing. A swap the bot wrote itself (FR27)
has already updated the stored shifts, so the next reading finds no
difference.

### Swaps (FR25–FR29)

- **Draft**: the requester's own shift is the one their intent's chore and date
  point to. If more than one fits, the bot lists them by number. The other
  person comes from `names.match`. **No shift of theirs named = a one-way
  hand-over.** A swap needs their shift named too (`other_chore` and/or
  `other_day`); if that fits more than one of their shifts, they are listed by
  number, and if it fits none, the bot says so and changes nothing. The exact
  statement is then confirmed (FR25).
- **Request**: a `swaps` row with `status='pending'`,
  `deadline = min(start of the shifts involved)`. A `swap_request` text goes to
  every chat that follows the other name (FR26, FR14).
- **Answer**: the first yes or no wins (`UPDATE … WHERE status='pending'`).
  With yes, under `plan_lock`: read the affected cells again, check that each
  still holds the expected name (FR29), write all changed cells in **one**
  `batchUpdate` (only the name inside the cell text changes, separators stay;
  FR27), then update `shift_assignments`, then notify both names' followers.
  A failed check or write sets `status='failed'`, writes nothing more, and
  notifies both sides and the operator (FR29).
- **Expiry**: the reminder loop sets `pending` swaps past their deadline to
  `expired` and tells the requester (FR28).
- A chat with an open request (to answer) and no dialogue of its own: `ja` or
  `nein` answers that request. With more than one open request, the bot lists
  them by number first.

### Festival end (FR33)

`festival_end = max(shift end)`. When `now >= festival_end + 7 days`, every
table except `meta` is emptied in one transaction, `meta` keeps only
`purged_for=<festival_end>`, and the operator gets one notice. A reading whose
last shift ends more than 7 days ago is thrown away and not stored, so the
unchanged sheet does not fill the bot again. The sheet is never written here.

## Data model

SQLite at `DATABASE_PATH` (`/data/marstallwache.db`, volume `marstallwache-bot-data`).
Times are stored as ISO 8601 with the festival's offset.

```sql
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- layout_fingerprint, layout_map (JSON), plan_unreachable_notified ('0'/'1'),
-- unreadable_signature (hash of the last reported unreadable rows), purged_for

CREATE TABLE shifts (
  id        TEXT PRIMARY KEY,   -- sha1(chore|start|end|tab|anchor_cell)[:16]
  chore     TEXT NOT NULL,
  start_at  TEXT NOT NULL,
  end_at    TEXT NOT NULL,
  tab       TEXT NOT NULL,
  position  INTEGER NOT NULL    -- order in the reading
);
CREATE INDEX shifts_start ON shifts(start_at);

CREATE TABLE shift_assignments (
  shift_id  TEXT NOT NULL REFERENCES shifts(id) ON DELETE CASCADE,
  plan_name TEXT NOT NULL,
  cell      TEXT NOT NULL,      -- A1 reference incl. tab, e.g. 'Samstag'!E5
  PRIMARY KEY (shift_id, plan_name)
);
CREATE INDEX assignments_name ON shift_assignments(plan_name);

CREATE TABLE chats (
  chat_id    TEXT PRIMARY KEY,  -- router scope id, e.g. dm:+49…, dm:…@c.us
  target     TEXT NOT NULL,     -- send address (scope id without 'dm:')
  accepted   INTEGER NOT NULL DEFAULT 0,
  plan_name  TEXT UNIQUE,       -- claimed name; NULL until FR9
  language   TEXT NOT NULL DEFAULT 'de',
  schedule   TEXT,              -- JSON list of rules; NULL = default (FR17)
  paused     INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE TABLE follows (
  chat_id   TEXT NOT NULL REFERENCES chats(chat_id) ON DELETE CASCADE,
  plan_name TEXT NOT NULL,
  PRIMARY KEY (chat_id, plan_name)
);                              -- own name is a row too; FR12 forbids removing it

CREATE TABLE dialogue (
  chat_id    TEXT PRIMARY KEY REFERENCES chats(chat_id) ON DELETE CASCADE,
  kind       TEXT NOT NULL,     -- see DialogueKind
  payload    TEXT NOT NULL,     -- JSON
  created_at TEXT NOT NULL
);

CREATE TABLE swaps (
  id             INTEGER PRIMARY KEY,
  requester_chat TEXT NOT NULL,
  from_name      TEXT NOT NULL,
  from_shift     TEXT NOT NULL,   -- shift id
  to_name        TEXT NOT NULL,
  to_shift       TEXT,            -- NULL = hand-over
  snapshot       TEXT NOT NULL,   -- JSON: chore/start/end/cell of both shifts at request time
  status         TEXT NOT NULL,   -- pending|accepted|declined|expired|failed
  deadline       TEXT NOT NULL,
  answered_by    TEXT,
  created_at     TEXT NOT NULL
);

CREATE TABLE reminders_sent (
  chat_id   TEXT NOT NULL,
  plan_name TEXT NOT NULL,
  shift_key TEXT NOT NULL,       -- chore|start|end: a moved shift gets new reminders
  rule      TEXT NOT NULL,       -- canonical JSON of the rule
  sent_at   TEXT NOT NULL,
  PRIMARY KEY (chat_id, plan_name, shift_key, rule)
);

CREATE TABLE outbox (
  id         INTEGER PRIMARY KEY,
  target     TEXT NOT NULL,
  text       TEXT NOT NULL,
  status     TEXT NOT NULL DEFAULT 'pending',  -- pending|sent|failed
  attempts   INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
```

The bot keeps no message log; incoming text lives only as long as a
`dialogue` payload needs it (Privacy NFR, FR33).

### Layout map (LLM output, checked by `layout.validate`)

```json
{
  "tabs": [
    {"tab": "Plan", "kind": "rows", "header_row": 1,
     "columns": {"chore": "A", "date": "B", "start": "C", "end": "D",
                 "time_range": null, "names": ["E", "F", "G"]},
     "tab_date": null},
    {"tab": "Samstag", "kind": "grid", "chores_on": "columns",
     "header_index": 1, "label_index": 1, "tab_date": "10.07.2027"}
  ],
  "year": "2027",
  "weekday_dates": {"Sa": "10.07.2027", "So": "11.07.2027"}
}
```

`kind` ∈ `rows | grid`. Rows: `start`/`end` or `time_range` (one cell
`"14–16"`). Grid: `chores_on` ∈ `columns | rows`; `header_index` is the row
(or column) with the chore names; `label_index` is the column (or row) with
the slot labels. Indexes are 1-based. Every field outside this schema is
rejected.

### Reminder rules

```json
{"kind": "before", "minutes": 30}
{"kind": "clock", "day": "before" | "same", "time": "20:00"}
```

`minutes` 1–2880; `time` `HH:MM`; at most 4 rules; duplicates removed.
Default when `chats.schedule IS NULL`: `[{"kind":"before","minutes":60}]`
(FR17). A rule whose due time is at or after the shift's start is skipped for
that shift.

## Contracts

### Router ⇄ MarstallwacheBot (HTTP, same contract as the other bots)

| Endpoint | Request | Response |
|---|---|---|
| `GET /health` | — | `{"status":"ok","service":"marstallwache-bot"}` |
| `POST /internal/scope` | `{"scope_id","sender"?}` | `{"scope_id","has_admins": <chat accepted>, "is_ready": <has plan_name>, "is_admin": false, "language": <lang or null>}` |
| `POST /internal/handle` | `{"scope_id","sender","message","group_id"}` | `{"status":"processed","reply": str \| [str]}`; with `group_id` set: `{"status":"processed","reply":""}` (direct chats only) |

`language en`, `english`, `sprache deutsch` and the like, as the router sends
them after a pick or switch, set `chats.language`. A chat that has not been
accepted then gets the greeting and the keyword question (FR6, FR30).

### Router (pure, unit-tested)

```python
@dataclass(frozen=True)
class NewChatRoute:
    kind: Literal["keyword", "picked", "picker"]
    job: Job | None
    language: str | None

def contains_keyword(text: str, keyword: str = FESTIVAL_KEYWORD) -> bool
def pickable_jobs(is_group: bool) -> tuple[Job, ...]
def new_chat_route(text: str, is_group: bool) -> NewChatRoute
    # direct chat + keyword → keyword; then parse_job_and_language limited to
    # pickable_jobs(is_group) → picked; else picker
def job_picker_text(message_hint: str = "", is_group: bool = True) -> str
```

### MarstallwacheBot (Python)

```python
# sheets.py
class SheetClient(Protocol):
    def read_all(self) -> dict[str, list[list[str]]]        # tab -> rows of cell strings
    def read_cells(self, refs: list[str]) -> dict[str, str]  # 'Tab'!E5 -> value
    def write_cells(self, values: dict[str, str]) -> None    # one values:batchUpdate, RAW
    # spreadsheets.get?fields=sheets.properties.title, values:batchGet (FORMATTED_VALUE),
    # values:batchUpdate; auth: google.oauth2.credentials.Credentials loaded from the
    # authorized-user token file (client id, client secret, refresh token) + AuthorizedSession,
    # scope https://www.googleapis.com/auth/spreadsheets. Raises SheetError; a refresh that
    # Google refuses raises SheetAuthError (the FR4 notice then says: run google_login.py again).
class GoogleSheetClient(SheetClient):
    def __init__(self, sheet_id: str, token_file: str) -> None

# google_login.py (operator machine only; needs google-auth-oauthlib, not in requirements.txt)
#   python google_login.py <client_secret.json> <out_token.json>
#   installed-app flow on localhost, scope spreadsheets, writes the authorized-user JSON.

# layout.py
def fingerprint(values: dict[str, list[list[str]]]) -> str
def detect(values, llm: LlmClient) -> dict | None
    # llm = the layout client (thinking on). Invalid map → one correction round
    # (previous answer + problems), that answer is returned; None on LLM failure.
def validate(layout: dict, values) -> list[str]             # problems; [] = usable

# plan_parse.py
@dataclass(frozen=True)
class Shift:
    id: str; chore: str; start: datetime; end: datetime; tab: str; position: int
    names: tuple[tuple[str, str], ...]                     # (plan_name, cell)
@dataclass(frozen=True)
class Unreadable: tab: str; row: int; reason: str
@dataclass(frozen=True)
class ParseResult: shifts: list[Shift]; unreadable: list[Unreadable]
def parse(values, layout: dict, tz: ZoneInfo) -> ParseResult
def split_names(cell: str) -> list[str]
def replace_name(cell: str, old: str, new: str) -> str

# plan_sync.py
@dataclass(frozen=True)
class Change: plan_name: str; kind: Literal["added","removed","moved"]; old: Shift | None; new: Shift | None
def diff(old: list[Shift], new: list[Shift]) -> list[Change]
def run_once(storage, sheet: SheetClient, llm, now: datetime) -> None
def purge_if_over(storage, now: datetime) -> bool

# names.py
def fold(text: str) -> str                    # casefold, ä→ae ö→oe ü→ue ß→ss, collapse spaces
def match(query: str, plan_names: list[str]) -> list[str]
    # [] none; [x] one clear hit; [x, y, …] candidates, best first.
    # Exact folded match > first-name match > difflib ratio ≥ 0.8 on full name or first name.

# llm.py
class LlmClient:
    def __init__(self, base_url: str, model: str, timeout: float,
                 reasoning_effort: str | None = "none") -> None
        # "none" = thinking off (intents); "low"/"medium"/"high" = thinking on (layout);
        # None leaves the field out. The answer is message.content; a reasoning field
        # is ignored, a leading <think>…</think> is stripped. Thinking on: temperature
        # 0.6/top_p 0.95 (greedy thinking loops), and the schema goes into the system
        # message instead of response_format (Ollama's MLX runner stalls on grammar +
        # thinking); the JSON object is cut out of the content, layout.validate checks it.
        # app.py builds two clients: intents (FESTIVAL_LLM_TIMEOUT_SECONDS, "none")
        # and layout (FESTIVAL_LAYOUT_TIMEOUT_SECONDS, FESTIVAL_LAYOUT_REASONING).
    def complete_json(self, messages: list[dict], schema: dict, name: str) -> dict | None

# intents.py
IntentKind = Literal["today","day","all","partners","follow","unfollow","set_schedule",
                     "pause","resume","swap","help","leave","language","yes","no",
                     "number","unclear"]
@dataclass(frozen=True)
class Intent:
    kind: IntentKind
    day: date | None = None; chore: str | None = None; person: str | None = None
    schedule: tuple[dict, ...] = (); language: str | None = None; number: int | None = None
    other_chore: str | None = None; other_day: date | None = None
def short_command(text: str, today: date) -> Intent | None   # hilfe/help, heute, morgen, alle,
                                                             # pause, weiter, english/deutsch,
                                                             # raus, ja/nein, a bare number
def interpret(text: str, today: date, festival_days: list[date], llm) -> Intent
    # short_command, else LLM with strict schema; fields checked (dates must be festival days,
    # schedule rules through schedule.validate); LLM failure or bad output → kind="unclear"

# schedule.py
def validate(rules: list[dict]) -> list[dict] | None
def describe(rules: list[dict], language: str) -> str   # "20:00 am Abend vorher und 30 Minuten vorher"
def due_times(rules: list[dict], shift_start: datetime) -> list[tuple[dict, datetime]]
DEFAULT_RULES = [{"kind": "before", "minutes": 60}]

# reminders.py
def run_once(storage, now: datetime) -> int    # reminders queued; also expires swaps
    # for each chat (not paused) × followed name × shift with due <= now < shift start:
    # INSERT OR IGNORE reminders_sent; only if a row was inserted → outbox

# swaps.py
def draft(storage, chat_id: str, intent: Intent, now) -> DraftResult   # proposal or numbered choice
def request(storage, chat_id: str, draft: dict, now) -> int
def answer(storage, sheet, chat_id: str, swap_id: int, accept: bool, now) -> None
def expire(storage, now) -> int

# dialogue.py
DialogueKind = Literal["await_name","confirm_name","choose_name","confirm_follow",
                       "choose_follow","confirm_schedule","choose_shift","choose_swap_target",
                       "confirm_swap","choose_swap_answer","confirm_leave"]
def handle_message(storage, sheet, llm, chat_id: str, text: str, now: datetime) -> list[str]
```

Order inside `handle_message`: not accepted → language command or keyword
check (FR6, FR7) → open `dialogue` row (answers are a yes/no, a number or a
name; anything else drops the dialogue and is read as a new request) → open
swap requests to answer → `interpret` → action. Every action that changes
something and comes from free text is confirmed first (FR8, FR11, FR15, FR25,
FR32). `unclear` asks back (FR24).

### Configuration (env)

| Name | Default | Used by |
|---|---|---|
| `FESTIVAL_KEYWORD` | `Marstallwache` | router, bot |
| `MARSTALLWACHE_BOT_URL` | `http://marstallwache-bot:5003` | router |
| `FESTIVAL_SHEET_ID` | — (required) | bot |
| `GOOGLE_TOKEN_FILE` | `/secrets/marstallwache-google-token.json` | bot |
| `FESTIVAL_TZ` | `Europe/Berlin` | bot |
| `PLAN_POLL_MINUTES` | `10` | bot |
| `OPERATOR_CHAT` | — (required) | bot: target for FR2, FR4, FR29, FR33 notices |
| `LLM_BASE_URL`, `LLM_MODEL` | shared with chore bot | bot |
| `FESTIVAL_LLM_TIMEOUT_SECONDS` | `60` | bot: intents (thinking off) |
| `FESTIVAL_LAYOUT_REASONING` | `low` | bot: thinking level for layout detection |
| `FESTIVAL_LAYOUT_TIMEOUT_SECONDS` | `900` | bot: timeout per layout detection call |

### Operator side

- `docker-compose.yml`: service `marstallwache-bot` (build `./MarstallwacheBot`,
  port `127.0.0.1:5003:5003`, `DATABASE_PATH=/data/marstallwache.db`, `BOT_INSTANCE_NAME=MarstallwacheBot`, `TZ=Europe/Berlin`,
  volume `marstallwache-bot-data:/data`, read-only bind
  `./secrets/marstallwache-google-token.json:/secrets/marstallwache-google-token.json:ro`);
  `bot-router` gets `MARSTALLWACHE_BOT_URL` and `depends_on: marstallwache-bot`.
- `deploy_stack.py`: `MarstallwacheBot` in `PROJECTS`; `marstallwache.db` in the
  backup list; `MARSTALLWACHE_BOT_URL` in the appended keys; `marstallwache` in health
  and verify. `secrets/` is never uploaded: the operator copies the token
  file to the host once, and `verify` reports whether it is there.
- **Google setup, once:** a Google Cloud project with the Sheets API on, an
  OAuth client of type *Desktop app*, and the consent screen set to
  **In production** (in *Testing*, Google drops the refresh token after 7
  days and the bot stops reading the plan). The app stays unverified, which is
  fine for the operator's own account: the login shows a warning to click
  through. Then run `google_login.py`, copy the token file to
  `/home/signalbot/bots/secrets/`. If Google ever refuses the token, the bot
  keeps the last reading and the operator gets one notice to log in again
  (FR4).
- `broadcast_changelog.py`: `CONTAINERS["marstallwache"] = "marstallwache-bot"` and a
  per-container chat query. Its chats = `chats` rows that are accepted,
  with their `language`, because MarstallwacheBot has no `chat_admins`
  /`chat_settings`.
- `requirements.txt`: `Flask`, `requests`, `python-dotenv`, `google-auth>=2.30`,
  `tzdata`. Dockerfile like the rental bot's, without the browser, with
  `ENV TZ=Europe/Berlin`, `EXPOSE 5003`.

## Test strategy

Tests use `unittest`, run per folder
(`python -m unittest discover -p 'test_*.py'`) on Python 3.10 or newer. Test
doubles: `FakeSheet` (tabs in memory, records `write_cells`, can be set to
fail or change between calls), `FakeLlm` (canned JSON per call; can return
`None`), a fixed `now`, and an in-memory `Storage(":memory:")`. The outbox is
inspected directly, so no network is needed.

**Fixtures** (`MarstallwacheBot/fixtures/*.json`, cell values per tab) for
the four layouts the spec names: `rows_one_tab`, `rows_tab_per_day`,
`grid_chores_columns`, `grid_chores_rows_tab_per_day`. Each comes with its
expected layout map and expected shifts.

**Unit level**: `names`, `schedule`, `plan_parse` (each fixture; merged cells;
name splitting; past midnight; `replace_name` keeps separators),
`layout.validate` (made-up dates, out-of-range columns), `plan_sync.diff`,
`intents.short_command`, `intents.interpret` with `FakeLlm` (bad output →
`unclear`), and the router's `contains_keyword`, `new_chat_route` and
`pickable_jobs`.

**Integration level** (`dialogue.handle_message` plus the loops' `run_once`
against `Storage(":memory:")`, `FakeSheet` and `FakeLlm`): every acceptance
criterion below.

**Live checks, not in CI**: `evals/run_layout_eval.py` sends each fixture to
the real local model and compares the layout map it returns with the expected
one (FR1 "using the local AI"). When the real sheet arrives, the same script
and a dry swap on a copy of the sheet are the go-live check that the spec's
*Open questions* asks for (FR1, FR27).

| AC | Test (file :: case) | Level |
|---|---|---|
| FR1 | `test_plan_parse` :: each fixture → expected shifts, ordered; `test_plan_sync` :: first reading stores them | unit + integ |
| FR2 | `test_plan_sync` :: row without time → others stored, one operator outbox row naming tab+row; same reading again → no second row | integ |
| FR3 | `test_plan_sync` :: Anna's Tor 14→16 → one `moved` message to Anna's chat and her follower, none to others | integ |
| FR4 | `test_plan_sync` :: `FakeSheet` fails 6× → shifts unchanged, reminders still due, exactly one operator row | integ |
| FR5 | `HouseBotRouter/test_marstallwache_route` :: "Hallo Marstallwache" in a DM → `keyword`; `test_dialogue` :: same text to a new chat → accepted, asked for name | unit + integ |
| FR6 | router :: "festival" in a DM → `picked`; in a group → not offered; "marstallwache" → `keyword`, not `picked`; no picker, selected or switch text contains the keyword; `test_dialogue` :: `sprache deutsch` to a new chat → greeting + keyword question | unit + integ |
| FR7 | `test_dialogue` :: " marstall-wache" → accepted; "Hallo" → kind refusal, not accepted | integ |
| FR8 | `test_names` :: "anna" → two candidates; "Ana Mueller" → one; `test_dialogue` :: numbered list, "Bist du Anna Müller?" | unit + integ |
| FR9 | `test_dialogue` :: confirm → reply lists all her shifts and asks about reminders | integ |
| FR10 | `test_dialogue` :: chat B claims "Ben" → taken + offer to follow; Ben still on chat A | integ |
| FR11 | `test_dialogue` :: "erinnere mich auch für Ben" + "ja" → follow row (`FakeLlm` gives `follow`) | integ |
| FR12 | `test_dialogue` :: unfollow Ben removes it; unfollow own name refused | integ |
| FR13 | `test_reminders` :: Ben's reminder goes to Ben's and Anna's chats; Anna's text names Ben | integ |
| FR14 | `test_swaps` :: Opa unclaimed, Anna follows Opa → request reaches Anna; her "ja" applies it | integ |
| FR15 | `test_schedule` :: describe(); `test_dialogue` :: sentence → plain-words echo; "ja" → stored | unit + integ |
| FR16 | `test_dialogue` :: "irgendwann" (`FakeLlm` gives no rules) → ask again with example; schedule unchanged | integ |
| FR17 | `test_reminders` :: no schedule, Tor 14:00, now 13:00 → one reminder; `test_dialogue` :: question after FR9 mentions 60 minutes | integ |
| FR18 | `test_reminders` :: rules 20:00 day before + 30 min; loop at Fri 20:00, Sat 13:30 and every 30 s between → exactly two, naming Tor, 14:00, Clara; restart (new loop, same DB) → no repeat; loop down from Fri 19:00 to Sat 13:45 → both go out at 13:45, once each; loop first back at 14:05 → none | integ |
| FR19 | `test_dialogue` :: change to 60 min → schedule is that one rule | integ |
| FR20 | `test_reminders` :: paused → none; resumed → next due one sent | integ |
| FR21 | `test_dialogue` :: "was hab ich heute?" → both names, time order, partners; none → "keine"; no overview sent by any loop | integ |
| FR22 | `test_dialogue` :: Friday, "mit wem mach ich Tor?" → Saturday's partners, says Saturday | integ |
| FR23 | `test_dialogue` :: "alle meine Schichten" → four in order | integ |
| FR24 | `test_intents` :: "wann muss ich morgen ran" → `day`=tomorrow; nonsense → `unclear`, no state change | unit + integ |
| FR25 | `test_swaps` :: "Tor am Samstag mit Clara tauschen" → hand-over statement + confirm question; "… gegen ihre Schranke am Sonntag" → swap statement; named shift she doesn't have → told, nothing drafted | integ |
| FR26 | `test_swaps` :: confirm → outbox row for every chat following Clara | integ |
| FR27 | `test_swaps` :: accept → `FakeSheet` got one batch write changing only those names; stored shifts match; Ben, Clara and followers told | integ |
| FR28 | `test_swaps` :: loop past the earlier start → `expired`, Ben told; decline → Ben told | integ |
| FR29 | `test_swaps` :: sheet changed before accept → no write, both told, operator row; write raises → same | integ |
| FR30 | `test_dialogue` :: "English please" → next answers from `texts['en']` | integ |
| FR31 | `test_dialogue` :: "hilfe" → at most 8 lines, each with an example | integ |
| FR32 | `test_dialogue` :: "ich will raus" + "ja" → name free, no follows, no reminders | integ |
| FR33 | `test_plan_sync` :: now = last end + 7 d → all tables empty, operator told, no `write_cells`; next reading of the same sheet stores nothing; the chat writing again → asked for keyword | integ |
| Privacy NFR | `test_texts` :: no text template takes a phone number or chat id | unit |

## Constitution compliance

Checked against `CLAUDE.md` and `specs/README.md` (in place of
`memory/constitution.md`).

| Rule | How the plan meets it |
|---|---|
| Every deployed change is announced to every chat, per bot, in its language | MarstallwacheBot gets a `marstallwache` job name and `marstallwache-de`/`marstallwache-en` changelog blocks. `broadcast_changelog.py` learns its container and chat query, so later changes reach its chats. **First release (decided 2026-11-25):** a CHANGELOG entry with no `chores`/`rentals` blocks, so no existing chat gets a message; the new option in the direct-chat picker is noted under "Under the hood". The bot has no chats yet, so its own blocks start with the next change. |
| CLAUDE.md names the bots (`chores`, `rentals`, `expenses`) | **Needs a change:** add `marstallwache` to that list in the same commit that deploys the bot. |
| Commit, push, deploy, verify, broadcast dry run, send | No change to the sequence; `deploy_stack.py` and `verify` learn the new service (Operator side). |
| A change in behaviour updates the matching spec in the same commit | Besides spec 010: **spec 001 (bot router)** gets the `marstallwache` job, keyword routing and the direct-chat-only picker option, and **spec 009 (operations)** gets the new service, the secret file, and the deploy and broadcast changes. Neither was read for this plan (skill rule), so `/sdd-tasks` must give each one a task. |
| Scripts need `paramiko`, read `.env` through `ssh_config.py` | Unchanged. New env keys go to the server `.env` via `deploy_stack.py`'s append list. The Google token file is a secret (it acts as the operator's Google account): kept in `secrets/` (to be added to `.gitignore`), never in git, never uploaded by the script. |
| Live stack runs from `/home/signalbot/bots` | The bind mount is relative (`./secrets/…`), so it resolves there. |
| Tests per bot folder, `unittest`, Python 3.10 or newer | All new tests are `test_*.py` in `MarstallwacheBot/` and `HouseBotRouter/`, stdlib `unittest` only. No `match` statements or 3.11+ syntax (`zoneinfo` is 3.9+). |
| specs/README: only the human moves a spec out of `draft` | Moved to `approved` on your answer of 2026-11-25. This plan does not set `planned`. |
| Local AI only (spec Privacy NFR, and how the bots work today) | `llm.py` talks only to `LLM_BASE_URL` (the Mac mini's Ollama). Google receives no helper messages: only the cells of a swap the bot writes back. Access is the operator's own Google account (decided 2026-11-25), limited to the `spreadsheets` scope. |

### Choices this plan makes inside the spec's room

Each one follows from a requirement. Reject any you do not want before
`/sdd-tasks`.

- The LLM reads the **layout once** (per layout fingerprint), and plain code
  reads the rows (FR1, Timeliness and Scale NFRs, and FR27 needs exact cell
  references to write back).
- Name matching uses no LLM (FR8 asks for tolerance, not for AI).
- An **outbox table** for messages the bot starts itself (Reliability NFR: no
  lost and no doubled reminders across restarts).
- A swap with no named counter-shift is a one-way hand-over (decided
  2026-11-25).
- Reminders are marked sent before they go to the outbox (Reliability NFR:
  never twice). A missed reminder still goes out as long as its shift has not
  started, so after an outage several may arrive at once (decided 2026-11-25).
- The `marstallwache` job is offered and the keyword works **in direct chats only**
  (Out of scope: group chats).
