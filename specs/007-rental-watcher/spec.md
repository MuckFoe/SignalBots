# 007 — Holiday rental watcher

**Status:** draft · written 2026-11-24 from the code
(`HouseRentalTracker/app.py`, `commands.py`, `poller.py`, `scrapers.py`,
`storage.py`, `drive_time.py`, `docker-compose.yml`). How pages are read when
the scrapers miss something is spec 008.

## Summary

A group watches holiday rentals for fixed dates and a guest count. The bot
checks every rental once a night and tells the group when the price or
availability changes.

## Functional requirements

- **FR1** — Group setup, language, `admin` prefix and `admin language` work as
  in the chore bot (spec 005, FR3–FR5). The person who sets the language
  becomes admin.
- **FR2** — `add` starts a guided add: link, check-in, check-out, guests,
  then a confirmation that names the website and the adapter. `add <link>`
  and `add <link> <check-in> <check-out> [guests]` fill in steps. Dates are
  YYYY-MM-DD, check-out must be after check-in, and guests must be 1–30.
  The name comes from the listing (built 2026-12-30): its title (HomeToGo app
  data, else the page's schema.org name, og:title or `<title>`), cut to the
  first clause (at most 40 characters), without the site's own name, plus the
  place when the title ends in "- <place>". A name the chat already uses gets
  " 2", " 3", …. The reply shows the name, and `name <new name>` changes it at
  any later step of the add. Only when the page gives no usable title (a bot
  check, an error page, just the site's name) does the bot ask for a name,
  with the host as suggestion, as before.
- **FR3** — Every http(s) link is accepted. The HomeToGo family (HomeToGo,
  Casamundo, …) is read through its API when the link holds an offer id
  (`/rental/<id>`); a link without one (fewo-direkt's `p1332801a` pages) is
  read as a generic page, also when an older rental stored the API reader
  (fixed 2026-12-30; before, such links got "Unknown error"). Any other page as a
  generic page (schema.org JSON-LD, then the LLM reader of spec 008). A website
  added with `add website <domain>` is listed under `websites` for the group
  that added it only, and read as a generic page. A text that is not a link
  gets "That does not look like a valid link". (Built 2026-11-24. Before that,
  added websites used the HomeToGo adapter and were shared by all groups.)
- **FR4** — On add, the rental is read once and stored with what was found:
  availability, price per night, total, cleaning fee, currency, title,
  location, bedrooms, bathrooms, rating, and drive time. Casamundo's checkout
  answer gives the total as `priceDetails.travelPrice` and the cleaning fee as
  its `FINAL_CLEANING` items, added up (read since 2026-12-30; before that,
  Casamundo rentals showed no total). The capacity (how many people the
  house takes) is only what the page states: schema.org `occupancy`
  (`maxValue` or `value`), or the LLM reader of spec 008. The HomeToGo API
  gives none. The guest count of the search is never the capacity (fixed
  2026-12-30: until then every scraper stored the searched guests as the
  capacity, so "at least N guests" was met by any search for N. Those stored
  capacities were dropped once at the first start after the fix).
  Dates can be written `2027-08-07` or the German way `7.8.2027`, `07.08.2027`,
  `7.8.27` (2026-12-30). An add in plain words with a stay in the sentence
  ("für 8 Leute vom 7.8. bis 21.8.2027") uses those dates and guests and goes
  straight to the confirmation. The stay is read from the message text when
  the model leaves it out, and a house added for a trip with dates takes the
  trip's dates and guests. A step-by-step add lets a message through that is
  clearly no answer (no number, three words or more) and keeps waiting; a
  whole stay in one answer fills every step. Yes and no may be said in
  everyday words ("passt", "ok", "👍", "nö").
  **fewo-direkt (spec 015, 2026-12-30):** its page shows price and
  availability only in a browser. They are read by the page reader on the Mac
  mini, one stay at a time, between 07:00 and 23:00, at most once an hour (the
  caps and tiers of spec 015), each stay about once a day, the stays a chat
  asked for first, then new ones. The answer for a stay is shared by every
  chat that watches it. The add and a `check` by hand say when it comes ("You'll
  get them around 14:00"); the first read sends "First check of …", a later
  change the usual change message, an asked check its result even unchanged.
  The nightly check takes price and availability from the newest read, never
  from the plain page; no good read for 3 days counts as a failed read (FR7).
  While the site is paused (spec 015 FR12) a `check` gives the link. Without
  `PAGE_READER_URL` and `PAGE_READER_TOKEN` nothing is loaded and fewo-direkt
  has no price, as before.
- **FR5** — `overview` (also `list`, `status`) shows every rental of the group
  with stay, nights, guests, availability, prices, cleaning fee, location,
  drive time, rooms, rating, last checked and last changed. Location is only
  the place the website names, never the rental's title; unknown shows as
  "n/a" / "k.A." (2026-12-30). Prices are written the chat's way: `€5,085.97`
  in English, `5.085,97 €` in German.
- **FR6** — Scheduled check: at each time in `POLL_TIMES` (container clock,
  UTC; deployed `02:00`, code default `08:00,20:00`) every active rental of
  every group is read again, once per time slot.
- **FR7** — A change in availability, price per night, total, currency or
  cleaning fee is stored in the rental's history and announced to the rental's
  group: "Change for '<name>'" with availability, price per night and total.
  Nothing is sent if nothing changed. A website that cannot be read (no
  answer, an error page, a page that does not load) is no change: the last
  known values, the history and "last checked" stay as they were, and the next
  good read compares with them. After 3 failed reads in a row the group gets
  one notice ("could not be read 3 times in a row … remove <name>"), then
  nothing more until a read works again. A `check` by hand says per rental
  that its website could not be read right now. (Built 2026-12-30. Before,
  an outage was announced as "booked", and again when the site came back.)
- **FR8** — `check` / `prüfen` / `jetzt prüfen` (also `admin check`) reads
  this group's rentals now and answers with their changes, or "No changes
  found". Other groups' rentals are left for the nightly run. (Built
  2026-11-24. Before that it read every group's rentals, and their changes
  were stored without being announced.)
- **FR9** — `remove <name>`, `history <name>` (stored changes with date,
  availability, prices), `websites` (known and added), and `stats` (rentals the
  sender added, rentals in the group).
- **FR10** — Drive time from the group's origin (default Stuttgart), set with
  `drive from <city>`. The place is looked up with Nominatim and the drive with
  the public OSRM server. If a rental has no coordinates, its last known drive
  time is kept.
- **FR11** — Charts *(changed 2026-12-31)*: `stats` comes with both price
  charts (total and per night), `history <name>` with the rental's price chart
  once it has two entries. There are no separate chart commands; the old ones
  (`overview chart`, `overview chart night`, `history <name> chart`) give the
  same replies. The expense bot's `stats` likewise comes with all its charts
  (your payments, balances, who paid, biggest expenses).
- **FR12** — Data lives in `rentals.db` only. The rental bot never reads chore
  data.
- **FR13** — In a group, a message the bot does not understand, or one with no
  text (a photo, a sticker), gets no reply. In a direct chat it gets
  "I don't know that command" plus the help. (Built 2026-11-24.)
- **FR14** — Each check also refreshes the listing's *from the page* facts in
  its listing file (spec 012, FR2). Drive time and distance questions are
  answered from the trip's start address, else the chat's `drive from` start
  point (spec 012, FR18–FR20). Free text about a tracked listing (a question,
  a note, "what do you know about house 3?") is answered; other text is still
  silent in a group (FR13).
- **FR15** — A listing in trips with dates (spec 013) is checked once per
  trip, for the trip's dates and guest count (guests as in the listing when the
  trip has none); a listing in no trip, only in undated trips, or only in
  finished trips is checked for its own dates once, as before. Each target
  keeps its own last state, so a trip target alerts on its own changes. A
  chat without trips is checked exactly as before.
- **FR16** — An alert for a trip target starts with a line naming the trip, its
  dates and guest count. The first check after a trip's end date sends one
  notice that the trip is over, and no more checks for its dates. A trip is
  over the day after its end date (server time).
- **FR17** — When a deleted chat is restored (spec 016 FR21), nothing that
  changed while it was deleted is announced. The first good read of each stay
  after the restore saves new values and history without a message, also when a
  requirement result (spec 014) changes with it; a change found by a later read
  is announced. A read that gave no new price or availability leaves this open
  for the next one. A trip that ended meanwhile gets no "is over" message, and
  stay changes not told yet (spec 011) count as told. A `check` by hand still
  shows the change, and a fewo-direkt house never read before still gets its
  "First check of …".

## Acceptance criteria

- **FR1** — `deutsch` in a new rental group completes setup, and the sender is
  admin.
- **FR2** — `add <link> 2027-07-08 2027-07-01 4` returns "check-out must be
  after check-in". `add https://www.casamundo.de/rental/950127ede8c77b30`
  answers "Name from the listing: Familienorientiertes Chalet mit Garten" and
  asks for the check-in; `name Sauna-Chalet` then keeps the step and the
  listing is saved as Sauna-Chalet.
- **FR3** — `add not-a-link` returns "That does not look like a valid link".
  After `add website example.com` in group A, `websites` lists example.com in
  A but not in B, and a link to it is read as a generic page in both.
- **FR4** — A HomeToGo link added for 7 nights shows a total price in
  `overview`.
- **FR5** — `overview` in a group with two rentals lists both with all fields,
  and missing values are shown as unknown.
- **FR6** — With `POLL_TIMES=02:00`, rentals are read once between 02:00 and
  02:01 UTC, and not again in the same minute after a restart.
- **FR7** — A total price going from 1200 to 1100 sends one change message to
  that group and adds one history row. A site that is down for one check
  sends nothing and the overview still shows the last values; down for 3
  checks sends one notice; back up with the same values sends nothing.
- **FR8** — `check` with no changes returns "No changes found". A `check` in
  group A reads none of group B's rentals.
- **FR9** — `remove Haus am See` removes it from `overview`.
- **FR10** — `drive from München` changes the drive time at the next check.
- **FR11** — `stats` in a group with prices returns text plus two images; the
  help names no chart commands.
- **FR12** — Deleting `chores.db` has no effect on the rental bot.
- **FR13** — "bis später" in a rental group gets no reply. "?" gets the help.
- **FR14** — After a check that read 4 bedrooms where the file said 3, the file
  holds 4 *from the page*; `drive from` still sets the fallback start point.
- **FR15** — House 3 is in "Skiing" (14.-21.2., 6 guests) and "Summer"
  (1.-15.8.): one check per trip, each with its own dates and guests. House 4
  is in no trip: one check for its own dates.
- **FR16** — An availability alert for house 3 in "Skiing" begins "Trip
  'Skiing': 14-21 February 2027 · 6 guests". The day after 21.2. the chat gets
  one "Trip 'Skiing' is over" message and house 3 is checked for its own dates.
- **FR17** — A house at 700 € when its chat was deleted costs 800 € after the
  restore: the first check saves 800 € and sends nothing. At the next check it
  costs 900 €: one change message.

## Open questions

None. Decided 2026-11-24: a manual check covers the asking group only (FR8),
the bot is silent on unknown text in groups (FR13), and added websites are
generic, read with the LLM, and kept per group (FR3).

## Sources

Tests: `test_scope_migration.py`, `test_restore_alerts.py` (FR17). The scrapers and the poller have no tests.
