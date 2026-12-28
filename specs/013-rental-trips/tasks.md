# 013 — Trips: tasks

All code lives in `HouseRentalTracker/`. Tests run there with
`python -m unittest discover -p 'test_*.py'`, offline: LLM and page fetch
stubbed, the store on a temporary SQLite file, the clock faked.

How the plan's roles map to the code:

| Plan role | Code |
|---|---|
| `chat_id` | `scope_id` (as in `listings`, and what `scope_migration.move_scope` re-keys) |
| listing id / `<n>` | `listings.id` (INTEGER); `<n>` is the position `_format_overview` prints, or the label |
| the store | `storage.Storage` (one SQLite file); new trip code in `trip_store.py` on the same connection |
| the watcher | `Poller.poll_listing_row` / `poll_all`, called by `app._run_poll` |
| per-listing check state | the `listings` row itself (`available`, prices, …) plus `listing_changes`; written by `Storage.apply_poll_result` |
| alert renderer | `commands.format_change_message`, sent by `app._run_poll` via `_notify_scope` |
| list renderer | `commands._format_overview` (commands `list`, `liste`, `overview`, `übersicht`, `status`) |
| add-listing flow | `commands._try_start_quick_add` / `_handle_pending_add` → `Storage.add_listing` |
| confirm-before-acting flow | `commands._confirmation_answer` (yes/no parsing) plus a dialogue row; there is no generic pending-action table, so `pending_trip_delete` is built |
| date parser | `utils.parse_date` (single dates); the range "14.–21.2." needs a range parser |
| start point today | `Storage.get_drive_origin(scope_id)` (per chat, Stuttgart default); geocoding `commands.geocode_place`, routing `drive_time.driving_time_minutes` |
| free-text LLM path | none for messages yet: spec 012 task 5 creates `free_text.py`; trip intents join it (task 10 here) |
| group move (spec 002) | `storage.MIGRATION` (`scope_tables`, `transient_tables`, `person_columns`) |

Two consequences of the code that the plan did not know:

- `move_scope` re-keys a table by its `scope_id` column, so `trip_listings`
  and the trip check state carry a `scope_id` column too.
- The own-dates check state is the `listings` row. It stays exactly as it is
  (`trip_id = null` in the plan's words), so no data migration is needed. Trip
  targets keep their state in a new `trip_check_state` table keyed
  `(listing_id, trip_id)`.

Decisions taken from the plan's open questions (change here if the human
decides otherwise): a trip is over the day after `end_date`, server time (OQ1);
a listing whose only dated trips have ended falls back to its own dates (OQ2);
the FR9 question lapses at the next listing added or after 24 h, silently
(OQ3); one alert per target (OQ4); names ignore case (OQ5); a single date is
refused and asked again (OQ6).

## Waves

| Wave | Tasks | Why this order |
|---|---|---|
| 1 | 1, 2 — all `[P]` | the store and the short-command parser need nothing else |
| 2 | 3, 6, 7 — all `[P]` | planner, handlers and renderers each sit on the store (handlers also on the parser); different files |
| 3 | 4, 8 — all `[P]` | per-target checks need the planner; the add-listing flow needs the handlers; `poller.py` vs `commands.py` |
| 4 | 5, 11 — all `[P]` | alerts and the ended notice need per-target checks; storage wiring needs every new table |
| 5 | 9 | the dispatch in `handle_command` needs parser, handlers, renderers and the add flow; same file as 5 and 8 |
| 6 | 10 | free-text trip intents extend spec 012's classifier and the dispatch from 9 |
| 7 | 12 | specs and changelog describe what was built |

## Checklist

- [x] **1** — `[P]` Trip store: tables, migration and store functions
- [x] **2** — `[P]` Short-command parser and date ranges
- [x] **3** — `[P]` Check planner: check targets, ended trips, drive origin
- [x] **4** — `[P]` Watcher runs one check per target with its own state
- [x] **5** — `[P]` Trip line in alerts and the trip-is-over notice
- [x] **6** — `[P]` Trip handlers: create, change, delete, list trips, assign
- [x] **7** — `[P]` List renderer: one trip, and the grouped list
- [x] **8** — `[P]` Add-listing flow: trip named, or ask which trip
- [x] **9** — Dispatch trip commands in `handle_command`
- [x] **10** — Free-text trip intents in the shared classifier
- [x] **11** — `[P]` Storage wiring: group move and untrack
- [x] **12** — Specs and changelog

## Tasks

### 1. `[P]` Trip store: tables, migration and store functions

- **Plan:** Architecture 1 (Trip store), Data model, Contracts (Store). **Spec:** FR1, FR2, FR3, FR4, FR5, FR7, FR8, FR11, NFR Per chat, NFR Durable.
- **Files:** `trip_store.py` (new), `test_trip_store.py` (new)
- **Depends on:** nothing
- **Do:** `ensure_schema(conn)` creates, idempotently and without touching existing rows: `trips` (plan columns plus `scope_id`, `UNIQUE(scope_id, name_key)`, dates both-or-none), `trip_listings` (`scope_id`, `trip_id` FK `ON DELETE CASCADE`, `listing_id`, `added_at`, PK `(trip_id, listing_id)`), `pending_trip_question` (PK `scope_id`), `pending_trip_delete`. Turn on `PRAGMA foreign_keys` on the connection used. Implement `create_trip`, `update_trip`, `delete_trip`, `list_trips`, `has_trips`, `add_to_trips`, `remove_from_trip`, `trips_of`, `listings_of`, `resolve_trip` and the pending-row helpers, each taking `scope_id` and filtering by it. `update_trip`: rename checks `name_key`, new dates clear `ended_notified`, new address clears `start_geo`.
- **Acceptance:**
  - *FR1 — … then trip "Skifahren" exists with those dates and no start address.* `create_trip("Skifahren", 14.2., 21.2.)` stores both dates, address NULL.
  - *FR2 — Given trip "Skiing" exists, when someone asks to create a trip "Skiing", then no second trip is created.* "Skiing" and "skiing" return `NameTaken`; the row count stays 1.
  - *FR3* `update_trip(address="Munich")` sets it and clears `start_geo`; new dates clear `ended_notified`.
  - *FR4 — Given trip "Summer" holds house 2 (only in Summer) and house 3 (also in Skiing), when someone deletes "Summer" … then both houses are still tracked, house 2 is no trip and house 3 is in Skiing.* `delete_trip` returns `[house 2]`; both `listings` rows remain.
  - *FR7* `add_to_trips(house 3, [Skiing, Summer])` twice gives two links, not four. *FR8* `remove_from_trip(Summer)` leaves Skiing only.
  - *FR11 — Given a chat tracking four listings before the deploy …* running `ensure_schema` on a copy of an existing database leaves the four `listings` rows unchanged, creates no `trip_listings` or pending rows, and a second run changes nothing.
  - Per chat: chat B cannot resolve, list, change or delete chat A's trips.

### 2. `[P]` Short-command parser and date ranges

- **Plan:** Architecture 2 (Parser, short commands), Contracts (Parser output, Short commands). **Spec:** FR1, FR3, FR4, FR5, FR7, FR8, FR13, FR20, NFR Clear on doubt.
- **Files:** `trip_parse.py` (new), `utils.py` (date range), `test_trip_parse.py` (new)
- **Depends on:** nothing
- **Do:** Dataclasses for the intent kinds `trip_create`, `trip_update`, `trip_delete`, `trips_list`, `trip_list`, `trip_assign`, `trip_unassign`, `trip_answer`, `clarify`. `parse_trip_command(text, trip_names, listing_refs) -> Intent | None`: deterministic, case-insensitive, both languages: `trip new|neu <name> [dates] [guests] [address]`, "neuer Trip …" / "new trip …", `trips` / `reisen`, `trip <name> rename|dates|guests|start <value>` (and "start address for <trip>: <x>" / "Startadresse für <trip>: <x>"), `trip delete|löschen <name>`, `trip add <n> <trip>[, <trip>…]`, `trip remove <n> <trip>`, `list|liste <trip>`. Trip names match exactly ignoring case; no match or several → `clarify`. Add `utils.parse_date_range` for "14.–21.2.", "14.2.–21.2.", "2027-02-14 – 2027-02-21", built on `parse_date`; one date alone → no range (OQ6). Returns `None` for text that is not a trip command, so the existing commands are untouched.
- **Acceptance:**
  - *FR1 — "neuer Trip Skifahren 14.–21.2."* → `trip_create(name="Skifahren", start=14 Feb, end=21 Feb)`, no address.
  - *FR3 — "start address for skiing: Munich"* → `trip_update(trip=Skiing, address="Munich")`.
  - *FR13 — "list skiing"* → `trip_list(Skiing)`; plain "list" / "liste" → `None` (existing overview).
  - *FR20* Each short command parses in German and in English.
  - Clear on doubt: a trip name that matches nothing, or two trips, gives `clarify` with the candidates.

### 3. `[P]` Check planner: check targets, ended trips, drive origin

- **Plan:** Architecture 4 (Check planner), Contracts (Check planner); Coordination with spec 012. **Spec:** FR6, FR15, FR16, FR17, FR19, FR21, NFR No extra load per listing.
- **Files:** `trip_planner.py` (new), `test_trip_planner.py` (new)
- **Depends on:** 1
- **Do:** `check_targets(storage, scope_id, listing_row, today) -> list[CheckTarget(trip_id|None, start, end, guests, origin)]` per Contracts: dated, not-ended trips give one target each with `trip.guests or listing.guests` and `trip.start_geo or get_drive_origin`; none → `[own]`. `ended_trips_to_announce(today)` and `mark_ended_notified`. `drive_origin(scope_id, listing_id, trip_id|None)`. Also `trip_start_addresses(scope_id, listing_id) -> list[(trip_name, address)]`, the call spec 012 makes (its task 11 holds a stub until this lands; replace the stub's import there in the same commit). Geocode a trip's start address lazily into `start_geo` via `commands.geocode_place`-equivalent (no import cycle: move or wrap the Nominatim call if needed).
- **Acceptance:**
  - *FR15 — Given house 1 has its own dates 1–8 March and is in "Skiing" (14–21 February), when the check runs, then price and availability are checked for 14–21 February.*
  - *FR16 — Given house 3 is in "Skiing" (14–21 Feb) and "Summer" (1–15 Aug), when the check runs, then it is checked once for each date range.* Two targets.
  - *FR17 — Given house 4 is in no trip with its own dates 1–8 March, when the check runs, then it is checked for 1–8 March.* Also a listing only in undated trips.
  - *FR21 — Given house 1 has its own guest count 4 and is in "Skiing" with guest count 6, when the check runs, then it is checked for 6 guests. Given "Summer" has no guest count, house 2 in Summer is checked for its own count.*
  - *FR6* With today 2027-02-22 Skiing (ends 2027-02-21) gives no target and is returned once by `ended_trips_to_announce`; after `mark_ended_notified` it is not returned again.
  - *FR19 — Given "Skiing" has start address Munich … measured from Munich. Given a listing in no trip, the start point used today stays.* `drive_origin` for both cases.
  - No extra load: a listing in 0 or 1 trips gets exactly one target.

### 4. `[P]` Watcher runs one check per target with its own state

- **Plan:** Architecture 4, Data model (Per-target check state). **Spec:** FR11, FR12, FR15, FR16, FR17, FR19, FR21, NFR No extra load per listing.
- **Files:** `poller.py`, `trip_store.py` (state table and its read/write), `test_trip_poller.py` (new)
- **Depends on:** 3
- **Do:** Add `trip_check_state` (`scope_id`, `listing_id`, `trip_id`, the tracked values snapshot, `drive_minutes`, `drive_km`, `last_checked_at`, PK `(listing_id, trip_id)`) to `ensure_schema`. In `Poller.poll_listing_row`, ask `check_targets`; the own target runs today's code unchanged (`apply_poll_result` on the `listings` row). A trip target scrapes with the target's dates and guests, computes drive from the target's origin, compares with its `trip_check_state` row and stores there, never on the `listings` row. Return outcomes per target so `app._run_poll` can alert per target. `has_trips` false → the old path exactly. **Shared with spec 012 task 8** (`poller.py`): do not run the two in the same wave.
- **Acceptance:**
  - *FR15/FR16* With a stubbed scraper, a listing in Skiing and Summer is scraped twice, with each trip's dates; a listing in no trip once, with its own.
  - *FR21* The scrape for Skiing gets 6 guests.
  - *FR19* The Skiing target's drive time is computed from Munich's coordinates.
  - *FR11 — … then all four are no trip and the chat gets no question.* On a pre-feature database the first poll changes nothing on the `listings` rows beyond today's behaviour and reports no change caused by the deploy.
  - *FR12* In a chat with no trips the scraper calls and `apply_poll_result` arguments are the same as before (recorded with a stub).
  - A first check of a new trip target stores its state and reports no change (no burst of alerts).

### 5. `[P]` Trip line in alerts and the trip-is-over notice

- **Plan:** Architecture 5 (alert renderer), Contracts (Alert renderer); ended-trip notice. **Spec:** FR6, FR18, FR12, FR20.
- **Files:** `commands.py` (`format_change_message`, texts), `app.py` (`_run_poll`), `test_trip_alerts.py` (new)
- **Depends on:** 4
- **Do:** `format_change_message` takes an optional `CheckTarget`; with `trip_id` set it prints a first line with trip name, dates and guests, in the chat's language. `_run_poll` first sends one "trip is over" notice per `ended_trips_to_announce` and marks it, then alerts per target outcome. Without a target the output is unchanged.
- **Acceptance:**
  - *FR18 — Given house 3 in "Skiing" (6 guests) becomes available, when the alert is sent, then it names "Skiing", 14–21 February and 6 guests.*
  - *FR6 — Given trip "Skiing" ends on 2027-02-21, when the first check after that date runs, then the chat gets one message that the trip is over, no further checks run for Skiing's dates, and the trip is still listed.* A second run sends no notice.
  - *FR12* An alert for a listing in a chat without trips is byte for byte the text recorded before the change.

### 6. `[P]` Trip handlers: create, change, delete, list trips, assign

- **Plan:** Architecture 3 (Trip handlers), Data model (`pending_trip_delete`). **Spec:** FR1, FR2, FR3, FR4, FR5, FR7, FR8, FR20, NFR Clear on doubt.
- **Files:** `trip_handlers.py` (new, with its de/en texts), `test_trip_handlers.py` (new)
- **Depends on:** 1, 2
- **Do:** One function per intent, `handle_trip_intent(storage, scope_id, sender, intent, lang) -> str`. Create/update confirm (a new start address is geocoded into `start_geo`; a failed geocode keeps the address and says the place was not found). Delete writes `pending_trip_delete` and asks; the next yes (via `commands._confirmation_answer`-style parsing, moved or shared without an import cycle) deletes and names the listings that are now *no trip*; anything else cancels. `trips_list` renders each trip with dates (or "no dates"), guests, start address and listing count. Assign/unassign confirm. `clarify` asks with the candidates and changes nothing. All replies in the chat language.
- **Acceptance:**
  - *FR1 — … and the bot confirms it.*
  - *FR2 — … the bot says the name is taken.*
  - *FR3 — … then the trip has start address Munich and the bot confirms it.*
  - *FR4 — … Without the confirmation, nothing is deleted.* Delete + "nein" or another message keeps the trip; delete + "ja" deletes it.
  - *FR5 — Given trips "Skiing" (3 listings, Munich) and "Summer" (1 listing, no dates), when someone asks "which trips do we have?", then both are listed with their dates, start address and number of listings.*
  - *FR7 — "put house 3 in skiing and summer", then house 3 is in both trips.* *FR8 — … it is in "Skiing" only and still tracked.*
  - Clear on doubt: `clarify` changes no row.

### 7. `[P]` List renderer: one trip, and the grouped list

- **Plan:** Architecture 5 (list renderer), Contracts (List renderer). **Spec:** FR12, FR13, FR14.
- **Files:** `trip_render.py` (new), `commands.py` (split `_format_overview`'s per-listing block into a reusable function, output unchanged), `test_trip_render.py` (new, with a golden of today's overview)
- **Depends on:** 1
- **Do:** Record the current `_format_overview` output for a fixture chat first (golden). Extract the per-listing block. `render_list(storage, scope_id, lang, trip=None)`: with a trip, a header with its dates then its listings; without, when `has_trips`, one section per trip in `created_at` order and then a *no trip* section, repeating a listing under each of its trips; otherwise call the unchanged `_format_overview`. Listing numbers stay those of the full list, so "house 3" means the same everywhere.
- **Acceptance:**
  - *FR13 — Given "Skiing" holds houses 1 and 3 and "Summer" holds house 2, when someone writes "list skiing", then the reply shows houses 1 and 3 and Skiing's dates, and does not show house 2.*
  - *FR14 — Given house 3 is in both trips and house 4 is in none, when someone asks for the full list, then house 3 appears under Skiing and under Summer, and house 4 appears under no trip.*
  - *FR12* For a chat without trips the list matches the golden byte for byte.

### 8. `[P]` Add-listing flow: trip named, or ask which trip

- **Plan:** Contracts (Add-listing flow), Data model (`pending_trip_question`). **Spec:** FR9, FR10, FR12.
- **Files:** `commands.py` (`_extract_add_payload`, `_try_start_quick_add`, `_handle_pending_add`), `trip_handlers.py` (`trip_answer`), `test_trip_add_flow.py` (new)
- **Depends on:** 1, 6
- **Do:** Recognise a trip named in the add message ("track this for skiing <link>", "für Skifahren <link>"), resolved with `resolve_trip`; an unresolved name → ask, add nothing extra. After `add_listing`: trips named → `add_to_trips`, confirm in the same reply. None named and `has_trips` → append the which-trip question and write `pending_trip_question` (replacing an older one). While it is open, a reply naming trips assigns them; "keine"/"none" clears it; it lapses after 24 h or at the next add, silently. Otherwise the reply is today's. **Shares `commands.py` with task 9 and spec 012 task 13.**
- **Acceptance:**
  - *FR9 — Given a chat with trip "Skiing", when someone sends a new listing link with no trip named, then the listing is tracked and the bot asks which trip it is for. Given no answer, the listing is no trip.* The pending row exists; after 24 h (fake clock) it is gone and the listing has no trip; no message is sent.
  - *FR10 — Given trip "Skiing", when someone writes "track this for skiing <link>", then the listing is tracked in "Skiing" and the bot asks nothing.*
  - *FR12 — Given a chat with no trips, when someone adds a listing … then the replies are the same as before this feature.* Golden of the add reply.

### 9. Dispatch trip commands in `handle_command`

- **Plan:** Architecture 2 and 3 (parser → handlers), FR12 structural guard. **Spec:** FR12, FR13, FR14, FR20.
- **Files:** `commands.py` (`handle_command`), `test_trip_commands.py` (new)
- **Depends on:** 2, 6, 7, 8
- **Do:** In `handle_command`, before the existing `list`/`liste` branch, try `parse_trip_command` with the chat's trip names and listing refs; a hit goes to `handle_trip_intent`. An open `pending_trip_delete` or `pending_trip_question` gets the message first. The existing list commands call `render_list` only when `has_trips`, otherwise the old `_format_overview` path with no new branch inside it. Add the trip commands to the help texts only for chats with trips, so the help of a chat without trips is unchanged (FR12).
- **Acceptance:**
  - *FR13* "list skiing" through `handle_command` gives task 7's per-trip list.
  - *FR14* "liste" in a chat with trips gives the grouped list.
  - *FR12 — Given a chat with no trips, when someone adds a listing or asks for the list, then the replies are the same as before this feature.* Goldens for add, list, help and an alert pass.
  - *FR20* Short trip commands in German and English reach the right handler; the reply follows the chat language.
  - Every existing command still gives its previous reply.

### 10. Free-text trip intents in the shared classifier

- **Plan:** Architecture 2 (free text through the LLM path), Contracts (Parser output); Coordination with spec 012. **Spec:** FR20, FR1, FR3, FR7, FR10, NFR Clear on doubt.
- **Files:** `free_text.py`, `commands.py` (route trip kinds), `test_trip_free_text.py` (new)
- **Depends on:** 9; spec 012 task 5 (`free_text.py` exists). If 012 task 5 has not landed, stop and land it first.
- **Do:** Add the trip kinds to the classifier's kinds table, in the same LLM call (no second call per message). Give the prompt the chat's real trip names and listing refs; the model must pick a trip from those names (cross-language: "Sommertrip" → "Summer"), and the code checks the pick with `resolve_trip`. Invalid, unsure or ambiguous output → `clarify` when a trip kind was meant, `chatter` otherwise. Route trip kinds to `handle_trip_intent`.
- **Acceptance:**
  - *FR20 — Given a chat set to English, when someone writes "pack Haus 3 in den Sommertrip", then house 3 is in "Summer" and the reply is in English.* (LLM stubbed)
  - A stubbed answer naming a trip the chat does not have gives `clarify` and changes nothing.
  - A stubbed `chatter` answer still sends nothing in a group.
  - Live check by hand before the release, with the Mac mini model, on the FR1, FR3, FR7, FR10 and FR20 phrasings.

### 11. `[P]` Storage wiring: group move and untrack

- **Plan:** Data model (Durability and group move). **Spec:** NFR Durable, FR11.
- **Files:** `storage.py`, `test_scope_migration.py`
- **Depends on:** 1, 4
- **Do:** Call `trip_store.ensure_schema` from `Storage._init_db`. Add `trips`, `trip_listings` and `trip_check_state` to `MIGRATION.scope_tables`, and `pending_trip_question`, `pending_trip_delete` to `transient_tables`. In `Storage.delete_listing`, delete the listing's `trip_listings` and `trip_check_state` rows in the same transaction. **Shared with spec 012 task 7** (same `MIGRATION` and `delete_listing`): do not run the two in the same wave.
- **Acceptance:**
  - Durable: `move_scope` carries trips, assignments and per-target state to the new scope and drops the pending rows; `Storage` restarted on the same file keeps them.
  - Removing a listing (`remove <name>`) leaves no link or state row for it; its trips stay.
  - *FR11* `Storage(db)` on a pre-feature database starts cleanly and leaves every `listings` row unchanged.

### 12. Specs and changelog

- **Plan:** Constitution compliance. **Spec:** all (documentation of FR1–FR21).
- **Files:** `specs/013-rental-trips/spec.md`, `specs/007-rental-watcher/spec.md`, `specs/002-group-move-and-identity/spec.md`, `CHANGELOG.md`
- **Depends on:** 5, 10, 11
- **Do:** Update spec 013 where the build differs (the OQ decisions above). Update spec 007 (check targets, alert header, per-target state) and spec 002 (the move carries trips) where their wording needs it. Add the `## <date> – <title>` entry with `rentals-de` and `rentals-en` blocks for chat members: create a trip, put a house in it, list it, what the new alert line means, and that chats without trips see no change. Technical notes under "Under the hood". If spec 012 ships in the same release, write one entry that covers both. Deploy and broadcast follow `CLAUDE.md` and are run with the human.
- **Acceptance:**
  - The changelog entry has exactly one `rentals-de` and one `rentals-en` block and no `chores` or `expenses` block.
  - `python broadcast_changelog.py` (dry run) lists the rental chats and shows the two texts.
  - The full test suite passes in `HouseRentalTracker/`.
