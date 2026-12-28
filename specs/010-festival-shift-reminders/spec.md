# 010 – Festival shift reminders

Status: approved 2026-11-25 · Written 2026-11-25 · All questions answered 2026-11-25

## Problem / Why

At a small festival our group shares a set of shifts: *Tor* (gate), *Schranke*
(barrier), *Tribüne* (stand) and others. Who does which shift, and when, sits
in one shared spreadsheet that most people look at once and then forget. People
miss shifts, don't know who they are on with, and swapping is arranged by word
of mouth, so the plan goes out of date. We want one more bot, separate from the
others, that reads the plan, lets each person claim their name with almost no
effort, reminds them (and their partner or family, if they want) before their
shifts at times they choose, answers simple questions such as "what do I have
today?" and "who am I with?", and lets two people agree a swap that then shows
up in the shared plan.

## Users

- **Helpers**: members of the festival group, of all ages, including older
  people who are not comfortable with apps. They talk to the bot in a private
  chat, mostly in German.
- **Households**: couples and families where one person keeps track for
  others, or where both want to hear about each other's shifts.
- **Operator**: the one person who runs the bots, keeps the plan, hands out the
  keyword, and gets every notice meant for the organisers. There are no other
  organisers.

## Terms

- **Plan**: the shared shift spreadsheet, kept as a Google Sheet.
- **Shift**: one entry in the plan: a chore (e.g. Tor), a day, a start and end
  time, and the plan names assigned to it.
- **Plan name**: a name exactly as it appears in the plan.
- **Keyword**: `Marstallwache`, the one word that lets a chat into the group.
- **Helper**: a chat that has joined and claimed a plan name.
- **Followed name**: a plan name whose reminders a chat receives. A helper
  always follows their own name and may follow others (household).
- **Reminder schedule**: when a chat wants to be reminded of a shift, chosen
  by the helper, e.g. "the evening before at 20:00 and 30 minutes before".

## Functional requirements

### Reading the plan

- **FR1** WHEN the bot starts, and again at a regular interval, THE SYSTEM SHALL
  read the plan from the configured Google Sheet and turn it into an ordered list
  of shifts (chore, date, start, end, plan names), using the local AI to
  interpret the sheet's layout.
- **FR2** WHEN a reading of the plan yields a shift with a missing or
  unreadable date, time or chore, THE SYSTEM SHALL leave that shift out, keep
  the rest, and tell the operator which rows could not be read.
- **FR3** WHEN a new reading of the plan differs from the previous one, THE
  SYSTEM SHALL replace the stored shifts with the new reading, and tell each
  affected helper (and their followers) about a shift of theirs that was added,
  removed or moved in time.
- **FR4** WHEN the plan cannot be reached or read at all, THE SYSTEM SHALL keep
  working from the last good reading and tell the operator once, not on every
  attempt.

### Reaching the bot and joining

The festival bot is one more bot on the bots' existing phone number, next to
the others a new chat can choose from.

- **FR5** WHEN a new chat's first message to the bots' number contains the
  keyword, THE SYSTEM SHALL give that chat to the festival bot, accept it into
  the group, and ask which plan name is theirs.
- **FR6** WHEN a new chat chooses the festival bot from the choice of bots,
  THE SYSTEM SHALL greet it in plain words and ask for the keyword.
- **FR7** WHEN the festival bot receives the keyword (case, spaces and
  hyphens ignored), THE SYSTEM SHALL accept the chat and ask which plan name is
  theirs; WHEN it receives anything else before the chat is accepted, THE SYSTEM
  SHALL say kindly that it needs the keyword and let them try again.
- **FR8** WHEN an accepted chat names itself, THE SYSTEM SHALL match the answer
  against the plan names, tolerating typos, first-name-only and different
  capitalisation, and ask "Are you <plan name>?" before claiming it; WHEN more
  than one plan name fits, THE SYSTEM SHALL offer them as a short numbered list
  to answer with a number.
- **FR9** WHEN a helper confirms a plan name, THE SYSTEM SHALL link the chat to
  that name, show their shifts for the whole festival, and ask when they want
  to be reminded (FR15).
- **FR10** WHEN a plan name is already claimed by another chat, THE SYSTEM SHALL
  not claim it again, tell the asking chat that the name is taken, and offer to
  follow that name instead.

### Households

- **FR11** WHEN a helper asks to also get reminders for another plan name (e.g.
  "also remind me for Anna"), THE SYSTEM SHALL add that name to the helper's
  followed names after confirming which plan name is meant.
- **FR12** WHEN a helper asks to stop following a name, THE SYSTEM SHALL remove
  it; a helper cannot stop following their own name.
- **FR13** WHEN a reminder, change notice or swap result concerns a plan name,
  THE SYSTEM SHALL send it to every chat that follows that name, saying whose
  shift it is when it is not the reader's own.
- **FR14** WHEN a chat follows a plan name that nobody has claimed (e.g. a
  family member without a phone), THE SYSTEM SHALL let that chat answer swap
  requests on that name's behalf.

### Reminders

- **FR15** WHEN a helper says in their own words when they want to be reminded
  (e.g. "a day before and again half an hour before", "abends vorher um 8"),
  THE SYSTEM SHALL work out a reminder schedule with the local AI, repeat it back
  in plain words, and use it once the helper confirms. A schedule may hold
  several reminders: a time span before the shift, or a clock time on the day
  before or on the shift's day.
- **FR16** WHEN the bot cannot turn the helper's words into a schedule, THE
  SYSTEM SHALL ask again with one example instead of guessing.
- **FR17** WHEN a helper has not chosen a reminder schedule, THE SYSTEM SHALL
  remind them 60 minutes before each shift, and say so when it asks for their
  choice (FR9).
- **FR18** WHEN a reminder in a chat's schedule falls due for a shift of a
  followed name, THE SYSTEM SHALL send it once to that chat with the chore,
  time, and who else is on that shift. One schedule per chat applies to all its
  followed names.
- **FR19** WHEN a helper asks to change their reminders, THE SYSTEM SHALL handle
  it as in FR15 and replace the old schedule.
- **FR20** WHEN a helper asks to pause reminders, THE SYSTEM SHALL send none to
  that chat until they turn them back on.

### Questions

There is no automatic daily overview; every overview is on request.

- **FR21** WHEN a helper asks for today's schedule ("was hab ich heute?"), THE
  SYSTEM SHALL list today's shifts of every followed name in time order, with
  chore, time and the others on each shift; with no shifts it says so.
- **FR22** WHEN a helper asks who they are with on a shift ("mit wem mach ich
  Tor?"), THE SYSTEM SHALL name the other plan names on that shift; when it is
  unclear which shift is meant, THE SYSTEM SHALL pick the next upcoming one and
  say which.
- **FR23** WHEN a helper asks about a given day or about all their shifts, THE
  SYSTEM SHALL list those shifts the same way as FR21.
- **FR24** WHEN a helper writes free text, THE SYSTEM SHALL understand it
  through the local AI, and accept the same requests as short commands too; it
  SHALL ask instead of guessing when the request is unclear.

### Swapping shifts

- **FR25** WHEN a helper asks to swap or hand over one of their shifts with a
  named person, THE SYSTEM SHALL state the exact swap ("You give Tor Sat
  14–16 to Ben; Ben gives you Schranke Sun 10–12" or a one-way hand-over) and
  ask the helper to confirm.
- **FR26** WHEN the helper confirms, THE SYSTEM SHALL send the request to every
  chat that follows the other person and wait for one of them to accept or
  decline.
- **FR27** WHEN the other side accepts, THE SYSTEM SHALL write the swap into the
  plan by replacing the names on the affected shifts (no note, colour or log),
  update its own shifts, and tell both sides and their followers.
- **FR28** WHEN the other side declines, or does not answer before the earlier
  of the shifts begins, THE SYSTEM SHALL drop the request and tell the asking
  helper.
- **FR29** WHEN writing a swap into the plan fails, or the plan has changed
  so that the swapped shifts no longer match, THE SYSTEM SHALL not apply the
  swap, and tell both sides and the operator.

### Language, help and leaving

- **FR30** WHEN a chat asks for English, THE SYSTEM SHALL answer that chat in
  English from then on; German is the default.
- **FR31** WHEN a helper asks for help, THE SYSTEM SHALL list what they can ask,
  in at most a few short lines with one example each.
- **FR32** WHEN a helper asks to leave, THE SYSTEM SHALL release their plan
  name, drop their followed names, and send them nothing more.

### After the festival

- **FR33** WHEN 7 days have passed since the end of the last shift in the
  plan, THE SYSTEM SHALL delete everything it holds for the festival (shifts,
  helpers, followed names, reminder schedules, pending swaps, stored messages)
  and tell the operator; the Google Sheet itself is left alone. A chat that
  writes afterwards is treated as new.

## Non-functional requirements

- **Ease of use**: every step a helper needs works with plain sentences or a
  single number/yes/no. Apart from the keyword there is nothing to learn: no
  links, apps, codes or formatting. Messages are short, plain text, without
  jargon.
- **Privacy**: the plan's contents and the helpers' messages are interpreted by
  the local AI only; nothing is sent to an outside AI service. Helpers see only
  plan names and shifts, never other helpers' phone numbers. Nothing is kept
  past FR33.
- **Separate bot**: one more bot of its own, with its own data, on the bots'
  existing number; it does not change how the other bots behave.
- **Timeliness**: a reminder goes out within 2 minutes of its due time; a plan
  change is picked up within 15 minutes.
- **Reliability**: a restart neither loses joined helpers, followed names,
  schedules or pending swaps, nor sends a reminder twice.
- **Scale**: one festival group, up to about 100 plan names and a few hundred
  shifts over a few days.
- **Time zone**: all times are festival local time.

## Out of scope

- More than one festival or group at a time.
- Organisers other than the operator.
- Group chats: the bot works in direct chats only.
- Automatic daily overviews or previews: overviews come only when asked for.
- Editing the plan through the bot other than by an agreed swap or
  hand-over (no adding, deleting or renaming shifts or chores), and marking a
  swap in the sheet.
- Excel files sent in chat or loaded by hand; the plan is read from the Google
  Sheet only.
- Strong identity checks (ID, phone verification beyond the chat itself).
- Attendance tracking, check-in, or marking a shift as done.
- Payment, tickets or anything beyond shifts.

## Acceptance criteria

**FR1** Given a plan sheet with shifts for Tor, Schranke and Tribüne over two
days, When the bot reads it, Then its stored shifts list each shift once with
chore, date, start, end and plan names, ordered by date and start time.

**FR2** Given a plan row with no time, When the plan is read, Then the other
shifts are stored and the operator gets one message naming that row.

**FR3** Given Anna's Tor shift moves from 14:00 to 16:00 in the sheet, When the
next reading runs, Then Anna and every chat following Anna get one message
about the move, and nobody else does.

**FR4** Given the sheet cannot be reached for an hour, When readings fail, Then
reminders keep coming from the last good reading and the operator gets exactly
one notice.

**FR5** Given a chat that has never written to the bots' number, When its first
message is "Hallo Marstallwache", Then it is with the festival bot, accepted,
and asked for its name.

**FR6** Given a new chat, When it chooses the festival bot from the choice of
bots, Then it is greeted and asked for the keyword.

**FR7** Given a chat that chose the festival bot, When it writes
" marstall-wache", Then it is accepted and asked for its name; When it writes
"Hallo", Then it is told kindly it needs the keyword and is not accepted.

**FR8** Given plan names "Anna Müller" and "Anna Schmidt", When an accepted chat
writes "anna", Then the bot offers both as "1" and "2"; When it writes "Ana
Mueller", Then the bot asks "Bist du Anna Müller?".

**FR9** Given an accepted chat confirms "Anna Müller", When the claim is stored,
Then the reply lists all of Anna Müller's shifts and asks when she wants to be
reminded.

**FR10** Given "Ben" is claimed by chat A, When chat B claims "Ben", Then B is
told the name is taken and is offered to follow Ben; Ben stays claimed by A.

**FR11** Given helper Anna, When she writes "erinnere mich auch für Ben", Then
after she confirms "Ben", Anna's chat follows Ben.

**FR12** Given Anna follows Ben, When she writes "nicht mehr für Ben", Then she
no longer gets Ben's reminders; When she tries to unfollow Anna, Then she is
told that isn't possible.

**FR13** Given Anna follows Ben, When Ben's shift reminder is due, Then both
Ben's chat and Anna's chat get it, and Anna's says it is Ben's shift.

**FR14** Given Opa is in the plan with no chat and Anna follows Opa, When
someone asks to swap with Opa, Then Anna gets the request and can accept it for
Opa.

**FR15** Given Ben writes "am Abend vorher um 8 und nochmal eine halbe Stunde
vorher", When the bot answers, Then it repeats "20:00 the evening before and 30
minutes before" in plain words and asks to confirm; When Ben confirms, Then
that is his schedule.

**FR16** Given Ben writes "irgendwann", When the bot cannot read a schedule
from it, Then it asks again with one example and Ben's schedule is unchanged.

**FR17** Given Ben never chose a schedule and has Tor at 14:00, When it is
13:00, Then he gets a reminder; and the question after claiming his name
mentioned the 60-minute default.

**FR18** Given Ben's schedule is "20:00 the evening before and 30 minutes
before", his Tor shift is Sat 14:00 with Clara, When Fri 20:00 and Sat 13:30
come, Then he gets one reminder at each, naming Tor, 14:00 and Clara, and no
others for that shift.

**FR19** Given Ben's schedule is "30 minutes before", When he writes "erinner
mich lieber eine Stunde vorher" and confirms, Then his schedule is "60 minutes
before" only.

**FR20** Given Ben pauses reminders, When his shift is due, Then he gets none;
When he turns them on again, Then the next due reminder arrives.

**FR21** Given Anna follows Ben and both have shifts today, When Anna asks "was
hab ich heute?", Then she gets both people's shifts in time order with partners;
Given no shifts today, Then she is told there are none. Given she never asks,
Then she gets no overview.

**FR22** Given Ben has Tor on Saturday and Sunday, When he asks "mit wem mach
ich Tor?" on Friday, Then he gets the others on Saturday's Tor shift and is told
it is Saturday's.

**FR23** Given Ben has four shifts, When he asks "alle meine Schichten", Then he
gets all four in date and time order.

**FR24** Given the message "wann muss ich morgen ran", When the bot reads it,
Then it answers with tomorrow's shifts; Given a message it cannot place, Then
it asks what was meant and changes nothing.

**FR25** Given Ben has Tor Sat 14–16, When he writes "ich will Tor am Samstag
mit Clara tauschen", Then the bot states the exact swap and asks Ben to
confirm.

**FR26** Given Ben confirms, When the request is sent, Then every chat
following Clara gets it with a yes/no question.

**FR27** Given Clara accepts, When the swap is applied, Then the sheet shows
Clara on Tor Sat 14–16 (and Ben on Clara's shift, for a swap) with nothing else
changed in the sheet, the bot's shifts match, and Ben, Clara and their
followers are told.

**FR28** Given Clara has not answered, When the earlier shift begins, Then the
request is dropped and Ben is told.

**FR29** Given the sheet changed so that Ben no longer has Tor Sat 14–16, When
Clara accepts, Then nothing is written, Ben and Clara are told, and the
operator gets a notice.

**FR30** Given a helper writes "English please", When they ask anything after,
Then answers are in English.

**FR31** Given a helper writes "hilfe", When the bot answers, Then the reply is
a few short lines with one example each.

**FR32** Given Ben writes "ich will raus", When he confirms, Then "Ben" can be
claimed by another chat and Ben's chat gets no more reminders.

**FR33** Given the last shift ends Sun 18:00, When the following Sunday 18:00
has passed, Then the bot holds no shifts, helpers, schedules or messages, the
operator has been told, the sheet is unchanged, and a chat that writes is asked
for the keyword as new.

## Open questions

None. The plan sheet's layout is not known yet (resolved 2026-11-25: work
starts without it), so the following holds until the real sheet arrives:

- Reading the plan (FR1–FR4) and writing a swap back (FR27, FR29) must work
  for the common layouts: one row per shift, a grid of days × chores with names
  in the cells, and either of these spread over several tabs.
- They are built and tested against sample sheets in those layouts. When the
  real sheet arrives, it is checked against FR1 and FR27 before the bot goes
  live, and any layout it uses beyond these is added then.
