# 014 – Trip settings and requirements

## Problem / Why

A group collecting houses for a trip knows what it needs before it looks: how
many people come, when, and a handful of things that rule a house in or out
(a sauna, at least five bedrooms, no more than six hours' drive, dogs
allowed). Today a trip holds only its name, dates, guest count and start
address (spec 013), so every member has to read each new listing and check
those points by hand, and the group's must-haves live only in people's heads.
A trip should carry its **settings** in one place, including free
**requirements** written as a name and a condition, and the bot should check
every house in the trip against them: when the house is added, when a
requirement changes, on request, in the trip list, and when the nightly check
sees a listing change.

## Users

- **Chat members** of a group or direct chat that uses the rental bot and has
  trips (spec 013). They set requirements, add houses and read the results, in
  plain German or English.
- **Chats without trips, and trips without requirements.** For them nothing
  changes.

## Functional requirements

**Settings**

- **FR1** WHEN a chat member asks for a trip's settings ("settings skiing")
  THE SYSTEM SHALL show in one message the trip's people (guest count), time
  (exact dates, or the open window of spec 013 FR23), start address and every
  requirement with its condition. A setting that is not set is shown as not
  set.

**Requirements**

- **FR2** WHEN a chat member asks to add a requirement to a trip THE SYSTEM
  SHALL store it as a name and a condition and confirm it, repeating how it
  understood the condition. A condition is one of:
  - **yes / no** ("sauna: yes", "pets allowed", "no stairs"),
  - **a number with a comparison** ("bedrooms ≥ 5", "drive time ≤ 5 h",
    "straight-line distance ≤ 3000 km", "price per night ≤ 400 €"), with its
    unit where one applies,
  - **free text** that must appear in the listing ("lake view").
- **FR3** WHEN a chat member asks to add a requirement whose name the trip
  already has THE SYSTEM SHALL replace the old condition with the new one and
  say so.
- **FR4** WHEN a chat member asks to change or remove a requirement THE SYSTEM
  SHALL do so and confirm it. Removing an unknown requirement says so and
  changes nothing. A removal matches the requirement's name as written, or
  else the one requirement on the same subject ("drop stairs" removes "no
  stairs", "ohne Haustiere" removes "pets allowed").
- **FR5** WHEN a chat member writes a requirement whose condition the system
  cannot read as one of the kinds of FR2 THE SYSTEM SHALL ask how it is meant
  and store nothing. A number with no comparison word ("bedrooms 5") is such
  a condition.
- **FR6** WHEN a trip has a guest count THE SYSTEM SHALL treat it as a built-in
  requirement "sleeps at least that many guests", checked like the others.
  It cannot be removed separately; it follows the guest count.

**How a requirement is decided**

- **FR7** WHEN the system checks a house against a requirement THE SYSTEM SHALL
  decide it only from what is known about that listing (page facts, group
  notes, looked-up and computed values of spec 012) and give one of three
  results: **met**, **not met** or **unknown**. It SHALL never guess: a fact
  that is not known gives *unknown*.
- **FR8** WHEN a requirement depends on the trip (drive time, straight-line
  distance, total price, guests) THE SYSTEM SHALL decide it for that trip:
  drive time and straight-line distance from the trip's start address, prices
  for the trip's dates and guest count (spec 013 FR15, FR19, FR21).
- **FR18** WHEN a requirement is on the straight-line distance ("Luftlinie",
  "as the crow flies", the stand-in for a flight requirement) THE SYSTEM SHALL
  compute it from the coordinates of the trip's start address and of the
  listing (spec 012), mark it as *computed*, and keep it apart from the road
  distance of spec 012 FR18. It needs no routing and no flight data. A
  requirement on flight time is not one of the kinds of FR2: THE SYSTEM SHALL
  say it cannot check flight times and offer a straight-line distance instead
  (FR5).
- **FR19** WHEN a drive-time requirement cannot be decided because no road
  route exists or the routing service is not reachable THE SYSTEM SHALL give
  *unknown* for it and say why, and still decide the trip's other
  requirements, including straight-line distance.
- **FR17** WHEN a trip has only an open window (spec 013 FR23) and no exact
  dates THE SYSTEM SHALL decide a price or availability requirement as *met*
  if at least one period inside the window, of the trip's length where one is
  known, fits it, as *not met* if the whole window has been searched and no
  period fits, and say which period decided it. This uses the search inside a
  window of spec 011; until that exists, such a requirement is *unknown*.
- **FR9** WHEN a result is *met* or *not met* THE SYSTEM SHALL be able to say
  which fact decided it and where that fact came from (page, group note,
  looked up, computed), in the words spec 012 uses.
- **FR10** WHEN a member answers an *unknown* requirement for a house ("house 3
  has a sauna") THE SYSTEM SHALL store the answer as a group note on that
  listing (spec 012) and decide the requirement from it from then on.
  A note that says how many people the house takes, with exactly one number
  next to a guest word ("max. 8 Gäste", "Platz für 8 Personen", "sleeps 8",
  "up to 8 guests"), is stored as `max_guests` and decides the guest
  requirement (built 2026-12-30).
  A note that only lists counts ("5 Schlafzimmer, 2 Bäder und 3 Toiletten") is
  stored as one fact per count. For a free-text requirement the LLM also reads
  the listing's free notes, with the same quote rule as FR22; a note decides
  before the page, and is read again only when the notes change.

**When it is checked**

- **FR11** WHEN a house is put into a trip that has requirements, by adding a
  new listing (spec 013 FR9, FR10) or by putting a tracked listing into the
  trip (spec 013 FR7, FR22) THE SYSTEM SHALL add it as usual and, in the same
  reply or right after it, list the requirements as met, not met and unknown.
  A house that fails a requirement is still added; nothing is asked.
- **FR12** WHEN a requirement of a trip is added, changed or removed THE SYSTEM
  SHALL re-check every house in that trip and report the result per house in
  one message. Houses whose results did not change are summed up in one line.
- **FR13** WHEN a chat member asks to check a trip ("check skiing") THE SYSTEM
  SHALL show every house of the trip against every requirement of the trip,
  with the result of each.
- **FR14** WHEN a chat member asks for the list of a trip that has requirements
  (spec 013 FR13), or for the full list (spec 013 FR14) THE SYSTEM SHALL show
  under each house in such a trip how many requirements it meets, how many it
  fails and how many are unknown, and name the failed ones.
- **FR15** WHEN the nightly check finds that a listing's facts changed so that a
  requirement of one of its trips changes its result THE SYSTEM SHALL tell the
  chat once, naming the house, the trip, the requirement and the old and new
  result. Every change counts, including changes to and from *unknown*
  ("sauna no longer found on the page"). A result that stays the same sends
  nothing.
- **FR20** WHEN a chat member changes a trip's guest count, start address,
  dates or open window THE SYSTEM SHALL re-check every house in that trip
  against every requirement. IF any house then has a requirement that is *not
  met* or *unknown* THE SYSTEM SHALL send one message naming each such house
  and requirement with its result. IF every house meets every requirement,
  nothing beyond the usual confirmation is sent. After a change of the dates,
  window or guest count, a price or availability requirement is *unknown*
  ("not checked for the new dates or guest count yet") until the nightly
  check has read the page for the new settings; that read then decides it and
  is reported like any other change (FR15).

**What the bot keeps from a page**

- **FR21** WHEN the bot reads a listing page (adding it, the nightly check of
  spec 007) THE SYSTEM SHALL keep the page's text (not its HTML) and as many
  facts as the local LLM can read from it (spec 012 vocabulary, including
  every amenity and house rule the page names), replacing what it kept from
  the last read of that page.
- **FR22** WHEN a requirement is free text, or a yes/no requirement has no
  matching fact (FR7), THE SYSTEM SHALL ask the local LLM whether the kept
  page text states it. The answer counts only with a passage that is found
  word for word in the kept text (spec 008): *met* if the passage says the
  house has it, *not met* if the passage says it does not. Not stated, no
  kept text, or the LLM not reachable gives *unknown*. The answer is reused
  until the kept text changes. It is marked as from the page, and asked why,
  the bot quotes the passage (FR9).

**Language**

- **FR24** WHEN a member mentions in an ordinary message something the trip's
  house has to suit ("we just decided we're bringing the cat") THE SYSTEM
  SHALL have the LLM work out what the house needs and handle it as a
  requirement (FR2), without a fixed list of possible requirements. A number
  with a comparison for anything outside FR2's numeric subjects ("at least 2
  toilets") is free text that the LLM compares with the page. The LLM is
  given the names already stored for the chat's trips, so the same need in
  other words keeps the stored name (FR3) and is not stored twice. With one
  trip it is that one; with several and none named the bot asks. In a chat
  without trips such a message gets no reply.
- **FR23** WHEN a trip name in any trip request (commands and free text)
  does not match a trip by the usual rule (case and spaces ignored) THE SYSTEM
  SHALL ask the LLM which of the chat's trips is meant, and use it when the
  LLM names exactly one; otherwise it behaves as for an unknown trip. Creating
  a trip never uses this, so "trip new Summer 2028" is not taken as "Summer
  2027". With the LLM off or unreachable only the usual rule applies.
- **FR16** THE SYSTEM SHALL understand settings and requirement requests as
  German or English free text and as short commands, reply in the chat's
  language, and show requirement names as the members wrote them, or the short
  name the LLM gave a need that was only implied (FR24).

## Non-functional requirements

- **Per chat.** Requirements belong to one trip in one chat. Other chats and
  other trips never see them.
- **Durable.** Requirements and the last known result per house survive
  redeploys and restarts, and move with the group (spec 002).
- **No extra page loads.** Checking requirements uses what the bot already
  knows about a listing, including the kept page text (FR21). It adds no page
  fetch of its own; the nightly check of spec 007 stays the only regular
  fetch.
- **Honest.** A result is only *met* or *not met* when a known fact decides it
  (FR7). Facts read by the local LLM follow spec 008: only values found on the
  page.
- **Clear on doubt.** If a free-text request could mean more than one trip,
  requirement or house, the bot asks before changing anything.

## Out of scope

- Refusing or blocking a house because it fails a requirement, and weights,
  must-have versus nice-to-have, or scores and rankings.
- Searching listing sites for houses that meet the requirements (spec 011).
- Requirements on a chat or a listing without a trip.
- Copying requirements from one trip to another.
- Requirements that combine others ("sauna or pool").
- Fetching a page again just to decide a requirement.

## Acceptance criteria

**FR1** Given trip "2027-Familie" with 10 guests, the open window 2027 without
May–July, start address Stuttgart and requirements "sauna: yes" and
"bedrooms ≥ 5", when someone writes "was sind die Einstellungen von 2027
Familie", then one message shows all of these. Given trip "Summer" with no
guest count, the same request shows guests as not set.

**FR2** Given trip "Skiing", when someone writes "skiing needs at least 5
bedrooms", then the trip has requirement "bedrooms ≥ 5" and the bot confirms
"bedrooms: at least 5". When someone writes "skiing: drive time under 6 h",
then the trip has "drive time < 6 h". When someone writes "skiing: lake
view", then the trip has a free-text requirement "lake view".

**FR3** Given "Skiing" has "bedrooms ≥ 5", when someone writes "skiing: bedrooms
at least 4", then the trip has "bedrooms ≥ 4" only and the bot says it
replaced the old one.

**FR4** Given "Skiing" has "sauna: yes", when someone removes "sauna" from
skiing, then the trip has no sauna requirement and the bot confirms it. When
someone removes "pool", then the bot says skiing has no requirement "pool".

**FR5** Given trip "Skiing", when someone writes "skiing: bedrooms nice", then
no requirement is stored and the bot asks how it is meant.

**FR6** Given "Skiing" has 10 guests and house 1's page says it sleeps 8, when
house 1 is checked, then "at least 10 guests" is *not met*. When the guest
count is changed to 8, then it is *met*.

**FR7** Given "Skiing" has "sauna: yes" and house 2's page does not mention a
sauna and no group note does, when house 2 is checked, then "sauna" is
*unknown*, not *not met*.

**FR8** Given "Skiing" (start Munich) and "Summer" (start Stuttgart) both have
"drive time < 4 h" and house 3 is in both, 3 h from Munich and 5 h from
Stuttgart, when house 3 is checked, then the requirement is *met* for Skiing
and *not met* for Summer.

**FR9** Given house 1 is *met* for "bedrooms ≥ 5" because its page lists 6
bedrooms, when someone asks why, then the bot names 6 bedrooms and that it is
from the page.

**FR10** Given "sauna" is *unknown* for house 2, when someone writes "Haus 2
hat eine Sauna", then house 2 gets a group note that it has a sauna and
"sauna" is *met* for house 2 from then on. Given a trip for 10 and a house
whose capacity is unknown, "note for house 1: sleeps 8" makes "at least 10
guests" *not met* (8, group note).

**FR11** Given "Skiing" has "sauna: yes" and "bedrooms ≥ 5", when someone adds a
listing for skiing whose page lists a sauna and 4 bedrooms, then the house is
tracked in Skiing and the reply shows sauna *met* and bedrooms *not met*, and
the bot asks nothing about it. Given "Summer" has no requirements, adding a
house to Summer replies as before this feature.

**FR12** Given "Skiing" holds houses 1, 2 and 3, when someone adds "pets
allowed" to skiing, then one message shows the result of "pets allowed" for
each of the three houses.

**FR13** Given "Skiing" has three requirements and two houses, when someone
writes "check skiing", then the reply shows both houses with the result of all
three requirements each.

**FR14** Given house 1 in "Skiing" meets 3 of 4 requirements and fails "sauna",
when someone writes "list skiing", then house 1 shows "3 met, 1 not met:
sauna". Given a chat whose trips have no requirements, the list is the same as
before this feature.

**FR15** Given "Skiing" has "price per night ≤ 400 €" and house 1 was *met* at
380 €, when the nightly check reads 420 €, then the chat gets one message that
house 1 no longer meets "price per night ≤ 400 €" for Skiing (380 € → 420 €).
When the next check reads 420 € again, nothing is sent. Given house 2 was
*met* for "sauna" from its page, when the page no longer mentions a sauna,
then the chat is told that "sauna" for house 2 changed from *met* to
*unknown*.

**FR18** Given "Summer" (start Stuttgart) has "straight-line distance ≤ 3000
km" and house 4 is in Lisbon (about 1900 km), when house 4 is checked, then
the requirement is *met*, and asked why, the bot names about 1900 km as
*computed* from the coordinates. When someone writes "summer: max 24 h flight",
then nothing is stored and the bot offers a straight-line distance instead.

**FR19** Given "Summer" has "drive time ≤ 5 h" and "straight-line distance ≤
3000 km" and house 5 is on Madeira, when house 5 is checked, then drive time
is *unknown* with the reason that there is no road route, and the distance is
decided as usual.

**FR17** Given "2027-Familie" has the window 2027 without May–July and "price per
night ≤ 400 €", when house 1 costs 380 € in a period in September and more in
every other searched period, then the requirement is *met* and the bot names
the September period. Given no period in the window costs 400 € or less, it is
*not met*. Given spec 011 is not available, it is *unknown*.

**FR23** Given trip "2027-Familie", when someone writes "settings 2027
Familie" or "check familie 2027", then the bot answers for "2027-Familie".
Given trips "Summer 2027" and "Skiing", when someone writes "trip new Summer
2028", then a new trip "Summer 2028" is created. Given the LLM is not
reachable, "settings 2027 Familie" says there is no such trip.

**FR16** Given a chat set to English and trip "Skifahren", when someone writes
"Skifahren braucht eine Sauna", then the requirement "Sauna: yes" is stored on
"Skifahren", shown with the name "Sauna", and the reply is in English. The
short command `trip skifahren need sauna` does the same.

**FR20** Given "Skiing" has 8 guests and houses 1 (sleeps 10) and 2 (sleeps 8),
when the guest count is changed to 10, then the bot confirms the change and
sends one message that house 2 does not meet "at least 10 guests". When it is
changed back to 8, only the confirmation is sent. Given "Summer" has "drive
time ≤ 5 h" and its start address changes to one from which house 4 has no
road route, then the message names drive time *unknown* for house 4.

**FR21** Given house 1 was added and its page names a sauna, a ski room and
"no pets", when the page has been read, then the bot keeps its text and the
facts sauna, ski room and pets not allowed, and no HTML. When the nightly check reads a
newer version, the kept text and facts are those of the newer version.

**FR22** Given "Skiing" has the free-text requirement "lake view" and house 1's
kept text says "Panoramablick auf den See", when house 1 is checked, then
"lake view" is *met*, and asked why, the bot quotes "Panoramablick auf den
See" from the page. Given house 2's kept text says nothing about a lake, it is
*unknown*. Given "Skiing" has "ski room: yes" with no ski-room fact and house
3's text says "kein Skikeller", it is *not met*. Given the LLM is not
reachable, all three are *unknown*. Checking the same house again with the
same kept text asks the LLM nothing.

## Open questions

None. Resolved 2026-12-29: price and availability against an open window are
met if any period in the window fits (FR17, needs spec 011; left out of
the first release, such requirements stay *unknown* until 011 is merged); the nightly check
announces every result change, including to and from *unknown* (FR15); flight
time is not checked, straight-line distance stands in for it (FR18, FR19); a
change to a trip's guests, start address or time re-checks its houses and
reports only what is not met or unknown (FR20); the bot keeps page text and
uses the local LLM on it for free-text and unmapped yes/no requirements
(FR21, FR22).
