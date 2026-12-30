# 015 – Reading rental pages in tiers: official API, ordinary browser, last-resort browser

Builds on spec 011 (rough-period watch). It changes one rule from 011's
notes.md, the fixed limit "no solving or evading of bot checks, no stealth":
from now on that holds for tiers 1 and 2 only. Tier 3 is a deliberate
exception the operator decided on 2026-12-30, and it is fenced in by the caps
below. Everything else in 011 still holds.

## Problem / Why

The rental bot has to read availability and price for the houses a chat
watches. fewo-direkt's bot protection refuses the ordinary browser after a few
loads. Both completed trials on the Mac mini were stopped by HTTP 429 within
three loads (2026-12-29: at load 3 and at load 2). Without a reading that gets
through, the watch from spec 011 cannot work. The bot should always use the
gentlest way that works. That means an official interface first, then an
ordinary, undisguised browser, and a browser made to pass bot checks only as a
last resort, kept slow and capped so the risk to the home connection stays
small.

## Users

- **People in chats that use the rental bot.** They want correct availability
  and prices for their watched houses, and they don't care how the bot got
  them.
- **The operator.** Runs the Mac mini and the bots. They want to see which way
  each answer came, and they want to be told when a site keeps refusing.

## Terms

- **Site:** a rental website the bot reads, such as fewo-direkt.
- **Tier 1, official API:** an interface the site's owner offers and the bot
  has access to.
- **Tier 2, ordinary browser:** a normal browser in a visible window, used as
  it is, with no disguise. Today's page reader on the Mac mini is tier 2.
- **Tier 3, last-resort browser:** a browser built to pass bot checks.
- **Load:** one page opened by a browser tier.
- **Refusal:** the site answers the bot's data requests with "too many
  requests" or "forbidden", or shows a bot check instead of the page.

## Functional requirements

- **FR1** WHEN the bot needs availability or price for a listing, and the site
  has an official API the bot has access to, THE SYSTEM SHALL read it through
  that API and load no page.
- **FR2** WHEN a site has no official API the bot has access to, THE SYSTEM
  SHALL read the listing with the ordinary browser, unless FR4 puts that site
  on the last-resort browser.
- **FR3** WHEN the official API fails for one check (error or no answer), THE
  SYSTEM SHALL treat that check as failed and SHALL NOT fall back to a browser
  for it. The API is tried again at the next scheduled check.
- **FR4** WHEN the ordinary browser is refused by a site, THE SYSTEM SHALL read
  that site with the last-resort browser from its next scheduled check on, for
  7 days. It SHALL NOT switch within the same check, and SHALL NOT retry the
  refused load.
- **FR5** WHEN the 7 days of FR4 are over, THE SYSTEM SHALL read that site with
  the ordinary browser again. A new refusal starts a new 7 days.
- **FR6** WHEN the last-resort browser is refused by a site, THE SYSTEM SHALL
  make no further load on that site for the rest of that day, and SHALL report
  the affected checks as "refused".
- **FR7** THE SYSTEM SHALL make at most one ordinary-browser load per site per
  hour.
- **FR8** THE SYSTEM SHALL make at most 6 last-resort-browser loads per site
  per day, at least 2 hours apart.
- **FR9** WHEN a check can't run because of a cap (FR7, FR8) or a stop (FR6),
  THE SYSTEM SHALL move it to the next allowed time. If none is left that day,
  it moves to the next day. It SHALL tell a person who asked for the check on
  demand that the answer comes later.
- **FR10** THE SYSTEM SHALL record, for every check, which tier answered (or
  that it was refused, failed or postponed), with the time. The operator can
  read this record.
- **FR11** WHEN a site has refused the last-resort browser on 3 different days
  within 7 days, THE SYSTEM SHALL pause all reading of that site, send the
  operator a Signal message naming the site and the refusals, and write the
  same to the log.
- **FR12** WHILE a site is paused (FR11), THE SYSTEM SHALL make no loads on it,
  and SHALL tell a chat that asks about one of its listings that it can't
  check that site right now, and show the link instead.
- **FR13** WHEN the operator lifts the pause on a site, THE SYSTEM SHALL read
  it with the ordinary browser again.
- **FR14** THE SYSTEM SHALL give the rest of the bot the same answer, whatever
  tier gave it: availability, price, or "refused", "failed" or "postponed".
  Messages to chats never mention the tier.

## Non-functional requirements

- **Home connection:** both browser tiers run on the Mac mini, from the home
  connection. The caps in FR7 and FR8 are hard limits that hold across
  restarts, and no tier retries in a loop.
- **Access:** the browser tiers are reached only through the Mac mini's
  existing token-protected page reader. Nothing new is reachable from outside
  the home network.
- **Visible browser:** tiers 2 and 3 open a visible browser window. So they
  need the Mac mini's logged-in desktop session, not a background service.
- **Pace over speed:** an on-demand check may wait for a free slot (FR9). A
  correct "later" is better than an extra load.
- **Accepted risk:** the operator accepts that tier 3 may get the home IP
  blocked by fewo-direkt and other sites of its group, including for booking
  by hand.

## Out of scope

- Proxies, VPNs, or reading from any other IP address.
- Logging in to an account on a site.
- Calling a site's private, internal interface directly outside a browser.
- Solving CAPTCHAs or other bot checks that need an answer.
- Applying for official API access. That's a separate step the operator does
  by hand; FR1 just uses access once it exists.
- Sites other than the ones the rental bot already reads.

## Acceptance criteria

**AC1 (FR1)** Given a site with an official API the bot has access to, when the
nightly check reads one of its listings, then availability and price come from
the API and the page reader is not called.

**AC2 (FR2)** Given a site with no API access and no tier-3 period running,
when a listing is checked, then the ordinary browser loads it.

**AC3 (FR3)** Given a site with API access, when the API answers with an error,
then the check is "failed", no browser load happens, and the next scheduled
check uses the API again.

**AC4 (FR4)** Given the ordinary browser gets a 429 from fewo-direkt at 10:00,
when that check ends, then no other load happens in that check. The next
scheduled check of a fewo-direkt listing uses the last-resort browser, and so
does every one in the following 7 days.

**AC5 (FR5)** Given fewo-direkt was switched to the last-resort browser on day
1, when a check runs on day 8, then the ordinary browser is used. If that is
refused, the last-resort browser is used from the next check on, for another
7 days.

**AC6 (FR6)** Given the last-resort browser is refused by fewo-direkt at 14:00,
when more fewo-direkt checks are due that day, then none of them loads a page.
Each is reported "refused" and moved to the next day.

**AC7 (FR7)** Given an ordinary-browser load on a site at 10:00, when another
check of that site is due at 10:20, then it waits until 11:00 at the earliest.

**AC8 (FR8)** Given 6 last-resort loads on a site today, when a seventh check
is due, then it moves to the next day. Given a last-resort load at 08:00, a
second one happens no earlier than 10:00.

**AC9 (FR9)** Given a person asks for a check now and the site's next free
slot is in 40 minutes, when the bot answers, then it says the answer comes
later. It sends the answer after the load in 40 minutes.

**AC10 (FR10)** Given three checks were answered by the API, the ordinary
browser and the last-resort browser, when the operator reads the record, then
it shows each check's time, listing and tier, and any refusal or postponement.

**AC11 (FR11)** Given the last-resort browser was refused by fewo-direkt on
Monday, Wednesday and Friday of one week, when Friday's refusal happens, then
fewo-direkt is paused. The operator gets a Signal message naming fewo-direkt
and the three refusals, and the log has the same entry.

**AC12 (FR12)** Given fewo-direkt is paused, when a chat asks about a
fewo-direkt listing, then no load happens, and the reply says it can't be
checked right now and gives the link.

**AC13 (FR13)** Given fewo-direkt is paused, when the operator lifts the pause,
then the next check uses the ordinary browser.

**AC14 (FR14)** Given the same listing is answered once by the API and once by
the last-resort browser, when the bot reports to the chat, then both messages
look the same and neither mentions how it was read.

## Open questions

None. Decided by the operator on 2026-12-30: sticky fallback for 7 days;
tier 2 is the visible, undisguised Chrome; home-IP risk accepted with a
tier-3 cap of 6 loads per site per day, 2 hours apart; repeated refusals go to
the operator by Signal and log; write the spec now. The result of the hourly
trial (fourth run, ends 2026-12-31) is added to notes.md as evidence for
tier 2 when it ends.
