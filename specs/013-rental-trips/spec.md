# 013 – Trips

## Problem / Why

One group often plans several holidays at once, like a summer trip and a skiing trip,
and collects candidate houses for each in the same chat. Today every watched
listing sits in one flat list, so nobody can tell which house is meant for
which trip, and each listing needs its dates entered separately. A group should
be able to create **trips** and put listings into them. Each trip has its own
list, dates, guest count and start address, and alerts say which trip a house is for.

## Users

- **Chat members** of a group or direct chat that uses the rental bot. They
  create trips, put houses into them and read the lists, in plain German or
  English.
- **Groups that never create a trip.** For them nothing changes.

## Functional requirements

**Trips**

- **FR1** WHEN a chat member asks to create a trip with a name THE SYSTEM SHALL
  create it in that chat. Dates, a guest count and a start address can be
  given at the same time or later, and all three are optional.
- **FR2** WHEN a chat member asks to create a trip with a name the chat already
  uses THE SYSTEM SHALL refuse and say the name is taken.
- **FR3** WHEN a chat member asks to rename a trip or change its dates, guest count
  or start address THE SYSTEM SHALL do so and confirm it.
- **FR4** WHEN a chat member asks to delete a trip THE SYSTEM SHALL ask for
  confirmation first. Once it is confirmed, it SHALL delete the trip and keep tracking all of its
  listings. A listing that was in no other trip becomes *no trip*.
- **FR5** WHEN a chat member asks for the trips THE SYSTEM SHALL list each trip
  with its dates, guest count, start address and number of listings.
- **FR6** WHEN a trip's end date has passed THE SYSTEM SHALL say once in the chat
  that the trip is over and stop the price and availability checks for that
  trip. The trip stays until someone deletes it.

**Listings in trips**

- **FR7** WHEN a chat member asks to put a listing into one or more trips THE
  SYSTEM SHALL add it to each and confirm it. A listing can be in several trips.
- **FR8** WHEN a chat member asks to take a listing out of a trip THE SYSTEM
  SHALL remove it from that trip only and keep tracking it.
- **FR9** WHEN a listing is added in a chat that has at least one trip and the
  message names no trip THE SYSTEM SHALL start tracking it and ask which trip or
  trips it is for. "None" or no answer leaves it as *no trip*.
- **FR10** WHEN a listing is added together with a trip name ("track this for
  the skiing trip") THE SYSTEM SHALL put it into that trip without asking.
  Any wording counts, as long as the message holds the link: the local LLM
  only says it is an add and for which trips; the link itself is always taken
  from the message text, and a message that names a link as the house of a
  "put into trip" request is treated as this add. Without a link nothing is
  added.
  (When a house goes into a trip that has requirements, by FR7, FR9, FR10 or
  FR22, the reply also lists them as met, not met and unknown: spec 014 FR11.)
- **FR11** WHEN this feature is first deployed THE SYSTEM SHALL keep every
  listing that is already tracked as *no trip* and ask no questions about them.
- **FR12** WHEN a chat has no trips THE SYSTEM SHALL behave exactly as before
  this feature: same list, same questions, same alerts.

**Lists**

- **FR13** WHEN a chat member asks for the list of one trip ("list skiing") THE
  SYSTEM SHALL show only that trip's listings, with the trip's dates.
- **FR14** WHEN a chat member asks for the full list in a chat that has trips
  THE SYSTEM SHALL group it by trip, followed by a *no trip* section. A listing
  in several trips appears under each of them.
  (Both lists also show a requirements summary under each house of a trip
  with requirements: spec 014 FR14.)

**Checks and alerts**

- **FR15** WHEN the watcher checks a listing that is in a trip with dates THE
  SYSTEM SHALL check price and availability for the trip's dates, not the
  listing's own dates.
- **FR16** WHEN a listing is in several trips with dates THE SYSTEM SHALL check
  it once for each trip's dates.
- **FR16a** WHEN a listing is checked for a trip's dates for the first time
  THE SYSTEM SHALL compare with the listing's own last values if they were
  for the same stay (dates and guests), and otherwise tell the group the
  prices it found ("First check of '<name>' for these dates"). Later checks
  of those dates only tell changes. A failed read of the website stores
  nothing for those dates (spec 007 FR7). (2026-12-30; before, a first check
  was stored silently, so a change found by it was never told.)
- **FR17** WHEN a listing is in no trip, or only in trips without dates, THE
  SYSTEM SHALL check it for its own dates as today.
- **FR21** WHEN the watcher checks a listing for a trip that has a guest count
  THE SYSTEM SHALL check it for the trip's guest count, not the listing's own.
  WHEN the trip has no guest count, the listing's own count is used.
- **FR18** WHEN a price or availability alert is sent for a listing in a trip
  THE SYSTEM SHALL name the trip and the dates and guest count it was checked for.

**Start address**

- **FR19** WHEN a trip has a start address THE SYSTEM SHALL use it for the
  drive time of that trip's listings: the drive time the watcher shows and the
  answers of spec 012 (FR18–FR19 there). Otherwise the start point used today
  stays.

**Moving a house**

- **FR22** WHEN a member asks to move a tracked house from one trip to another
  THE SYSTEM SHALL take it out of the first and put it into the second in one
  step, leave its other trips alone, and keep it tracked. WHEN no trip to
  leave is named, THE SYSTEM SHALL use the one trip the house is in; WHEN the
  house is in several, or is not in the named trip, or a name is unknown, it
  SHALL ask or say so and change nothing.

**Language**

- **FR23** WHEN a chat member gives a trip a vague period ("sometime in 2027, but
  not May, June or July") THE SYSTEM SHALL store it as the trip's open window
  (a range and the months left out), show it wherever the trip's dates are shown,
  and not use it for checks (only exact dates are checked, FR15). Exact dates
  set later replace the window. Free text only; there is no short command.
- **FR20** THE SYSTEM SHALL understand trip requests as German or English free
  text, and also as short commands, and SHALL reply in the chat's language.

## Non-functional requirements

- **Per chat.** Trips belong to one chat. Other chats never see them.
- **Durable.** Trips and listing assignments survive redeploys and restarts,
  and they move with the group (spec 002).
- **No extra load per listing.** A listing in no trip, or in one trip, causes
  no more checks than today. Only a listing in several trips with dates gets
  one check per trip (FR16).
- **Clear on doubt.** If a free-text request could mean more than one trip or
  listing, the bot asks before changing anything.

## Out of scope

- Voting, rankings or choosing the winning house of a trip.
- Shared trips across chats.
- Budgets, costs or splitting money for a trip.
- Bookings.
- Archiving trips automatically. A finished trip stays until it is deleted
  (FR6).
- Questions about listings (spec 012).

## Acceptance criteria

**FR1** Given a chat with no trips, when someone writes "neuer Trip Skifahren
14.–21.2.", then trip "Skifahren" exists with those dates and no start address,
and the bot confirms it.

**FR2** Given trip "Skiing" exists, when someone asks to create a trip
"Skiing", then no second trip is created and the bot says the name is taken.

**FR3** Given trip "Skiing" without a start address, when someone writes "start
address for skiing: Munich", then the trip has start address Munich and the bot
confirms it.

**FR4** Given trip "Summer" holds house 2 (only in Summer) and house 3 (also in
Skiing), when someone deletes "Summer" and confirms, then both houses are still
tracked, house 2 is *no trip* and house 3 is in Skiing. Without the
confirmation, nothing is deleted.

**FR5** Given trips "Skiing" (3 listings, Munich) and "Summer" (1 listing, no
dates), when someone asks "which trips do we have?", then both are listed with
their dates, start address and number of listings.

**FR6** Given trip "Skiing" ends on 2027-02-21, when the first check after that
date runs, then the chat gets one message that the trip is over, no further
checks run for Skiing's dates, and the trip is still listed.

**FR7** Given house 3 and trips "Skiing" and "Summer", when someone writes "put
house 3 in skiing and summer", then house 3 is in both trips.

**FR8** Given house 3 is in "Skiing" and "Summer", when someone takes it out of
"Summer", then it is in "Skiing" only and still tracked.

**FR9** Given a chat with trip "Skiing", when someone sends a new listing link
with no trip named, then the listing is tracked and the bot asks which trip it
is for. Given no answer, the listing is *no trip*.

**FR10** Given trip "Skiing", when someone writes "track this for skiing
<link>", then the listing is tracked in "Skiing" and the bot asks nothing. Given trip "2027-Familie", when someone writes
"tracke folgendes haus fuer familie 2027. <link>", then the bot starts adding
that link (asking for a name and dates as usual) and puts it into
"2027-Familie" at the end.

**FR11** Given a chat tracking four listings before the deploy, when the
feature is deployed, then all four are *no trip* and the chat gets no question.

**FR12** Given a chat with no trips, when someone adds a listing or asks for the
list, then the replies are the same as before this feature.

**FR13** Given "Skiing" holds houses 1 and 3 and "Summer" holds house 2, when
someone writes "list skiing", then the reply shows houses 1 and 3 and Skiing's
dates, and does not show house 2.

**FR14** Given house 3 is in both trips and house 4 is in none, when someone
asks for the full list, then house 3 appears under Skiing and under Summer, and
house 4 appears under *no trip*.

**FR15** Given house 1 has its own dates 1–8 March and is in "Skiing" (14–21
February), when the check runs, then price and availability are checked for
14–21 February.

**FR16** Given house 3 is in "Skiing" (14–21 Feb) and "Summer" (1–15 Aug), when
the check runs, then it is checked once for each date range.

**FR17** Given house 4 is in no trip with its own dates 1–8 March, when the check
runs, then it is checked for 1–8 March.

**FR18** Given house 3 in "Skiing" (6 guests) becomes available, when the
alert is sent, then it names "Skiing", 14–21 February and 6 guests.

**FR19** Given "Skiing" has start address Munich, when the watcher shows the
drive time for house 1 in Skiing, then it is measured from Munich. Given a
listing in no trip, the start point used today stays.

**FR20** Given a chat set to English, when someone writes "pack Haus 3 in den
Sommertrip", then house 3 is in "Summer" and the reply is in English.

**FR21** Given house 1 has its own guest count 4 and is in "Skiing" with guest
count 6, when the check runs, then it is checked for 6 guests. Given "Summer"
has no guest count, house 2 in Summer is checked for its own count.

**FR22** Given house 1 is in "Skiing" and "Autumn", when someone writes
"trip move 1 Skiing to Summer", then house 1 is in "Summer" and "Autumn", no
longer in "Skiing", and still tracked. Given the same house, "trip move 1
Summer" changes nothing and names "Skiing" and "Autumn". Given house 2 is only
in "Skiing", "trip move 2 Summer" moves it. "Move house 1 from skiing to summer"
as free text does the same.

## As built (2026-12-28)

Decisions from the plan's open questions, and where the build differs:

- A trip is over the day after its `end_date` (server time). A listing whose
  only dated trips are over falls back to its own dates. The FR9 question
  lapses silently at the next listing added or after 24 h. One alert per
  check target. Trip names ignore case. A single date is refused and asked
  again.
- A trip name that matches no trip this way is offered to the LLM, which may
  name one of the chat's trips (spec 014 FR23); creating a trip never is.
- Short commands: `trip new <name> [14.-21.2.] [4 guests] [from <address>]`,
  `trips`, `list <trip>`, `trip add <n> <trip>[, <trip>]`, `trip remove <n>
  <trip>`, `trip move <n> <from> to <to>` (or `-> `; `trip move <n> <to>` when
  the house is in one trip; German `trip verschieben <n> <von> nach <nach>`),
  `trip <name> rename|dates|guests|start <value>`, `start address for
  <trip>: <place>`, `trip delete <name>` (German forms too). `for <trip> <link>`
  names the trip when adding. `list <name>` in a chat with trips and no such
  trip answers "unknown trip".
- A trip's settings, requirements, check and "why" (`settings`, `need`,
  `drop`, `check`) go through the same trip handlers; see spec 014 FR1-FR5,
  FR9, FR12, FR13.
- Store functions in `trip_store.py` take an open `sqlite3` connection first,
  then the chat id.
- SQLite foreign-key cascade is not active, so deleting a trip or a listing
  deletes its `trip_listings` and `trip_check_state` rows explicitly.
- `start_geo` is stored as `"lat,lon"` text, filled when first needed.
- The add-flow memory of a trip named in the add message is the table
  `pending_add_trips` (a transient table, dropped on a group move).
- Free text is classified by the shared classifier of spec 012
  (`free_text.py`); unsure picks are asked again and change nothing (FR20,
  *Clear on doubt*).
- Not yet done: the live check of the free-text phrasings (FR1, FR3, FR7, FR10,
  FR20) with the Mac mini model, by hand before release.

- FR23 open window: columns `window_start`, `window_end`, `window_skip`
  (comma list of month numbers) on `trips`, added by `ensure_schema`. The
  classifier gives `start`/`end` plus `skip_months`; `trip_free_text` turns that
  into `window=(start, end, months)`. The watcher still reads only
  `start_date`/`end_date`; searching inside a window belongs to spec 011.

## Open questions

None. (A trip's guest count wins over the listing's, like its dates: FR21,
resolved 2026-12-28.)
