# 010 – Festival shift reminders: notes

## 2026-11-26 – Validation after implementation (all 34 tasks done)

Checked by three fresh agents against spec.md, driving the bot end to end
(Flask `/internal/handle`, router `/webhook` with the bot as a real HTTP
server, loop step functions on a stepped clock, `FakeSheet` on all four
fixture layouts, the real local AI qwen3.6:35b for every free-text message).
Unit suites: MarstallwacheBot 344 OK, HouseBotRouter 35 OK. Scripts and
outputs were kept in the session scratchpad, not in the repo.

### Result per acceptance criterion

| FR | Result | Note |
|---|---|---|
| 1 | PASS | All 4 layouts: 13 shifts, each once, ordered; real AI layout detection exact on 2 fixtures (80–90 s each) |
| 2 | PASS | One operator notice naming the row; not repeated |
| 3 | PASS | Same-day move: one message to Anna and each follower, nobody else |
| 4 | PASS | Reminders continue from last good reading; exactly one operator notice per outage |
| 5 | PASS | Full router path |
| 6 | PASS | |
| 7 | PASS | See D1 (soft gate) |
| 8 | PASS | |
| 9 | PASS | |
| 10 | PASS | |
| 11 | PASS | |
| 12 | PASS | |
| 13 | PASS | See D9 (duplicate reminder for a shared shift) |
| 14 | PASS | |
| 15 | PARTIAL | Test sentence works 3/3; "eine halbe Stunde vorher" alone is "unclear" 3/3 although the bot's own example contains it (D4) |
| 16 | PARTIAL | Example only given while the schedule question is open; elsewhere the generic "nicht verstanden" (D5) |
| 17 | PASS | |
| 18 | PASS | On time to the second; no duplicate after restarts or a crash between queue and send |
| 19 | PASS | |
| 20 | PARTIAL | Next due reminder arrives after resume, but stale missed reminders arrive in a burst too (D6) |
| 21 | PASS | No unasked overview over 2.5 simulated days |
| 22 | PASS | |
| 23 | PASS | |
| 24 | PASS | |
| 25 | PASS | See D11 ("tauschen" drafted as a hand-over) |
| 26 | PASS | |
| 27 | PARTIAL | Normal cases pass on all 4 layouts (only swapped cells change); **bug B1** |
| 28 | PASS | |
| 29 | PASS | Operator notice depends on the `OPERATOR_CHAT` env var (D13) |
| 30 | PASS | |
| 31 | PASS | Borderline: 8 lines, last line has four examples |
| 32 | PASS | |
| 33 | PASS | See privacy note B2 and D16 |

NFRs: Separate bot, Reliability, Scale, Time zone, Timeliness PASS.
Privacy PARTIAL (B2). Out of scope (group chats, editing only by swap) PASS
apart from B1. Common layouts (Open questions): write-back verified on all four.

### Bugs (behaviour contradicts spec.md)

- **B1 – swap to someone already on the shift corrupts the sheet (FR27, FR29).**
  Handing Ben's Tor to Anna, who is already on it, writes `'Anna Müller, Anna
  Müller'` to the sheet, then `update_assignment_name` hits the UNIQUE
  constraint; the swap stays pending, nobody is told, the bot still has Ben.
  `swaps._write_back` writes the sheet before storage and has no guard.
- **B2 – purged data stays readable in the SQLite file (Privacy, FR33).** Rows
  are deleted, but the file still contains phone numbers, names and unsent
  texts (no `secure_delete` / `VACUUM`).

### Drift: code chose where spec.md is silent, or a decision made during the build

- D1 Keyword is a soft gate (user decision 2026-11-25): the picker shows
  "MarstallwacheBot", which contains the keyword, so typing it gets a chat in.
- D2 A chat that only follows (FR10 "follow instead") without its own name
  can't ask anything: every message is read as a name attempt.
- D3 A shift moved to another day or chore is announced as added + removed
  (two messages), not as moved.
- D4 Schedule phrases: "eine halbe Stunde vorher" alone not understood.
- D5 The FR16 example only appears inside the open schedule question.
- D6 Missed reminders are caught up late until the shift starts (after
  resume, downtime, late join).
- D7 Schedule limits: at most 4 rules, at most 48 h before; beyond that it
  counts as unclear. `describe` wording rough edges ("08:00 am Abend vorher",
  "1440 Minuten vorher"); a same-day clock rule after the start is silently
  skipped but repeated back.
- D8 Change notices only once a reading is stored (none on the first reading
  or after a purge); paused chats still get change notices.
- D9 A chat following two names on one shift gets two reminders for it.
- D10 Unfollow is immediate, without a confirm question (FR12 wording).
- D11 "tauschen" without naming the other's shift is drafted as a one-way
  hand-over; double booking (same time) is not checked; several open requests
  for one shift are allowed.
- D12 Late answers to a swap get "nicht verstanden" instead of `swap_gone`;
  a leaving requester's open requests expire silently.
- D13 Swap operator notices read `OPERATOR_CHAT` from the env, not
  `cfg.operator_chat`; failure text always says "Plan geändert" even on a
  write error.
- D14 Every applied swap changes the layout fingerprint and so triggers a
  slow thinking-mode layout detection inside `plan_lock`.
- D15 Intent AI timeout (60 s) gives "nicht verstanden" while the Mac mini is
  busy (about 20 % during validation with three validators sharing it).
- D16 After FR33 a writing chat gets the "not the keyword" refusal text
  instead of the FR6 greeting.
- D17 Operator notices mix English reasons / raw error strings into German text.
- D18 Layout detection runs with thinking on (reasoning "low", own 900 s
  timeout, one correction round; schema in the prompt because strict grammar
  plus thinking stalls Ollama). plan.md updated; spec.md does not mention it.
- D19 plan.md still lists help/language after the open dialogue; the code
  answers them first and keeps the dialogue.
- D20 tasks.md task 1 calls `FESTIVAL_KEYWORD` required; plan and code give
  it the default `Marstallwache`.

**spec.md is now stale on: what a follow-only chat (no own name) can do (D2),
how a move to another day/chore is announced (D3), catch-up of missed
reminders after pause/downtime (D6), schedule limits (D7), and the soft
keyword gate (D1). Update it before the next change to this feature.**

## 2026-11-27 – B1 and B2 fixed

- **B1:** a swap or hand-over that would put a name on a shift it is already on
  is refused while drafting ("Clara ist für diese Schicht schon eingeteilt" /
  "Du bist für diese Schicht von Clara schon eingeteilt"); such counter shifts
  are not offered. If the plan changes after the request, `_write_back` checks
  both the bot's reading and the sheet cell before writing; on a hit nothing is
  written, the swap is `failed`, both sides and the operator are told (FR29).
  The bot's renames now go in one transaction.
- **B2:** the database runs with `PRAGMA secure_delete = ON` and `purge_all`
  ends with `VACUUM`; a test checks the file holds no phone number, name or
  message text after the purge.

MarstallwacheBot suite: 351 OK.
