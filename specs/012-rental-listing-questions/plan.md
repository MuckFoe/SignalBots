# 012 – Questions about tracked listings: plan

Input: [spec.md](spec.md). This plan was written from the spec, `CLAUDE.md` and
`specs/README.md` only. No code was read, so places where this feature hooks
into the rental bot are named by their role ("the track command", "the nightly
check"). `/sdd-tasks` maps each one to the real function.

## Architecture

All new parts live in the rental bot's folder (the `rentals` bot). Nothing changes
in the router (spec 001) apart from the data-move list (see Data model).

```
chat message ──► rental bot handler
                  ├─ existing commands (track, untrack, …)  ── unchanged
                  └─ otherwise ─► intent classifier (local LLM)
                                   ├─ chatter ──────────────► silent (FR16)
                                   ├─ add / change / remove note ─► notes (FR3, FR5)
                                   ├─ show file ────────────► file renderer (FR6)
                                   └─ question ─► listing resolver (FR8)
                                                   └─► answer planner (LLM, structured)
                                                        ├─ from file ─► conflict rule (FR4) ─┐
                                                        ├─ compute ──► calculator (FR11) ────┤
                                                        ├─ lookup ───► lookup cache (FR13) ──┤
                                                        │               └─► lookup services (FR10, FR15, FR18–FR20)
                                                        └─ unknown ──────────────────────────┤ (FR12)
                                                                                              ▼
                                                                    answer renderer (marks, dates, language: FR9, FR17)

watcher check ─► page fact extractor ─► listing store: replace page facts (FR1, FR2)
                                          └─► invalidate dependent derived facts (FR14)
untrack ─► listing store: delete file (FR7)
```

### New modules

1. **Listing store** (`listing_facts`): all reads and writes of the listing
   file go through one module on top of the bot's existing database. No other
   module touches the table. It owns the invalidation rule (FR14): every write
   that changes or removes a page fact or note checks the derived facts whose
   basis names that fact key and deletes them in the same transaction.
2. **Page fact extractor**: turns a page the watcher has already fetched into
   a list of `(key, value)` page facts (FR1, FR2). It reuses the watcher's
   fetch and the spec 008 LLM page reading. It does not fetch anything itself.
   Two steps:
   - structured data the page carries (JSON-LD / embedded listing JSON) is
     parsed directly;
   - the local LLM fills the rest, under the same rule as spec 008: a value
     is kept only if its text appears on the page, so no fact is invented
     (Honesty NFR).
   Keys are normalised to a fixed vocabulary (see Data model) so that a refresh
   and a group note on the same thing meet on the same key (FR2, FR4).
3. **Intent classifier**: one local-LLM call per non-command message. It returns
   one of `chatter | question | add_note | change_note | remove_note | show_file`
   plus the listing reference text, if there is one. The output is validated
   against that schema. Invalid or unsure output counts as `chatter`, so the bot
   stays silent (FR16). Explicit forms ("Notiz Haus 3: …", "note for house 3: …")
   are matched before the LLM is called (FR3).
4. **Listing resolver** (FR8): deterministic first, in this order: listing
   number ("Haus 3", "house 3"), then name, then place, each matched against the
   chat's tracked listings. If the chat tracks only one listing, that one is
   used. Zero or more than one match: reply with a question naming the
   candidates, and do nothing else.
5. **Answer planner**: one local-LLM call that gets the question and the
   listing file (each fact with an id, key, value and mark) and must return
   exactly one structured plan:
   - `from_file{fact_ids, answer_text}`
   - `compute{operation, input_fact_ids}`
   - `lookup{kind, params}`, where `kind` is `drive_time | distance |
     nearest_poi | place_info`, and `params` holds the POI category or an
     explicit start point (FR20)
   - `unknown`
   The code validates the plan: every cited id must exist, compute inputs must
   be numeric facts of the right keys, and the lookup kind must be one of the
   list. A plan that fails becomes `unknown` (FR12). The LLM never writes a
   number, a mark or a date into the reply; the code does.
6. **Calculator** (FR11): a fixed set of pure functions (price per night, per
   person, per person per night, beds per guest, …) chosen by
   `operation`. Its result is stored as *computed*, with its inputs as the basis.
7. **Lookup services** (FR10, FR15, Free, Little leaves the house, Polite):
   thin HTTP clients on free, keyless public services:
   - geocoding (listing address or place, start points): OSM Nominatim;
   - drive time and distance: public OSRM routing (`driving` profile);
   - nearest POI (ski lift, lake, shop, town): OSM Overpass, with a fixed
     map from category to OSM tags, searched by radius around the listing's
     coordinates;
   - general facts about the place: the Wikipedia REST summary for the place
     name, in the chat's language.

   Each client sends only coordinates, address or place name, and the category
   or page title. It uses a generic User-Agent, a per-service throttle (Nominatim
   at most 1 request per second, the others serialised with a minimum gap) and a
   short timeout. On a timeout, a connection error, HTTP 429 or 5xx it raises
   one `LookupUnavailable` error. The answer path turns that into the FR15 reply
   and writes nothing.
8. **Lookup cache** (FR13): before any service call, the store is asked for a
   derived fact with the same `derived_key`. A hit is answered with its stored
   date and makes no network call. The listing's coordinates are a derived fact
   of their own (basis: the address/location key), so geocoding is cached and
   dropped by FR14 the same way.
9. **Start-point resolver** (FR18–FR20): if the question names a start point,
   it uses that for this answer only (FR20). Otherwise it asks spec 013 for the
   trips this listing is in and their start addresses. One or more give one
   drive time each, named by trip (FR19). With none, it uses the watcher's
   existing start point (spec 007). With none of those, it asks the chat for a
   start point. Drive-time facts are keyed by start point, so a Stuttgart answer
   never replaces or alters a trip's Munich entry (FR20).
10. **Renderers**: the answer renderer and the file renderer (FR6) are
    deterministic de/en templates in the chat's language (FR17):
    - The answer renderer prints the answer and then one source line per fact it
      used: mark, date, plus who for a note, the source for *looked up*, and
      the inputs for *computed* (FR9–FR11, Honesty NFR).
    - The FR4 rule lives here: if a cited key has both a note and a page fact,
      the note's value is the answer and the page's value is named as
      contradicting it.
    - A fact without a mark cannot reach a template, because the mark is a
      required column.

### Hooks into existing rental-bot code

- **Track command / listing added:** after the first successful page read, call
  the extractor and write page facts (FR1).
- **Watcher check:** after each successful page read, replace page facts
  (FR2). A check whose page read failed, or whose extraction returned no facts
  at all, leaves the file untouched. A failed read is not "reading the page",
  and this keeps a blocked page from wiping the file (see open question 2).
- **Untrack command:** delete the listing's facts in the same transaction as
  the listing (FR7).
- **Message handler:** the existing command parser runs first; only messages
  it does not claim reach the intent classifier (FR16).

## Data model

One new table in the rental bot's existing database, so it survives redeploys
and restarts like the rest of that database (Durable NFR):

`listing_fact`

| column | meaning |
|---|---|
| `id` | primary key |
| `chat_key` | same chat/group key that tracked listings use |
| `listing_id` | the tracked listing's id (same id the listings table uses) |
| `mark` | `page`, `note`, `looked_up` or `computed`; NOT NULL, CHECK on the four values |
| `fact_key` | normalised key, e.g. `bedrooms`, `beds`, `bathrooms`, `max_guests`, `address`, `location`, `checkin_time`, `checkout_time`, `price_total`, `price_nights`, `amenity:<name>`, `rule:<name>`; for derived facts, the `derived_key` |
| `value` | text value as stated or computed |
| `note_text` | for notes: the text as the member wrote it |
| `author_member_id` | for notes: member id (spec 002 identity); the display name is resolved at render time |
| `source` | for *looked up*: service name and what was asked (e.g. "OpenStreetMap / OSRM") |
| `basis` | for *looked up* and *computed*: JSON list of the `fact_key`s (and their values at the time) it was worked out from |
| `recorded_at` | date the fact was read, written, looked up or computed |

`derived_key` is canonical, so FR13 can find a cached result:
`drive_time|from=<normalised start>`, `distance|from=<…>`,
`nearest_poi|<category>`, `place_info`, `coords`, `calc|<operation>`.

Rules the store enforces:
- page facts for a listing are replaced as a set on each refresh (FR2): one
  transaction of delete-all-`page` and insert;
- at most one note per `fact_key` and listing; a new note on the same key
  replaces the old one, which is the "correct" case of FR3/FR5;
- whenever a `page` or `note` fact's value changes, appears or disappears, any
  derived fact whose `basis` contains that key is deleted (FR14);
- deleting a listing deletes all its rows (FR7).

**Moves (spec 002):** `listing_fact` has to be added to the set of tables that a
group move copies and re-keys, alongside tracked listings (Durable NFR).

## Contracts

Python 3.10 signatures (names are proposals; `/sdd-tasks` may adapt them to
existing naming):

```
# listing store
replace_page_facts(chat_key, listing_id, facts: list[PageFact], read_on: date) -> None
upsert_note(chat_key, listing_id, fact_key: str, value: str, note_text: str,
            author_member_id: str, on: date) -> Fact
remove_note(chat_key, listing_id, fact_key: str) -> bool
get_file(chat_key, listing_id) -> list[Fact]
get_derived(chat_key, listing_id, derived_key: str) -> Fact | None
put_derived(chat_key, listing_id, derived_key: str, value: str, mark: Literal["looked_up","computed"],
            source: str | None, basis: list[tuple[str, str]], on: date) -> Fact
delete_file(chat_key, listing_id) -> None

# extractor
extract_page_facts(page_html: str, page_text: str) -> list[PageFact]   # [] means "no read"

# intent / resolver / planner
classify(message: str, chat_lang: str) -> Intent          # kind, listing_ref, note payload
resolve_listing(chat_key, listing_ref: str | None) -> Listing | Ambiguous(candidates)
plan_answer(question: str, file: list[Fact]) -> Plan      # validated; invalid -> Unknown

# calculator
compute(operation: str, inputs: dict[str, float]) -> float

# lookups (all raise LookupUnavailable)
geocode(query: str) -> tuple[float, float]
drive(origin: tuple[float,float], dest: tuple[float,float]) -> tuple[seconds, metres]
nearest_poi(at: tuple[float,float], category: str) -> PoiResult(name, metres)
place_summary(place_name: str, lang: str) -> str

# start points (spec 013 boundary)
trip_start_addresses(chat_key, listing_id) -> list[tuple[trip_name, address]]
```

`trip_start_addresses` is the only call into spec 013. Until 013 is built it
returns `[]`, and FR18 falls back to the watcher's start point.

Every answer is one outgoing message; there are no progress messages (Speed
NFR).

## Test strategy

Tests are `unittest`, in the rental bot's folder, run with
`python -m unittest discover -p 'test_*.py'`. They run offline: the local LLM,
HTTP services and the clock are faked. Store tests use a temporary SQLite
database.

| AC | Level | Test |
|---|---|---|
| FR1 | unit + integration | extractor on a fixture page with "3 Schlafzimmer, 6 Gäste, Sauna" yields three facts; track hook writes them as `page` with today's date |
| FR2 | unit (store) | replace with bedrooms 4 and no sauna leaves bedrooms 4 and no sauna page fact; failed read / empty extraction leaves the file unchanged |
| FR3 | integration | "Notiz Haus 3: Kamin ist kaputt" from Anna stores a note with Anna's member id and today's date, and a confirmation is sent |
| FR4 | unit (renderer) | page bedrooms 2 plus note 3 renders 3 (group note) and names the page's 2 |
| FR5 | integration | "remove the fireplace note for house 3" deletes the note and confirms |
| FR6 | unit (renderer) | a file with all four marks lists every fact with mark and date |
| FR7 | integration | untrack removes all `listing_fact` rows for the listing |
| FR8 | unit (resolver) | two listings plus "how many beds?" gives Ambiguous; the reply asks and holds no answer; number, name, place and single-listing cases resolve |
| FR9 | integration | "für wie viele Personen ist Haus 3?" answers 6, marked *from the page* |
| FR10 | integration (fake Overpass) | ski-lift question answers *looked up* with its source and stores a derived fact dated today |
| FR11 | unit (calculator) + integration | 1,200 € / 4 nights / 6 guests gives 50 €, stored as *computed* with the basis price and guest keys |
| FR12 | integration | dogs question with nothing in the file and planner `unknown` says it does not know and suggests a note; no yes/no |
| FR13 | integration (fake clock) | drive time stored on 2027-01-03 and asked on 2027-01-10: zero HTTP calls, the reply shows 2027-01-03 |
| FR14 | unit (store) | a refresh that changes `address` deletes `coords` and `drive_time|…`; the next ask makes a new lookup |
| FR15 | integration (fake raising `LookupUnavailable`) | the reply says it cannot look up now; the row count is unchanged |
| FR16 | integration | "who's bringing snacks?" with the classifier returning chatter sends nothing; invalid LLM output also sends nothing |
| FR17 | integration | German chat and English question give a German reply (template language follows the chat setting) |
| FR18 | unit (start-point resolver) | trip start Munich is used; with no trip and no watcher start point, it asks for a start point |
| FR19 | unit + integration | two trips give two drive times, named by trip |
| FR20 | integration | "from Stuttgart" measures from Stuttgart, and `trip_start_addresses` is unchanged |

Extra tests for the NFRs:
- **Little leaves the house:** each lookup client's request is captured and
  must hold no member name, phone number or message text.
- **Polite:** the throttle delays consecutive Nominatim calls by at least 1 s
  (fake clock).
- **Durable:** the group-move test (spec 002) copies `listing_fact` rows.

The live checks after deploy are manual: one question per lookup kind in a
test chat.

## Constitution compliance

**No `memory/constitution.md` exists in this repository. Human: please decide
whether to create one (`/sdd-constitution`).** Until then this section walks
the rules in `CLAUDE.md`.

- **Every deployed change is announced:** the release adds a `CHANGELOG.md`
  entry with a `rentals-de` and a `rentals-en` block. They are written for chat
  members: ask questions about a house, "Notiz Haus 3: …" / "note for house 3:
  …", "what do you know about house 3?", and how answers are marked. The
  technical notes go under "Under the hood". Only the rentals bot changes, so
  there are no `chores` or `expenses` blocks. Then come commit and push,
  `deploy_stack.py` and `verify`, a broadcast dry run, then `--send`.
- **Specs updated in the same commit:** spec 012 itself, plus:
  - spec 007, because the watcher check now refreshes listing facts and
    drive time gets a new path;
  - spec 002, because moves now carry `listing_fact`.

  Those two specs were not read for this plan, so whether their wording needs
  to change is for the implementer to check.
- **Tests per bot folder, `unittest`, Python 3.10+:** everything in the test
  strategy lives in the rental bot's folder and uses only `unittest` and the
  standard library. The signatures use 3.10 syntax (`X | None`).
- **Scripts / paramiko / `.env`:** not touched by this feature.
- **No new paid dependency:** the lookup clients use the standard library or
  the HTTP client the bot already has. No new API keys (Free NFR).

## Open questions for the human

1. **Language of stored notes.** AC FR3 shows "Kamin ist kaputt" stored as
   "fireplace broken". The plan stores the member's original text and a
   normalised key, and shows the original text. Should notes also be
   translated into the chat's language when they are shown?
2. **Empty extraction on a successful fetch.** The plan treats "page fetched
   but zero facts extracted" as a failed read, so it keeps the old page facts.
   The alternative is to remove them all, which is FR2 read literally. Which
   one?
3. **Reply after "which listing?" (FR8).** The plan asks and then forgets the
   question, so the member asks again with the listing named. Should the bot
   remember the pending question for the next message instead? The spec does
   not require that, so it is left out.
4. **Watcher's existing start point (FR18).** The plan assumes spec 007's
   watcher has one start point per chat that this feature can read. If it is
   per listing or global, the resolver's fallback changes accordingly.
5. **Public OSRM / Overpass / Nominatim terms.** All three are free and keyless,
   but their public instances limit heavy or commercial use. Is a few lookups
   per day from a home server acceptable to you as the operator, or do you want
   a self-hosted router later? (Out of scope now.)

## Coordination with spec 013 (rental trips)

- **Shared listing identity:** `listing_fact` keys on the same
  `(chat_key, listing_id)` as tracked listings. If 013 changes how listings are
  stored or identified (for example, one listing in several trips), both plans
  must agree on one listing id. A listing in two trips has **one** listing file.
- **Start-address interface:** 012 needs only
  `trip_start_addresses(chat_key, listing_id) -> [(trip_name, address)]`. 013
  should provide it, or agree on where it lives.
- **Untrack versus leaving a trip:** FR7 deletes the file when the listing
  stops being tracked. If 013 lets a listing leave one trip and stay in another,
  the file should be deleted only when the listing leaves the last one. Both
  plans need to agree on what "stops being tracked" means.
- **Move list (spec 002):** both features may add tables to the group-move
  set. The changes should be made together to avoid a conflict.
