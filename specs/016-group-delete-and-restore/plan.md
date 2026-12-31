# 016 – Delete a group, with a backup to restore it: plan

Based on `spec.md` (approved, no open questions). There is no
`memory/constitution.md`; the rules checked at the end are those of `CLAUDE.md`.

## Architecture

The **router** runs every deletion and restore. It already knows which bot a
chat uses, reaches every bot over `/internal/*`, and sends to both messengers.
Each **bot** only exports, deletes and imports its own rows, one transaction
per call. The **operator** uses a script that talks to the router.

```
chat ── "admin delete group" ──► router ──► job worker ──► bot: export / delete / import
operator ── group_backups.py ──► docker exec operator_cli.py ──► router /operator/*
                                   job worker ──► /backups/<reference>.json
```

### Each bot (chores, rentals, expenses)

| Part | Change |
|---|---|
| `scope_backup.py` (new, byte-identical in each bot, like `scope_migration.py`) | Generic count, export, delete and import, driven by a `BackupSpec`. It finds tables with a `scope_id` column in `sqlite_master` **at run time**, so a table added later is covered without anyone listing it (NFR1). |
| `scope_guard.py` (new, byte-identical) | In-memory set of chats deleted in this process. Holds back late messages and late writes (FR7, FR11). |
| `storage.py` | A `BACKUP` spec beside the existing `MIGRATION`, and thin methods around `scope_backup`. |
| `app.py` | Four `/internal/backup/*` endpoints; guard checks in the send loop and background loops. |
| Free text (`llm_assist.py` + `commands.py` in chores, `free_text.py` + `commands.py` in rentals) | New intent `delete_group`. It only returns `{"action": "delete_group"}` to the router (FR4). The expense bot has no free-text reading, so only the exact command works there. |

### Router (`HouseBotRouter`)

| Part | Responsibility |
|---|---|
| `group_data.py` (new) | Chat commands, German and English texts, tables for requests, jobs, silenced chats and events |
| `backup_files.py` (new) | Write, check, list, expire and remove backup files |
| `router_data.py` (new) | The router's own rows of a chat: count, export, delete, import |
| `group_data_jobs.py` (new) | One worker thread: deletion, restore, recovery after a restart, expiry, silenced chats |
| `operator_cli.py` (new) | Command line inside the container; calls `/operator/*` |
| `signal_client.py`, `whatsapp_client.py` | `leave_group`, `list_groups` |
| `app.py` | Hook for the chat command, `/operator/*` endpoints, ignoring chats that are being worked on or silenced, starting the worker |

### Repository root

- `group_backups.py` (new): the operator's script, over SSH like
  `broadcast_changelog.py`.
- `docker-compose.yml`: new named volume `group-backups`, mounted at `/backups`
  in `bot-router` only (NFR2, NFR3).
- `broadcast_changelog.py`: skips chats with an unfinished job or a silence
  entry (FR11).

### Decisions

1. **Unfinished removal always goes forward.** Once the backup is checked, the
   job is stored as `removing` and retried every 60 s until all bots are clear,
   also after a restart. Until then the router ignores the chat, so it never
   works with half its data (FR8). The operator is told at the first failure.
   The bot the chat uses now is cleared first, so its reminders stop first.
2. **No row is lost between export and delete.** Delete gets the digest of the
   export and compares it inside its transaction. If the data changed, it
   answers 409 and deletes nothing; the router exports that bot again, rewrites
   and re-checks the file, and retries (FR5).
3. **Rows keep their ids.** The tables use `AUTOINCREMENT`, so SQLite does not
   give a deleted id to another chat, and ids inside stored JSON stay right. If
   an id is taken anyway, the import refuses and changes nothing (FR19).
   Consequence: a later table rebuild must carry over `sqlite_sequence`. This
   goes into spec 009.
4. **Members in a new chat** use the existing move mechanism: known phone
   numbers match by themselves, others write "ich bin <Name>" (FR16).
5. **Missed reminders** are moved past, not marked as done: an overdue chore
   still shows as overdue (FR21).
6. **Confirmation needs two words**, "ja löschen" / "yes delete". A plain "ja"
   within 10 minutes could belong to another conversation (FR3).
7. **Restore refuses any chat in use**, also one used by a bot that is not in
   the backup. This follows the spec's decision "never into a chat that already
   has data" and is slightly stricter than the wording of FR18.

## Data model

### Backup file `/backups/<reference>.json`

Directory mode 0700, files 0600. The reference is `G-` plus 6 random characters
without look-alikes, and contains nothing about the chat.

```json
{
  "format": 1,
  "reference": "G-7K3M9Q",
  "deleted_at": "2027-03-03T10:15:00Z",
  "expires_at": "2027-06-01T10:15:00Z",
  "chat": {"scope_id": "group:…", "group_id": "…", "name": "WG", "platform": "signal", "language": "de"},
  "active_job": "chores",
  "parts": {
    "router":  {"version": 1, "tables": {"group_jobs": [{}]}, "counts": {"group_jobs": 1}},
    "chores":  {"version": 1, "tables": {"chores": [{}]}, "counts": {"chores": 12}}
  },
  "sha256": "<of the canonical JSON of everything above>"
}
```

`expires_at` is `deleted_at` + 90 days and never changes (FR14, FR22). Only bots
that hold data get a part. For a direct chat, `name` is the chat id.

Writing: temporary file in the same directory, `fsync`, re-read, compare
checksum and row counts with the exports, then `os.replace`. A failure removes
the temporary file (FR5, FR6).

### New tables in `router.db`

```sql
CREATE TABLE delete_requests (      -- FR1, FR3
    scope_id TEXT PRIMARY KEY, requested_by TEXT NOT NULL,
    language TEXT NOT NULL, expires_at TEXT NOT NULL);
CREATE TABLE group_data_jobs (      -- only unfinished jobs; the row goes when the job ends
    reference TEXT PRIMARY KEY, kind TEXT NOT NULL,          -- delete | restore
    state TEXT NOT NULL, scope_id TEXT NOT NULL, group_id TEXT,
    language TEXT NOT NULL, source TEXT NOT NULL,            -- chat | operator
    payload TEXT NOT NULL DEFAULT '{}',                      -- bots still to do
    operator_told INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE silenced_chats (       -- FR10
    scope_id TEXT PRIMARY KEY, reason TEXT NOT NULL,         -- left | leave_failed
    since TEXT NOT NULL);
CREATE TABLE group_data_events (    -- NFR5: no chat id, no name, no contents
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, event TEXT NOT NULL,
    reference TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
```

`group_data_jobs` and `silenced_chats` hold a chat id only while the bot still
has work there. They are operating state, not group data in the sense of FR7:

- `left`: removed after 60 s. It only stops the bot from answering late messages.
- `leave_failed`: removed when the hourly check finds the bot no longer a member.

If the bot is added again after that, the chat is new (FR12). A deleted direct
chat gets no silence entry, because FR12 wants the next message treated as new.

Job states: delete `confirmed → removing → goodbye → leaving → (row deleted)`;
restore `importing → announcing → (row deleted)`.

### What counts as a chat's data

| Where | Rows |
|---|---|
| All bots | every table with `scope_id`; `chat_groups` by group id; `bot_state` keys `<prefix>:<scope_id>`; `contacts` of people who appear in no other chat |
| Chores | also `vacation_prep_done` (through `member_vacations`) |
| Expenses | also `expense_splits` (through `expenses`) |
| Rentals | also `listing_changes` (through `listings`). Shared page cache: `page_answers` rows whose URL no other chat tracks are removed; `asked_scope` is cleared; `reads.listing_id` is set to NULL and the row kept, because it counts towards the load limits of all chats |
| Router | `group_jobs`, `job_switches`, `merged_aliases`, `migration_claims`, `migration_hints`, `migration_codes.from_scope`; `known_numbers` of people in no other chat; `moved_scopes.moved_to` is blanked, so the old, moved-away group stays quiet |

The rental page cache is not in the backup: it can be read again. Open questions
and half-finished dialogues (`pending_*`, `reset_requests`) are in the backup,
because the spec counts them as group data. They are not imported, since they
expire within an hour at most.

## Contracts

### `scope_backup.py`

```python
@dataclass(frozen=True)
class BackupSpec:
    version: int
    migration: MigrationSpec                     # person columns, bot_state prefixes
    children: tuple[tuple[str, str], ...] = ()   # (table, predicate with one "?" for the scope)
    unscoped: tuple[str, ...] = ()               # tables known to hold no chat's data
    skip_on_import: tuple[str, ...] = ()         # tables besides pending_*
    summary: tuple[tuple[str, str, str], ...] = ()  # (table, English label, German label)
    upgrades: Mapping[int, Callable[[dict], dict]] = {}  # part of version n -> n + 1
    cleanup: Callable[[Connection, str], None] | None = None
    after_import: Callable[[Connection, str, datetime], None] | None = None

def count(conn, spec, scope_id, group_id) -> dict[str, int]
def export(conn, spec, scope_id, group_id) -> dict      # {"version", "tables", "counts", "digest"}
def delete(conn, spec, scope_id, group_id, digest: str | None) -> None   # raises Changed
def load(conn, spec, part, old_scope, new_scope, new_group_id, now) -> dict[str, int]  # raises Refused(reason)
```

`load` refuses an unknown version, a table or column that does not exist, a
count that does not match, and any key conflict. A column that is new since the
backup gets its default. A change that renames or drops a column raises
`version` and adds an entry in `upgrades` (NFR4).

### Bot endpoints

All are `POST` with JSON. `group_id` is null in direct chats.

| Path | Request | Answer |
|---|---|---|
| `/internal/backup/count` | `scope_id, group_id, language` | `{"counts": {}, "total": 412, "summary": ["12 Aufgaben"], "language": "de"}` |
| `/internal/backup/export` | `scope_id, group_id` | `{"version", "tables", "counts", "digest"}` |
| `/internal/backup/delete` | `scope_id, group_id, digest` | `{"status": "deleted"}`, or 409 `{"error": "changed"}`. Without a digest it deletes unconditionally; used only to undo a restore. No data: still `deleted` |
| `/internal/backup/import` | `part, from_scope, to_scope, to_group_id, dry_run` | `{"counts", "members"}`; 409 `{"error": "in_use"}`; 422 `{"error": "refused", "reason"}`. `dry_run` does everything and rolls back |

`total` counts only tables with `scope_id` and their children, so a chat that is
merely registered in `chat_groups` counts as empty.

### `scope_guard.py`

```python
def block(scope_id) -> None          # by delete, before its transaction
def unblock(scope_id) -> None        # when /internal/handle starts, or an import succeeded
def is_blocked(scope_id) -> bool
def blocked() -> list[str]
```

Send loops drop messages to blocked chats. After each unit of background work
(rental poll, browser tick, chore reminder pass, deferred LLM message) and at
the end of an `/internal/handle` that was overtaken by a deletion, the bot
deletes again whatever was written for blocked chats. The set may be lost in a
restart, because the late work is lost with it.

### Chat commands (router, before forwarding, like `job_switch`)

| Step | German | English |
|---|---|---|
| Ask | `admin gruppe löschen` (also `loeschen`) | `admin delete group` |
| Confirm | `ja löschen` | `yes delete` |
| Cancel | `nein`, `abbrechen` | `no`, `cancel` |

- `/internal/scope` of the active bot gives `is_admin` and `has_admins`. In a
  group with admins only an admin may ask; without admins, and in direct chats,
  anyone (FR2).
- The reply lists `summary` of every bot with data, says that the bot leaves,
  and names the 90 days (FR1).
- The confirmation words from someone else get "only the person who asked can
  confirm". Any other message goes to the bot as usual; the request stays open.
- `{"action": "delete_group"}` from a bot starts the same first step (FR4). When
  the chore bot answers later because its model was cold, the router is no
  longer waiting, so that reply names the exact command instead.

### Deletion job

1. `confirmed`: export router and all bots, look up the chat name, write and
   check the file. On any error: drop the job, say it failed, stay (FR6).
2. `removing`: delete per bot with its digest, the active bot first, then the
   router's rows (decisions 1 and 2).
3. `goodbye`: stored **before** sending, so a crash cannot send it twice. Sent
   directly, not through the queue; queued messages to the chat are dropped.
4. `leaving`: groups only. Success gives `left`; failure gives `leave_failed`
   and a message to the operator (FR10).

For an operator deletion the router first checks membership. If the bot is not
in the group, steps 3 and 4 are skipped (FR23).

### Restore job

1. Check the file. Check that the target exists and the bot is in it. For a
   direct chat only the id's form can be checked.
2. Count the target in all bots and the router; anything there means refusal.
3. `import` with `dry_run` in every bot. The preview ends here (FR17, FR19).
4. State `importing`: import for real, router rows last. If a step fails, or the
   router restarts in this state, delete the target's rows again in every bot.
   They were empty before, so this changes nothing (FR16).
5. For another chat than the original, create the member claims of decision 4.
6. `announcing`: tell the chat the data is back, with the deletion date (FR20).

After import, inside the same transaction (FR21):

- **Chores:** for each chore already due, set `last_reminded_at` to the last
  occurrence before now, using the repeat schedule where one applies. Apply
  vacation starts and ends without announcing them. Set an overdue
  `last_auth_reminder_at` to now.
- **Rentals:** store `restored_at:<scope_id>` in `bot_state` and mark ended trips
  as announced. A change or requirement alert is held back when the value it
  compares with was read before `restored_at`; the new value is still saved.
- **Expenses:** nothing to do.

### Messenger calls

| | Signal | WhatsApp |
|---|---|---|
| Leave | `POST /v1/groups/{number}/{group}/quit` → 204 | `POST /api/default/groups/{id}/leave` |
| List | `GET /v1/groups/{number}` | `GET /api/default/groups?exclude=participants` |

`{group}` is `group.<base64 of internal_id>`, as in `send_group_message`. In
WhatsApp paths `@` is sent as `%40`.

### Operator

`python group_backups.py <command>`:

| Command | Effect |
|---|---|
| `chats` | Chats with data and groups the bot is in: name, platform, id |
| `delete <chat>` | Shows chat and amounts, asks, then deletes (FR23) |
| `list` | Backups with all fields of FR13; an unreadable file is listed as such |
| `restore <reference> <chat> [--preview]` | Shows source, target and amounts; without `--preview` it asks, then restores (FR16, FR17) |
| `remove <reference>` | Asks, then removes the file (FR15) |
| `log` | The recorded events (NFR5) |

The router's `/operator/*` endpoints answer only `127.0.0.1` **inside the
container**, so they need `docker exec`, which only the operator has. They
return names, amounts and dates, never contents (NFR2).

Messages to the operator go to `RENTAL_OPERATOR_NUMBER`, the existing setting
for this, and to the log. Without it they only go to the log.

## Test strategy

- **Unit tests** per bot folder and in `HouseBotRouter`, with temporary
  databases and fake messenger clients, as today.
- **End to end:** `HouseBotRouter/test_group_data_e2e.py` starts the three real
  bots as separate processes (their module names collide in one) with temporary
  databases, and a fake messenger server. It goes over every entry in
  `router.bot_urls`, so a bot added later without the endpoints fails (NFR1).
- **Compatibility:** each bot has a stored `backup_fixture_v1.json` that must
  always import. A schema change that breaks old backups fails there (NFR4).

| Criterion | Test |
|---|---|
| FR1–FR3 | `test_group_data.py`: texts, admin rule, no admins, other person, 9 and 11 minutes, cancel, data unchanged |
| FR4 | chores `test_llm_assist.py`, rentals `test_free_text.py`: intent returns only the action. Router: action leads to the question |
| FR5 | `test_backup_files.py`; e2e: one file, two bots, checked before the first delete; 409 leads to a new export |
| FR6 | `test_group_data_jobs.py`: unwritable directory, bot unreachable at export |
| FR7 | `test_scope_backup.py` per bot: no row left for A, B identical, every table covered or listed in `unscoped`; e2e over all databases |
| FR8 | `test_group_data_jobs.py`: second bot fails, router restarts, job finishes, operator told once |
| FR9, FR10 | `test_group_data_jobs.py`: one goodbye, order, direct chat, leave fails |
| FR11 | `test_scope_guard.py` per bot; `test_broadcast_targets.py` at the root |
| FR12 | e2e: bot added again gets the picker |
| FR13–FR15, FR22 | `test_backup_files.py`: fields, 89 and 90 days, remove, expiry unchanged after a restore |
| FR16 | e2e: Signal to WhatsApp, content compared with the file |
| FR17–FR19 | `test_restore_jobs.py`: preview, target in use, cut-off file, unknown version; databases unchanged |
| FR20 | `test_restore_jobs.py`: English message with 3 March |
| FR21 | chores `test_restore_reminders.py`, rentals `test_restore_alerts.py` |
| FR23 | `test_operator.py`: confirm, do not confirm, bot already gone, other caller refused |
| NFR2, NFR5 | `test_backup_files.py`: modes; `test_group_data.py`: events without chat id |
| NFR3 | Manual: backup still listed after a redeploy |
| NFR6 | `test_group_data.py`: same keys in both languages |

**Before the rollout, a live check** with one Signal and one WhatsApp test
group: the pages read for this plan give neither the WhatsApp answer formats nor
what happens when the bot is a group's only admin.

## Rules of `CLAUDE.md`

| Rule | How |
|---|---|
| Announce to every chat | All three bots change visibly: changelog entry with six blocks, then broadcast |
| Specs in the same commit | 001 (new command), 002 (claims after a restore), 004 (reminders), 007 (alerts), 009 (volume, script, `sqlite_sequence`) |
| `.venv`, tests per folder | No new dependency |
| Constitution | **Missing.** `/sdd-constitution` can create it; nothing here waits for it |

## Risks and limits

- **Copies made by deploys.** `deploy_stack.py` keeps the last 10 copies of each
  database. A deleted group stays in them until 10 more deploys have run. The
  spec leaves whole-server backups out; these copies are close to that, so
  please confirm this is fine.
- **WhatsApp ids without a phone number.** The rental bot stores no member names.
  If its only admin has such an id and the group is restored elsewhere, nobody
  can claim the admin role.
- **Existing gap, not fixed here:** the rental bot's `pending_plan` table is
  missing from its `MIGRATION` list, so a move leaves such a row behind. The
  run-time table search covers it for deletion.
- **Festival bot (spec 010):** not in the stack today. It needs the four
  endpoints before it is deployed (NFR1).
