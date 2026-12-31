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

- **Unknown membership:** a WhatsApp group whose participants do not tell is listed as `unknown`.
  Only an action on that group is refused; before, it blocked every WhatsApp group.

## Live check on 2026-12-31

- Signal server 0.100 has no `member` flag. Membership now comes from `members`; a left group stays
  listed with no members or only the others.
- WhatsApp: WAHA 2026.9.2, WEBJS. `me` gives `id` and `lid`, participants are `@c.us`, the list is fast.
  One old group is listed with no participants although its `size` is 2.
- After the server restart five containers had no DNS server (they had started before the server's network
  was ready): Signal could not leave a group (400) and the rental bot could not look up websites. WhatsApp
  hung in `STARTING`, probably for the same reason. Restarting the containers fixed it;
  `docker-compose.yml` now names the DNS server.
- Leaving works on both. WhatsApp: 200, then listed with only the other participant. Signal: 204, then
  listed without the bot's number. Both are seen as left at once.
- No `chore_logs` rows without a chat. `RENTAL_OPERATOR_NUMBER` is not set.
- Free text: rental phrases right. Chore eval: 122 of 124; "setz die gruppe zurück, wir wollen neu
  anfangen" is still taken for a deletion (which asks first), one other miss did not repeat in three runs.

## Release on 2026-12-31

- Deployed at 16:56, announced to all three groups in use. Specs 011 (tasks 5, 6, 8, 9, 10) went along.
- Tested live: operator deletion and restore into another WhatsApp group; deletion from the chat with the
  command (Signal) and in a WhatsApp group. No other chat lost data (row hashes before and after).
- `/operator/*` through the published port answers 403.
- After a deploy that recreates `whatsapp-api`, WhatsApp needs about a minute; until then the group list fails.

## Still open

1. What happens when the bot is the only admin of a group (not tested).
2. `RENTAL_OPERATOR_NUMBER` is not set on the server; operator messages only go to the log.
