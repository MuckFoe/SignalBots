# 016 – Delete a group, with a backup to restore it

## Problem / Why

A group that no longer needs a bot has no way to remove itself: its members,
history and settings stay in the databases, and the bot stays in the chat. A
group should be able to delete itself completely. Because a deletion can be a
mistake, or a group can come back later, everything removed is first saved in
one backup file on the server, from which the operator can recreate the group.

## Users

- **Group admins**, who delete their group from the chat. Where a chat has no
  admins, any member.
- **Members**, who are told what happened and whom to ask for a restore.
- **The operator**, who restores groups from backup files on the server, and
  can delete a group there, for example when its admin is gone.

## Terms

- **Chat**: a Signal or WhatsApp group, or a direct chat with a bot.
- **Group data**: everything stored for one chat by any bot and by the router:
  members and their ids, settings, entries, history, stored messages, pending
  reminders and questions, and the record of which bot the chat uses.
- **Admin**: an admin as the bot in that chat already defines it.

## Functional requirements

### Deleting

- **FR1** – WHEN a person who may delete asks a bot to delete the group THE
  SYSTEM SHALL reply with what will be removed, that the bot will leave, and
  that the operator can restore the group for 90 days, and ask for
  confirmation. It SHALL change nothing yet.
- **FR2** – WHEN someone who is not an admin asks for deletion in a chat that
  has admins THE SYSTEM SHALL refuse and say that only an admin can do it.
  WHERE a chat has no admins, any member may ask.
- **FR3** – WHEN the person who asked confirms within 10 minutes THE SYSTEM
  SHALL carry out the deletion. A confirmation from anyone else SHALL NOT
  count. WHEN the person cancels, or 10 minutes pass, THE SYSTEM SHALL drop
  the request and keep all data.
- **FR4** – WHEN a request to delete is understood from free text and not from
  the exact command THE SYSTEM SHALL still require the confirmation of FR3.
- **FR5** – WHEN a deletion is confirmed THE SYSTEM SHALL write all group data
  of that chat, from every bot that holds any, into one single backup file and
  check that the file is complete and readable before removing anything.
- **FR6** – IF the backup cannot be written or fails its check THEN THE SYSTEM
  SHALL remove nothing, stay in the chat, and say that the deletion failed.
- **FR7** – WHEN the backup has passed its check THE SYSTEM SHALL remove all
  group data of that chat from every database, and leave the data of all other
  chats unchanged.
- **FR8** – IF removal fails partway THEN THE SYSTEM SHALL keep the backup,
  tell the operator, and finish or undo the removal, so that no chat keeps
  working with half of its data.
- **FR9** – WHEN the data is removed THE SYSTEM SHALL send one goodbye message
  in the chat's language, with a backup reference and the date until which a
  restore is possible, and then leave the group.
- **FR10** – WHERE the chat is a direct chat, or leaving fails, THE SYSTEM
  SHALL stay silent there after the goodbye message. IF leaving a group failed
  THEN it SHALL also tell the operator.
- **FR11** – WHILE a chat is deleted THE SYSTEM SHALL send it no reminders,
  alerts or release announcements.
- **FR12** – WHEN someone writes in a deleted direct chat, or adds the bot to a
  deleted group again, THE SYSTEM SHALL treat the chat as new and SHALL NOT
  restore old data by itself.
- **FR23** – THE SYSTEM SHALL let the operator delete a chat's group data from
  the server, including a chat the bot has already left. It SHALL first show the
  chat and the amount of data and ask the operator to confirm. After that
  FR5–FR12 apply. IF the bot is no longer in the chat THEN no goodbye message is
  sent.

### Backup files

- **FR13** – THE SYSTEM SHALL let the operator list the backup files with
  reference, chat name, platform, bots included, deletion date and expiry date.
- **FR14** – WHEN a backup file is 90 days old THE SYSTEM SHALL remove it
  automatically, whether or not it was restored.
- **FR15** – THE SYSTEM SHALL let the operator remove a backup file early.

### Restoring

- **FR16** – WHEN the operator chooses a backup file and a target chat THE
  SYSTEM SHALL recreate the group data in that chat. The target may be the same
  chat or a new one, on Signal or WhatsApp, and the bot must be in it.
- **FR17** – THE SYSTEM SHALL offer a preview of a restore that shows the
  source, the target and the amount of data, and changes nothing.
- **FR18** – IF the target chat already has data from a bot in the backup THEN
  THE SYSTEM SHALL refuse the restore and change nothing.
- **FR19** – IF the backup file is damaged, incomplete, or cannot be read by
  the current version of a bot THEN THE SYSTEM SHALL refuse the restore, say
  why, and change nothing.
- **FR20** – WHEN a restore succeeds THE SYSTEM SHALL tell the chat, in the
  group's language, that its data is back and from which date it is.
- **FR21** – WHEN a restore succeeds THE SYSTEM SHALL NOT send the reminders
  and alerts that fell into the time the group was deleted. It SHALL continue
  with those due from then on.
- **FR22** – A restore SHALL keep the backup file until it expires under FR14.

## Non-functional requirements

- **NFR1 – Coverage.** Every deployed bot supports this, including the expenses
  bot, which existing groups still use. A bot added later must support it too.
- **NFR2 – Privacy.** Backup files hold names, phone ids and history. Only the
  operator can read them, and they are never sent to a chat or put in the
  source repository.
- **NFR3 – Durability.** Backup files survive a restart and a redeploy.
- **NFR4 – Compatibility.** A backup stays restorable for its full 90 days,
  even if a bot was updated in between.
- **NFR5 – Traceability.** Deletions, restores and expiries are recorded for
  the operator with time and reference, without message contents.
- **NFR6 – Languages.** All chat texts exist in German and English.

## Out of scope

- Restoring from the chat, by command or code.
- Removing the Signal or WhatsApp group itself, or its members or messages.
- Deleting one person's data, or only part of a group's data.
- Merging a backup into a chat that already has data.
- Deleting groups automatically because they are inactive.
- A bot's own automatic cleanup, such as the festival bot's after the festival
  (spec 010). It creates no backup under this spec, so that data is really gone.
- Copies outside the databases, such as technical server logs or backups of the
  whole server. They follow their own retention.
- The decommissioned grocery bot.

## Acceptance criteria

**FR1** – Given a set-up group, when an admin asks to delete it, then the bot
lists what will be removed, mentions leaving and the 90 days, asks for
confirmation, and all data is unchanged.

**FR2** – Given a group with an admin Anna and a member Ben, when Ben asks to
delete it, then the bot refuses and names the admin rule. Given a chat without
admins, when Ben asks, then he gets the confirmation question.

**FR3** – Given Anna asked for deletion, when Ben confirms, then nothing is
deleted. When Anna confirms after 9 minutes, then the group is deleted. When
she cancels, or confirms after 11 minutes, then nothing is deleted.

**FR4** – Given an admin writes "we don't need you any more, delete everything",
when the bot understands it as a deletion, then it asks for confirmation first.

**FR5** – Given a chat with data from two bots, when deletion is confirmed, then
exactly one new backup file exists, it contains the data of both, and it was
checked before the first record was removed.

**FR6** – Given the backup location cannot be written to, when deletion is
confirmed, then all data is still there, the bot is still in the group, and it
says that the deletion failed.

**FR7** – Given groups A and B, when A is deleted, then no database holds any
record of A, and B's data is identical to before.

**FR8** – Given removal fails after the first of two bots, when the failure is
handled, then the chat's data is either all present or all removed, the backup
exists, and the operator has been told.

**FR9** – Given a German group, when deletion finishes, then it gets one German
goodbye message with the reference and the last restore date, and the bot is no
longer a member.

**FR10** – Given a direct chat, when deletion finishes, then nothing is sent
after the goodbye message. Given a group the bot cannot leave, then it stays
silent there and the operator is told.

**FR11** – Given a deleted group had a reminder due tomorrow, when tomorrow
comes and a release is announced, then the group receives neither.

**FR12** – Given a deleted group, when the bot is added again, then it starts
setup as for a new group and shows no old data.

**FR13** – Given two deleted groups, when the operator lists the backups, then
both appear with all the fields of FR13.

**FR14** – Given one backup 89 days old and one 90 days old, when expiry runs,
then only the second is removed.

**FR15** – Given a backup 5 days old, when the operator removes it, then it is
gone and no longer listed.

**FR16** – Given a backup of a Signal group, when the operator restores it into
a new, empty WhatsApp group with the bot in it, then members, settings, entries
and history match the backup.

**FR17** – Given a backup and a target, when the operator asks for a preview,
then source, target and amounts are shown and no database has changed.

**FR18** – Given a target chat already set up with the same bot, when a restore
is attempted, then it is refused and the target's data is unchanged.

**FR19** – Given a backup file cut off in the middle, when a restore is
attempted, then it is refused with the reason and nothing has changed.

**FR20** – Given an English group deleted on 3 March, when it is restored, then
it gets an English message saying its data from 3 March is back.

**FR21** – Given a weekly reminder and three weeks of deletion, when the group
is restored, then no missed reminder is sent and the next one comes on time.

**FR22** – Given a backup restored on day 10, when day 11 comes, then the file
is still listed with its original expiry date.

**FR23** – Given a group whose admin has left, when the operator deletes it on
the server and confirms, then one checked backup exists, the data is gone, and
the bot says goodbye and leaves. Given a group the bot has already left, then
the same happens without a message. Given the operator does not confirm, then
nothing has changed.

## Open questions

None. Decided on 2026-12-31:

- Admins delete from the chat, with confirmation; the operator can also delete
  on the server (FR2, FR3, FR23).
- The bot leaves afterwards (FR9).
- Deletion covers the data of every bot the chat has used (FR5, FR7).
- Only databases are cleared; server logs and whole-server backups are not.
- Only the operator restores, and never into a chat that already has data
  (FR16, FR18).
- Backups are kept for 90 days (FR14).

Defaults accepted at approval on 2026-12-31:

- The confirmation is valid for 10 minutes (FR3).
- Reminders missed during the deletion are skipped (FR21).
