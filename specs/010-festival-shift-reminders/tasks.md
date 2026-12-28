# 010 — Festival shift reminders: tasks

Built from [plan.md](plan.md) and [spec.md](spec.md). All new bot code lives in
`MarstallwacheBot/`; tests are `test_*.py` there (or in `HouseBotRouter/` for
the router), stdlib `unittest` only, Python 3.10 or newer, no 3.11+ syntax.

## Waves

| Wave | Tasks | Why this order |
|---|---|---|
| 1 | 1, 2, 3, 4, 5, 6, 7, 8, 9, 10 — all `[P]` | Leaf modules and fixtures with no dependency on each other: config/clock, texts, name matching, reminder rules, LLM client, sheet client + test doubles, layout fixtures, Google login, copied senders, router pure functions |
| 2 | 11, 12, 13, 14, 15 — all `[P]` | Need only wave 1: parser (fixtures), layout detection (LLM + fixtures), intents (rules + LLM), router wiring (pure functions), container files (requirements) |
| 3 | 16, 17, 18, 19 — all `[P]` | Storage needs the `Shift` type from the parser; the layout eval needs `layout.py`; deploy needs the compose service; spec 001 needs the router change |
| 4 | 20, 21, 22, 23, 24 — all `[P]` | Everything here sits on storage; each touches its own module (`plan_sync`, `reminders`, `dialogue`, `swaps`, broadcast script) |
| 5 | 25, 26, 27, 28 — all `[P]` | Purge extends plan_sync; swap answers extend swaps and hook expiry into the reminder loop; households extend dialogue; spec 009 describes the finished operator side |
| 6 | 29 | Second `dialogue.py` slice (reminder schedules); same file as 27 |
| 7 | 30 | Third `dialogue.py` slice (questions); same file |
| 8 | 31 | Fourth `dialogue.py` slice (help, language, leave); same file |
| 9 | 32 | Swap dialogue needs swap answers (26) and the dialogue skeleton |
| 10 | 33 | `app.py` wires every module and loop together |
| 11 | 34 | Release bookkeeping (CLAUDE.md bot list, first CHANGELOG entry) once the bot exists |

## Checklist

- [x] **1** — `[P]` Scaffold: config, clock, requirements
- [x] **2** — `[P]` All user-facing texts (`texts.py`), de and en
- [x] **3** — `[P]` Plan-name matching (`names.py`)
- [x] **4** — `[P]` Reminder rules (`schedule.py`)
- [x] **5** — `[P]` Local LLM client (`llm.py`)
- [x] **6** — `[P]` Google Sheet client and test doubles
- [x] **7** — `[P]` Sample sheet fixtures for the four layouts
- [x] **8** — `[P]` Operator Google login script
- [x] **9** — `[P]` Copy Signal and WhatsApp senders
- [x] **10** — `[P]` Router: keyword, pickable jobs, new-chat route
- [x] **11** — `[P]` Plan parser (`plan_parse.py`)
- [x] **12** — `[P]` Layout detection and validation (`layout.py`)
- [x] **13** — `[P]` Intents: short commands and LLM interpretation
- [x] **14** — `[P]` Router: wire the festival job into app and job switch
- [x] **15** — `[P]` Dockerfile, compose service, secrets ignore
- [x] **16** — `[P]` Storage (`storage.py`)
- [x] **17** — `[P]` Live layout eval script
- [x] **18** — `[P]` Deploy script learns the new service
- [x] **19** — `[P]` Spec 001 (bot router) update
- [x] **20** — `[P]` Plan sync: reading, diff, change and operator notices
- [x] **21** — `[P]` Reminder loop (`reminders.py`)
- [x] **22** — `[P]` Dialogue skeleton: joining and claiming a name
- [x] **23** — `[P]` Swaps: draft and request
- [x] **24** — `[P]` Broadcast script learns the new bot
- [x] **25** — `[P]` Festival end: purge
- [x] **26** — `[P]` Swaps: answer, write-back, expiry
- [x] **27** — `[P]` Dialogue: households (follow, unfollow)
- [x] **28** — `[P]` Spec 009 (operations) update
- [x] **29** — Dialogue: reminder schedules, pause, resume
- [x] **30** — Dialogue: questions (today, day, all, partners, unclear)
- [x] **31** — Dialogue: help, language, leave
- [x] **32** — Dialogue: swap flow and answering requests
- [x] **33** — Flask app, endpoints and the three loops
- [x] **34** — CLAUDE.md bot list and first CHANGELOG entry

## Tasks

### 1. `[P]` Scaffold: config, clock, requirements

- **Plan:** MarstallwacheBot modules `config.py`, `clock.py`; Operator side `requirements.txt`; Configuration (env). **Spec:** Time zone NFR, Separate bot NFR.
- **Files:** `MarstallwacheBot/config.py`, `MarstallwacheBot/clock.py`, `MarstallwacheBot/requirements.txt` (+ `test_config.py`)
- **Depends on:** nothing
- **Do:** `Config` frozen dataclass read once from env with the defaults in the plan's Configuration table (`FESTIVAL_KEYWORD`, `FESTIVAL_SHEET_ID` and `OPERATOR_CHAT` required, `GOOGLE_TOKEN_FILE`, `FESTIVAL_TZ`, `PLAN_POLL_MINUTES`, `LLM_BASE_URL`, `LLM_MODEL`, `FESTIVAL_LLM_TIMEOUT_SECONDS`, `DATABASE_PATH`). `clock.now()` returns an aware datetime in `FESTIVAL_TZ`; tests can replace it. `requirements.txt`: `Flask`, `requests`, `python-dotenv`, `google-auth>=2.30`, `tzdata`.
- **Acceptance:**
  - *Time zone NFR — all times are festival local time.* `clock.now()` is aware and its `tzinfo` is `Europe/Berlin` by default, `FESTIVAL_TZ` overrides it.
  - Missing `FESTIVAL_SHEET_ID` or `OPERATOR_CHAT` raises a clear error; every other key takes the plan's default.

### 2. `[P]` All user-facing texts (`texts.py`), de and en

- **Plan:** `texts.py` — every user-facing text, `de` and `en`, one key each. **Spec:** FR30, FR31, Ease of use NFR, Privacy NFR.
- **Files:** `MarstallwacheBot/texts.py`, `MarstallwacheBot/test_texts.py`
- **Depends on:** nothing
- **Do:** `TEXTS = {"de": {...}, "en": {...}}` and `t(key, language, **fields)`. Keys for every flow in the plan: greeting + keyword question, keyword refusal, accepted + name question, name candidates (numbered), "Bist du …?", name taken + follow offer, claimed + shift list + reminder question (mentions the 60-minute default), follow/unfollow confirm and done, cannot unfollow own name, schedule echo + confirm, schedule not understood (one example), schedule stored, pause/resume, reminder (own and "<name>'s shift"), change notices added/removed/moved (own and other's), today/day/all lists, no shifts, partners ("for Saturday's Tor …"), unclear ask-back, help (≤ 8 lines, one example each), language switched, leave confirm and done, swap/hand-over statement + confirm, swap request yes/no, swap open-request list, swap applied, declined, expired, failed, operator notices (unreadable rows, plan unreachable, Google login needed, swap failed, purged).
- **Acceptance:**
  - *FR30 — Given a helper writes "English please", When they ask anything after, Then answers are in English.* Every key exists in both `de` and `en` with the same placeholders.
  - *FR31 — Given a helper writes "hilfe", When the bot answers, Then the reply is a few short lines with one example each.* The help text is ≤ 8 lines in both languages and each line contains an example.
  - *Privacy NFR — helpers never see other helpers' phone numbers.* No template has a placeholder for a phone number, target or chat id.

### 3. `[P]` Plan-name matching (`names.py`)

- **Plan:** `names.py` — fuzzy matching of plan names (no LLM). **Spec:** FR8, FR11, FR25.
- **Files:** `MarstallwacheBot/names.py`, `MarstallwacheBot/test_names.py`
- **Depends on:** nothing
- **Do:** `fold(text)` (casefold, ä→ae ö→oe ü→ue ß→ss, collapse spaces). `match(query, plan_names) -> list[str]`: `[]` none, `[x]` one clear hit, several = candidates best first. Exact folded match > first-name match > `difflib` ratio ≥ 0.8 on full name or first name.
- **Acceptance:**
  - *FR8 — Given plan names "Anna Müller" and "Anna Schmidt", When an accepted chat writes "anna", Then the bot offers both as "1" and "2"; When it writes "Ana Mueller", Then the bot asks "Bist du Anna Müller?".* `match("anna", …)` returns both; `match("Ana Mueller", …)` returns `["Anna Müller"]`.
  - Different capitalisation and a typo in a first name still match; an unrelated word returns `[]`.

### 4. `[P]` Reminder rules (`schedule.py`)

- **Plan:** `schedule.py`; Reminder rules. **Spec:** FR15, FR17, FR18, FR19.
- **Files:** `MarstallwacheBot/schedule.py`, `MarstallwacheBot/test_schedule.py`
- **Depends on:** nothing
- **Do:** `validate(rules)` (kinds `before` with `minutes` 1–2880, `clock` with `day` `before|same` and `time` `HH:MM`; at most 4 rules; duplicates removed; anything else → `None`). `describe(rules, language)`. `due_times(rules, shift_start)`, skipping a rule whose due time is at or after the start. `DEFAULT_RULES = [{"kind":"before","minutes":60}]`.
- **Acceptance:**
  - *FR15 — … it repeats "20:00 the evening before and 30 minutes before" in plain words …* `describe([clock before 20:00, before 30], "de")` gives "20:00 am Abend vorher und 30 Minuten vorher" and the English equivalent for `en`.
  - *FR18 — rules 20:00 the evening before and 30 minutes before, Tor Sat 14:00* → `due_times` gives Fri 20:00 and Sat 13:30.
  - *FR17* — `DEFAULT_RULES` with a 14:00 start gives 13:00.
  - Five rules, `minutes: 0`, `time: "25:00"` or an unknown kind → `None`; duplicates are removed.

### 5. `[P]` Local LLM client (`llm.py`)

- **Plan:** `llm.py` — OpenAI-compatible `/chat/completions`, strict `json_schema`, `temperature 0`, thinking off, fails open. **Spec:** FR1, FR15, FR24, Privacy NFR.
- **Files:** `MarstallwacheBot/llm.py`, `MarstallwacheBot/test_llm.py`
- **Depends on:** nothing
- **Do:** `LlmClient(base_url, model, timeout).complete_json(messages, schema, name) -> dict | None`. Talks only to `base_url`. Timeout, HTTP error, non-JSON or a reply that does not fit the schema's required keys → `None`.
- **Acceptance:**
  - *Privacy NFR — interpreted by the local AI only.* The request goes to `<base_url>/chat/completions` only, with `response_format` `json_schema` strict and `temperature: 0` (checked with a patched `requests.post`).
  - A good reply returns the parsed dict; timeout, 500, or invalid JSON returns `None` without raising.

### 6. `[P]` Google Sheet client and test doubles

- **Plan:** `sheets.py` (`SheetClient`, `GoogleSheetClient`, `SheetError`, `SheetAuthError`); Test strategy `FakeSheet`, `FakeLlm`. **Spec:** FR1, FR4, FR27, FR29.
- **Files:** `MarstallwacheBot/sheets.py`, `MarstallwacheBot/testing_fakes.py`, `MarstallwacheBot/test_sheets.py`
- **Depends on:** nothing
- **Do:** `GoogleSheetClient(sheet_id, token_file)` with `read_all()` (`spreadsheets.get?fields=sheets.properties.title` + `values:batchGet` FORMATTED_VALUE), `read_cells(refs)`, `write_cells(values)` (one `values:batchUpdate`, RAW), authorized-user credentials + `AuthorizedSession`, scope `spreadsheets`. Errors → `SheetError`; refused refresh → `SheetAuthError`. `FakeSheet` (tabs in memory, records `write_cells`, can fail or change between calls) and `FakeLlm` (canned JSON per call, can return `None`) for all later tests.
- **Acceptance:**
  - *FR27 — the swap is written … with nothing else changed in the sheet.* `write_cells` sends exactly one `batchUpdate` request with only the given cells (patched session).
  - *FR4 — the plan cannot be reached.* A network error raises `SheetError`; a refused token refresh raises `SheetAuthError`.
  - `FakeSheet` returns its tabs, records writes, and raises `SheetError` when set to fail.

### 7. `[P]` Sample sheet fixtures for the four layouts

- **Plan:** Test strategy — Fixtures. **Spec:** FR1, FR2, Open questions (common layouts).
- **Files:** `MarstallwacheBot/fixtures/rows_one_tab.json`, `rows_tab_per_day.json`, `grid_chores_columns.json`, `grid_chores_rows_tab_per_day.json` (one concern: sample data)
- **Depends on:** nothing
- **Do:** Each file holds `values` (tab → rows of cell strings), `layout` (the expected layout map in the plan's schema) and `shifts` (expected chore, start, end, names with cells, in order). Use Tor, Schranke and Tribüne over two days; include merged-cell blanks, multi-name cells with `, / und`, one shift past midnight, and in `rows_one_tab` one row without a time.
- **Acceptance:**
  - *FR1 — Given a plan sheet with shifts for Tor, Schranke and Tribüne over two days …* Every fixture covers those three chores on two days, and its expected shifts are ordered by date and start.
  - *FR2 — Given a plan row with no time …* `rows_one_tab` has one such row, listed as expected unreadable.
  - Every date in `layout.weekday_dates`/`tab_date`/`year` occurs in some cell or tab title.

### 8. `[P]` Operator Google login script

- **Plan:** `google_login.py` — run once on the operator's machine. **Spec:** FR1, FR27.
- **Files:** `MarstallwacheBot/google_login.py`
- **Depends on:** nothing
- **Do:** `python google_login.py <client_secret.json> <out_token.json>`: installed-app flow on localhost (`google-auth-oauthlib`, not in requirements), scope `https://www.googleapis.com/auth/spreadsheets`, writes the authorized-user JSON (client id, client secret, refresh token). Not imported by the bot; not copied into the image.
- **Acceptance:**
  - Running it without arguments prints usage and exits non-zero; the file imports `google_auth_oauthlib` only inside `main()`, so the bot's tests do not need it.
  - The written token loads with `google.oauth2.credentials.Credentials.from_authorized_user_file` (checked by hand once; noted in the docstring).

### 9. `[P]` Copy Signal and WhatsApp senders

- **Plan:** `signal_client.py`, `whatsapp_client.py` — copied from `HouseRentalTracker/`. **Spec:** Separate bot NFR.
- **Files:** `MarstallwacheBot/signal_client.py`, `MarstallwacheBot/whatsapp_client.py`
- **Depends on:** nothing
- **Do:** Copy both files unchanged except for anything naming the rental bot; no import from another bot folder.
- **Acceptance:**
  - *Separate bot — one more bot of its own … it does not change how the other bots behave.* `HouseRentalTracker/` is unchanged; `grep` shows no import of another bot's package in `MarstallwacheBot/`.

### 10. `[P]` Router: keyword, pickable jobs, new-chat route

- **Plan:** Router changes — `group_router.py` (`Job`, `contains_keyword`, `pickable_jobs`, aliases, `JOB_TEXT`/`JOB_SELECTED`, `new_chat_route`, `job_picker_text`); Contracts — Router (pure). **Spec:** FR5, FR6, FR7, Out of scope (group chats).
- **Files:** `HouseBotRouter/group_router.py`, `HouseBotRouter/test_marstallwache_route.py`
- **Depends on:** nothing
- **Do:** Add job `"marstallwache"`; `GroupRouter.__init__` takes `marstallwache_bot_url`. `contains_keyword` (lower-case, drop spaces and hyphens, substring of normalised `FESTIVAL_KEYWORD`). `pickable_jobs(is_group)`. `_MARSTALLWACHE_ALIASES`. Picker/selected lines say `festival` and `MarstallwacheBot`, never the keyword. `new_chat_route(text, is_group)`: direct chat + keyword → `keyword`; else pick limited to `pickable_jobs` → `picked`; else `picker`. `job_picker_text(hint, is_group)`.
- **Acceptance:**
  - *FR5 — Given a chat that has never written to the bots' number, When its first message is "Hallo Marstallwache" …* → `new_chat_route("Hallo Marstallwache", False).kind == "keyword"`.
  - *FR7 — " marstall-wache"* → `contains_keyword` is true; "Hallo" → false.
  - *FR6 — Given a new chat, When it chooses the festival bot from the choice of bots …* "festival" in a DM → `picked` with job `marstallwache`; in a group → not `picked`; "marstallwache" → `keyword`, not `picked`; `pickable_jobs(True)` has no `marstallwache`; no picker or selected text contains the keyword.
  - Existing router tests still pass.

### 11. `[P]` Plan parser (`plan_parse.py`)

- **Plan:** `plan_parse.py` — applies a layout map to cell values (no LLM); Reading the plan step 4. **Spec:** FR1, FR2, FR27.
- **Files:** `MarstallwacheBot/plan_parse.py`, `MarstallwacheBot/test_plan_parse.py`
- **Depends on:** 7
- **Do:** Dataclasses `Shift`, `Unreadable`, `ParseResult` as in Contracts. `parse(values, layout, tz)` for `rows` (start/end or `time_range`; empty chore/date cells take the value above) and `grid` (chores on columns or rows; slot labels like `"Sa 14–16"`, `"10.07. 14:00-16:00"`), over one or several tabs. Shift id `sha1(chore|start|end|tab|anchor_cell)[:16]`. A shift ending at or before its start ends next day. `split_names` on `, ; / + & \n`, ` und `, ` and `. `replace_name(cell, old, new)` keeps separators.
- **Acceptance:**
  - *FR1 — … When the bot reads it, Then its stored shifts list each shift once with chore, date, start, end and plan names, ordered by date and start time.* Each fixture parsed with its expected layout gives exactly its expected shifts, in order, with cells.
  - *FR2 — Given a plan row with no time, When the plan is read, Then the other shifts are stored …* `rows_one_tab` → that row in `unreadable` (tab, row, reason), all others in `shifts`.
  - Past-midnight shift ends next day; `replace_name("Ben / Clara", "Ben", "Anna") == "Anna / Clara"`.

### 12. `[P]` Layout detection and validation (`layout.py`)

- **Plan:** `layout.py`; Reading the plan steps 2–3; Layout map schema. **Spec:** FR1.
- **Files:** `MarstallwacheBot/layout.py`, `MarstallwacheBot/test_layout.py`
- **Depends on:** 5, 6, 7
- **Do:** `fingerprint(values)` (hash of tab titles + each tab's first 3 rows and first 2 columns). `detect(values, llm)`: compact preview (tab titles + first 15 rows as `A1: value` lines), strict layout-map schema, returns dict or `None`. `validate(layout, values) -> list[str]`: rejects out-of-range rows/columns, unknown `kind`/`chores_on`, extra fields, and any `weekday_dates`/`tab_date`/`year` not present in the sheet's text.
- **Acceptance:**
  - *FR1 — … using the local AI to interpret the sheet's layout.* `detect` with `FakeLlm` returning a fixture's layout gives that layout; `FakeLlm` returning `None` gives `None`.
  - Each fixture's expected layout validates to `[]`; a made-up date, a column past the data, or an unknown field each produce a problem.
  - Fingerprint is unchanged when only names below row 3 change, and changes when a tab is added.

### 13. `[P]` Intents: short commands and LLM interpretation

- **Plan:** `intents.py` — short commands first, then the LLM; returns a checked `Intent`. **Spec:** FR24, FR15, FR16, FR21–FR23, FR25.
- **Files:** `MarstallwacheBot/intents.py`, `MarstallwacheBot/test_intents.py`
- **Depends on:** 4, 5
- **Do:** `Intent` dataclass and `IntentKind` as in Contracts. `short_command(text, today)` for hilfe/help, heute, morgen, alle, pause, weiter, english/deutsch, raus, ja/nein, a bare number. `interpret(text, today, festival_days, llm)`: short command, else LLM with strict schema; dates must be festival days; schedule rules through `schedule.validate`; LLM failure or bad output → `unclear`.
- **Acceptance:**
  - *FR24 — Given the message "wann muss ich morgen ran", When the bot reads it, Then it answers with tomorrow's shifts; Given a message it cannot place, Then it asks what was meant and changes nothing.* `FakeLlm` giving `day`=tomorrow → `Intent(kind="day", day=tomorrow)`; nonsense / `None` → `unclear`.
  - *FR16 — "irgendwann"* with `FakeLlm` giving `set_schedule` and no valid rules → `unclear`.
  - A date outside the festival days or an invalid rule → `unclear`; "hilfe", "heute", "3", "ja" are recognised without calling the LLM.

### 14. `[P]` Router: wire the festival job into app and job switch

- **Plan:** Router changes — `app.py` `_process_incoming` (`job is None` branch), `MARSTALLWACHE_BOT_URL`; `job_switch.py`. **Spec:** FR5, FR6, FR30.
- **Files:** `HouseBotRouter/app.py`, `HouseBotRouter/job_switch.py`, `HouseBotRouter/test_marstallwache_route.py`
- **Depends on:** 10
- **Do:** For a chat with no job use `new_chat_route`: `keyword` → `set_job(scope,"marstallwache")` and forward the message unchanged; `picked` marstallwache → `set_job`, forward `language_command_for(lang or "de")` and return the bot's reply instead of `job_set_ack`; other picks unchanged. `MARSTALLWACHE_BOT_URL` env (default `http://marstallwache-bot:5003`). `job_switch.py`: job names for `marstallwache`, offers `pickable_jobs(bool(group_id))`. `resolve_job` does not probe the festival bot.
- **Acceptance:**
  - *FR5 — When its first message is "Hallo Marstallwache", Then it is with the festival bot …* With a stubbed bot client, the DM gets job `marstallwache` and the bot receives "Hallo Marstallwache".
  - *FR6 — When it chooses the festival bot from the choice of bots, Then it is greeted and asked for the keyword.* Picking "festival" forwards `sprache deutsch` and returns the bot's reply, not `job_set_ack`.
  - The switch menu in a group does not offer the festival bot and no switch text contains the keyword; existing router tests pass.

### 15. `[P]` Dockerfile, compose service, secrets ignore

- **Plan:** Operator side — `docker-compose.yml`, Dockerfile; Constitution compliance (`secrets/` in `.gitignore`). **Spec:** Separate bot NFR, Privacy NFR.
- **Files:** `MarstallwacheBot/Dockerfile`, `docker-compose.yml`, `.gitignore`
- **Depends on:** 1
- **Do:** Dockerfile like the rental bot's without the browser, `ENV TZ=Europe/Berlin`, `EXPOSE 5003`, `CMD ["python","app.py"]`, does not copy `google_login.py`. Compose service `marstallwache-bot` (port `127.0.0.1:5003:5003`, `DATABASE_PATH=/data/marstallwache.db`, `BOT_INSTANCE_NAME=MarstallwacheBot`, `TZ`, volume `marstallwache-bot-data:/data`, read-only bind of `./secrets/marstallwache-google-token.json`); `bot-router` gets `MARSTALLWACHE_BOT_URL` and `depends_on: marstallwache-bot`. `.gitignore` adds `secrets/`.
- **Acceptance:**
  - *Separate bot — its own data, on the bots' existing number.* `docker compose config` is valid, the new service has its own volume, and no other service's settings change apart from `bot-router`'s env and `depends_on`.
  - `git check-ignore secrets/marstallwache-google-token.json` matches.

### 16. `[P]` Storage (`storage.py`)

- **Plan:** `storage.py`; Data model (all tables). **Spec:** Reliability NFR, FR3, FR9–FR14, FR18, FR26, FR33.
- **Files:** `MarstallwacheBot/storage.py`, `MarstallwacheBot/test_storage.py`
- **Depends on:** 1, 11
- **Do:** `Storage(path)` (`":memory:"` for tests), creates every table and index in the Data model, foreign keys on, one `RLock` around writes. The full access API later tasks use: meta get/set; `replace_shifts(shifts)` in one transaction, shifts by name / day / all, `festival_days()`, `festival_end()`, update assignment name; chats (create, accept, claim name with `UNIQUE`, release, language, schedule, paused); follows (add, remove, list per chat, chats following a name); dialogue get/set/clear; swaps (insert, pending for a name, `set_status ... WHERE status='pending'` returning whether it won, expire past deadline); `mark_reminder_sent` (`INSERT OR IGNORE` → inserted?); outbox enqueue / next pending / mark sent or failed with attempts; `purge_all(keep_meta)`.
- **Acceptance:**
  - *Reliability NFR — a restart neither loses joined helpers, followed names, schedules or pending swaps, nor sends a reminder twice.* With a file DB: write chats, follows, schedule, a pending swap; reopen → all there; `mark_reminder_sent` twice for the same key → second returns false.
  - *FR10 — Ben stays claimed by A.* Claiming a name another chat holds fails and leaves it with the first chat.
  - Only one of two `set_status` calls on the same pending swap wins; `replace_shifts` keeps the old shifts if the transaction fails.

### 17. `[P]` Live layout eval script

- **Plan:** Test strategy — Live checks, `evals/run_layout_eval.py`. **Spec:** FR1, Open questions (go-live check).
- **Files:** `MarstallwacheBot/evals/run_layout_eval.py`
- **Depends on:** 5, 7, 12
- **Do:** For each fixture (or a sheet given by `--sheet-id` and token file), call `layout.detect` with the real `LlmClient` from env, run `validate`, parse, and compare the layout map and shifts with the expected ones; print per-fixture pass/fail. Not run in CI (no `test_` prefix).
- **Acceptance:**
  - *FR1 — using the local AI.* Against the Mac mini model, the script prints a pass/fail line per fixture and exits non-zero if any fail (run by hand; result noted in the task's commit message).

### 18. `[P]` Deploy script learns the new service

- **Plan:** Operator side — `deploy_stack.py`. **Spec:** Separate bot NFR; CLAUDE.md deploy rule.
- **Files:** `deploy_stack.py`
- **Depends on:** 15
- **Do:** `MarstallwacheBot` in `PROJECTS`; `marstallwache.db` in the backup list; `MARSTALLWACHE_BOT_URL` (and the bot's env keys) in the appended keys; `marstallwache` in health and `verify`. Never upload `secrets/`; `verify` reports whether `/home/signalbot/bots/secrets/marstallwache-google-token.json` exists.
- **Acceptance:**
  - A dry inspection (or the script's existing test, if any) shows `secrets/` excluded from the upload list and the new service in health/verify.
  - `verify` prints a clear line when the token file is missing.

### 19. `[P]` Spec 001 (bot router) update

- **Plan:** Constitution compliance — spec 001 gets the `marstallwache` job, keyword routing and the direct-chat-only picker option. **Spec:** FR5, FR6, FR7.
- **Files:** `specs/001-*/spec.md` (the bot router spec)
- **Depends on:** 14
- **Do:** Describe the fourth job, the keyword route for a new direct chat (case, spaces and hyphens ignored), the picker option in direct chats only, that no router text shows the keyword, and that the festival chat keeps its `group_jobs` row after the purge.
- **Acceptance:**
  - *FR5/FR6* — spec 001 states both routes as behaviour, matching what task 14 built; nothing in it contradicts spec 010.

### 20. `[P]` Plan sync: reading, diff, change and operator notices

- **Plan:** `plan_sync.py` (`diff`, `run_once`, `plan_lock`); Reading the plan; Diff for change notices. **Spec:** FR1, FR2, FR3, FR4, FR13.
- **Files:** `MarstallwacheBot/plan_sync.py`, `MarstallwacheBot/test_plan_sync.py`
- **Depends on:** 2, 6, 11, 12, 16
- **Do:** Module-level `plan_lock`. `run_once(storage, sheet, llm, now)`: `read_all`; reuse stored layout if fingerprint matches, else `detect` + `validate`; `parse`; report unreadable rows to the operator once per distinct set (`unreadable_signature`); `diff` per plan name (same chore + same date = move); `replace_shifts`; queue one notice per change to every chat following that name (saying whose shift it is). Any `SheetError`/`SheetAuthError`/rejected layout → keep stored shifts, tell the operator once (`plan_unreachable_notified`; auth case says run `google_login.py`), reset the flag after a good reading.
- **Acceptance:**
  - *FR1 — Then its stored shifts list each shift once … ordered by date and start time.* First reading of a fixture stores its expected shifts.
  - *FR2 — Given a plan row with no time, When the plan is read, Then the other shifts are stored and the operator gets one message naming that row.* Same reading again → no second operator message.
  - *FR3 — Given Anna's Tor shift moves from 14:00 to 16:00 in the sheet, When the next reading runs, Then Anna and every chat following Anna get one message about the move, and nobody else does.*
  - *FR4 — Given the sheet cannot be reached for an hour, When readings fail, Then reminders keep coming from the last good reading and the operator gets exactly one notice.* `FakeSheet` fails 6× → shifts unchanged, exactly one operator outbox row.

### 21. `[P]` Reminder loop (`reminders.py`)

- **Plan:** `reminders.py` — what is due, write to the outbox, mark as sent; Reminder rules. **Spec:** FR13, FR17, FR18, FR20.
- **Files:** `MarstallwacheBot/reminders.py`, `MarstallwacheBot/test_reminders.py`
- **Depends on:** 2, 4, 16
- **Do:** `run_once(storage, now) -> int`: for each accepted, not paused chat × followed name × shift, each `due_times` entry with `due <= now < shift start` → `mark_reminder_sent` (key `chore|start|end`, canonical rule JSON); only when inserted, queue text with chore, time, others on the shift, and whose shift when it is not the chat's own name. `NULL` schedule = `DEFAULT_RULES`. (Swap expiry is added in task 26.)
- **Acceptance:**
  - *FR13 — Given Anna follows Ben, When Ben's shift reminder is due, Then both Ben's chat and Anna's chat get it, and Anna's says it is Ben's shift.*
  - *FR17 — Given Ben never chose a schedule and has Tor at 14:00, When it is 13:00, Then he gets a reminder.*
  - *FR18 — Given Ben's schedule is "20:00 the evening before and 30 minutes before", his Tor shift is Sat 14:00 with Clara, When Fri 20:00 and Sat 13:30 come, Then he gets one reminder at each, naming Tor, 14:00 and Clara, and no others for that shift.* Also: loop every 30 s between → exactly two; new loop on the same DB → no repeat; loop down Fri 19:00–Sat 13:45 → both at 13:45 once each; first back at 14:05 → none.
  - *FR20 — Given Ben pauses reminders, When his shift is due, Then he gets none; When he turns them on again, Then the next due reminder arrives.*

### 22. `[P]` Dialogue skeleton: joining and claiming a name

- **Plan:** `dialogue.py` — `handle_message`, order inside it, `DialogueKind` (`await_name`, `confirm_name`, `choose_name`, `confirm_follow`); Contracts — language commands from the router. **Spec:** FR5, FR6, FR7, FR8, FR9, FR10, FR17 (default named in the question).
- **Files:** `MarstallwacheBot/dialogue.py`, `MarstallwacheBot/test_dialogue.py`
- **Depends on:** 2, 3, 13, 16
- **Do:** `handle_message(storage, sheet, llm, chat_id, text, now) -> list[str]` with the plan's order: not accepted → router language command (sets language, replies greeting + keyword question) or keyword check (accept, ask name) or kind refusal; open dialogue row (yes/no/number/name, else drop and read as new request); then a stub for intents (later tasks). Name flow: `names.match` → none / "Bist du …?" / numbered list; confirm → claim, follow own name, list all shifts, ask about reminders mentioning the 60-minute default. Taken name → say so and offer to follow; "ja" adds the follow.
- **Acceptance:**
  - *FR5 — When its first message is "Hallo Marstallwache", Then it is with the festival bot, accepted, and asked for its name.*
  - *FR6 — When it chooses the festival bot … Then it is greeted and asked for the keyword.* `sprache deutsch` to a new chat → greeting + keyword question.
  - *FR7 — When it writes " marstall-wache", Then it is accepted and asked for its name; When it writes "Hallo", Then it is told kindly it needs the keyword and is not accepted.*
  - *FR8 — "anna" → offers both as "1" and "2"; "Ana Mueller" → asks "Bist du Anna Müller?".*
  - *FR9 — Given an accepted chat confirms "Anna Müller", When the claim is stored, Then the reply lists all of Anna Müller's shifts and asks when she wants to be reminded.* The question mentions 60 minutes (FR17).
  - *FR10 — Given "Ben" is claimed by chat A, When chat B claims "Ben", Then B is told the name is taken and is offered to follow Ben; Ben stays claimed by A.*

### 23. `[P]` Swaps: draft and request

- **Plan:** `swaps.py` — `draft`, `request`; Swaps — Draft, Request. **Spec:** FR25, FR26, FR14, FR13.
- **Files:** `MarstallwacheBot/swaps.py`, `MarstallwacheBot/test_swaps.py`
- **Depends on:** 2, 3, 13, 16
- **Do:** `draft(storage, chat_id, intent, now) -> DraftResult`: own shift from intent's chore/day (several → numbered choice); other person via `names.match`; no counter-shift named = one-way hand-over; named counter-shift → swap (several → numbered, none → say so, nothing drafted); returns the exact statement. `request(storage, chat_id, draft, now) -> int`: `swaps` row `pending`, snapshot of both shifts (chore/start/end/cell), `deadline = min(starts)`; queue a yes/no request to every chat following the other name, including followers of an unclaimed name.
- **Acceptance:**
  - *FR25 — Given Ben has Tor Sat 14–16, When he writes "ich will Tor am Samstag mit Clara tauschen", Then the bot states the exact swap and asks Ben to confirm.* No counter-shift → hand-over statement; "… gegen ihre Schranke am Sonntag" → swap statement; a counter-shift Clara does not have → told, nothing drafted.
  - *FR26 — Given Ben confirms, When the request is sent, Then every chat following Clara gets it with a yes/no question.*
  - *FR14 — Given Opa is in the plan with no chat and Anna follows Opa, When someone asks to swap with Opa, Then Anna gets the request.*

### 24. `[P]` Broadcast script learns the new bot

- **Plan:** Operator side — `broadcast_changelog.py`; Constitution compliance (announce per bot). **Spec:** Separate bot NFR; CLAUDE.md broadcast rule.
- **Files:** `broadcast_changelog.py`
- **Depends on:** 16
- **Do:** `CONTAINERS["marstallwache"] = "marstallwache-bot"` and a per-container chat query: accepted `chats` rows with their `language` and `target` (no `chat_admins`/`chat_settings`). A `marstallwache-de`/`-en` block reaches those chats; no block → no message.
- **Acceptance:**
  - Dry run with a changelog entry that has only `chores` blocks lists no MarstallwacheBot targets; with `marstallwache-de`/`-en` blocks it lists the accepted chats in their language (checked against a local copy of a test DB).
  - Existing targets for `chores`, `rentals`, `expenses` are unchanged.

### 25. `[P]` Festival end: purge

- **Plan:** Festival end (FR33); `plan_sync.purge_if_over`. **Spec:** FR33, Privacy NFR.
- **Files:** `MarstallwacheBot/plan_sync.py`, `MarstallwacheBot/test_plan_sync.py`
- **Depends on:** 20, 22
- **Do:** `purge_if_over(storage, now)`: when `now >= festival_end + 7 days`, empty every table except `meta` in one transaction, keep only `purged_for=<festival_end>`, queue one operator notice (outbox row survives the purge or is queued after it). `run_once` throws away a reading whose last shift ended more than 7 days ago. Never calls `write_cells`.
- **Acceptance:**
  - *FR33 — Given the last shift ends Sun 18:00, When the following Sunday 18:00 has passed, Then the bot holds no shifts, helpers, schedules or messages, the operator has been told, the sheet is unchanged, and a chat that writes is asked for the keyword as new.* Next reading of the same sheet stores nothing; `dialogue.handle_message` from the old chat → keyword question.

### 26. `[P]` Swaps: answer, write-back, expiry

- **Plan:** `swaps.answer`, `swaps.expire`; Swaps — Answer, Expiry; reminder loop expires swaps. **Spec:** FR27, FR28, FR29, FR13, FR14.
- **Files:** `MarstallwacheBot/swaps.py`, `MarstallwacheBot/test_swaps.py`, `MarstallwacheBot/reminders.py`
- **Depends on:** 20, 21, 23
- **Do:** `answer(storage, sheet, chat_id, swap_id, accept, now)`: first answer wins. Decline → `declined`, tell requester. Accept → under `plan_lock`: `read_cells` of the snapshot cells, check each still holds the expected name, one `write_cells` with `replace_name` results, update assignments, tell both names' followers. Failed check or write → `failed`, nothing more written, tell both sides and the operator. `expire(storage, now)`: pending past deadline → `expired`, tell requester. `reminders.run_once` calls `swaps.expire`.
- **Acceptance:**
  - *FR27 — Given Clara accepts, When the swap is applied, Then the sheet shows Clara on Tor Sat 14–16 (and Ben on Clara's shift, for a swap) with nothing else changed in the sheet, the bot's shifts match, and Ben, Clara and their followers are told.* `FakeSheet` got one batch write with only those cells.
  - *FR28 — Given Clara has not answered, When the earlier shift begins, Then the request is dropped and Ben is told.* Decline → Ben told.
  - *FR29 — Given the sheet changed so that Ben no longer has Tor Sat 14–16, When Clara accepts, Then nothing is written, Ben and Clara are told, and the operator gets a notice.* `write_cells` raising → same.
  - *FR14 — … Anna … can accept it for Opa.* Anna's accept applies the swap.

### 27. `[P]` Dialogue: households (follow, unfollow)

- **Plan:** `dialogue.py` — `follow`/`unfollow` intents, `confirm_follow`, `choose_follow`. **Spec:** FR11, FR12, FR13.
- **Files:** `MarstallwacheBot/dialogue.py`, `MarstallwacheBot/test_dialogue.py`
- **Depends on:** 22
- **Do:** Route `follow` intent → `names.match` → confirm (or numbered choice) → add follow. `unfollow` → remove; own name refused.
- **Acceptance:**
  - *FR11 — Given helper Anna, When she writes "erinnere mich auch für Ben", Then after she confirms "Ben", Anna's chat follows Ben.* (`FakeLlm` gives `follow`.)
  - *FR12 — Given Anna follows Ben, When she writes "nicht mehr für Ben", Then she no longer gets Ben's reminders; When she tries to unfollow Anna, Then she is told that isn't possible.*

### 28. `[P]` Spec 009 (operations) update

- **Plan:** Constitution compliance — spec 009 gets the new service, the secret file, and the deploy and broadcast changes; Operator side — Google setup. **Spec:** Separate bot NFR, Privacy NFR.
- **Files:** `specs/009-*/spec.md` (the operations spec)
- **Depends on:** 15, 18, 24
- **Do:** Describe `marstallwache-bot` (port, volume, DB backup), the Google token file in `secrets/` (never in git, never uploaded, copied once by hand; `verify` reports it), the one-time Google setup (Sheets API, Desktop OAuth client, consent screen *In production*), and that the broadcast reaches accepted MarstallwacheBot chats.
- **Acceptance:**
  - Spec 009 matches what tasks 15, 18 and 24 built; nothing contradicts spec 010.

### 29. Dialogue: reminder schedules, pause, resume

- **Plan:** `dialogue.py` — `set_schedule`, `pause`, `resume` intents, `confirm_schedule`; `schedule.describe`. **Spec:** FR15, FR16, FR19, FR20.
- **Files:** `MarstallwacheBot/dialogue.py`, `MarstallwacheBot/test_dialogue.py`
- **Depends on:** 4, 27
- **Do:** `set_schedule` → echo `describe(rules)` and ask to confirm; "ja" stores (replacing any old schedule). `unclear` while a schedule was expected (after FR9 question or a change request) → ask again with one example, schedule unchanged. `pause`/`resume` set `chats.paused`.
- **Acceptance:**
  - *FR15 — Given Ben writes "am Abend vorher um 8 und nochmal eine halbe Stunde vorher", When the bot answers, Then it repeats "20:00 the evening before and 30 minutes before" in plain words and asks to confirm; When Ben confirms, Then that is his schedule.*
  - *FR16 — Given Ben writes "irgendwann", When the bot cannot read a schedule from it, Then it asks again with one example and Ben's schedule is unchanged.*
  - *FR19 — Given Ben's schedule is "30 minutes before", When he writes "erinner mich lieber eine Stunde vorher" and confirms, Then his schedule is "60 minutes before" only.*
  - *FR20* — "pause" sets paused, "weiter" clears it, each with a short reply.

### 30. Dialogue: questions (today, day, all, partners, unclear)

- **Plan:** `dialogue.py` — `today`, `day`, `all`, `partners`, `unclear` intents. **Spec:** FR21, FR22, FR23, FR24.
- **Files:** `MarstallwacheBot/dialogue.py`, `MarstallwacheBot/test_dialogue.py`
- **Depends on:** 29
- **Do:** List shifts of every followed name for today / a day / all, in time order with chore, time and others (whose shift when not own); "none" text when empty. `partners`: the shift matching chore/day, else the next upcoming one, saying which day. `unclear` → ask back, change nothing.
- **Acceptance:**
  - *FR21 — Given Anna follows Ben and both have shifts today, When Anna asks "was hab ich heute?", Then she gets both people's shifts in time order with partners; Given no shifts today, Then she is told there are none. Given she never asks, Then she gets no overview.* (No loop queues an overview.)
  - *FR22 — Given Ben has Tor on Saturday and Sunday, When he asks "mit wem mach ich Tor?" on Friday, Then he gets the others on Saturday's Tor shift and is told it is Saturday's.*
  - *FR23 — Given Ben has four shifts, When he asks "alle meine Schichten", Then he gets all four in date and time order.*
  - *FR24 — "wann muss ich morgen ran" → tomorrow's shifts; a message it cannot place → asks what was meant and changes nothing.*

### 31. Dialogue: help, language, leave

- **Plan:** `dialogue.py` — `help`, `language`, `leave` intents, `confirm_leave`. **Spec:** FR30, FR31, FR32.
- **Files:** `MarstallwacheBot/dialogue.py`, `MarstallwacheBot/test_dialogue.py`
- **Depends on:** 30
- **Do:** `help` → help text. `language` → set `chats.language`, reply in the new language. `leave` → confirm; "ja" releases the plan name, deletes follows, schedule and dialogue, marks the chat not accepted so nothing more is sent.
- **Acceptance:**
  - *FR30 — Given a helper writes "English please", When they ask anything after, Then answers are in English.*
  - *FR31 — Given a helper writes "hilfe", When the bot answers, Then the reply is a few short lines with one example each.* (≤ 8 lines.)
  - *FR32 — Given Ben writes "ich will raus", When he confirms, Then "Ben" can be claimed by another chat and Ben's chat gets no more reminders.*

### 32. Dialogue: swap flow and answering requests

- **Plan:** `dialogue.py` — `swap` intent, `choose_shift`, `choose_swap_target`, `confirm_swap`, `choose_swap_answer`; Swaps — open requests answered with ja/nein. **Spec:** FR25, FR26, FR27, FR28, FR14.
- **Files:** `MarstallwacheBot/dialogue.py`, `MarstallwacheBot/test_dialogue.py`
- **Depends on:** 26, 31
- **Do:** `swap` intent → `swaps.draft`; numbered choices via `choose_shift`/`choose_swap_target`; statement → `confirm_swap`; "ja" → `swaps.request`. A chat with open requests to answer and no dialogue of its own: "ja"/"nein" → `swaps.answer`; several open → numbered list first (`choose_swap_answer`).
- **Acceptance:**
  - *FR25/FR26 — Ben writes "ich will Tor am Samstag mit Clara tauschen" → statement + confirm; "ja" → every chat following Clara gets a yes/no question.*
  - *FR27 — Clara's chat writes "ja" → swap applied* (via `FakeSheet`); *FR28 — "nein" → Ben told.*
  - *FR14 — Anna, following unclaimed Opa, answers "ja" → applied for Opa.* With two open requests, "ja" first gets a numbered list.

### 33. Flask app, endpoints and the three loops

- **Plan:** `app.py` — Flask endpoints, send loop, plan loop, reminder loop; Threads and timing; Contracts — Router ⇄ MarstallwacheBot. **Spec:** FR1, FR4, FR18, FR33, Timeliness NFR, Reliability NFR, Out of scope (group chats).
- **Files:** `MarstallwacheBot/app.py`, `MarstallwacheBot/test_app.py`
- **Depends on:** 1, 9, 20, 21, 25, 26, 32
- **Do:** `GET /health`, `POST /internal/scope`, `POST /internal/handle` exactly as in Contracts (`group_id` set → empty reply). Daemon threads: send loop (oldest pending outbox row → WhatsApp if target has `@`, else Signal; `failed` after 3 attempts); plan loop (`run_once` at start then every `PLAN_POLL_MINUTES`, plus `purge_if_over`); reminder loop every 30 s. Loop bodies are callable functions so tests run one step.
- **Acceptance:**
  - *Contract* — `/health` returns `{"status":"ok","service":"marstallwache-bot"}`; `/internal/scope` reports `has_admins` = accepted, `is_ready` = has plan name, `language`; `/internal/handle` with `group_id` returns `{"status":"processed","reply":""}`.
  - *Reliability NFR* — one send step with a failing sender three times → row `failed`; a `@` target goes to the WhatsApp client, others to Signal.
  - *Timeliness NFR — a reminder within 2 minutes; a plan change within 15 minutes.* Reminder interval is 30 s and plan interval defaults to 10 min (checked from config, not by waiting).

### 34. CLAUDE.md bot list and first CHANGELOG entry

- **Plan:** Constitution compliance — CLAUDE.md names the bots; first release CHANGELOG entry with no `chores`/`rentals` blocks. **Spec:** Separate bot NFR.
- **Files:** `CLAUDE.md`, `CHANGELOG.md`
- **Depends on:** 33
- **Do:** Add `marstallwache` to the CLAUDE.md bot list. Add a `## <date> – <title>` entry at the top of `CHANGELOG.md` with no bot blocks; under "Under the hood": the new MarstallwacheBot service and the new `festival` option in the direct-chat picker. To land in the same commit that deploys the bot.
- **Acceptance:**
  - `python broadcast_changelog.py` (dry run) on this entry lists no targets for any bot.
  - CLAUDE.md lists `chores`, `rentals`, `expenses`, `marstallwache`.
