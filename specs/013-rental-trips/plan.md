# 013 – Trips: plan

Input: `specs/013-rental-trips/spec.md` (no open markers). Planned without reading
code or other specs, so module names below are roles ("the store", "the
watcher", "the parser") and `/sdd-tasks` has to map them to the actual files of
the rental bot.

## Architecture

The rental bot gets one new concept, the **trip**. It is added in five places
and touches nothing outside the rental bot folder except the group move (spec 002).

1. **Trip store** (new module beside the existing listing storage, same
   database). It owns the `trips` and `trip_listings` tables and the
   pending-question rows. All trip reads and writes go through it. Every call
   takes the chat id, so a chat can only reach its own trips (NFR *Per chat*).
2. **Parser** (existing intent layer, extended). Adds trip intents for free
   text (German and English, through the same LLM path the bot already uses for
   free text) and short commands (deterministic, no LLM) (FR20). The parser
   gets the chat's trip names and listing references as context. It resolves a
   trip name to exactly one trip or reports it as ambiguous or unknown. It never
   picks between candidates (NFR *Clear on doubt*). Cross-language matches
   ("Sommertrip" → "Summer", FR20 AC) are left to the LLM, which picks from the
   chat's real trip names. A short command matches names exactly, ignoring case.
3. **Trip handlers** (new). One handler per intent, each a thin step between
   the parser and the store, with replies in the chat's language (FR20). Delete
   goes through the bot's existing confirm-before-acting flow (FR4). If the bot
   has no such flow, it uses a pending-delete row of its own (see Data model).
4. **Check planner** (new, called by the existing watcher). For each listing it
   turns trips into a list of **check targets**, each one a date range, a guest
   count and an origin. The watcher then runs its existing check once per
   target instead of once per listing (FR15–FR17, FR21, FR19). Change
   detection and alerts are kept per target, so the same house in two date
   ranges does not overwrite its own price history (FR16, FR18).
5. **List and alert renderers** (existing, extended). In a chat with trips the
   list is grouped and a trip list is added. Alerts get a trip header line
   (FR13, FR14, FR5, FR18). In a chat with no trips the existing renderer code
   runs unchanged (FR12).

The ended-trip notice (FR6) runs at the start of each watcher run, before
planning. It also lives in the check planner.

FR12 is guarded structurally. Every new path first asks the store
`has_trips(chat)`. If the answer is false the old code path runs as it is, with
no new branches inside it: the add-listing reply, the list, the alerts and the
checks.

## Data model

New tables, created by an additive migration that runs at start-up and is
idempotent. No existing row is changed and nothing is backfilled. A listing
with no `trip_listings` row *is* "no trip" (FR11).

**trips**
| column | type | notes |
|---|---|---|
| id | integer pk | |
| chat_id | text, not null | the chat key the listing storage already uses |
| name | text, not null | as typed, for display |
| name_key | text, not null | casefolded and trimmed; `UNIQUE(chat_id, name_key)` enforces FR2 |
| start_date, end_date | date, nullable | both set or both null (FR1, FR3) |
| guests | integer, nullable | FR21 |
| start_address | text, nullable | FR19, as typed |
| start_geo | text, nullable | geocoded form of `start_address`, cached; reset when the address changes |
| ended_notified | date, nullable | set when the FR6 notice was sent; reset when the dates change |
| created_at | timestamp | used for the order in lists |

**trip_listings**
| column | type | notes |
|---|---|---|
| trip_id | fk → trips.id, on delete cascade | the cascade makes FR4 keep the listings: only the links go |
| listing_id | fk → the existing listings table | |
| added_at | timestamp | |
| | | `PRIMARY KEY(trip_id, listing_id)`, so adding twice changes nothing (FR7) |

**pending_trip_question** (FR9): `chat_id`, `listing_id`, `asked_at`, with
primary key `chat_id`. There is at most one open question per chat, and a newer
listing replaces it. The row is cleared by an answer, by "none", or once it
expires (see Open questions). It changes no data while open, because the
listing is already "no trip".

**pending_trip_delete** (FR4, only if the bot has no confirm flow to reuse):
`chat_id`, `trip_id`, `asked_at`.

**Per-target check state.** Wherever the watcher keeps the last seen price
and availability per listing, the key becomes `(listing_id, trip_id)`, where
`trip_id` is null for the listing's own dates. The existing rows become
`trip_id = null` and keep their history, so a chat without trips sees no
change and gets no burst of "change" alerts after the deploy (FR11, FR12).

**Durability and group move.** The tables live in the same database file as
the listings, so they survive redeploys like them (NFR *Durable*). The
spec 002 move has to copy `trips`, `trip_listings` and the per-target check
state along with the listings, and rewrite `chat_id` to the new chat. The
pending rows are dropped on a move.

## Contracts

Store (every function takes `chat_id`, and none of them reaches another chat):

- `create_trip(chat_id, name, start=None, end=None, guests=None, address=None) -> Trip | NameTaken` (FR1, FR2)
- `update_trip(chat_id, trip_id, *, name=…, dates=…, guests=…, address=…) -> Trip | NameTaken` (FR3). A rename checks `name_key`. New dates clear `ended_notified`. A new address clears `start_geo`.
- `delete_trip(chat_id, trip_id) -> list[listing_id]`, which returns the listings that are now "no trip", for the reply (FR4)
- `list_trips(chat_id) -> list[TripSummary(trip, listing_count)]` (FR5)
- `has_trips(chat_id) -> bool` (FR9, FR12, FR14)
- `add_to_trips(chat_id, listing_id, trip_ids) -> None` and `remove_from_trip(chat_id, listing_id, trip_id) -> None` (FR7, FR8)
- `trips_of(chat_id, listing_id) -> list[Trip]` and `listings_of(chat_id, trip_id) -> list[listing_id]` (FR13, FR14, planner)
- `resolve_trip(chat_id, text) -> Trip | Ambiguous(list[Trip]) | Unknown`, an exact `name_key` match. The free-text fuzzy match happens in the parser, which then calls this with the chosen name.

Parser output, as new intent kinds next to the existing ones:

`trip_create{name, start?, end?, guests?, address?}`,
`trip_update{trip, name?, start?, end?, guests?, address?}`,
`trip_delete{trip}`, `trips_list{}`, `trip_list{trip}`,
`trip_assign{listing, trips[]}`, `trip_unassign{listing, trip}`,
`trip_answer{trips[] | none}` (only valid while a FR9 question is open), and the
existing add-listing intent gets an optional `trips[]` (FR10). A trip or
listing reference that is unresolved or ambiguous comes out as a `clarify`
result carrying the candidates. The handler asks and changes nothing.

Short commands, one form in each language and case-insensitive, with `<trip>`
being a name and `<n>` the listing number the bot's list already shows:
`trip new <name> [dates] [guests] [address]` / `trip neu …`, `trips` /
`reisen`, `trip <name> rename|dates|guests|start <value>`, `trip delete <name>`,
`trip add <n> <trip>[, <trip>…]`, `trip remove <n> <trip>`, `list <trip>` /
`liste <trip>`. Dates use whatever date parser the bot already has for listing
dates, so "14.–21.2." works the same as it does today (FR1 AC).

Check planner:

- `check_targets(chat_id, listing, today) -> list[CheckTarget(trip_id|None, start, end, guests, origin)]`
  - The trips are the listing's trips that have dates and that have not ended (`end_date >= today`).
  - With none: `[own]`, meaning the listing's own dates and guests and today's origin (FR17).
  - Otherwise one target per such trip: the trip's dates, `trip.guests or listing.guests`, and `trip.start_geo or today's origin` (FR15, FR16, FR21, FR19).
  - So a listing in no trip or one trip gets exactly one target (NFR *No extra load*).
- `ended_trips_to_announce(today) -> list[Trip]`, returning trips with `end_date < today` and `ended_notified` null. The watcher sends one notice per trip and then sets `ended_notified` (FR6).
- `drive_origin(chat_id, listing_id, trip_id|None) -> origin`. This is the single function spec 012 calls for its drive-time answers (FR19). It returns the trip's start address when the trip has one, otherwise today's start point.

Alert renderer: it receives the `CheckTarget` along with the change. When
`trip_id` is set it prints a first line with the trip name, dates and guests
(FR18). When it is null the output is the same as before.

List renderer: `render_list(chat_id, trip=None)`. With a trip it shows that
trip's listings under a header with the trip's dates (FR13). Without one, and
when `has_trips`, it shows one section per trip in `created_at` order, then a
"no trip" section, and repeats a listing under each of its trips (FR14).
Otherwise it runs the existing renderer (FR12).

Add-listing flow: once the listing is stored, if the intent named trips, call
`add_to_trips` and confirm in the same reply (FR10). If not, and `has_trips`
is true, append the question and write `pending_trip_question` (FR9). In any
other case the reply is the same as before (FR12).

## Test strategy

All tests use `unittest` in the rental bot folder, run with
`python -m unittest discover -p 'test_*.py'` on Python 3.10+. The store runs on
a temporary database, the LLM is stubbed with canned parser outputs, and the
page fetch is stubbed in the watcher tests.

| AC | Level | Test |
|---|---|---|
| FR1 | unit (short command parser, date parsing) + handler | "neuer Trip Skifahren 14.–21.2." becomes `trip_create` with dates; the trip is stored with no address; the confirmation is sent |
| FR2 | store + handler | a second "Skiing" (also "skiing") returns NameTaken and the row count stays the same |
| FR3 | handler | "start address for skiing: Munich" sets the address and clears `start_geo` |
| FR4 | handler + store | delete without a confirmation keeps everything; after the confirmation, house 2 has no trip, house 3 is still in Skiing, and both are still tracked |
| FR5 | renderer | the trip list shows dates, address and listing count, and "no dates" for Summer |
| FR6 | planner + watcher | with today after 2027-02-21, one notice goes out; a second run sends none; Skiing makes no target; `list_trips` still shows it |
| FR7, FR8 | store + handler | assigning to two trips, then removing from one |
| FR9 | handler | a new link in a chat with a trip is tracked, the question is asked and the pending row exists; after expiry or "none" the listing has no trip |
| FR10 | parser stub + handler | "track this for skiing <link>" assigns the listing and asks nothing |
| FR11 | migration | an existing database with four listings, after the migration: no `trip_listings` rows, no pending rows, no messages, and the check state rows have `trip_id` null and keep their values |
| FR12 | golden | in a chat without trips, the add reply, the list and the alert text match the replies recorded before the change byte for byte |
| FR13, FR14 | renderer | per-trip list; grouped list with house 3 under both trips and house 4 under "no trip" |
| FR15, FR16, FR17, FR21 | planner unit | `check_targets` for each AC case: the trip's dates win; two trips give two targets; no trip gives the own dates; the trip's guest count wins, and with no trip count the listing's own count applies |
| FR18 | renderer | the alert for house 3 in Skiing names Skiing, 14–21 Feb and 6 guests |
| FR19 | planner unit | `drive_origin` returns Munich for a listing in Skiing and the existing origin for a listing in no trip |
| FR20 | parser (LLM stubbed) + handler | German text in a chat set to English gives `trip_assign` to Summer and an English reply; short commands are tested in both languages |
| NFR per chat | store | chat B cannot resolve, list or change chat A's trips |
| NFR load | planner | a listing in 0 or 1 trips gives exactly one target |
| NFR doubt | parser + handler | an ambiguous trip name gives `clarify` and nothing changes |
| NFR durable | integration with spec 002 | moving a group carries over its trips, assignments and per-target state |

There is also one live check of the LLM free-text trip intents, with the
LLM stub swapped for the Mac mini model, run by hand before the release.

## Constitution compliance

**There is no `memory/constitution.md` in this repo.** The human should decide
whether to create one, with `/sdd-constitution`. Until then this section walks the rules
in `CLAUDE.md`:

- **Changelog and broadcast.** Users of the rentals bot will notice this
  change. The release needs a `CHANGELOG.md` entry with a `rentals-de` and a
  `rentals-en` block, written for the chat: how to create a trip, put a house
  in it, list it, and what the new alert line means. They should also be told
  that chats without trips see no change. The build notes go under "Under the
  hood". No `chores` or `expenses` block. After that come the commit, push,
  `deploy_stack.py` plus `verify`, the dry run of `broadcast_changelog.py`, and
  `--send`. Nothing in the plan conflicts with this.
- **Spec updated in the same commit.** The commit that ships this updates
  `specs/013-rental-trips/spec.md` where the build differs. It also updates
  spec 007 (watcher: check targets, alert header, per-target state) and
  spec 002 (the move carries trips), because their behaviour changes.
- **Tests per bot folder, unittest, Python 3.10+.** Covered by the test
  strategy. No new test framework and no new dependency.
- **Scripts and paramiko.** Not affected; the feature adds no deploy step. The
  migration runs on its own when the bot starts.

## Open questions for the human

1. **When is a trip over (FR6)?** The plan takes "over" to mean the day after
   `end_date`, counted in the chat's timezone if the bot knows it and in
   server time otherwise. Should the end date count as the check-out day?
2. **A listing whose only trips have ended.** FR6 stops the checks *for that
   trip*. FR17 covers only "no trip" and "trips without dates". The plan
   leaves out ended trips and so falls back to the listing's own dates. The
   alternative is to stop checking the listing altogether. Which one is wanted?
3. **FR9 "no answer".** When does the open question lapse? The plan proposes
   lapsing on the next listing added or after 24 h, whichever comes first, and
   staying silent when it lapses.
4. **Two targets changing in the same run (FR16, FR18).** The plan sends one
   alert per target. Should they be merged into one message per house?
5. **Trip names ignoring case (FR2).** The plan treats "Skiing" and "skiing"
   as the same name. Is that right?
6. **Dates with only one end.** The plan accepts a full range or no dates at
   all, and asks again for a single date. Is that acceptable?

## Coordination with spec 012 (planned in parallel)

- **Drive-time origin.** Spec 012 FR18–FR19 should get its start point only
  from `drive_origin(chat_id, listing_id, trip_id)` defined here. For a
  listing in several trips, 012's answer has to pick a trip or give one drive
  time per trip. That choice belongs to 012, but the two plans have to agree on it.
- **Shared listing storage.** Both features hang new data off the tracked
  listing. This plan only adds tables that reference the listing's id and does
  not change the listings table. If 012 changes how listings are stored or
  identified (for example, a listing file keyed by something other than the
  listing id), the `trip_listings` foreign key and the group-move copy have to
  follow it.
- **Group move.** Both features add per-chat data that the spec 002 move has
  to carry. One change to the move code should cover both.
