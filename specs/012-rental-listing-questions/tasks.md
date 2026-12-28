# 012 — Questions about tracked listings: tasks

All code lives in `HouseRentalTracker/`. Tests run there with
`python -m unittest discover -p 'test_*.py'`, offline: LLM, HTTP and clock faked,
the store on a temporary SQLite file.

How the plan's roles map to the code:

| Plan role | Code |
|---|---|
| chat/group key, `chat_key` | `scope_id` (as in `listings`, and what `scope_migration.move_scope` re-keys) |
| listing id | `listings.id` (INTEGER). "house 3" = label, or position 3 in `Storage.list_listings` (the number `_format_overview` prints) |
| track command / listing added | `commands._try_start_quick_add` / `_handle_pending_add` → `Storage.add_listing` after `Poller.initial_scrape` |
| watcher check | `Poller.poll_listing_row` (called from `poll_all`, from `app._run_poll`) |
| untrack command | `remove <name>` / `entfernen <name>` → `Storage.delete_listing` |
| message handler fall-through | end of `commands.handle_command`: group chatter returns `""` |
| group move (spec 002) | `storage.MIGRATION` (`scope_tables`, `transient_tables`, `person_columns`) |
| watcher's start point (FR18) | `Storage.get_drive_origin(scope_id)`: one per chat, defaults to Stuttgart |
| existing geocoding / routing | `commands.geocode_place` (Nominatim), `drive_time.driving_time_minutes` (OSRM) |
| local LLM | `llm_extract.get_client().complete(messages)` |

Decisions taken from the plan's open questions (change here if the human
decides otherwise): notes are shown in the words the member wrote, not
translated (OQ1); a fetch with zero extracted facts keeps the old page facts
(OQ2); after "which listing?" the question is forgotten (OQ3); the fallback
start point is the per-chat `get_drive_origin` (OQ4). Because that function
always returns a value (the Stuttgart default), the FR18 "ask for a start point"
branch is reached only when it is made to return nothing; it is still built and
tested.

## Waves

| Wave | Tasks | Why this order |
|---|---|---|
| 1 | 1, 2, 3, 4, 5, 6 — all `[P]` | new, self-contained modules with no dependency on each other |
| 2 | 7, 8, 9, 10, 11 — all `[P]` | each needs only one wave-1 module (store, extractor or lookups); they touch different files |
| 3 | 12 | the answer flow joins store, lookups, calculator, planner, renderer and start points |
| 4 | 13 | wiring into `handle_command` needs the classifier, resolver, hooks and answer flow |
| 5 | 14 | specs and changelog describe what was built |

## Checklist

- [x] **1** — `[P]` Listing store: `listing_fact` table and store module
- [x] **2** — `[P]` Page fact extractor
- [x] **3** — `[P]` Lookup services (geocode, route, nearest POI, place summary)
- [x] **4** — `[P]` Calculator
- [x] **5** — `[P]` Free-text intent classifier
- [x] **6** — `[P]` Listing resolver
- [x] **7** — `[P]` Storage wiring: group move and untrack delete the listing file
- [x] **8** — `[P]` Track and watcher hooks write page facts
- [x] **9** — `[P]` Answer and file renderers
- [x] **10** — `[P]` Answer planner
- [x] **11** — `[P]` Start-point resolver
- [x] **12** — Answer flow: from file, compute, lookup, unknown
- [x] **13** — Wire notes, show-file and questions into `handle_command`
- [x] **14** — Specs and changelog

## Tasks

### 1. `[P]` Listing store: `listing_fact` table and store module

- **Plan:** New module 1 (Listing store), Data model. **Spec:** FR2, FR3, FR5, FR7, FR13, FR14, NFR Durable, NFR Honesty.
- **Files:** `listing_facts.py` (new), `test_listing_facts.py` (new)
- **Depends on:** nothing
- **Do:** Create `listing_fact` with the plan's columns, using `scope_id` for `chat_key`; `mark` NOT NULL with a CHECK on `page|note|looked_up|computed`; `CREATE TABLE IF NOT EXISTS`, run from a function `ensure_schema(conn)` that task 7 calls from `Storage._init_db`. Define the `Fact` and `PageFact` dataclasses and the fixed key vocabulary (`bedrooms`, `beds`, `bathrooms`, `max_guests`, `address`, `location`, `checkin_time`, `checkout_time`, `price_total`, `price_nights`, `amenity:<name>`, `rule:<name>`) plus `derived_key` builders (`drive_time|from=<norm>`, `distance|from=<norm>`, `nearest_poi|<cat>`, `place_info`, `coords`, `calc|<op>`). Implement `replace_page_facts`, `upsert_note`, `remove_note`, `get_file`, `get_derived`, `put_derived`, `delete_file` as in Contracts. Every write that changes, adds or removes a `page` or `note` value deletes, in the same transaction, the derived rows whose `basis` names that key.
- **Acceptance:**
  - *FR2 — Given a listing file with bedrooms 3 from the page, when a check reads the page and it now says 4 bedrooms and no longer mentions the sauna, then the file holds bedrooms 4 from the page and no sauna fact from the page.* `replace_page_facts` with `[bedrooms=4]` over `[bedrooms=3, amenity:sauna]` leaves exactly bedrooms 4 as `page`.
  - *FR3* `upsert_note` stores value, `note_text`, `author_member_id` and date; a second note on the same key replaces the first.
  - *FR5 — Given a group note "fireplace broken", when someone writes "remove the fireplace note for house 3", then the note is gone.* `remove_note` returns True and `get_file` holds no note on that key; returns False when there was none.
  - *FR13* `put_derived` then `get_derived` with the same key returns the fact with its original `recorded_at`.
  - *FR14 — Given a stored drive time and a page refresh that changes the address, when someone next asks for the drive time, then a new lookup is done from the new address.* A refresh that changes `address` deletes `coords` and `drive_time|…` rows whose basis holds `address`; a refresh that keeps `address` deletes nothing.
  - *FR7* `delete_file` removes every row of the listing and none of another listing.
  - Honesty: inserting a row with a NULL or unknown `mark` raises.

### 2. `[P]` Page fact extractor

- **Plan:** New module 2 (Page fact extractor). **Spec:** FR1, FR2, NFR Honesty.
- **Files:** `page_facts.py` (new), `test_page_facts.py` (new), fixture page under `testdata/` (new)
- **Depends on:** nothing (uses the `PageFact` shape from task 1; if task 1 has not landed, define it here and let task 1 import it — agree on one place in whichever lands first)
- **Do:** `extract_page_facts(page_html, page_text, scrape_result=None) -> list[PageFact]`. Step 1: facts the scraper already has (`bedrooms`, `bathrooms`, `guests_max` → `max_guests`, `location_name` → `location`, `pets_allowed` → `rule:pets`, `total_price` → `price_total`, nights → `price_nights`) and JSON-LD / embedded listing JSON. Step 2: one local-LLM call (via `llm_extract.get_client()`) for the rest, keys limited to the vocabulary; a value is kept only if its text appears on the page (reuse `llm_extract.number_on_page` / `_norm`). LLM off or failing: return step-1 facts only. Returns `[]` when nothing was found.
- **Acceptance:**
  - *FR1 — Given a page that states "3 Schlafzimmer, 6 Gäste, Sauna", when the listing starts being tracked, then its listing file holds bedrooms 3, guests 6 and sauna.* The fixture gives `bedrooms=3`, `max_guests=6`, `amenity:sauna`.
  - Honesty: a faked LLM answer with a value not on the page (e.g. `bathrooms=4`) is dropped.
  - Faked LLM returning invalid JSON: structured facts are still returned, nothing is invented.

### 3. `[P]` Lookup services (geocode, route, nearest POI, place summary)

- **Plan:** New module 7 (Lookup services). **Spec:** FR10, FR15, NFR Free, NFR Little leaves the house, NFR Polite.
- **Files:** `lookups.py` (new), `test_lookups.py` (new)
- **Depends on:** nothing
- **Do:** `geocode`, `drive`, `nearest_poi`, `place_summary` as in Contracts, on Nominatim, public OSRM (same URL as `drive_time.OSRM_URL`), Overpass (fixed category → OSM-tag map: ski lift, lake, shop/supermarket, town, …, radius search) and Wikipedia REST summary in the chat language. Generic User-Agent (the existing `HouseRentalTracker/1.0`), short timeout, a per-service throttle (Nominatim ≥ 1 s between calls; others serialised with a minimum gap) driven by an injectable clock. Timeout, connection error, HTTP 429 or 5xx raise one `LookupUnavailable`. "Nothing found" is a separate, non-raising result. Requests take only coordinates, address/place name and category/title as parameters.
- **Acceptance:**
  - *FR15 — Given the lookup service is unreachable* — a faked connection error, timeout, 429 and 503 each raise `LookupUnavailable`.
  - Little leaves the house: every captured request (URL, params, headers, body) holds no member name, phone number or message text from a sample chat context.
  - Polite: two consecutive `geocode` calls on a fake clock are at least 1 s apart.
  - Free: no client takes or sends an API key.

### 4. `[P]` Calculator

- **Plan:** New module 6 (Calculator). **Spec:** FR11.
- **Files:** `listing_calc.py` (new), `test_listing_calc.py` (new)
- **Depends on:** nothing
- **Do:** Pure `compute(operation, inputs) -> float` over a fixed table: `price_per_night`, `price_per_person`, `price_per_person_per_night`, `beds_per_guest` (and any other the plan lists), each declaring the input keys it needs. Unknown operation or missing/non-numeric input raises `ValueError`.
- **Acceptance:**
  - *FR11 — Given a price of 1,200 € for 4 nights and 6 guests in the file, when someone asks "price per person per night?", then the answer is 50 €.* `compute("price_per_person_per_night", {price_total:1200, price_nights:4, max_guests:6}) == 50`.
  - Each operation exposes its required keys, so task 10 can validate a plan against them.

### 5. `[P]` Free-text intent classifier

- **Plan:** New module 3 (Intent classifier). **Spec:** FR3, FR5, FR6, FR16, FR17.
- **Files:** `free_text.py` (new), `test_free_text.py` (new)
- **Depends on:** nothing
- **Do:** `classify(message, chat_lang) -> Intent(kind, listing_ref, note)` with kinds `chatter | question | add_note | change_note | remove_note | show_file`. First a deterministic match for the explicit forms "Notiz Haus 3: …", "note for house 3: …", "remove the … note for house 3", "was weißt du über Haus 3" / "what do you know about house 3". Otherwise one local-LLM call, output validated against the schema; invalid, unsure or LLM-off counts as `chatter`. Build the kinds table so that spec 013 (its task 10) can add trip kinds to the same call instead of a second LLM call per message.
- **Acceptance:**
  - *FR3 — when Anna writes "Notiz Haus 3: Kamin ist kaputt"* → `add_note`, `listing_ref="Haus 3"`, note text "Kamin ist kaputt", without calling the LLM.
  - *FR16 — when someone writes "who's bringing snacks?", then the bot sends nothing.* Faked LLM saying chatter → `chatter`; faked invalid JSON → `chatter`; LLM disabled → `chatter`.
  - A faked LLM answer `question` for "für wie viele Personen ist Haus 3?" gives `question` with `listing_ref="Haus 3"`.

### 6. `[P]` Listing resolver

- **Plan:** New module 4 (Listing resolver). **Spec:** FR8.
- **Files:** `listing_resolver.py` (new), `test_listing_resolver.py` (new)
- **Depends on:** nothing (reads `Storage.list_listings`)
- **Do:** `resolve_listing(storage, scope_id, listing_ref) -> Listing | Ambiguous(candidates)`. Order: number ("Haus 3", "house 3", "#3" = position in `list_listings`, or a label equal to it), then label/title, then `location_name`. A chat with exactly one listing resolves to it when no ref is given. Zero or several matches give `Ambiguous` with the candidates.
- **Acceptance:**
  - *FR8 — Given two tracked listings, when someone asks "how many beds?" without naming one, then the bot asks which listing is meant and answers nothing else.* No ref + two listings → `Ambiguous` with both.
  - Number, label, place and single-listing cases each resolve to the right row; an unknown name → `Ambiguous` with all candidates.

### 7. `[P]` Storage wiring: group move and untrack delete the listing file

- **Plan:** Hooks (Untrack command), Data model (Moves). **Spec:** FR7, NFR Durable.
- **Files:** `storage.py`, `test_scope_migration.py`
- **Depends on:** 1
- **Do:** Call `listing_facts.ensure_schema` from `Storage._init_db`. Add `listing_fact` to `MIGRATION.scope_tables` and `("listing_fact", "author_member_id", _IN_SCOPE)` to `person_columns`. In `Storage.delete_listing`, delete the listing's `listing_fact` rows in the same transaction. **Shared with spec 013 task 11** (same `MIGRATION` and `delete_listing`): do not run the two in the same wave.
- **Acceptance:**
  - *FR7 — Given house 3 has a listing file, when house 3 stops being tracked, then its listing file no longer exists.* `delete_listing` leaves zero `listing_fact` rows for it.
  - Durable: `move_scope` re-keys `listing_fact` rows to the new scope; `merge_member` rewrites `author_member_id`.
  - Restarting `Storage` on the same file keeps the rows.

### 8. `[P]` Track and watcher hooks write page facts

- **Plan:** Hooks (Track command, Watcher check), New module 2. **Spec:** FR1, FR2.
- **Files:** `scrape_types.py`, `scrapers.py`, `poller.py` (and a hook test, `test_page_fact_hooks.py`, new)
- **Depends on:** 1, 2
- **Do:** Carry the page the scraper already fetched on `ScrapeResult` as non-stored, `compare=False` fields (`page_html`, `page_text`), filled by `ScraperRegistry.scrape` / `_llm_fill` without a second fetch. After a successful read in `Poller.poll_listing_row` and after `add_listing` in the track flow (via a `Poller` method the command code calls), run `extract_page_facts` and `replace_page_facts(…, read_on=today)`. A read with `result.error`, `fallback_failed`, or `[]` from the extractor leaves the file untouched. Extraction errors never break a poll. **Shared with spec 013 task 4** (`poller.py`): do not run the two in the same wave.
- **Acceptance:**
  - *FR1 — … each marked from the page with today's date.* Tracking the fixture page writes three `page` rows dated the fake today.
  - *FR2* A poll whose faked page now says 4 bedrooms and no sauna leaves bedrooms 4 and no sauna page fact.
  - A poll with a faked fetch error, or an empty extraction, leaves the listing file unchanged.
  - `ScrapeResult.tracked_values()` and `TRACKED_FIELDS` do not include the page fields, so no change alert is triggered by them.

### 9. `[P]` Answer and file renderers

- **Plan:** New module 10 (Renderers). **Spec:** FR4, FR6, FR9, FR10, FR11, FR12, FR15, FR17, NFR Honesty.
- **Files:** `listing_render.py` (new), `test_listing_render.py` (new)
- **Depends on:** 1
- **Do:** Deterministic de/en templates. `render_answer(answer_value, facts_used, lang, names)` prints the answer and one source line per fact: mark, date, who for a note (display name resolved at render time), source for *looked up*, inputs for *computed*. The FR4 rule: a key with both a note and a page fact answers with the note and names the page value. `render_file(facts, lang)` lists every fact with mark and date. Fixed texts for: which-listing question, does-not-know + suggest a note (FR12), cannot look up now (FR15), ask for a start point (FR18), note saved/changed/removed confirmations.
- **Acceptance:**
  - *FR4 — Given bedrooms 2 from the page and a group note saying 3 bedrooms … then the answer is 3 (group note) and it mentions that the page says 2.*
  - *FR6 — Given a listing file with facts of all four marks, when someone asks "what do you know about house 3?", then the reply lists every fact with its mark and date.*
  - *FR12* The does-not-know text contains no "yes"/"no"/"ja"/"nein" answer and suggests a group note.
  - *FR17 — Given a chat set to German* every template renders in German whatever language the question had.

### 10. `[P]` Answer planner

- **Plan:** New module 5 (Answer planner). **Spec:** FR9, FR10, FR11, FR12, FR20.
- **Files:** `answer_planner.py` (new), `test_answer_planner.py` (new)
- **Depends on:** 1 (uses `Fact`; operation keys from task 4 if landed, else a list kept in sync)
- **Do:** `plan_answer(question, file) -> Plan`: one LLM call with the question and the facts (id, key, value, mark); output one of `from_file{fact_ids, answer_text}`, `compute{operation, input_fact_ids}`, `lookup{kind, params}` (`drive_time | distance | nearest_poi | place_info`; `params` has the POI category or an explicit start point), `unknown`. Validate: ids exist, compute inputs numeric and of the operation's keys, lookup kind in the list, POI category in task 3's map. Anything failing → `Unknown`. The LLM's text never carries a number, mark or date to the reply.
- **Acceptance:**
  - *FR12* A faked plan citing a non-existent fact id, an unknown operation or an unknown lookup kind becomes `Unknown`.
  - *FR20* "how long from Stuttgart to house 3?" with a faked LLM plan → `lookup{drive_time, start="Stuttgart"}` passes validation.
  - A valid `from_file` plan keeps its fact ids; the LLM's `answer_text` is not used for numbers.

### 11. `[P]` Start-point resolver

- **Plan:** New module 9 (Start-point resolver), Contracts (spec 013 boundary). **Spec:** FR18, FR19, FR20.
- **Files:** `start_points.py` (new), `test_start_points.py` (new)
- **Depends on:** 3
- **Do:** `start_points(storage, scope_id, listing_id, explicit=None) -> list[StartPoint(label, name, coords)] | AskForStart`. Explicit start → that one only, not stored anywhere (FR20). Else `trip_start_addresses(scope_id, listing_id)` → one start per trip, labelled by trip name (FR19). Else `Storage.get_drive_origin`. Else `AskForStart`. `trip_start_addresses` comes from spec 013 (its task 3, `trip_planner.py`); until then this module holds a stub returning `[]`, imported so that 013 replaces it without touching callers. Normalise the start name for the `drive_time|from=` key.
- **Acceptance:**
  - *FR18 — Given house 3 is in trip "Skiing" with start address Munich … measured from Munich. Given a listing in no trip and no start point at all, the bot asks for a start point.*
  - *FR19 — Given house 3 is in "Skiing" (start Munich) and "Summer" (start Cologne) … one time from Munich and one from Cologne, each named by trip.* Two start points labelled by trip.
  - *FR20 — … measured from Stuttgart and the trip's start address stays Munich.* Explicit start returns only Stuttgart; the stubbed trip source is unchanged.
  - With the stub returning `[]`, the chat's `get_drive_origin` is used.

### 12. Answer flow: from file, compute, lookup, unknown

- **Plan:** Architecture (answer planner branches), New modules 6–9. **Spec:** FR9, FR10, FR11, FR12, FR13, FR14, FR15, FR18, FR19, FR20, NFR Speed.
- **Files:** `listing_questions.py` (new), `test_listing_questions.py` (new)
- **Depends on:** 1, 3, 4, 9, 10, 11
- **Do:** `answer_question(storage, scope_id, listing, question, lang, today) -> str`: get the file, plan, then: `from_file` → render with cited facts; `compute` → calculator, `put_derived(computed, basis=inputs)`; `lookup` → `get_derived` first (FR13); on a miss, coords via cached `coords` derived fact (basis `address`/`location`), then the service, then `put_derived(looked_up, source, basis)`; drive time once per start point from task 11, each keyed `drive_time|from=<start>`; `LookupUnavailable` → FR15 text, nothing stored; `AskForStart` → ask text; `unknown` → FR12 text. One returned message, no progress messages.
- **Acceptance:**
  - *FR9 — Given the page states 6 guests, when someone asks "für wie viele Personen ist Haus 3?", then the answer is 6 and is marked from the page.*
  - *FR10 — … "how far is the nearest ski lift?", then the answer is marked looked up, names its source, and is stored in the listing file with that mark and today's date.* (fake Overpass)
  - *FR11 — … the answer is 50 €, marked computed, and stored with the price and guest count it was worked out from.*
  - *FR12 — … "are dogs allowed?", then the bot says it does not know and suggests adding a group note. It does not say yes or no.*
  - *FR13 — Given a drive time stored as looked up on 2027-01-03, when someone asks the same question on 2027-01-10, then no new lookup is done and the answer shows 2027-01-03.* Zero HTTP calls.
  - *FR14* After a refresh that changes the address, the next drive-time question makes a new geocode and route call.
  - *FR15 — … the bot says it cannot look it up right now and stores nothing.* Row count unchanged.
  - *FR19* Two trips give one reply with two drive times, each named by trip.
  - *FR20* A Stuttgart answer stores under `drive_time|from=stuttgart` and leaves a stored Munich entry untouched.

### 13. Wire notes, show-file and questions into `handle_command`

- **Plan:** Hooks (Message handler), New modules 3, 4, 10. **Spec:** FR3, FR4, FR5, FR6, FR8, FR16, FR17.
- **Files:** `commands.py`, `listing_questions.py`, `test_listing_commands.py` (new)
- **Depends on:** 5, 6, 7, 8, 12
- **Do:** At the end of `handle_command`, where unknown text now returns `""` in a group (and the `unknown` help text in a direct chat), call `classify`. `chatter` keeps today's return value. Otherwise resolve the listing (`Ambiguous` → which-listing question, nothing else), then: `add_note`/`change_note` → map the note to a fact key (the vocabulary, or a free `note:<slug>` key) and `upsert_note` with the sender as author, confirm; `remove_note` → `remove_note`, confirm or say there is none; `show_file` → `render_file`; `question` → `answer_question`. Replies in `storage.get_language(scope_id)`. Existing commands run first and are unchanged. **Shared with spec 013 tasks 5, 8, 9, 10** (`commands.py`): do not run them in the same wave.
- **Acceptance:**
  - *FR3 — Given house 3 is tracked, when Anna writes "Notiz Haus 3: Kamin ist kaputt", then the listing file holds a group note … from Anna with today's date, and the bot confirms it.* Stored with Anna's member id, shown as "Kamin ist kaputt" (OQ1).
  - *FR5 — … "remove the fireplace note for house 3", then the note is gone and the bot confirms it.*
  - *FR6 — "what do you know about house 3?"* replies with the full file.
  - *FR8* "how many beds?" with two listings replies only with the which-listing question.
  - *FR16 — Given a chat that uses the rental bot, when someone writes "who's bringing snacks?", then the bot sends nothing.*
  - *FR17 — Given a chat set to German, when someone asks in English, then the answer is in German.*
  - Every existing command (list, add, remove, history, drive from, poll, help) gives the same reply as before.

### 14. Specs and changelog

- **Plan:** Constitution compliance. **Spec:** all (documentation of FR1–FR20).
- **Files:** `specs/012-rental-listing-questions/spec.md`, `specs/007-rental-watcher/spec.md`, `specs/002-group-move-and-identity/spec.md`, `CHANGELOG.md`
- **Depends on:** 13
- **Do:** Update spec 012 where the build differs (OQ decisions above). Update spec 007 (watcher refreshes the listing file; new drive-time answers) and spec 002 (moves carry `listing_fact`) if their wording needs it. Add the `## <date> – <title>` entry with `rentals-de` and `rentals-en` blocks for chat members (ask about a house, "Notiz Haus 3: …" / "note for house 3: …", "was weißt du über Haus 3?" / "what do you know about house 3?", what the marks mean), and the technical notes under "Under the hood". If spec 013 ships in the same release, write one entry that covers both. Deploy and broadcast follow `CLAUDE.md` and are run with the human.
- **Acceptance:**
  - The changelog entry has exactly one `rentals-de` and one `rentals-en` block and no `chores` or `expenses` block.
  - `python broadcast_changelog.py` (dry run) lists the rental chats and shows the two texts.
  - The full test suite passes in `HouseRentalTracker/`.
