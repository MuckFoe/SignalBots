# 015 — Reading rental pages in tiers: tasks

Tasks 10 and 11 build on parts that spec 011 has not built yet: the `stays`
table, `stay_checker.py` and the `check` command. Per plan.md, tasks 1–9 come
before 011's tasks 5, 6, 10 and 16. Tasks 10 and 11 come after the 011 tasks
that create those parts.

## Waves

| Wave | Tasks | Why this order |
|---|---|---|
| 1 | 1, 3, 4, 5 — all `[P]` | Separate files with no shared code: reader opener, reader client, tables, operator alert |
| 2 | 2, 6 — all `[P]` | Reader ledger needs task 1's `browser` field. Tier choice needs task 4's tables |
| 3 | 7, 13 — all `[P]` | `read_stay` needs the client (3) and `plan_check` (6). The live check needs the finished reader (1, 2) |
| 4 | 8 | Tier-3 refusal, pause and resume extend task 7's `read_stay` and use task 5's alert |
| 5 | 9, 10 — all `[P]` | Admin CLI needs `resume` (8). Chat replies need `read_stay` outcomes (7) and 011's `check` |
| 6 | 11 | stay_checker uses the `asked_scope` columns and replies from task 10 |
| 7 | 12 | Spec and changelog text describe the finished behaviour |

## Checklist

- [x] **1** — `[P]` Page reader: `browser` field and Patchright opener
- [x] **2** — `[P]` Page reader: cap ledger `loads.json`
- [x] **3** — `[P]` `page_reader_client.py`: one load, mapped to `LoadResult`
- [x] **4** — `[P]` Storage: `reads` and `site_state` tables, cap counts, 30-day prune
- [x] **5** — `[P]` `operator_alert.py`: pause message by Signal and log
- [x] **6** — `[P]` `page_tiers.plan_check` and `next_slot`: tier choice and caps
- [x] **7** — `[P]` `page_tiers.read_stay`: API and ordinary tiers, sticky switch, record
- [x] **8** — Tier-3 refusal: day stop, FR11 pause, `resume`
- [x] **9** — `[P]` `reading_admin.py`: `log`, `status`, `resume`
- [ ] **10** — `[P]` `check` command: "comes later" and "can't check right now"
- [ ] **11** — stay_checker: cap-aware gap, postponed on-demand answers, stopped day
- [ ] **12** — Specs 011 and 009, CHANGELOG entry
- [x] **13** — `[P]` Operator setup and live tier-3 load on the Mac mini (by hand) — 2026-12-30: `ok` in 9 s, 401 without token, in `loads.json`; `RENTAL_OPERATOR_NUMBER` still unset

- [x] **W** — (added 2026-12-30) The watcher of spec 007 reads fewo-direkt through `read_stay`:
  `browser_sites.py`, `page_answers`, background loop in app.py, "comes later" / "can't check"
  replies for `add` and `check` (FR9, FR12, FR14 on the watcher). Tasks 10 and 11 still wait for
  011's stays.

## Tasks

### 1. `[P]` Page reader: `browser` field and Patchright opener

- **Plan:** `macmini/page-reader/reader.py` (second opener, `browser` field); `requirements.txt`, `README.md`; "Tier 3 browser rules". **Spec:** FR2, FR4.
- **Files:** `macmini/page-reader/reader.py`, `macmini/page-reader/requirements.txt`, `macmini/page-reader/README.md` (+ `test_reader.py`)
- **Depends on:** nothing
- **Do:** `POST /read` accepts `browser`: `"ordinary"` (default, Playwright, as today) or `"last_resort"` (Patchright, `channel="chrome"`, `headless=False`, no custom user agent, `locale="de-DE"`, fresh profile per load, optional cookies declined). Both go through the same `_load` page logic. Only the opener differs. Any other value → HTTP 400, nothing opened. Reply shape unchanged. Add `patchright` to the reader's `requirements.txt`. README: how tier 3 is installed. No proxy, no account, no CAPTCHA solving.
- **Acceptance:**
  - *FR2 — Given a site with no API access and no tier-3 period running, when a listing is checked, then the ordinary browser loads it.* A request without `browser` and with `"ordinary"` calls the Playwright opener. `trial.py`'s request shape still works (`test_trial.py` passes).
  - *FR4 — … the next scheduled check … uses the last-resort browser.* A request with `"last_resort"` calls the Patchright opener with the options above (checked with a fake opener). `"stealth"` gets 400 and no opener is called.

### 2. `[P]` Page reader: cap ledger `loads.json`

- **Plan:** `macmini/page-reader/reader.py` (own cap ledger); Contracts → Page reader. **Spec:** FR7, FR8, NFR "Home connection".
- **Files:** `macmini/page-reader/reader.py`, `macmini/page-reader/test_reader.py`
- **Depends on:** 1
- **Do:** Before opening, read `~/page-reader/loads.json` (site → list of `{at, browser}`, last 2 days kept). If the load would break FR7 (ordinary: last ordinary load on the site < 60 min ago) or FR8 (last resort: 6 today, Berlin day, or last one < 120 min ago), answer HTTP 429 `{"error": "cap", "next_at": "<ISO>"}` and open nothing. Otherwise write the entry *before* the load, then load. Site = host of the URL.
- **Acceptance:**
  - *FR7 — Given an ordinary-browser load on a site at 10:00, when another check of that site is due at 10:20, then it waits until 11:00 at the earliest.* 2nd ordinary request at 10:20 → 429 `cap`, `next_at` 11:00, opener not called.
  - *FR8 — Given 6 last-resort loads on a site today, when a seventh check is due, then it moves to the next day. Given a last-resort load at 08:00, a second one happens no earlier than 10:00.* 7th last-resort request → 429 `cap`. Request at 09:30 after one at 08:00 → 429, `next_at` 10:00. Opener not called in either case.
  - *NFR — caps hold across restarts.* A ledger written by one reader instance is honoured by a new instance on the same file.

### 3. `[P]` `page_reader_client.py`: one load, mapped to `LoadResult`

- **Plan:** `HouseRentalTracker/page_reader_client.py`; Contracts → `page_reader_client.py`. **Spec:** FR2, FR4.
- **Files:** `HouseRentalTracker/page_reader_client.py`, `HouseRentalTracker/test_page_reader_client.py`
- **Depends on:** nothing
- **Do:** `load(url, wait_for, browser, timeout=25) -> LoadResult` makes exactly one `POST /read` to the Mac mini (existing URL and token settings) with `browser` set. It never retries. Mapping: reader `outcome` ok → `'ok'` with `text`; reader refused (429/403 from the site or bot check) → `'refused'`; HTTP 429 `{"error": "cap"}` → `'capped'` with `next_at`; timeout, connection error, other HTTP error → `'error'`.
- **Acceptance:**
  - *FR4 — Given the ordinary browser gets a 429 from fewo-direkt … then no other load happens in that check.* A fake server answering "refused" gives `'refused'` after exactly one request.
  - The reader's own cap answer gives `'capped'` with the parsed `next_at`, never `'refused'` (plan: "never counted as a refusal by the site"). Timeout gives `'error'` after one request.

### 4. `[P]` Storage: `reads` and `site_state` tables, cap counts, 30-day prune

- **Plan:** `HouseRentalTracker/storage.py`; Data model. **Spec:** FR7, FR8, FR10, NFR "Home connection".
- **Files:** `HouseRentalTracker/storage.py`, `HouseRentalTracker/test_page_tiers.py` (storage part)
- **Depends on:** nothing
- **Do:** Create `reads` (with index `reads_site_at`) and `site_state` exactly as in plan.md. 011's `page_loads` is not created (011 task 5 uses `reads` instead). Methods: add a `reads` row; get and update `site_state` for a site; last load time per site and tier; count loads per site, tier and Berlin day (`loaded = 1` only); distinct Berlin days with a tier-3 `refused` row since a time; delete `reads` rows older than 30 days.
- **Acceptance:**
  - *FR10 — the record shows each check's time, listing and tier, and any refusal or postponement.* A written row reads back with `at`, `site`, `listing_id`, `tier`, `outcome`, `not_before`.
  - *NFR — caps hold across restarts.* Counts and last-load times written through one `Storage` are the same through a new `Storage` on the same file. Rows with `loaded = 0` don't count.
  - A row 31 days old is gone after the prune, and one 29 days old stays.

### 5. `[P]` `operator_alert.py`: pause message by Signal and log

- **Plan:** `HouseRentalTracker/operator_alert.py`; Contracts → `operator_alert.py`. **Spec:** FR11.
- **Files:** `HouseRentalTracker/operator_alert.py`, `HouseRentalTracker/test_operator_alert.py`, `HouseRentalTracker/app.py` (start-up warning)
- **Depends on:** nothing
- **Do:** `site_paused(site, refusal_days, client, now)` builds one German text naming the site, the refusal days and the resume command (`docker compose exec rentals python reading_admin.py resume <site>`). It sends it to `RENTAL_OPERATOR_NUMBER` through `SignalClient.send_message` and logs the same text at `WARNING`. If the setting is missing, it only logs. `app.py` warns once at start when the setting is missing.
- **Acceptance:**
  - *FR11 — The operator gets a Signal message naming fewo-direkt and the three refusals, and the log has the same entry.* With a fake client and Mon/Wed/Fri dates: one `send_message` to the configured number, text contains `fewo-direkt.de` and the three dates. The `WARNING` log record has the same text.
  - Without `RENTAL_OPERATOR_NUMBER`: no send, the log entry is still written.

### 6. `[P]` `page_tiers.plan_check` and `next_slot`: tier choice and caps

- **Plan:** `HouseRentalTracker/page_tiers.py`; Contracts → `Plan`, `plan_check`, `next_slot`, "FR7/FR8 rules"; "Time". **Spec:** FR1, FR2, FR4, FR6, FR7, FR8, FR9, FR12.
- **Files:** `HouseRentalTracker/page_tiers.py`, `HouseRentalTracker/test_page_tiers.py`
- **Depends on:** 4
- **Do:** `Plan(action, not_before)` and `plan_check(storage, site, has_api, now)` in this order: paused → `'paused'`; `has_api` → `'api'`; `stopped_day` = today → `'wait'` until next day 07:00; `tier3_until > now` → `'last_resort'` if FR8 allows, else `'wait'`; else `'ordinary'` if FR7 allows, else `'wait'`. `next_slot(storage, site, now)`: earliest time the site's current tier may load, inside 07:00–23:00 Berlin, else the next day at 07:00. Clock passed in.
- **Acceptance:**
  - *FR1 — Given a site with an official API the bot has access to … then availability and price come from the API.* `has_api=True` → `'api'`.
  - *FR2 — Given a site with no API access and no tier-3 period running, when a listing is checked, then the ordinary browser loads it.* Empty `site_state` → `'ordinary'`.
  - *FR7 — Given an ordinary-browser load on a site at 10:00, when another check of that site is due at 10:20, then it waits until 11:00 at the earliest.* → `'wait'`, `not_before` 11:00.
  - *FR8 — Given 6 last-resort loads on a site today, when a seventh check is due, then it moves to the next day. Given a last-resort load at 08:00, a second one happens no earlier than 10:00.* → `'wait'` with next day 07:00, and `'wait'` with 10:00. Same result through a new `Storage` on the same file.
  - *FR6 — when more fewo-direkt checks are due that day, then none of them loads a page.* `stopped_day` today → `'wait'`, `next_slot` = next day 07:00.
  - A slot that would fall after 23:00 moves to the next day 07:00.

### 7. `[P]` `page_tiers.read_stay`: API and ordinary tiers, sticky switch, record

- **Plan:** `HouseRentalTracker/page_tiers.py`; Contracts → `read_stay`, `StayAnswer`, "State changes in `read_stay`" (tier 1, tier 2, `wait`, paused rows); "Tier 1". **Spec:** FR1, FR2, FR3, FR4, FR5, FR9, FR10, FR12, FR14.
- **Files:** `HouseRentalTracker/page_tiers.py`, `HouseRentalTracker/test_page_tiers.py`
- **Depends on:** 3, 6
- **Do:** `StayAnswer` with `state` (`'free' | 'not_free' | 'unknown'`), `outcome` (`'answered' | 'unclear' | 'refused' | 'failed' | 'postponed' | 'paused'`), `not_before`, and no field naming the tier. 011's code imports it from here. Adapters get an optional `api_reader` (`None` for fewo-direkt). `read_stay(storage, adapter, listing, check_in, nights, now, on_demand=False)` runs `plan_check`, does at most one API call or one load, writes exactly one `reads` row, and applies: tier 1 error → `failed`, no browser; tier 2 refused → `tier3_until = now + 7 d`, `refused`, no retry; tier 2 load when `tier3_until` has passed → clear it; `wait` or reader `'capped'` → `postponed` row with `not_before`; paused → `paused` row, no load. Tier 3 loads are recorded here too. Tier-3 refusal handling comes in task 8.
- **Acceptance:**
  - *AC1 — Given a site with an official API the bot has access to, when the nightly check reads one of its listings, then availability and price come from the API and the page reader is not called.* Fake API + fake reader client: answer from API, client call count 0, row `tier=1`.
  - *AC3 — Given a site with API access, when the API answers with an error, then the check is "failed", no browser load happens, and the next scheduled check uses the API again.*
  - *AC4 — Given the ordinary browser gets a 429 from fewo-direkt at 10:00, when that check ends, then no other load happens in that check. The next scheduled check of a fewo-direkt listing uses the last-resort browser, and so does every one in the following 7 days.* One client call in the refused check. The next check and one on day 6 call the client with `browser="last_resort"`.
  - *AC5 — Given fewo-direkt was switched to the last-resort browser on day 1, when a check runs on day 8, then the ordinary browser is used. If that is refused, the last-resort browser is used from the next check on, for another 7 days.*
  - *AC7 (via `read_stay`)* — check at 10:20 after an ordinary load at 10:00 → `postponed`, `not_before` 11:00, client not called, row `loaded=0`.
  - *AC14 — Given the same listing is answered once by the API and once by the last-resort browser … both messages look the same.* The two `StayAnswer`s for the same data are equal.
  - *FR10* — every call above leaves exactly one `reads` row with time, listing, tier (or NULL) and outcome.

### 8. Tier-3 refusal: day stop, FR11 pause, `resume`

- **Plan:** `HouseRentalTracker/page_tiers.py`; "State changes in `read_stay`" (tier 3 refused row), `resume`. **Spec:** FR6, FR11, FR12, FR13.
- **Files:** `HouseRentalTracker/page_tiers.py`, `HouseRentalTracker/test_page_tiers.py`
- **Depends on:** 5, 7
- **Do:** In `read_stay`, tier 3 refused → `stopped_day = today` (Berlin), outcome `refused`. Then count distinct Berlin days with a tier-3 refusal since `max(now − 7 d, resumed_at)`. At 3 or more, set `paused_at` and `paused_note`, and call `operator_alert.site_paused(site, days, client, now)` once. `resume(storage, site, now)` clears `paused_at`, `tier3_until` and `stopped_day`, and sets `resumed_at`.
- **Acceptance:**
  - *AC6 — Given the last-resort browser is refused by fewo-direkt at 14:00, when more fewo-direkt checks are due that day, then none of them loads a page.* Later calls that day: client not called. `next_slot` = next day 07:00. (The "refused" row and the move to tomorrow for due exact watches are task 11.)
  - *AC11 — Given the last-resort browser was refused by fewo-direkt on Monday, Wednesday and Friday of one week, when Friday's refusal happens, then fewo-direkt is paused. The operator gets a Signal message naming fewo-direkt and the three refusals, and the log has the same entry.* Fake Signal client gets exactly one message. Mon/Wed only → not paused, no message.
  - *FR12 — WHILE a site is paused, THE SYSTEM SHALL make no loads on it.* After the pause, `read_stay` returns `paused` with no client call.
  - *AC13 — Given fewo-direkt is paused, when the operator lifts the pause, then the next check uses the ordinary browser.* Plus: one tier-3 refusal right after resuming doesn't pause again.

### 9. `[P]` `reading_admin.py`: `log`, `status`, `resume`

- **Plan:** `HouseRentalTracker/reading_admin.py`; Contracts → `reading_admin.py`. **Spec:** FR10, FR13.
- **Files:** `HouseRentalTracker/reading_admin.py`, `HouseRentalTracker/test_reading_admin.py`
- **Depends on:** 8
- **Do:** CLI run as `docker compose exec rentals python reading_admin.py …`. `log [--site S] [--days N]`: one line per `reads` row with time (Berlin), listing name, stay, tier, outcome, `not_before`. `status`: per site, the tier in use, `tier3_until`, loads today per tier, stopped or paused. `resume <site>`: calls `page_tiers.resume`.
- **Acceptance:**
  - *AC10 — Given three checks were answered by the API, the ordinary browser and the last-resort browser, when the operator reads the record, then it shows each check's time, listing and tier, and any refusal or postponement.* After those three plus one postponed row, `log` prints four lines with Berlin time, listing name, tier 1/2/3 and outcome, and the postponed line shows `not_before`. `--site` and `--days` filter.
  - *AC13 — … when the operator lifts the pause, then the next check uses the ordinary browser.* `resume fewo-direkt.de` on a paused site → `status` shows it unpaused on the ordinary tier.

### 10. `[P]` `check` command: "comes later" and "can't check right now"

- **Plan:** `HouseRentalTracker/commands.py`, `HouseRentalTracker/storage.py` (`stays.asked_scope`, `asked_at`); "Chat texts"; "Behaviour on top of 011" (on-demand `check`). **Spec:** FR9, FR12, FR14.
- **Files:** `HouseRentalTracker/commands.py`, `HouseRentalTracker/storage.py`, `HouseRentalTracker/test_page_tiers.py` (or 011's command tests)
- **Depends on:** 7, and 011's `stays` table and `check` command
- **Do:** Add `asked_scope TEXT, asked_at TEXT` to `stays`. `check` calls `read_stay(..., on_demand=True)`. On `postponed`: set `asked_scope`/`asked_at`, reply (de/en) "I can't load that page right now. I'll send you the answer around HH:MM." with `not_before` in Berlin time. On `paused`: reply "I can't check <site> right now. Here is the link: <url>." Otherwise reuse 011's check reply. No text names a tier.
- **Acceptance:**
  - *AC9 (first half) — Given a person asks for a check now and the site's next free slot is in 40 minutes, when the bot answers, then it says the answer comes later.* Reply has the FR9 text with the slot time, and the stay has `asked_scope` set.
  - *AC12 — Given fewo-direkt is paused, when a chat asks about a fewo-direkt listing, then no load happens, and the reply says it can't be checked right now and gives the link.* Fake client not called. Reply has the FR12 text and the listing URL, in de and en.
  - *AC14 — … neither mentions how it was read.* Replies from an API answer and a last-resort answer for the same data are identical, and no reply in de or en contains "API", "browser", "Browser" or "tier"/"Stufe".

### 11. stay_checker: cap-aware gap, postponed on-demand answers, stopped day

- **Plan:** "Behaviour on top of 011" (stay_checker's gap, on-demand, exact watches due today); `next_slot`. **Spec:** FR6, FR7, FR8, FR9.
- **Files:** `HouseRentalTracker/stay_checker.py`, its 011 test file
- **Depends on:** 10, and 011's `stay_checker.py`
- **Do:** Gap = `max(next_slot(site, now), 011 gap)`. 011's random 0.5–1.5 spread never undercuts a cap. A stay with `asked_scope` set goes first at its `not_before`. When it is answered, send 011's check reply to `asked_scope` and clear both columns. Exact watches due today on a site with `stopped_day` = today get a `refused` row and move to tomorrow. Rough-watch stays just wait.
- **Acceptance:**
  - *AC9 (second half) — It sends the answer after the load in 40 minutes.* Stepped clock + stay_checker tick at +40 min → one load, the answer sent to the asking chat, `asked_scope` cleared. A tick at +20 min loads nothing.
  - *AC6 — … Each is reported "refused" and moved to the next day.* Exact watch due at 16:00 after a tier-3 refusal at 14:00 → `refused` row, no load, next due tomorrow.
  - *FR7/FR8 — caps* — with the spread at its lowest (0.5), the next load is never before `next_slot`.

### 12. Specs 011 and 009, CHANGELOG entry

- **Plan:** Rollout step 3; "Conflicts with 011". **Spec:** FR4, FR6, FR9, FR12 (texts), FR14.
- **Files:** `specs/011-rental-rough-period-watch/spec.md` (and its notes.md), `specs/009-operations/spec.md`, `CHANGELOG.md`
- **Depends on:** 1–11
- **Do:** 011: the "no stealth" rule now covers tiers 1–2 only. Refusal handling and pace per 015 ("`refused` closes the site until tomorrow" replaced by FR4/FR6). Full-check estimate divides by 16, or by 6 on tier 3. Reword task 3's go rule. 009: page reader `browser` field, ledger, `RENTAL_OPERATOR_NUMBER` and operator alert, `reading_admin.py`. `CHANGELOG.md` entry with `rentals-de` and `rentals-en` blocks for the two new replies, written for the chat. Technical notes under "Under the hood". Commit together with the code. Deploy and broadcast go with 011's release.
- **Acceptance:**
  - *FR14 — Messages to chats never mention the tier.* The `rentals-de`/`rentals-en` blocks describe "answer comes later" and "can't check right now, here's the link" without naming tiers or browsers.
  - Specs 011 and 009 say nothing that contradicts FR4–FR8. `python broadcast_changelog.py` (dry run) shows the rentals texts only.

### 13. `[P]` Operator setup and live tier-3 load on the Mac mini (by hand)

- **Plan:** Rollout step 1; Test strategy "Live check before release". **Spec:** FR4, NFR "Visible browser", NFR "Access".
- **Files:** none in the repo (the mini's reader env, its LaunchAgent, the server's `.env`, done by the operator)
- **Depends on:** 1, 2
- **Do:** Operator: `uv pip install patchright` in the reader's env on the mini, restart the LaunchAgent, add `RENTAL_OPERATOR_NUMBER` to the server's `.env`. Then make one `"browser": "last_resort"` load of a fewo-direkt stay through the reader with its token, from the home network.
- **Acceptance:**
  - *NFR Visible browser — tiers 2 and 3 open a visible browser window.* The load opens a normal-looking Chrome window in the logged-in desktop session, and the reply is `ok` or `refused` (not an error).
  - *NFR Access* — the reader still refuses a request without the token. Nothing new listens on the mini.
  - The load shows up in `~/page-reader/loads.json`.
