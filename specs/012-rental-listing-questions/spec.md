# 012 – Questions about tracked listings

## Problem / Why

A group that watches holiday rentals keeps asking the same things about each
house: how many bedrooms, whether there is a dishwasher, how long the drive
is. Today someone has to open the page and dig, or guess. The rental bot
should keep everything it knows about each tracked listing in one place, the
**listing file**, and answer questions from that file and nothing else. Anything the page
does not say but that can be found out or worked out, like drive time or price per
person, it may look up or compute. It must always say that it did, so the group can tell what the
page says apart from what the bot added.

## Users

- **Chat members** of a group or direct chat that uses the rental bot. They ask
  questions in plain German or English and add or correct facts.
- **The operator**. They need lookups to stay free and to send as little as
  possible to outside services.

## Functional requirements

**Listing file**

- **FR1** WHEN a listing starts being tracked THE SYSTEM SHALL create its
  listing file from the listing page: every fact the page states (for example
  bedrooms, beds, bathrooms, maximum guests, location or address, amenities,
  house rules, check-in and check-out times, price), each marked *from the
  page* with the date it was read. A website read through an API without a
  page (Casamundo) fills the file from what the API gave (bathrooms, total
  price and its nights, location), and its title counts as page text for
  amenities ("Sauna" in the title answers "is there a sauna?"). A failed read
  changes nothing (2026-12-30).
- **FR2** WHEN the watcher reads the listing page on any check THE SYSTEM SHALL
  refresh the facts marked *from the page*: changed values replace the old ones,
  new facts are added, and facts the page no longer states are removed.
- **FR3** WHEN a chat member adds or corrects a fact about a listing ("note for
  house 3: 3 bedrooms, not 2") THE SYSTEM SHALL store it as a *group note* with
  who added it and when, and confirm it in the chat. The confirmation shows
  the note in words, never an internal key: a free note as its own text
  ("Note saved: fireplace broken"), a note about a known fact with that
  fact's name ("Notiz gespeichert (max. Gäste): max. 8 Gäste"). A note for a
  house number that does not exist ("Haus 7" with 3 houses) asks which
  listing is meant and is never put on another house (2026-12-30). A note
  with one room count ("nur 3 Schlafzimmer, nicht 4") is that fact
  (bedrooms, bathrooms, beds). A note is found by a telling word it shares
  with the request ("vergesst das mit dem Fernseher"), and a question the
  file gives no fact for is answered by such a note ("dürfen wir den Hund
  mitnehmen?" → "Hunde sind ok").
  (A note that answers a trip requirement is stored under that requirement's
  fact and re-checks the house: spec 014 FR10.)
- **FR4** WHEN a group note and a fact from the page cover the same thing THE
  SYSTEM SHALL answer with the group note and say that the page states
  something else.
- **FR5** WHEN a chat member asks to remove or change a group note THE SYSTEM
  SHALL do so and confirm it.
- **FR6** WHEN a chat member asks what the bot knows about a listing THE SYSTEM
  SHALL show the whole listing file, each fact with its mark (*from the page*,
  *group note*, *looked up*, *computed*) and date. Facts are named in the
  chat's language ("Schlafzimmer", "Nächte im Preis", "Preis pro Nacht"), and
  in German yes/no and decimals are German ("ja", "363,28 €"), in answers
  and their sources as well (2026-12-30).
- **FR7** WHEN a listing stops being tracked THE SYSTEM SHALL delete its listing
  file.

**Answering**

- **FR8** WHEN a chat member asks a question about a tracked listing, in German
  or English free text, THE SYSTEM SHALL work out which listing is meant (by
  number, name or place, or the only listing tracked). If that stays unclear, it
  SHALL ask which one instead of guessing.
- **FR9** WHEN the listing file holds the answer THE SYSTEM SHALL answer from it
  and name the mark of every fact it used.
- **FR10** WHEN the listing file does not hold the answer and it can be found
  out from the listing's location or other facts in the file (drive time,
  distance, nearest town, shop, ski lift or lake, general facts about the place)
  THE SYSTEM SHALL look it up, answer marked *looked up* with where it came from,
  and store the result in the listing file with that mark and the date.
- **FR11** WHEN the answer can be worked out from facts in the listing file
  (price per night or per person, beds compared with guests) THE SYSTEM SHALL
  compute it, answer marked *computed*, and store it with that mark, the date
  and the facts it was worked out from.
- **FR12** WHEN the answer is neither in the listing file nor found by a lookup
  or computation THE SYSTEM SHALL say it does not know and suggest adding a group
  note. It SHALL never present a guess as a fact.
- **FR13** WHEN a stored *looked up* or *computed* fact can answer a later
  question THE SYSTEM SHALL reuse it and show its original date.
- **FR14** WHEN a fact that a stored *looked up* or *computed* fact was based on
  changes (by FR2 or FR3), for example the address or the price, THE SYSTEM SHALL
  drop the stored result and work it out again the next time it is needed.
- **FR15** WHEN a lookup cannot be done right now (service unreachable or
  refusing requests) THE SYSTEM SHALL say so and store nothing.
- **FR16** WHEN a message is not about a tracked listing and is not a rental-bot
  command THE SYSTEM SHALL stay silent.
- **FR17** THE SYSTEM SHALL answer in the chat's language.

**Drive time**

- **FR18** WHEN a chat member asks for the drive time or distance to a listing
  THE SYSTEM SHALL measure it from the start address of the listing's trip
  (spec 013). If the listing is in no trip or its trip has no start address, it
  SHALL use the start point the rental watcher uses today. If there is none, it
  SHALL ask for a start point.
  (Straight-line distance is a separate computed fact: spec 014 FR18.)
- **FR19** WHEN the listing is in several trips with different start addresses
  THE SYSTEM SHALL give the drive time from each, named by trip.
- **FR20** WHEN the question names a start point ("from Munich") THE SYSTEM
  SHALL use that one for this answer only.
- **FR21** WHEN a message is no command and no other free-text kind, but means
  one of the read-only commands (overview, stats, check, websites, history of a
  listing, help) THE SYSTEM SHALL let the local LLM match it and run that
  command as if it had been typed. WHEN the message asks for several, THE SYSTEM
  SHALL run them all in the order asked and answer each in turn; one invalid
  entry voids the whole message. The model never picks a command that changes
  data (remove, add, admin); an unsure or invalid match stays chatter.
- **FR22** WHEN a message asks for several things, or for a write that needs
  another step first (putting a house into a trip that does not exist yet),
  THE SYSTEM SHALL turn it into an ordered plan (the missing trip is created
  first) and run the steps in order, stopping at the first step it cannot
  resolve.
- **FR23** WHEN the model's reading needed interpretation (a house name matched
  fuzzily, a trip name matched fuzzily or created, or more than one write in the
  plan), THE SYSTEM SHALL list the steps and ask yes or no before changing
  anything. A "no" drops the plan; any other reply about the plan goes back to
  the model as a correction and the corrected plan is asked again. A plan
  nobody replies to for an hour is dropped. A single exact request runs at once.
  A reply that only reads (a question, the overview) is no correction: it is
  answered at once and the plan keeps waiting (2026-12-30).
- **FR24** WHEN a member asks in plain words to stop watching a house ("schmeiß
  das Chalet raus") THE SYSTEM SHALL name the house and ask yes or no first,
  always; only a yes removes it (2026-12-30).
- **FR25** WHEN a message names no house and the chat watches exactly one, or
  names no trip and the chat has exactly one (or, for removing a requirement,
  one trip has it), THE SYSTEM SHALL take that one. A name may be the start of
  a house's name ("Haus am See" for "Haus am See mit Steg") (2026-12-30).
- **FR26** WHEN a member asks in plain words that the bot go for good and delete
  everything stored for the chat, and asks for nothing else in that message, THE
  SYSTEM SHALL change nothing and pass `{"action": "delete_group"}` to the
  router, which checks the admin rule and asks for confirmation (spec 016,
  2026-12-31).

## Non-functional requirements

- **Free.** Lookups use only services that cost nothing and need no account or
  key.
- **Little leaves the house.** An outside service receives only what the lookup
  needs: the listing's place or address and what is being looked up. It never
  receives people's names, phone numbers or other messages from the chat.
- **Polite to services.** Lookups keep to each service's usage limits. Results
  that are stored are reused (FR13), so the same lookup is not repeated.
- **Durable.** Listing files survive redeploys and restarts, and they move with
  the group (spec 002).
- **Speed.** An answer from the listing file arrives within about a minute on
  the local model. An answer that needs a lookup may take longer, and the chat
  gets the answer, not progress messages.
- **Honesty.** Every answer shows where each fact came from (FR9–FR11). A fact
  without a mark is never shown.

## Out of scope

- Paid services or anything that needs an API key.
- Questions that compare listings ("which house is closest to the lake?"). This
  spec covers one listing per question.
- Asking the landlord or booking anything.
- Looking things up on its own initiative, without a question.
- Changing how the watcher detects price or availability changes (specs 007,
  008).
- Trips themselves (spec 013). This spec only uses a trip's start address.

## Acceptance criteria

**FR1** Given a page that states "3 Schlafzimmer, 6 Gäste, Sauna", when the
listing starts being tracked, then its listing file holds bedrooms 3, guests 6
and sauna, each marked *from the page* with today's date.

**FR2** Given a listing file with bedrooms 3 from the page, when a check reads
the page and it now says 4 bedrooms and no longer mentions the sauna, then the
file holds bedrooms 4 from the page and no sauna fact from the page.

**FR3** Given house 3 is tracked, when Anna writes "Notiz Haus 3: Kamin ist
kaputt", then the listing file holds a group note "fireplace broken" from Anna
with today's date, and the bot confirms it.

**FR4** Given bedrooms 2 from the page and a group note saying 3 bedrooms, when
someone asks "how many bedrooms does house 3 have?", then the answer is 3
(group note) and it mentions that the page says 2.

**FR5** Given a group note "fireplace broken", when someone writes "remove the
fireplace note for house 3", then the note is gone and the bot confirms it.

**FR6** Given a listing file with facts of all four marks, when someone asks
"what do you know about house 3?", then the reply lists every fact with its
mark and date.

**FR7** Given house 3 has a listing file, when house 3 stops being tracked,
then its listing file no longer exists.

**FR8** Given two tracked listings, when someone asks "how many beds?" without
naming one, then the bot asks which listing is meant and answers nothing else.

**FR9** Given the page states 6 guests, when someone asks "für wie viele
Personen ist Haus 3?", then the answer is 6 and is marked *from the page*.

**FR10** Given a listing with an address and no fact about ski lifts, when
someone asks "how far is the nearest ski lift?", then the answer is marked
*looked up*, names its source, and is stored in the listing file with that mark
and today's date.

**FR11** Given a price of 1,200 € for 4 nights and 6 guests in the file, when
someone asks "price per person per night?", then the answer is 50 €, marked
*computed*, and stored with the price and guest count it was worked out from.

**FR12** Given nothing in the file or any lookup says whether pets are allowed,
when someone asks "are dogs allowed?", then the bot says it does not know and
suggests adding a group note. It does not say yes or no.

**FR13** Given a drive time stored as *looked up* on 2027-01-03, when someone
asks the same question on 2027-01-10, then no new lookup is done and the answer
shows 2027-01-03.

**FR14** Given a stored drive time and a page refresh that changes the address,
when someone next asks for the drive time, then a new lookup is done from the
new address.

**FR15** Given the lookup service is unreachable, when someone asks for the
drive time and none is stored, then the bot says it cannot look it up right now
and stores nothing.

**FR16** Given a chat that uses the rental bot, when someone writes "who's
bringing snacks?", then the bot sends nothing.

**FR17** Given a chat set to German, when someone asks in English, then the
answer is in German.

**FR18** Given house 3 is in trip "Skiing" with start address Munich, when
someone asks "how long is the drive to house 3?", then the drive time is
measured from Munich. Given a listing in no trip and no start point at all, the
bot asks for a start point.

**FR19** Given house 3 is in "Skiing" (start Munich) and "Summer" (start
Cologne), when someone asks for the drive time, then the answer gives one time
from Munich and one from Cologne, each named by trip.

**FR20** Given house 3 is in "Skiing" with start Munich, when someone asks "how
long from Stuttgart to house 3?", then the time is measured from Stuttgart and
the trip's start address stays Munich.

**FR21** Given a chat with tracked listings, when someone writes "what are we
watching at the moment?" and the model answers command overview, then the
overview is sent. Given the model answers command "remove", then nothing is
sent.

**FR22** Given trip "Summer" only, when someone writes "put house 2 into the
winter trip", then the bot lists "1. create trip Winter, 2. put house 2 into
Winter" and after "yes" both are done.

**FR23** Given houses "Villa Sonne" and "Haus Meer", when someone writes "put
villa sone in summer", then the bot asks whether it means "Villa Sonne" and
changes nothing until "yes". Given "no, house 1 and call it Ski", the model
revises the plan and the bot asks again.

## Open questions

None. Decided while building (2026-12-28):

- Notes are shown in the words the member wrote, not translated.
- A page read that yields no facts keeps the old *from the page* facts instead
  of emptying the file.
- After "which listing?" the question is forgotten; the member asks again with
  the number.
- The fallback start point is the chat's `drive from` point
  (`Storage.get_drive_origin`, Stuttgart by default); the "ask for a start
  point" branch (FR18) is built and tested but is reached only if that returns
  nothing.

## As built

- Code: `listing_facts` (store), `page_facts` (page reader), `lookups`
  (geocode, route, nearest place, place summary), `listing_calc`, `free_text`
  (classifier), `listing_resolver`, `answer_planner`, `start_points` (delegates
  to `trip_planner` of spec 013), `listing_render` (de/en texts),
  `listing_questions` (answer flow and the `handle_command` entry point).
- The store functions take an open `sqlite3` connection first, and the plan's
  chat key is the bot's `scope_id`. Table `listing_fact` is moved by the group
  move and deleted with the listing.
- Page facts are written on track and refreshed on every watcher check
  (`poller`, `scrapers`, `scrape_types`).
- "Haus 3" / "house 3" is the listing's label or its position in `overview`.
