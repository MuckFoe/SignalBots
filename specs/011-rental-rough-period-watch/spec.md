# 011 – Rental watch for a rough period

Status: approved 2026-12-28, with the changes given that day · Written 2026-12-28

## Problem / Why

Today a rental can only be watched for one exact check-in and check-out
(spec 007). A group that only knows "some time in October, about a week" has to
guess dates, and misses that the rest of the month is being booked up. The two
rentals watched now are on fewo-direkt, where the bot has never read a price or
availability, so nobody would be told about any change to them.

## Users

Members of a rental chat (group or direct chat, German or English) who are
choosing a holiday home and have not fixed their dates.

## Terms

- **Period** – the rough time to watch, e.g. October 2027.
- **Stay** – one arrival day plus one of the wanted lengths, e.g. 2 October for
  7 nights. Arrival and departure both fall in the period.
- **Stay state** – *free* (the site offers it), *not free* (the site refuses
  it), or *unknown* (the site gave no answer).

fewo-direkt's calendar does not mark booked days (checked 2026-12-28). It only
answers for a given arrival, departure and guest count. The bot therefore
compares stays, not single days.

## Functional requirements

- **FR1** – WHEN a member adds a rental and answers the question for dates with
  a rough period THE SYSTEM SHALL create a rough watch. Exact dates keep working
  as in spec 007, also written in plain words ("2 October for a week").
- **FR2** – THE SYSTEM SHALL understand as a period: a month, with or without a
  year; early, mid or late in a month (days 1–10, 11–20, 21 to the end); several
  months; a quarter ("third quarter" = July to September). Without a year it
  means the next time that period comes round.
- **FR3** – THE SYSTEM SHALL always ask for the length of stay unless it was
  already given, and SHALL accept several lengths ("4 or 7 nights", "one or two
  weeks"), each 1–30 nights and at most 3 lengths. IF no stay of any length
  fits in the period THE SYSTEM SHALL say so and ask again.
- **FR4** – WHEN the period or the lengths are written in free text THE SYSTEM
  SHALL use the local AI to read them.
- **FR5** – Before saving, THE SYSTEM SHALL repeat what it understood (period as
  first and last day, lengths, guests, about how many days one full check
  takes) and ask whether that is right. Only a yes saves. After a no it asks for
  the period again.
- **FR6** – IF the local AI does not answer or its reading is not valid THE
  SYSTEM SHALL save nothing and ask for the period with an example it can read
  without the AI.
- **FR7** – THE SYSTEM SHALL turn a rough watch into its exact stays and
  remember each stay's state and price. For fewo-direkt it SHALL load each
  rental's page once a day, read its date calendar (every day's state and
  nightly price for the coming months) and work out every stay from it. That
  load is a dated link for one stay (one asked for by hand, else one never
  answered, else one that just became free, else the cheapest free one, else the
  earliest), so that stay also gets the site's exact total; the other prices are estimates from the calendar. The HomeToGo family
  is asked for each stay at random times through the day.
- **FR8** – WHEN a stay changes from free to not free THE SYSTEM SHALL tell the
  chat that it is no longer available, probably booked.
- **FR9** – WHEN a stay changes from not free to free THE SYSTEM SHALL tell the
  chat that it is available again, with its price ("about" when it is an
  estimate from the calendar).
- **FR10** – THE SYSTEM SHALL send changes (FR8, FR9) within 2 hours of seeing
  them, at most one message per rental in 2 hours, listing the changed stays and, for each wanted length, how many
  known free stays are left.
- **FR11** – WHEN the first full check of a watch is done THE SYSTEM SHALL send
  one summary of the free stays with the lowest price per length, and SHALL NOT
  report changes for it before that.
- **FR12** – THE SYSTEM SHALL read fewo-direkt rentals with a real browser, for
  rough watches and for exact dates, including those already watched. An exact
  date is read once a day; `check` answers with the last reading and its time.
- **FR13** – IF a site gives no usable answer (refused, bot check, error,
  unknown wording) THE SYSTEM SHALL treat the stay as unknown, keep its last
  known state and never report it as booked.
- **FR14** – IF a site refuses a request or shows a bot check THE SYSTEM SHALL
  stop reading that site until the next day. It SHALL NOT solve or evade the check.
- **FR15** – IF a rental could not be read for 3 days in a row THE SYSTEM
  SHALL tell its chat once, and once more when it can be read again.
- **FR16** – `overview` SHALL show a rough watch with its period, lengths,
  guests, free stays, lowest price per length and the date of the last check.
  `remove` SHALL work as for any rental.
- **FR17** – WHEN no stay of a watch lies in the future any more THE SYSTEM
  SHALL end the watch and tell the chat once.
- **FR18** – IF a site cannot answer for exact dates (a generic page) THE SYSTEM
  SHALL say so when a rough period is given and ask for exact dates instead.

## Non-functional requirements

- **Gentle** – page loads per website across all chats follow spec 015's caps:
  one at a time, between 07:00 and 23:00 German time, at most one ordinary load
  an hour (about 17 a day) plus spec 015's last-resort loads. The trial
  (2026-12-30) showed that faster loads are refused. On fewo-direkt one
  calendar load per house a day covers every stay, so a full check takes a day
  however long the period is. One watcher per house (decided 2026-12-31): the
  load covers every watch on the house in every chat and trip, whatever its
  guest count or way of writing the link; a stay whose guest count differs
  from the load's gets the answer for its dates and its price as an estimate. On the date picker the reader only opens it and
  pages the months, which sends the site no data request (probe 2026-12-31).
  Sites read per stay: new watches first, then free stays, then the longest
  unchecked.
- **Quiet hours** – no message from FR8–FR11, FR15 or FR17 between 22:00 and
  08:00 German time; it waits until 08:00.
- **Privacy** – the site gets only the rental, dates and guest count. No
  account is used, and optional cookies are declined.
- **Other bots** – a slow or failed browser never delays chat replies.

## Out of scope

- Finding new rentals; only links the chat added are watched.
- Booking or contacting an owner.
- Holidays or events as a period ("around Easter").
- Telling a booking apart from an owner blocking the days.
- Picking dates on the page and pressing "Senden": it sends about ten data
  requests, and on 2026-12-31 the site refused 8 of them.
- The minimum stay: the calendar does not show it, so a stay the calendar shows
  as free may be refused by its dated load. The dated load's answer wins.

## Acceptance criteria

- **FR1** – Given an add at the date question, when a member answers "Oktober",
  then the bot goes on with a rough watch; when they answer 2027-10-02, then it
  asks for the check-out as before.
- **FR2** – Given today is 2026-12-28, then "Oktober" is 1–31 October 2027,
  "Ende Oktober" 21–31 October 2027, "September-Oktober" 1 September to
  31 October 2027, "drittes Quartal" 1 July to 30 September 2027.
- **FR3** – Given "Oktober", then the bot asks for the nights; given "Oktober, 4
  oder 7 Nächte", then it does not ask and stores 4 and 7. Given "Anfang
  Oktober, 14 Nächte", then it says that nothing fits.
- **FR4** – Given "irgendwann im dritten Quartal, ein bis zwei Wochen", then the
  confirmation shows 1 July to 30 September and 7 and 14 nights.
- **FR5** – Given a confirmation, when the answer is no, then nothing is saved
  and the bot asks for the period again.
- **FR6** – Given the AI is off, when a member writes free text, then nothing is
  saved and the reply contains an example; "10/2027" still works.
- **FR7** – Given an October watch for 7 nights, then it has 24 stays (arrival
  1 to 24 October); for September–October it has 54, including 28 September to
  5 October. Given a fewo-direkt calendar with 6–10 October booked and 500 € a
  night elsewhere, then the stays arriving 1–10 October are not free, those
  arriving 11–24 October are free at about 3,500 €, and the day needed one load.
- **FR8** – Given 2 October for 7 nights was free, when the site now refuses it,
  then the chat gets one message naming that stay.
- **FR9** – Given a stay was not free, when it is offered for 9,984 €, then the
  message names the stay and that price; from the calendar it says "about".
- **FR10** – Given five stays of one rental change within an hour, then the chat
  gets one message, at most 2 hours after the first.
- **FR11** – Given a new watch, then the first full check sends one summary and
  no change message.
- **FR12** – Given Villa Baronessa, 2–9 October 2027, 10 guests, then the bot
  reads free and a total price from the live page.
- **FR13** – Given a stay was free, when the page shows no booking answer, then
  it stays free and no message is sent.
- **FR14** – Given the site refuses the third load of a day, then there is no
  fourth load that day.
- **FR15** – Given 3 failed days, then one message is sent; a fourth failed day
  sends none.
- **FR16** – Given a rough watch, then `overview` shows its period and lengths.
- **FR17** – Given a period that ended yesterday, then one message is sent and
  the rental is not read again.
- **FR18** – Given a link to an owner's own website, when a member answers
  "Oktober", then the bot says it needs exact dates for this site.
- **Gentle** – Given 150 stays due on one site, then no two ordinary loads are
  less than an hour apart, and none falls outside 07:00–23:00. Given two
  fewo-direkt rentals with rough watches, then there are two loads a day.
- **Quiet hours** – Given a change seen at 22:30, then its message goes out at
  08:00.

## Open questions

None. Decided 2026-12-28: arrival and departure both fall in the period, which
may span several months; sites are read through the day at random times; every
site is asked for exact stays worked out from the period and the lengths.
