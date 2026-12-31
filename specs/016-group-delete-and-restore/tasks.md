# 016 — Delete a group, with a backup to restore it: tasks

Nothing here is deployed before task 25. Tests run per bot folder with
`../.venv/bin/python -m unittest discover -p 'test_*.py'`. A task that names a
spec under **Files** updates it in the same commit (`CLAUDE.md`).

## Waves

| Wave | Tasks | Why this order |
|---|---|---|
| 1 | 1, 2, 3, 4, 5 — all `[P]` | Independent foundations: facts about the messengers, the backup engine, files, request store, router rows |
| 2 | 6, 7, 8, 9 — all `[P]` | Messenger calls need the facts from 1; the other bots reuse the engine from 2 |
| 3 | 10, 11, 12 — all `[P]` | The deletion job joins 3 to 6; endpoints and guard of two bots copy the pattern from 9 |
| 4 | 13, 14, 15, 16 — all `[P]` | Chat command and restore build on the job; restore hooks build on each bot's import |
| 5 | 17, 18, 19 — all `[P]` | Clean-up shares a file with 14; free text needs the router to understand the action |
| 6 | 20 | Operator access needs deletion, restore and expiry |
| 7 | 21, 22, 23 — all `[P]` | Operator script, broadcast and end-to-end test use the finished router |
| 8 | 24 | The announcement describes what was built |
| 9 | 25 | Deploy, live check, broadcast |

## Checklist

- [ ] **1** — `[P]` Live check: leaving and listing groups on Signal and WhatsApp
- [x] **2** — `[P]` Backup engine, first used by the expense bot
- [x] **3** — `[P]` Backup files: write, check, list, expire, remove
- [x] **4** — `[P]` Delete commands, texts and router tables
- [x] **5** — `[P]` The router's own rows of a chat
- [x] **6** — `[P]` Messenger clients: leave and list groups
- [x] **7** — `[P]` Chore bot: backup spec
- [x] **8** — `[P]` Rental bot: backup spec
- [x] **9** — `[P]` Expense bot: guard and backup endpoints
- [x] **10** — `[P]` Deletion job
- [x] **11** — `[P]` Chore bot: guard and backup endpoints
- [x] **12** — `[P]` Rental bot: guard and backup endpoints
- [x] **13** — `[P]` Router: delete command in the chat
- [x] **14** — `[P]` Restore job
- [x] **15** — `[P]` Chore bot: no missed reminders after a restore
- [x] **16** — `[P]` Rental bot: no missed alerts after a restore
- [x] **17** — `[P]` Expiry of backups and end of silence
- [x] **18** — `[P]` Chore bot: deletion from free text
- [x] **19** — `[P]` Rental bot: deletion from free text
- [x] **20** — Router: operator endpoints and command line
- [x] **21** — `[P]` Operator script and backup volume
- [x] **22** — `[P]` Release broadcast skips deleted chats
- [x] **23** — `[P]` End-to-end test with all bots
- [x] **24** — Changelog entry
- [ ] **25** — Deploy, live check, broadcast

## Tasks

### 1. `[P]` Live check: leaving and listing groups on Signal and WhatsApp

- **Plan:** Messenger calls; Test strategy (live check). **Spec:** FR9, FR10, FR16.
- **Files:** `specs/016-group-delete-and-restore/notes.md`
- **Depends on:** nothing in this list. **Needs the operator:** one Signal and one WhatsApp test group with the bot in it. Use no real group.
- **Do:** On the server, call the list and leave endpoints from the plan for the two test groups. Write down status codes and the fields for id, name and membership, without real names or numbers. Also check: what the list shows after leaving, and what happens when the bot is the only admin.
- **Acceptance:**
  - *FR9 — … and the bot is no longer a member.* The notes show for both messengers which call leaves and how the list proves it.
  - *FR10 — Given a group the bot cannot leave …* The notes show what a failed leave looks like, or that none could be provoked.
  - If an answer contradicts the plan, stop and correct `plan.md` before task 6.

### 2. `[P]` Backup engine, first used by the expense bot

- **Plan:** Each bot (`scope_backup.py`, `storage.py`); Contracts (`scope_backup.py`). **Spec:** FR5, FR7, FR16, FR18, FR19, NFR1, NFR4.
- **Files:** `HouseExpenseTracker/scope_backup.py`, `HouseExpenseTracker/storage.py`, `HouseExpenseTracker/test_scope_backup.py`, `HouseExpenseTracker/backup_fixture_v1.json`
- **Depends on:** nothing
- **Do:** Build `BackupSpec`, `count`, `export`, `delete`, `load` as in the plan, with tables found at run time. Add `BACKUP` for the expense bot with `expense_splits` as a child, and thin `Storage` methods. `delete` compares the digest inside its transaction; `load` supports the dry run by rolling back. Nothing in the module may be specific to one bot.
- **Acceptance:**
  - *FR7 — Given groups A and B, when A is deleted, then no database holds any record of A, and B's data is identical to before.* Compare all rows of B before and after; search all tables for A's scope, group id and members who are only in A.
  - *FR5* — A row added after `export` makes `delete` raise `Changed`, and nothing is deleted.
  - *FR16 — … members, settings, entries and history match the backup.* Export, delete, load into another scope: same balances, names and ids.
  - *FR18 — Given a target chat already set up with the same bot …* `load` refuses and the target is unchanged.
  - *FR19* — Unknown version, unknown column, wrong count and an id already in use are each refused with a reason; the database is unchanged.
  - *NFR1* — A test fails if a table is neither scoped, a child, nor listed in `unscoped`. A `scope_id` table added in the test is exported and deleted without a change to the spec.
  - *NFR4* — The stored fixture imports.

### 3. `[P]` Backup files: write, check, list, expire, remove

- **Plan:** Router (`backup_files.py`); Data model (backup file). **Spec:** FR5, FR6, FR13, FR14, FR15, FR19, FR22, NFR2.
- **Files:** `HouseBotRouter/backup_files.py`, `HouseBotRouter/test_backup_files.py`
- **Depends on:** nothing
- **Do:** Create the reference, write through a temporary file with `fsync`, re-read, check and `os.replace`. Add replacing one bot's part, reading with a check, listing headers, expiry by time, and removal. References from outside are matched against the exact pattern before they become a path.
- **Acceptance:**
  - *FR6 — Given the backup location cannot be written to …* Writing raises, and no temporary file is left.
  - *FR13 — Given two deleted groups, when the operator lists the backups, then both appear with all the fields of FR13.* A damaged file is listed as unreadable and does not break the list.
  - *FR14 — Given one backup 89 days old and one 90 days old, when expiry runs, then only the second is removed.*
  - *FR15 — Given a backup 5 days old, when the operator removes it, then it is gone and no longer listed.*
  - *FR19 — Given a backup file cut off in the middle …* Reading refuses with the reason. One changed character is refused too.
  - *NFR2* — The directory has mode 0700, files 0600. A reference such as `../router` is refused.

### 4. `[P]` Delete commands, texts and router tables

- **Plan:** Router (`group_data.py`); Data model (new tables); Chat commands. **Spec:** FR1, FR2, FR3, FR9, FR20, NFR5, NFR6.
- **Files:** `HouseBotRouter/group_data.py`, `HouseBotRouter/test_group_data.py`
- **Depends on:** nothing
- **Do:** Add the four tables with a store class, recognition of ask, confirm and cancel, and all German and English texts: question, not an admin, not the person who asked, cancelled, failed, goodbye, restored. No sending here.
- **Acceptance:**
  - *FR3 — … When Anna confirms after 9 minutes, then the group is deleted. When she cancels, or confirms after 11 minutes, then nothing is deleted.* At store level with a set clock: valid at 9 minutes, gone at 11, not valid for Ben. A plain "ja" is no confirmation.
  - *FR1* — The question contains the summary lines, that the bot leaves, and the 90 days.
  - *FR9 — … with the reference and the last restore date …* Both are in the goodbye text, the date in German time.
  - *NFR5* — Events hold time, kind and reference, and no chat id or name.
  - *NFR6* — Both languages have the same text keys and placeholders.

### 5. `[P]` The router's own rows of a chat

- **Plan:** Router (`router_data.py`); "What counts as a chat's data". **Spec:** FR5, FR7, FR12, FR16.
- **Files:** `HouseBotRouter/router_data.py`, `HouseBotRouter/test_router_data.py`
- **Depends on:** nothing
- **Do:** Count, export, delete and import the router tables listed in the plan. Import skips half-finished switches, move codes and hints, and removes a `moved_scopes` row of the target. For another chat it creates member claims.
- **Acceptance:**
  - *FR7* — After deleting A no router table holds A, and B's rows are identical. A number that is also in B stays in `known_numbers`.
  - *FR12* — `get_job` gives nothing for A. An old group that once moved to A is still treated as moved.
  - *FR16* — Import into another chat sets the job and creates open claims; import into the same chat creates none.

### 6. `[P]` Messenger clients: leave and list groups

- **Plan:** Messenger calls. **Spec:** FR9, FR10, FR16, FR23.
- **Files:** `HouseBotRouter/signal_client.py`, `HouseBotRouter/whatsapp_client.py`, `HouseBotRouter/test_messenger_groups.py`
- **Depends on:** 1
- **Do:** Add `leave_group(group_id)` and `list_groups()` (id, name, bot is a member) to both clients, following the notes from task 1.
- **Acceptance:**
  - *FR9* — With a fake HTTP layer: right path, `group.<base64>` for Signal, `%40` for WhatsApp.
  - *FR10* — An error status raises, so the caller can tell the operator.
  - *FR16, FR23* — `list_groups` leaves out groups the bot has left, using answers copied from the notes with invented ids.

### 7. `[P]` Chore bot: backup spec

- **Plan:** Each bot; "What counts as a chat's data" (chores). **Spec:** FR5, FR7, FR16, NFR1, NFR4.
- **Files:** `HouseChoreTracker/scope_backup.py` (copy), `HouseChoreTracker/storage.py`, `HouseChoreTracker/test_scope_backup.py`, `HouseChoreTracker/backup_fixture_v1.json`
- **Depends on:** 2
- **Do:** Add `BACKUP` with `vacation_prep_done` as a child, `reset_requests` skipped on import, and summary labels. Add the `Storage` methods.
- **Acceptance:**
  - *FR7* — As in task 2, with chores, logs, vacations, `llm_log`, the `last_auth_reminder_at` key and contacts filled for A and B.
  - *FR16* — Chores, history, names, admins and vacations match after a load into another scope.
  - *NFR1* — The coverage test passes, and the module is byte-identical to the expense bot's.
  - *NFR4* — The stored fixture imports.

### 8. `[P]` Rental bot: backup spec

- **Plan:** Each bot; "What counts as a chat's data" (rentals). **Spec:** FR5, FR7, FR16, NFR1, NFR4.
- **Files:** `HouseRentalTracker/scope_backup.py` (copy), `HouseRentalTracker/storage.py`, `HouseRentalTracker/test_scope_backup.py`, `HouseRentalTracker/backup_fixture_v1.json`
- **Depends on:** 2
- **Do:** Add `BACKUP` with `listing_changes` as a child, the clean-up of the shared page cache, and summary labels. Add the `Storage` methods.
- **Acceptance:**
  - *FR7* — As in task 2, with trips, requirements, listings, facts and changes. A URL tracked by A and B keeps its `page_answers` row; one tracked only by A loses it. `reads` keeps all rows, so load counts per site are the same.
  - *FR7* — `pending_plan` and `pending_add_trips`, which are created on first use, are covered when they exist and cause no error when they do not.
  - *FR16* — Trips, listings, requirements and their results match after a load.
  - *NFR1* — The coverage test passes, and the module is byte-identical.
  - *NFR4* — The stored fixture imports.

### 9. `[P]` Expense bot: guard and backup endpoints

- **Plan:** Contracts (bot endpoints, `scope_guard.py`). **Spec:** FR5, FR7, FR11, FR18, FR19, NFR1.
- **Files:** `HouseExpenseTracker/scope_guard.py`, `HouseExpenseTracker/app.py`, `HouseExpenseTracker/test_backup_endpoints.py`
- **Depends on:** 2
- **Do:** Add the four `/internal/backup/*` endpoints and the guard, with the drop in the send loop and the clean-up at the end of an overtaken `/internal/handle`.
- **Acceptance:**
  - *FR5* — A changed digest gives 409 and deletes nothing. Deleting a chat without data gives `deleted`.
  - *FR7* — A message still being handled while the chat is deleted leaves no row behind, and its reply is empty.
  - *FR11* — A queued message to a deleted chat is not sent. The next incoming message lifts the guard.
  - *FR18, FR19* — 409 `in_use` and 422 with a reason; `dry_run` returns amounts and changes nothing.

### 10. `[P]` Deletion job

- **Plan:** Router (`group_data_jobs.py`); Deletion job; decisions 1 and 2. **Spec:** FR5, FR6, FR7, FR8, FR9, FR10, NFR5.
- **Files:** `HouseBotRouter/group_data_jobs.py`, `HouseBotRouter/test_group_data_jobs.py`
- **Depends on:** 3, 4, 5, 6
- **Do:** Build the worker and the states `confirmed → removing → goodbye → leaving`, including recovery at start, the 60 s retry, messages to the operator, silence entries and events. Bots and messengers are passed in, so the tests use fakes.
- **Acceptance:**
  - *FR5 — Given a chat with data from two bots, when deletion is confirmed, then exactly one new backup file exists, it contains the data of both, and it was checked before the first record was removed.* Check the order of calls. A 409 leads to a new export and a file with the new data.
  - *FR6 — Given the backup location cannot be written to, when deletion is confirmed, then all data is still there, the bot is still in the group, and it says that the deletion failed.* The same when a bot cannot be reached during the export.
  - *FR8 — Given removal fails after the first of two bots, when the failure is handled, then the chat's data is either all present or all removed, the backup exists, and the operator has been told.* Also with a new worker in between; the operator is told once.
  - *FR9 — Given a German group, when deletion finishes, then it gets one German goodbye message with the reference and the last restore date, and the bot is no longer a member.* A restart after the goodbye sends no second one.
  - *FR10 — Given a direct chat, when deletion finishes, then nothing is sent after the goodbye message. Given a group the bot cannot leave, then it stays silent there and the operator is told.*

### 11. `[P]` Chore bot: guard and backup endpoints

- **Plan:** Contracts (bot endpoints, `scope_guard.py`). **Spec:** FR5, FR7, FR11, FR18, FR19, NFR1.
- **Files:** `HouseChoreTracker/scope_guard.py` (copy), `HouseChoreTracker/app.py`, `HouseChoreTracker/test_backup_endpoints.py`
- **Depends on:** 7, 9
- **Do:** As task 9, and also guard the reminder loop and the deferred LLM messages.
- **Acceptance:**
  - *FR11 — Given a deleted group had a reminder due tomorrow, when tomorrow comes …, then the group receives neither.* The reminder pass sends nothing, also for a reminder already in the queue.
  - *FR7* — A deferred message answered after the deletion leaves no row, in particular none in `llm_log`.
  - *FR5, FR18, FR19* — As in task 9.

### 12. `[P]` Rental bot: guard and backup endpoints

- **Plan:** Contracts (bot endpoints, `scope_guard.py`). **Spec:** FR5, FR7, FR11, FR18, FR19, NFR1.
- **Files:** `HouseRentalTracker/scope_guard.py` (copy), `HouseRentalTracker/app.py`, `HouseRentalTracker/test_backup_endpoints.py`
- **Depends on:** 8, 9
- **Do:** As task 9, and also guard the nightly poll and the browser loop.
- **Acceptance:**
  - *FR11* — A poll that started before the deletion sends no alert to the chat afterwards.
  - *FR7* — The same poll leaves no row, in particular none in `listing_fact`, `listing_page` and `trip_check_state`.
  - *FR5, FR18, FR19* — As in task 9.

### 13. `[P]` Router: delete command in the chat

- **Plan:** Router (`app.py`); Chat commands. **Spec:** FR1, FR2, FR3, FR4, FR10, FR12.
- **Files:** `HouseBotRouter/app.py`, `HouseBotRouter/test_delete_command.py`, `specs/001-bot-router/spec.md`
- **Depends on:** 10
- **Do:** Handle ask, confirm and cancel before forwarding; treat `{"action": "delete_group"}` from a bot as the ask. Ignore chats with an unfinished job or a silence entry, and drop queued replies to them. Start the worker.
- **Acceptance:**
  - *FR1 — Given a set-up group, when an admin asks to delete it, then the bot lists what will be removed, mentions leaving and the 90 days, asks for confirmation, and all data is unchanged.*
  - *FR2 — Given a group with an admin Anna and a member Ben, when Ben asks to delete it, then the bot refuses and names the admin rule. Given a chat without admins, when Ben asks, then he gets the confirmation question.*
  - *FR3 — Given Anna asked for deletion, when Ben confirms, then nothing is deleted. When Anna confirms after 9 minutes, then the group is deleted.* Another message from Anna in between reaches the bot and leaves the request open.
  - *FR4* — The action from a bot leads to the question, never straight to a job. Ben's free text in Anna's group is refused as in FR2.
  - *FR10, FR12* — A silenced group gets no reply. A deleted direct chat gets the bot picker at its next message.

### 14. `[P]` Restore job

- **Plan:** Restore job; decisions 3, 4 and 7. **Spec:** FR16, FR17, FR18, FR19, FR20, FR22, NFR5.
- **Files:** `HouseBotRouter/group_data_jobs.py`, `HouseBotRouter/test_restore_jobs.py`, `specs/002-group-move-and-identity/spec.md`
- **Depends on:** 10
- **Do:** Add preview and restore as in the plan, with the dry run in every bot first, the undo of a partly done import, recovery at start, and the message to the chat.
- **Acceptance:**
  - *FR17 — Given a backup and a target, when the operator asks for a preview, then source, target and amounts are shown and no database has changed.*
  - *FR18 — Given a target chat already set up with the same bot, when a restore is attempted, then it is refused and the target's data is unchanged.* The same for a target used by another bot.
  - *FR19 — Given a backup file cut off in the middle, when a restore is attempted, then it is refused with the reason and nothing has changed.* The same when the second bot refuses, or its real import fails after the first one succeeded.
  - *FR16* — Refused when the bot is not in the target group.
  - *FR20 — Given an English group deleted on 3 March, when it is restored, then it gets an English message saying its data from 3 March is back.*
  - *FR22* — File and expiry date are unchanged after a restore.

### 15. `[P]` Chore bot: no missed reminders after a restore

- **Plan:** Restore job ("After import", chores); decision 5. **Spec:** FR21.
- **Files:** `HouseChoreTracker/storage.py`, `HouseChoreTracker/test_restore_reminders.py`, `specs/004-chore-reminders-and-vacation/spec.md`
- **Depends on:** 11
- **Do:** Add the `after_import` hook for overdue chores, vacation changes and the Signal link reminder, inside the import transaction.
- **Acceptance:**
  - *FR21 — Given a weekly reminder and three weeks of deletion, when the group is restored, then no missed reminder is sent and the next one comes on time.* For "every Monday" and for "every 7 days", each on its original rhythm.
  - A chore that needs confirmation is not repeated at once, but at its next repeat time. A one-time chore that fell into the gap sends nothing. Both still show as open.
  - A vacation that started or ended in the gap has the right status and is not announced.

### 16. `[P]` Rental bot: no missed alerts after a restore

- **Plan:** Restore job ("After import", rentals). **Spec:** FR21.
- **Files:** `HouseRentalTracker/storage.py`, `HouseRentalTracker/poller.py`, `HouseRentalTracker/app.py`, `HouseRentalTracker/requirement_check.py`, `HouseRentalTracker/test_restore_alerts.py`, `specs/007-rental-watcher/spec.md`
- **Depends on:** 12
- **Do:** Store `restored_at:<scope_id>` and add the prefix to the scoped `bot_state` keys. Mark ended trips as announced. Hold back change and requirement alerts when the compared value was read before the restore. The code files get a few lines each; if it grows, split off the requirement alerts.
- **Acceptance:**
  - *FR21 — … SHALL NOT send the reminders and alerts that fell into the time the group was deleted.* A price that changed during the gap is saved by the first check without a message; a change found by the second check is announced.
  - The same for a trip's own dates and for a requirement result.
  - A trip that ended during the gap is not announced as over.
  - Chats that were never restored get the same alerts as before.

### 17. `[P]` Expiry of backups and end of silence

- **Plan:** Router (`group_data_jobs.py`); Data model (`silenced_chats`). **Spec:** FR10, FR12, FR14, FR22, NFR5.
- **Files:** `HouseBotRouter/group_data_jobs.py`, `HouseBotRouter/test_group_data_upkeep.py`
- **Depends on:** 14
- **Do:** In the worker, check expiry every hour and at start, end `left` entries after 60 s, and check membership for `leave_failed` every hour.
- **Acceptance:**
  - *FR14 — … when expiry runs, then only the second is removed.* The expiry is recorded as an event.
  - *FR22 — Given a backup restored on day 10, when day 11 comes, then the file is still listed with its original expiry date.*
  - *FR10, FR12* — A `leave_failed` group stays silent while the bot is a member. Once it is not, the entry goes and the chat counts as new. If the group list cannot be read, the entry stays.

### 18. `[P]` Chore bot: deletion from free text

- **Plan:** Each bot (free text); Chat commands. **Spec:** FR4.
- **Files:** `HouseChoreTracker/llm_assist.py`, `HouseChoreTracker/commands.py`, `HouseChoreTracker/app.py`, `HouseChoreTracker/test_llm_assist.py`, `HouseChoreTracker/evals/intent_cases.jsonl`
- **Depends on:** 11, 13
- **Do:** Add the intent `delete_group` with examples that set it apart from deleting one chore and from `reset group`. Return only the action. For a deferred message, answer with the exact command. Add the command to the admin help.
- **Acceptance:**
  - *FR4 — Given an admin writes "we don't need you any more, delete everything", when the bot understands it as a deletion, then it asks for confirmation first.* `handle_command` returns the action and changes no group data; the question itself is tested in task 13.
  - The intent is ignored when it comes with other actions in the same message.
  - New eval cases in both languages, including "delete the kitchen chore", which must not match. Run the live eval and report its result.

### 19. `[P]` Rental bot: deletion from free text

- **Plan:** Each bot (free text); Chat commands. **Spec:** FR4.
- **Files:** `HouseRentalTracker/free_text.py`, `HouseRentalTracker/commands.py`, `HouseRentalTracker/test_free_text.py`
- **Depends on:** 12, 13
- **Do:** Add the kind `delete_group`, handled before the action plan, and the command to the admin help.
- **Acceptance:**
  - *FR4* — As in task 18: only the action is returned, also inside a longer plan, where it is ignored.
  - "Schmeiß das Chalet raus" is still `remove_listing`, and deleting a trip is still `trip_delete`.

### 20. Router: operator endpoints and command line

- **Plan:** Operator; Router (`operator_cli.py`, `app.py`). **Spec:** FR13, FR15, FR16, FR17, FR23, NFR2, NFR5.
- **Files:** `HouseBotRouter/app.py`, `HouseBotRouter/operator_cli.py`, `HouseBotRouter/test_operator.py`
- **Depends on:** 13, 14, 17
- **Do:** Add `/operator/*` for chats, amounts, delete, list, preview, restore, remove, log and job status, open to `127.0.0.1` only. The command line prints JSON.
- **Acceptance:**
  - *FR23 — Given a group whose admin has left, when the operator deletes it on the server and confirms, then one checked backup exists, the data is gone, and the bot says goodbye and leaves. Given a group the bot has already left, then the same happens without a message.*
  - *FR13, FR15, FR17* — List, remove and preview return the fields and results of the spec.
  - *NFR2* — Another sender address gets 403. No answer contains rows from a backup.

### 21. `[P]` Operator script and backup volume

- **Plan:** Repository root (`group_backups.py`, `docker-compose.yml`); Operator. **Spec:** FR13, FR15, FR16, FR17, FR23, NFR2, NFR3.
- **Files:** `group_backups.py`, `test_group_backups.py`, `docker-compose.yml`, `specs/009-operations/spec.md`
- **Depends on:** 20
- **Do:** Add the script with the commands of the plan and its questions before `delete`, `restore` and `remove`. Mount `group-backups` at `/backups` in the router only. Spec 009 gets the volume, the script and the rule about `sqlite_sequence`.
- **Acceptance:**
  - *FR23 — Given the operator does not confirm, then nothing has changed.* With a fake connection: no changing call is made without "yes". The same for `restore` and `remove`.
  - *FR23* — Chat and amounts are shown before the question. A name that fits several chats is refused with the list of ids.
  - *NFR3* — `docker compose config` shows a named volume, mounted in `bot-router` only.

### 22. `[P]` Release broadcast skips deleted chats

- **Plan:** Repository root (`broadcast_changelog.py`). **Spec:** FR11.
- **Files:** `broadcast_changelog.py`, `test_broadcast_targets.py`
- **Depends on:** 13
- **Do:** Extend the router query with chats that have an unfinished job or a silence entry, and skip them. It must still work while the tables do not exist yet.
- **Acceptance:**
  - *FR11 — … when … a release is announced, then the group receives neither.* A chat with a job or a silence entry is not a target, even if a bot still has settings for it.
  - Other chats are targeted as before.

### 23. `[P]` End-to-end test with all bots

- **Plan:** Test strategy (end to end). **Spec:** FR5, FR7, FR12, FR16, FR21, NFR1.
- **Files:** `HouseBotRouter/test_group_data_e2e.py`
- **Depends on:** 15, 16, 20
- **Do:** Start the three bots as processes with temporary databases and a fake messenger server. Nothing may reach a real service. Go over `router.bot_urls`.
- **Acceptance:**
  - *FR5, FR7* — A chat with data in two bots, deleted from the chat: one file, no trace in any of the four databases, a second chat unchanged.
  - *FR12 — Given a deleted group, when the bot is added again, then it starts setup as for a new group and shows no old data.*
  - *FR16 — Given a backup of a Signal group, when the operator restores it into a new, empty WhatsApp group with the bot in it, then members, settings, entries and history match the backup.*
  - *FR21* — No reminder or alert is sent right after the restore.
  - *NFR1* — Every bot answers all four endpoints, and `scope_backup.py` and `scope_guard.py` are identical everywhere.

### 24. Changelog entry

- **Plan:** Rules of `CLAUDE.md`. **Spec:** FR1, FR9, NFR6.
- **Files:** `CHANGELOG.md`
- **Depends on:** 18, 19, 21, 22, 23
- **Do:** Add an entry with `chores`, `rentals` and `expenses` blocks in German and English: how to delete a group, that it needs a confirmation, that the bot leaves, and whom to ask within 90 days. Technical notes go under "Under the hood".
- **Acceptance:**
  - *NFR6* — Six blocks, found by `latest_messages()`. The commands in them are those of task 4.
  - The expense blocks promise no free-text deletion.

### 25. Deploy, live check, broadcast

- **Plan:** Test strategy (live check, NFR3); Rules of `CLAUDE.md`. **Spec:** FR9, FR16, FR23, NFR3.
- **Files:** `specs/016-group-delete-and-restore/notes.md`
- **Depends on:** 24
- **Needs the operator:** a go-ahead for the push, the deploy and the broadcast, and two test groups.
- **Do:** Run all tests, commit and push, deploy, `verify`. Then delete and restore the test groups. Only if that works: broadcast as a dry run, check, `--send`.
- **Acceptance:**
  - *FR9* — In a Signal and a WhatsApp test group: one goodbye, and the bot is gone.
  - *FR16* — The Signal test group is restored into a new WhatsApp test group, and its entries are there.
  - *FR23* — One test group is deleted with the operator script.
  - *NFR3* — The backups are still listed after `bot-router` is recreated.
  - The test backups are removed at the end, and the results are in the notes.
