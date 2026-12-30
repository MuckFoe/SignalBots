# 014 — Trip settings and requirements: tasks

All paths are under `HouseRentalTracker/`. Tests run there with
`python -m unittest discover -p 'test_*.py'` (Python 3.10 or newer, no 3.11-only
features). No test touches the network: use `llm_extract.set_client(FakeLlm(...))`,
patched `lookups` and patched `Poller.initial_scrape`.

## Waves

| Wave | Tasks | Why this order |
|---|---|---|
| 1 | 1, 2, 3, 4, 5 — all `[P]` | Leaf modules and small hooks with no dependency on new code: condition parser, page store, crow-distance key, page-facts prompt, short commands |
| 2 | 6, 7, 8, 9 — all `[P]` | Need the `Condition` type (1), the page store (2) or the new parse intents (5); each touches its own files |
| 3 | 10, 11 — all `[P]` | Table registration needs every store (2, 6, 7); `decide` needs `Condition`, the crow key and `PageAnswer` (1, 3, 7) |
| 4 | 12, 13 — all `[P]` | Texts and the check flows both build on `decide`'s `Result` (11); the flows also need the registered tables (10) |
| 5 | 14, 15, 16 — all `[P]` | Nightly alerts, chat handlers and the list summary each consume the check flows (13) and the texts (12), in separate files |
| 6 | 17 | House-into-trip lines extend the handlers of 15 (same `trip_handlers.py`) |
| 7 | 18 | Trip-change re-check edits `_update` in `trip_handlers.py` and the same flows test file as 17 |
| 8 | 19 | Note answers re-decide through the handlers and share the flows test file |
| 3 | 22 | Remove by subject extends the requirement store (6) |
| 4 | 21 | LLM fallback for trip names edits `trip_store.py` after 10 |
| 9 | 20 | Release: only after every behaviour has landed |

## Checklist

- [x] **1** — `[P]` Condition parser (`requirement_parse.py`)
- [x] **2** — `[P]` Kept page text store (`page_store.py`)
- [x] **3** — `[P]` Straight-line distance fact key (`listing_facts.crow_distance_key`)
- [x] **4** — `[P]` Page-facts prompt reads every amenity and house rule
- [x] **5** — `[P]` Short commands: settings, check, need, drop
- [x] **6** — `[P]` Requirement store (`requirement_store.py`)
- [x] **7** — `[P]` LLM answer on the kept text (`requirement_llm.py`)
- [x] **8** — `[P]` Poller keeps the page text on every read
- [x] **9** — `[P]` Free-text kinds for settings, require, unrequire, check
- [x] **10** — `[P]` Register the new tables: schema, scope move, trip delete
- [x] **11** — `[P]` Pure `decide()` with `FactView`, `Result` and the window seam
- [x] **12** — `[P]` Requirement texts in German and English (`requirement_render.py`)
- [x] **13** — `[P]` Check flows: `check_house`, `check_trip`, `recheck_after_trip_change`
- [x] **14** — `[P]` Nightly change alerts (`after_poll`, `app._run_poll`)
- [x] **15** — `[P]` Handlers: settings, add/replace/remove requirement, check, why
- [x] **16** — `[P]` Trip list summary under each house
- [x] **17** — Result lines when a house goes into a trip
- [x] **18** — Re-check after a trip's guests, address, dates or window change
- [x] **19** — A group note answers an unknown requirement
- [x] **21** — `[P]` Trip names: LLM fallback when the usual match fails
- [x] **22** — `[P]` Remove a requirement by name or subject
- [ ] **20** — Release: changelog, push, deploy, broadcast

## Tasks

### 1. `[P]` Condition parser (`requirement_parse.py`)

- **Plan:** `requirement_parse.py` (new), contracts `Condition`, `Unreadable`, `FlightTime`, `parse_condition`, `describe`; subjects table. **Spec:** FR2, FR5, FR16, FR18.
- **Files:** `requirement_parse.py` (new), `test_requirement_parse.py` (new)
- **Depends on:** nothing
- **Do:** Deterministic reader from `(name, condition, lang)` to `Condition | Unreadable | FlightTime`. Three kinds: `yes_no` (with `wanted`), `number` (op `>=`,`>`,`<=`,`<`,`=`, threshold in the subject's base unit: drive time in minutes, distance in km, prices in €; keep the shown `unit`), `text`. Map names to the subjects of the plan's table (`bedrooms`, `beds`, `bathrooms`, `price_per_night`, `total_price`, `available`, `drive_time`, `crow_distance` incl. "Luftlinie"/"as the crow flies", `amenity:<slug>` / `rule:<slug>` with `pets` → `rule:pets`, `text`). German and English wording ("mindestens", "at least", "unter", "under", "max", "≥", "no stairs", "braucht eine Sauna"). Flight time → `FlightTime`. `describe()` gives the echo text ("bedrooms: at least 5").
- **Acceptance:**
  - *FR2 — When someone writes "skiing needs at least 5 bedrooms", then the trip has requirement "bedrooms ≥ 5" and the bot confirms "bedrooms: at least 5". "skiing: drive time under 6 h" → "drive time < 6 h". "skiing: lake view" → a free-text requirement "lake view".* Test: the three conditions parse to `number bedrooms >= 5`, `number drive_time < 360` (unit `h`), `text "lake view"`; `describe` of the first gives "bedrooms: at least 5" (en) and the German equivalent.
  - Also covered: "sauna: yes", "pets allowed", "no stairs" (yes/no, `wanted` false), "straight-line distance ≤ 3000 km", "price per night ≤ 400 €".
  - *FR5 — When someone writes "skiing: bedrooms nice", then no requirement is stored and the bot asks how it is meant.* Test: returns `Unreadable`.
  - *FR18 — When someone writes "summer: max 24 h flight", then nothing is stored and the bot offers a straight-line distance instead.* Test: returns `FlightTime`.
  - *FR16 — "Skifahren braucht eine Sauna" stores "Sauna: yes".* Test: name "Sauna" with no condition parses to `yes_no amenity:sauna wanted=True`.

### 2. `[P]` Kept page text store (`page_store.py`)

- **Plan:** `page_store.py` (new), table `listing_page`, contract `KeptPage`, `ensure_schema`, `keep`, `get`. **Spec:** FR21, NFR Durable.
- **Files:** `page_store.py` (new), `test_page_store.py` (new)
- **Depends on:** nothing
- **Do:** Create `listing_page` (one row per listing, `ON DELETE CASCADE`). `keep()` stores `llm_extract.page_text` output and its sha256, replaces the previous row, returns True when the text changed; refuses or strips HTML so none is ever stored; ignores empty text (a failed read keeps the old page). `get()` returns `KeptPage | None`.
- **Acceptance:**
  - *FR21 — the bot keeps its text and no HTML. When the nightly check reads a newer version, the kept text is that of the newer version.* Test: `keep` then `get` returns the text and hash; a second `keep` with new text replaces it and returns True; the same text again returns False; no stored text contains HTML tags; empty text leaves the old row; deleting the listing deletes the row.

### 3. `[P]` Straight-line distance fact key (`listing_facts.crow_distance_key`)

- **Plan:** `listing_facts.py`: new key `crow_distance_key(start)`, kept apart from the road `distance_key`. **Spec:** FR18.
- **Files:** `listing_facts.py`, `test_listing_facts.py`, `specs/012-*/spec.md` (cross-reference line)
- **Depends on:** nothing
- **Do:** Add `crow_distance_key(start)` that never collides with `distance_key(start)`; a fact stored under it carries the `computed` mark. Add a one-line cross-reference to spec 014 FR18 in spec 012.
- **Acceptance:**
  - *FR18 — mark it as computed, and keep it apart from the road distance of spec 012 FR18.* Test: for the same start, `crow_distance_key` ≠ `distance_key`; storing a value under each and reading back returns both separately; the crow fact's mark is `computed`.

### 4. `[P]` Page-facts prompt reads every amenity and house rule

- **Plan:** `page_facts.py`: prompt asks for the open `amenity:` / `rule:` families; the existing `_on_page` check still drops anything not on the page. **Spec:** FR21, NFR Honest.
- **Files:** `page_facts.py`, `test_page_facts.py`
- **Depends on:** nothing
- **Do:** Extend the prompt with the open families and examples so the model names every amenity and house rule on the page; accept `amenity:<slug>` / `rule:<slug>` keys in the result.
- **Acceptance:**
  - *FR21 — Given house 1's page names a sauna, a ski room and "no pets", the bot keeps the facts sauna, ski room and pets not allowed.* Test (FakeLlm returning those three): facts `amenity:sauna`=yes, `amenity:ski_room`=yes, `rule:pets`=no are kept; a FakeLlm fact whose value is not on the page is still dropped by `_on_page`.

### 5. `[P]` Short commands: settings, check, need, drop

- **Plan:** `trip_parse.py`: intents `TripSettings`, `TripCheck`, `TripRequire`, `TripUnrequire`; short-command grammar. **Spec:** FR1, FR2, FR3, FR4, FR13, FR16.
- **Files:** `trip_parse.py`, `test_trip_parse.py`
- **Depends on:** nothing
- **Do:** Add the four dataclasses and parse `settings|einstellungen <trip>`, `check|prüfe <trip>` (with no trip name `check` stays the existing command), `trip <trip> need|braucht <name>[: <condition>]`, `trip <trip> drop|ohne <name>`. The condition is passed on untouched.
- **Acceptance:**
  - *FR16 — The short command `trip skifahren need sauna` does the same [stores "Sauna: yes" on "Skifahren"].* Test: parses to `TripRequire(trip="skifahren", name="sauna", condition=None)`.
  - `settings skiing` → `TripSettings("skiing")`; `check skiing` → `TripCheck("skiing")`; bare `check` → the existing command, unchanged; `trip skiing need bedrooms: at least 4` → `TripRequire(..., condition="at least 4")`; `trip skiing drop sauna` → `TripUnrequire`; German keywords give the same intents.

### 6. `[P]` Requirement store (`requirement_store.py`)

- **Plan:** `requirement_store.py` (new), tables `trip_requirement` and `trip_requirement_result`, contract `Requirement`, `put`, `remove`, `of_trip`, `effective`, `get_results`, `save_results`. **Spec:** FR2, FR3, FR4, FR6, NFR Per chat, NFR Durable.
- **Files:** `requirement_store.py` (new), `test_requirement_store.py` (new)
- **Depends on:** 1
- **Do:** Create both tables as in the plan (`UNIQUE (trip_id, name_key)`, cascades). `put` returns `(new, replaced)`. `remove` returns False for an unknown name and changes nothing. `effective` derives the built-in guests requirement from `trips.guests` (not a row), first in the list; `remove` of it is refused. Results are keyed `req:<id>` or `guests`, with `fact_value`.
- **Acceptance:**
  - *FR3 — Given "Skiing" has "bedrooms ≥ 5", when someone writes "skiing: bedrooms at least 4", then the trip has "bedrooms ≥ 4" only.* Test: second `put` with the same name returns the old one as `replaced`; `of_trip` has one row.
  - *FR4 — removes "sauna" … the trip has no sauna requirement. When someone removes "pool" … skiing has no requirement "pool".* Test: `remove("sauna")` True and gone; `remove("pool")` False, rows unchanged.
  - *FR6 — It cannot be removed separately; it follows the guest count.* Test: `effective` includes `guests ≥ 10` for a trip with 10 guests, none without a guest count, and follows an update of `trips.guests`.
  - NFR Per chat: a requirement in one scope/trip is not returned for another scope or trip.

### 7. `[P]` LLM answer on the kept text (`requirement_llm.py`)

- **Plan:** `requirement_llm.py` (new), table `requirement_page_answer`, contract `PageAnswer`, `question_key`, `answer`. **Spec:** FR22, NFR Honest.
- **Files:** `requirement_llm.py` (new), `test_requirement_llm.py` (new)
- **Depends on:** 1, 2
- **Do:** One `llm_extract.complete_json` call per (listing, question) returning `{"verdict": "has|has_not|not_stated", "quote": "..."}`. A quote not found word for word in the kept text (`llm_extract._norm` containment) becomes `not_stated`. Cache per `text_hash`; a stale hash asks again. Return `None` with no kept text, with `ask_ok=False` and no fresh answer, or with the LLM off or unreachable. `question_key` is shared across trips asking the same thing.
- **Acceptance:**
  - *FR22 — house 1's kept text says "Panoramablick auf den See" → "lake view" is met; the bot quotes "Panoramablick auf den See".* Test: verdict `has`, quote equals the passage.
  - *House 2's kept text says nothing about a lake → unknown.* Test: `not_stated`.
  - *House 3's text says "kein Skikeller" → "ski room: yes" not met.* Test: `has_not` with that quote.
  - Quote not in the text → `not_stated`. *Given the LLM is not reachable, all three are unknown.* Test: `None`.
  - *Checking the same house again with the same kept text asks the LLM nothing.* Test: second `answer` makes 0 FakeLlm calls; after `page_store.keep` with new text it asks once.

### 8. `[P]` Poller keeps the page text on every read

- **Plan:** `poller.py`: `record_page_facts` also calls `page_store.keep(...)`, on add and on every nightly read. **Spec:** FR21, NFR No extra page loads.
- **Files:** `poller.py`, `test_requirement_poll.py` (new)
- **Depends on:** 2
- **Do:** In `record_page_facts`, call `page_store.keep` with the page text whenever it is not empty, even when no facts were read. Add no fetch.
- **Acceptance:**
  - *FR21 — Given house 1 was added … the bot keeps its text and no HTML. When the nightly check reads a newer version, the kept text and facts are those of the newer version.* Test (patched `initial_scrape` and nightly scrape): after add `page_store.get` holds the text; after a nightly read with new text it holds the new text; a failed read keeps the old one; the scraper mock records no extra `scrape` call.

### 9. `[P]` Free-text kinds for settings, require, unrequire, check

- **Plan:** `free_text.py` (kinds `trip_settings`, `trip_require`, `trip_unrequire`, `trip_check`; `Intent` fields `requirement`, `condition`), `trip_free_text.py` (map to the new intents, `Clarify` when ambiguous). **Spec:** FR16, NFR Clear on doubt.
- **Files:** `free_text.py`, `trip_free_text.py`, `test_trip_free_text.py`
- **Depends on:** 5
- **Do:** Teach the classifier the four kinds; it only copies out the trip, the requirement name and the condition as written. Map them to `TripSettings`, `TripRequire`, `TripUnrequire`, `TripCheck` (with listing + requirement for "why"). Trip and house references resolve as today; ambiguity gives `Clarify`.
- **Acceptance:**
  - *FR16 — Given a chat set to English and trip "Skifahren", when someone writes "Skifahren braucht eine Sauna", then the requirement … is stored on "Skifahren", shown with the name "Sauna".* Test (FakeLlm): maps to `TripRequire(trip="Skifahren", name="Sauna", condition=None)`.
  - *FR1 — "was sind die Einstellungen von 2027 Familie"* maps to `TripSettings` for trip "2027-Familie".
  - A request that matches two trips gives `Clarify`, nothing changes.

### 10. `[P]` Register the new tables: schema, scope move, trip delete

- **Plan:** `storage.py` (four tables in `MIGRATION.scope_tables`; `ensure_schema` called where `trip_store.ensure_schema` is), `trip_store.delete_trip` (also deletes requirement and result rows). **Spec:** NFR Durable, NFR Per chat.
- **Files:** `storage.py`, `trip_store.py`, `test_scope_migration.py`
- **Depends on:** 2, 6, 7
- **Do:** Call `requirement_store`, `page_store` and `requirement_llm` `ensure_schema` next to `trip_store.ensure_schema` in `storage.py`. Add `trip_requirement`, `trip_requirement_result`, `listing_page`, `requirement_page_answer` to `scope_tables`. `delete_trip` deletes the trip's requirement and result rows, as it does for `trip_check_state`.
- **Acceptance:**
  - NFR Durable — *Requirements and the last known result per house survive redeploys and restarts, and move with the group (spec 002).* Test: a scope move carries rows of all four tables; reopening the database keeps them.
  - NFR Per chat: deleting a trip removes its requirement and result rows and leaves other trips' rows.

### 11. `[P]` Pure `decide()` with `FactView`, `Result` and the window seam

- **Plan:** `requirement_check.py`: `Result`, `FactView`, `decide` (pure, no I/O), `window_search` seam returning `None`; subjects table and source order (note, then page fact, then LLM answer). **Spec:** FR6, FR7, FR8, FR17, FR18, FR19, FR22.
- **Files:** `requirement_check.py` (new), `test_requirement_decide.py` (new)
- **Depends on:** 1, 3, 7
- **Do:** Decide every subject from the `FactView` only. Unknown carries a reason (`no_fact`, `no_route`, `routing_down`, `no_start`, `currency`, `no_window_search`, `no_text`, `llm_down`). Crow distance by haversine between `start_geo` and `coords`, source `computed`. Price snapshot currency must match the unit. A window-only trip with a price or `available` subject calls `window_search`, which returns `None` → unknown `no_window_search`.
- **Acceptance:**
  - *FR6 — Given "Skiing" has 10 guests and house 1's page says it sleeps 8 … "at least 10 guests" is not met. When the guest count is changed to 8, then it is met.*
  - *FR7 — house 2's page does not mention a sauna and no group note does … "sauna" is unknown, not not met.* Test: reason `no_fact`.
  - *FR8 — house 3 … 3 h from Munich and 5 h from Stuttgart … "drive time < 4 h" is met for Skiing and not met for Summer.*
  - *FR18 — "Summer" (start Stuttgart) has "straight-line distance ≤ 3000 km" and house 4 is in Lisbon (about 1900 km) … met … about 1900 km as computed.*
  - *FR19 — house 5 is on Madeira … drive time is unknown with the reason that there is no road route, and the distance is decided as usual.* Also `routing_down` for an unreachable service.
  - *FR17 — Given spec 011 is not available, it is unknown.* Test: reason `no_window_search` (the period cases come with spec 011).
  - *FR22* — a page answer `has` / `has_not` / `not_stated` / `None` gives met / not met / unknown, source page, with the quote; a group note wins over the page fact and the LLM answer.

### 12. `[P]` Requirement texts in German and English (`requirement_render.py`)

- **Plan:** `requirement_render.py` (new): settings, confirmations, result lines (✓ / ✗ / ? with value and `listing_render` mark words), list summary, change alert, trip-change alert. **Spec:** FR1, FR9, FR11, FR12, FR13, FR14, FR15, FR16, FR20.
- **Files:** `requirement_render.py` (new), `test_requirement_render.py` (new)
- **Depends on:** 1, 6, 11
- **Do:** Pure text functions in both languages; requirement names shown as written. Unknown lines show their reason. Re-check block sums up unchanged houses in one line. Summary format "3 met, 1 not met: sauna".
- **Acceptance:**
  - *FR1 — one message shows* guests, dates or window, start address and every requirement; *a trip with no guest count shows guests as not set.*
  - *FR9 — the bot names 6 bedrooms and that it is from the page.* *FR18 — names about 1900 km as computed.* *FR22 — quotes "Panoramablick auf den See".*
  - *FR14 — house 1 shows "3 met, 1 not met: sauna".*
  - *FR15 — house 1 no longer meets "price per night ≤ 400 €" for Skiing (380 € → 420 €)*; *"sauna" for house 2 changed from met to unknown.*
  - *FR16 — the reply is in English* for an English chat, name "Sauna" as written.

### 13. `[P]` Check flows: `check_house`, `check_trip`, `recheck_after_trip_change`

- **Plan:** `requirement_check.py`: `check_house` (builds `FactView`, `lookups_ok`, `ask_ok`, saves results, never fetches), `check_trip` (changed flag per house), `recheck_after_trip_change`. **Spec:** FR6, FR8, FR12, FR13, FR19, FR20, FR22, NFR No extra page loads.
- **Files:** `requirement_check.py`, `test_requirement_flows.py` (new)
- **Depends on:** 6, 7, 10, 11, 12
- **Do:** Build the view from the `listing_fact` file, `trip_check_state`, coords and trip geo; with `lookups_ok=True` allow a geocode or routing call (stored as derived facts, crow distance under `crow_distance_key`). Fill `page_answers` via `requirement_llm.answer(ask_ok=...)`. Save results with `fact_value`. `recheck_after_trip_change` returns '' when everything is met, else the not-met/unknown message from task 12.
- **Acceptance:**
  - *FR12 — Given "Skiing" holds houses 1, 2 and 3, when someone adds "pets allowed" … one message shows the result of "pets allowed" for each of the three houses.* Test: `check_trip` returns three houses with changed flags; unchanged ones are flagged as such.
  - *FR13 — "Skiing" has three requirements and two houses … both houses with the result of all three requirements each.*
  - *FR20 — guests 8 → 10 … one message that house 2 does not meet "at least 10 guests". Back to 8, only the confirmation.* Test: non-empty, then ''.
  - *FR22 — checking the same house again with the same kept text asks the LLM nothing.* NFR: the scraper mock records no `scrape` call.

### 14. `[P]` Nightly change alerts (`after_poll`, `app._run_poll`)

- **Plan:** `requirement_check.after_poll`; `app._run_poll` sends the messages it returns through `_notify_scope`. **Spec:** FR15, FR22, NFR No extra page loads.
- **Files:** `requirement_check.py`, `app.py`, `test_requirement_poll.py`
- **Depends on:** 8, 12, 13
- **Do:** After page facts and `trip_check_state` are written, re-decide each polled house in a trip with requirements (`lookups_ok=False`; the LLM only for houses whose text changed). Compare with `trip_requirement_result`; one message per (house, trip) listing each changed requirement old → new with values; then save. `_run_poll` sends them.
- **Acceptance:**
  - *FR15 — Given "Skiing" has "price per night ≤ 400 €" and house 1 was met at 380 €, when the nightly check reads 420 €, then the chat gets one message … (380 € → 420 €). When the next check reads 420 € again, nothing is sent. Given house 2 was met for "sauna" from its page, when the page no longer mentions a sauna, then the chat is told that "sauna" for house 2 changed from met to unknown.*
  - NFR No extra page loads: the scraper mock records no extra `scrape` call.

### 15. `[P]` Handlers: settings, add/replace/remove requirement, check, why

- **Plan:** `trip_handlers.py`: dispatch the new intents; add/replace/remove reply with `describe()` plus the FR12 block; `Unreadable` and `FlightTime` store nothing. **Spec:** FR1, FR2, FR3, FR4, FR5, FR9, FR12, FR13, FR16, FR18, FR22.
- **Files:** `trip_handlers.py`, `action_plan.py`, `test_requirement_flows.py`, `test_answer_planner.py` (or the existing action_plan test file), `specs/013-*/spec.md` (cross-reference line)
- **Depends on:** 9, 12, 13
- **Also (added 2026-12-29):** `action_plan.py` knows the four new kinds: step texts for `trip_settings`, `trip_require`, `trip_unrequire`, `trip_check` (no `KeyError` in `describe()`), `trip_require` / `trip_unrequire` count as writes in `WRITES`, and the trip-name branch covers them. Test: a plan holding each kind describes and runs.
- **Do:** Wire `TripSettings`, `TripRequire`, `TripUnrequire`, `TripCheck` (and "why" = listing + requirement) to store, `check_trip(lookups_ok=True)` and the texts.
- **Acceptance:**
  - *FR1 — Given trip "2027-Familie" with 10 guests, the open window 2027 without May–July, start address Stuttgart and requirements "sauna: yes" and "bedrooms ≥ 5", when someone writes "was sind die Einstellungen von 2027 Familie", then one message shows all of these. Given trip "Summer" with no guest count, the same request shows guests as not set.*
  - *FR2 — the bot confirms "bedrooms: at least 5".* *FR3 — the bot says it replaced the old one.* *FR4 — the bot confirms it; for "pool" the bot says skiing has no requirement "pool".*
  - *FR5 — "skiing: bedrooms nice" → no requirement is stored and the bot asks how it is meant.* *FR18 — "summer: max 24 h flight" → nothing is stored and the bot offers a straight-line distance instead.*
  - *FR12* one message with all three houses; *FR13* `check skiing` shows 2 houses × 3 results.
  - *FR9 — asked why, the bot names 6 bedrooms and that it is from the page.* *FR22 — asked why, the bot quotes "Panoramablick auf den See".*
  - *FR16 — English chat, "Skifahren braucht eine Sauna" stores "Sauna: yes" on "Skifahren", reply in English; `trip skifahren need sauna` does the same.*

### 16. `[P]` Trip list summary under each house

- **Plan:** `trip_render.section()` reads stored results (no lookups, `ask_ok=False`) and adds one summary line under each house of a trip with requirements. **Spec:** FR14.
- **Files:** `trip_render.py`, `test_trip_render.py`, `specs/013-*/spec.md` (cross-reference to FR13/FR14)
- **Depends on:** 12, 13
- **Acceptance:**
  - *FR14 — Given house 1 in "Skiing" meets 3 of 4 requirements and fails "sauna", when someone writes "list skiing", then house 1 shows "3 met, 1 not met: sauna". Given a chat whose trips have no requirements, the list is the same as before this feature.* Test: summary line present; `testdata/overview_golden_de.txt` / `_en.txt` unchanged for chats without requirements and guest counts; the full list (spec 013 FR14) shows it too.

### 17. Result lines when a house goes into a trip

- **Plan:** `trip_handlers.py`: after `add_to_trips` in `finish_add`, `_assign`, `trip_answer`, `_move`, append result lines only for trips with requirements (a guest count counts). **Spec:** FR11.
- **Files:** `trip_handlers.py`, `test_requirement_flows.py`, `specs/013-*/spec.md` (cross-reference to FR11)
- **Depends on:** 15
- **Acceptance:**
  - *FR11 — Given "Skiing" has "sauna: yes" and "bedrooms ≥ 5", when someone adds a listing for skiing whose page lists a sauna and 4 bedrooms, then the house is tracked in Skiing and the reply shows sauna met and bedrooms not met, and the bot asks nothing about it. Given "Summer" has no requirements, adding a house to Summer replies as before this feature.* Test: the Summer reply is byte-for-byte the old one; the tracked-listing paths (`_assign`, `trip_answer`, `_move`) also show the lines.

### 18. Re-check after a trip's guests, address, dates or window change

- **Plan:** `trip_handlers._update` calls `recheck_after_trip_change` (`lookups_ok=True`) after `update_trip`; a rename alone does not re-check. **Spec:** FR6, FR8, FR20.
- **Files:** `trip_handlers.py`, `test_requirement_flows.py`
- **Depends on:** 17
- **Also (added 2026-12-29, NFR Honest):** after the dates or window change, a price or `available` requirement is not decided from a `trip_check_state` read for the old dates: it is unknown ("not checked for the new dates yet") until the nightly check has read the new dates.
- **Acceptance:**
  - *FR20 — Given "Skiing" has 8 guests and houses 1 (sleeps 10) and 2 (sleeps 8), when the guest count is changed to 10, then the bot confirms the change and sends one message that house 2 does not meet "at least 10 guests". When it is changed back to 8, only the confirmation is sent. Given "Summer" has "drive time ≤ 5 h" and its start address changes to one from which house 4 has no road route, then the message names drive time unknown for house 4.*
  - *FR6 — When the guest count is changed to 8, then it is met* (stored result). A rename sends only the confirmation.

### 19. A group note answers an unknown requirement

- **Plan:** `listing_questions.py`: `_note_key(note, requirement_names)` maps the note to the requirement's fact key; after `_save_note` the house is re-decided for its trips and changed lines are added to the reply. **Spec:** FR10.
- **Files:** `listing_questions.py`, `test_requirement_flows.py`, `specs/012-*/spec.md` (cross-reference line)
- **Depends on:** 13, 18
- **Acceptance:**
  - *FR10 — Given "sauna" is unknown for house 2, when someone writes "Haus 2 hat eine Sauna", then house 2 gets a group note that it has a sauna and "sauna" is met for house 2 from then on.* Test: note stored under `amenity:sauna`=yes; the reply carries the changed line; a later check stays met.

### 21. `[P]` Trip names: LLM fallback when the usual match fails

- **Spec:** FR23 (added 2026-12-29 by the user: "for everything use LLM matching if standard matching doesn't work").
- **Files:** `trip_store.py` (`resolve_trip`), `trip_match.py` (new, the LLM pick), `test_trip_match.py` (new), callers that create trips if they use `resolve_trip` to check for an existing name, `specs/013-*/spec.md` (cross-reference line)
- **Depends on:** 10
- **Do:** `resolve_trip` first matches as today; on no match and with at least one trip in the chat, one `llm_extract.complete_json` call picks one of the chat's trip names or none; a pick not in the list, several, an LLM error or no LLM gives `Unknown` as today. Every lookup of an existing trip (short commands, free text, handlers, action_plan's trip step) goes through it; checks for "does this name exist yet" on create never do.
- **Acceptance:** FR23 — "2027 Familie" and "familie 2027" find "2027-Familie" (FakeLlm); "trip new Summer 2028" creates a trip although "Summer 2027" exists; with no LLM the old Unknown comes back; an exact match makes no LLM call.

### 22. `[P]` Remove a requirement by name or subject

- **Spec:** FR4 (subject match added 2026-12-29).
- **Files:** `requirement_store.py`, `test_requirement_store.py`
- **Depends on:** 6
- **Do:** `remove` first matches `name_key`; with no match, parse the name with `requirement_parse.parse_condition(name, None, lang)` and remove the one stored requirement on the same subject (`amenity:`/`rule:`/numeric subject); none or several → False, nothing changes.
- **Acceptance:** "no stairs" is removed by "stairs"; "pets allowed" by "Haustiere"; "pool" with no such requirement → False; two requirements on one subject and a subject-only name → False.

### 20. Release: changelog, push, deploy, broadcast

- **Plan:** Constitution compliance 1 and 2. **Spec:** all (users will notice this change).
- **Files:** `CHANGELOG.md`, `specs/README.md` (lists 014)
- **Depends on:** 1–19, 21, 22
- **Do:** Full suite green in `HouseRentalTracker/`. Add a `## <date> – <title>` entry at the top of `CHANGELOG.md` with ` ```rentals-de``` ` and ` ```rentals-en``` ` blocks only (what members type: `settings`, `need`, `check`; what they see), technical notes under "Under the hood". Check `specs/README.md` lists 014. Commit, push, `python deploy_stack.py`, `python deploy_stack.py verify`, `python broadcast_changelog.py` (dry run), then `--send`. Ask the user before push, deploy and send.
- **Acceptance:**
  - `python -m unittest discover -p 'test_*.py'` passes; verify passes; the dry run targets only rental-bot chats with the de/en texts; chores and expenses get no message.
