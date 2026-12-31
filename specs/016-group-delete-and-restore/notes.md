# 016 – Notes

## Decisions on 2026-12-31, during implementation

- "delete everything" / "lösche alles" typed as a command names `admin delete group` in the chore bot.
- Task 1 (live check of leaving and listing groups) is postponed to just before the deploy.
  Task 6 was built from the public documentation and source of both messenger APIs.
- The last 10 database copies made by deploys may keep a deleted chat's data (plan, Risks).
- A deletion also removes every `contacts` row that appears in no chat's rows (`scope_backup.py`).
  Such a row does not say which chat it came from, so it is not in the backup; it comes back with
  the person's next message.
- Known leftover in the router: `known_numbers` of someone who wrote in the chat only before a bot
  was chosen there. Everyone who wrote later is linked to the chat by `merged_aliases`, and their
  numbers are removed unless they are in another chat too.

## Differences from plan.md

- **WhatsApp group list:** loaded *with* participants, not `?exclude=participants`. The default
  engine (WEBJS) lists every group chat it has; only the participants show whether the bot is in it.
- **After leaving**, the group list is read once more: WhatsApp can accept the call although the
  bot stays. Still listed counts as `leave_failed`.
- **Restore:** extra first state `checking`; the undo touches only bots that may have imported.
- **Guard:** `scope_guard.py` also counts deletions, for work that outlasts a deletion and a new message.
- **Everyday reminders** changed with task 15 (spec 004 FR2): a chore's own reminder time counts for
  every reminder. Compared with the committed code over six simulated weeks.

## To check live (tasks 1 and 25)

1. WhatsApp: which engine and version runs; `/api/sessions/default/me` gives `id` (and `lid`) that
   match participant ids; the full list loads in acceptable time.
2. WhatsApp: is a left group still listed, and are its participants non-empty and without the bot?
   Empty participants make the whole list unreadable, and then no WhatsApp group can be deleted.
3. Signal: quit gives 204, a left group shows `member: false`, `internal_id` equals the stored id.
4. Both: what happens when the bot is the only admin or no longer a member.
5. `/operator/*` through the published port 5100 answers 403 (Docker gateway address).
6. `SELECT COUNT(*) FROM chore_logs WHERE scope_id = ''` in the live chore database: such old rows
   belong to no chat, so a deletion would miss them.
7. `RENTAL_OPERATOR_NUMBER` is set on the server; otherwise operator messages only go to the log.
8. Free text with the real model: chore intent eval, and four phrases for the rental bot. Not run yet:
   the Mac mini was not reachable on 2026-12-31.
