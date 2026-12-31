# Changelog

## 2026-12-31 – Stats always come with their charts

### For the groups

```chores-de
📊 Statistik jetzt immer mit Diagramm

„meine statistik“ und „gruppen statistik“ schicken die Diagramme jetzt gleich mit. „gruppen statistik aufgabe Bad“ zeigt, wer diese Aufgabe gemacht hat.

Die eigenen Diagramm-Befehle braucht ihr nicht mehr. Wer sie noch tippt, bekommt einfach die Statistik.
```

```chores-en
📊 Stats now always come with charts

"my stats" and "group stats" now send their charts right away. "group stats chore bathroom" shows who did that chore.

You no longer need the separate chart commands. If you still type one, you simply get the stats.
```

```rentals-de
📊 Statistik jetzt immer mit Diagramm

„statistik“ schickt jetzt gleich die Preisdiagramme mit, gesamt und pro Nacht. „verlauf <Name>“ zeigt den Preisverlauf der Unterkunft als Diagramm, sobald es zwei Preise gibt.

Die eigenen Diagramm-Befehle braucht ihr nicht mehr. Wer sie noch tippt, bekommt einfach die Statistik.
```

```rentals-en
📊 Stats now always come with charts

"stats" now sends the price charts right away, total and per night. "history <name>" shows the rental's prices as a chart once there are two.

You no longer need the separate chart commands. If you still type one, you simply get the stats.
```

```expenses-de
📊 Statistik jetzt immer mit Diagramm

„statistik“ schickt jetzt gleich die Diagramme mit: eure Zahlungen, Salden, wer wie viel bezahlt hat und die größten Ausgaben.

Die eigenen Diagramm-Befehle braucht ihr nicht mehr. Wer sie noch tippt, bekommt einfach die Statistik.
```

```expenses-en
📊 Stats now always come with charts

"stats" now sends the charts right away: payments, balances, who paid how much and the biggest expenses.

You no longer need the separate chart commands. If you still type one, you simply get the stats.
```

### Under the hood

- Specs 005 FR8 and 007 FR11: every stats reply carries its charts; the separate chart commands are
  gone from help and the tutorial but still answer with the stats (or history). Expense stats send
  up to four charts. With too little data the text comes alone.

## 2026-12-31 – Rental bot: wishes in your own words

### For the groups

Only the rental bot changed; chore and expense chats get no message.

```rentals-de
💬 Neu: Sagt einfach, was ihr braucht

Habt ihr eine Reise angelegt, versteht der Bot jetzt auch Wünsche, die nebenbei fallen. Zum Beispiel:
• „Wir nehmen doch den Hund mit“
• „Oma kommt mit, sie sitzt im Rollstuhl“
• „Ein Kamin wäre schön“
• „Mindestens 2 Toiletten wären gut“

Der Bot merkt sich das als Anforderung der Reise, sagt euch, was er verstanden hat, und prüft alle Häuser: ✓ erfüllt, ✗ nicht erfüllt, ? steht nicht auf der Seite. Habt ihr mehrere Reisen, nennt die Reise dazu.

❌ Falsch verstanden? Schreibt z. B. „vergiss die Anforderung Küche“.

🏠 Wisst ihr mehr als die Webseite, schreibt es in einem Satz: „Haus 1 hat 5 Schlafzimmer, 2 Bäder und 3 Toiletten“. Jede Zahl zählt einzeln, und eure Angabe geht vor.
```

```rentals-en
💬 New: just say what you need

Once you have created a trip, the bot also understands wishes you mention in passing. For example:
• "We're taking the dog after all"
• "Grandma is coming, she's in a wheelchair"
• "A fireplace would be nice"
• "At least 2 toilets would be good"

The bot saves it as a requirement of the trip, tells you what it understood and checks every house: ✓ met, ✗ not met, ? not on the page. If you have several trips, name the trip.

❌ Got it wrong? Write e.g. "forget the kitchen requirement".

🏠 If you know more than the website, say it in one sentence: "House 1 has 5 bedrooms, 2 bathrooms and 3 toilets". Each number counts on its own, and what you say comes first.
```

### Under the hood

- Spec 014 FR24: a message with no request gets a second, focused LLM question ("does this imply
  something the house needs?"). Only in chats with a trip; it costs one more LLM call per such message.
- Stored requirement names are in the prompt, so the same need in other words is not stored twice.
  `_own_subject` keeps "at least 6 beds" from replacing "bedrooms".
- Counts of unlisted things ("at least 2 toilets") are free text that the LLM compares with the page.
- FR10: notes that list counts are split into one fact each; the LLM reads free notes for free-text
  requirements (`answer_from_notes`, cached in `requirement_page_answer` under `notes:` keys).
- New live eval: `evals/run_wish_eval.py`.

## 2026-12-31 – The bot replies when a group is renamed

### For the groups

```chores-de
✏️ Neu: Der Bot merkt, wenn ihr eure Gruppe umbenennt

Gebt ihr der Gruppe einen neuen Namen, antwortet der Bot einmal kurz, z. B.:
„Neuer Gruppenname: „WG Bad“. Ich bin weiter für euch da.“

Ihr müsst dafür nichts tun. Alles bleibt, wie es ist: Der Bot kennt eure Gruppe weiter, auch mit neuem Namen.
```

```chores-en
✏️ New: the bot notices when you rename your group

When you give the group a new name, the bot replies once, e.g.:
"New group name: "Flat 3B". I'm still here for you."

You don't need to do anything. Everything stays as it is: the bot still knows your group under its new name.
```

```rentals-de
✏️ Neu: Der Bot merkt, wenn ihr eure Gruppe umbenennt

Gebt ihr der Gruppe einen neuen Namen, antwortet der Bot einmal kurz, z. B.:
„Neuer Gruppenname: „WG Bad“. Ich bin weiter für euch da.“

Ihr müsst dafür nichts tun. Alles bleibt, wie es ist: Der Bot kennt eure Gruppe weiter, auch mit neuem Namen.
```

```rentals-en
✏️ New: the bot notices when you rename your group

When you give the group a new name, the bot replies once, e.g.:
"New group name: "Flat 3B". I'm still here for you."

You don't need to do anything. Everything stays as it is: the bot still knows your group under its new name.
```

```expenses-de
✏️ Neu: Der Bot merkt, wenn ihr eure Gruppe umbenennt

Gebt ihr der Gruppe einen neuen Namen, antwortet der Bot einmal kurz, z. B.:
„Neuer Gruppenname: „WG Bad“. Ich bin weiter für euch da.“

Ihr müsst dafür nichts tun. Alles bleibt, wie es ist: Der Bot kennt eure Gruppe weiter, auch mit neuem Namen.
```

```expenses-en
✏️ New: the bot notices when you rename your group

When you give the group a new name, the bot replies once, e.g.:
"New group name: "Flat 3B". I'm still here for you."

You don't need to do anything. Everything stays as it is: the bot still knows your group under its new name.
```

### Under the hood

- Spec 001 FR16: the router keeps each group's last known name (`group_names` in router.db), from
  Signal group updates and messages, WAHA's `group.v2.update` (now in `WHATSAPP_HOOK_EVENTS`) and
  both group lists a minute after it starts. A new name gets one reply in the bot's language;
  members, descriptions, first sight, groups without a bot, moved or deleted groups stay silent.

## 2026-12-31 – fewo-direkt: one watcher per house (operator only)

### Under the hood

- Spec 011: a fewo-direkt load covers every watch on the house, in every chat and trip, whatever
  its guest count or way of writing the link (matched by the house number). One calendar per
  house (`calendars.guests` = 0); a stay with another guest count than the load gets the answer
  for its dates and its price as an estimate. No message to the chats.

## 2026-12-31 – Delete a group, with a backup for 90 days

### For the groups

```chores-de
🗑️ Neu: Ihr könnt eure Gruppe beim Bot löschen

Wenn ihr den Bot nicht mehr braucht, schreibt ein Admin: admin gruppe löschen
Gibt es keine Admins, darf das jede Person in der Gruppe.

❓ Der Bot zeigt euch zuerst, was er löscht, und fragt nach. Erst mit „ja löschen“ geht es los. Danach verabschiedet er sich und verlässt die Gruppe.

💾 Aus Versehen gelöscht? Wer den Bot betreibt, kann 90 Tage lang alles wiederherstellen. Den Code dafür schickt der Bot zum Abschied.

⏰ Außerdem: Hat eine Aufgabe eine eigene Uhrzeit, z. B. 18:00, kommt jetzt jede Erinnerung um diese Zeit. Bisher kamen die späteren manchmal schon um 8:00.
```

```chores-en
🗑️ New: you can delete your group from the bot

If you no longer need the bot, an admin writes: admin delete group
If there are no admins, anyone in the group can do it.

❓ The bot first shows what it will delete and asks you to confirm. Nothing happens until you reply "yes delete". Then it says goodbye and leaves the group.

💾 Deleted by mistake? The person who runs the bot can bring everything back for 90 days. The bot sends you the code for that when it says goodbye.

⏰ Also: if a chore has its own time, e.g. 18:00, every reminder now comes at that time. Until now, later ones sometimes came at 8:00.
```

```rentals-de
🗑️ Neu: Ihr könnt eure Gruppe beim Bot löschen

Wenn ihr den Bot nicht mehr braucht, schreibt ein Admin: admin gruppe löschen
Gibt es keine Admins, darf das jede Person in der Gruppe.

❓ Der Bot zeigt euch zuerst, was er löscht, und fragt nach. Erst mit „ja löschen“ geht es los. Danach verabschiedet er sich und verlässt die Gruppe.

💾 Aus Versehen gelöscht? Wer den Bot betreibt, kann 90 Tage lang alles wiederherstellen, auch Häuser und Reisen. Den Code dafür schickt der Bot zum Abschied.

💶 Außerdem bei fewo-direkt: Beobachtet ihr ein Haus für mehrere Zeiträume, kann der Preis für einige davon geschätzt sein und um ein paar Euro abweichen.
```

```rentals-en
🗑️ New: you can delete your group from the bot

If you no longer need the bot, an admin writes: admin delete group
If there are no admins, anyone in the group can do it.

❓ The bot first shows what it will delete and asks you to confirm. Nothing happens until you reply "yes delete". Then it says goodbye and leaves the group.

💾 Deleted by mistake? The person who runs the bot can bring everything back for 90 days, including houses and trips. The bot sends you the code for that when it says goodbye.

💶 Also, for fewo-direkt: if you watch one house for several date ranges, the price for some of them may be an estimate and a few euros off.
```

```expenses-de
🗑️ Neu: Ihr könnt eure Gruppe beim Bot löschen

Wenn ihr den Bot nicht mehr braucht, schreibt ein Admin genau das: admin gruppe löschen
Gibt es keine Admins, darf das jede Person in der Gruppe.

❓ Der Bot zeigt euch zuerst, was er löscht, und fragt nach. Erst mit „ja löschen“ geht es los. Danach verabschiedet er sich und verlässt die Gruppe.

💾 Aus Versehen gelöscht? Wer den Bot betreibt, kann 90 Tage lang alles wiederherstellen, auch Ausgaben und Rückzahlungen. Den Code dafür schickt der Bot zum Abschied.
```

```expenses-en
🗑️ New: you can delete your group from the bot

If you no longer need the bot, an admin writes exactly this: admin delete group
If there are no admins, anyone in the group can do it.

❓ The bot first shows what it will delete and asks you to confirm. Nothing happens until you reply "yes delete". Then it says goodbye and leaves the group.

💾 Deleted by mistake? The person who runs the bot can bring everything back for 90 days, including expenses and settlements. The bot sends you the code for that when it says goodbye.
```

### Under the hood

- Spec 011 tasks 5, 6, 8, 9, 10: fewo-direkt reads one calendar per house a day, HomeToGo checks one stay;
  new tables `calendars` and `stay_changes`. Free-text periods and lengths are not wired to the chat yet.
- Every container names its DNS server (after a server restart some had none).
- Spec 016. The router runs deletions and restores in one worker thread
  (`group_data.py`, `group_data_jobs.py`, `backup_files.py`, `router_data.py`). Each bot has
  `/internal/backup/{count,export,delete,import}` on top of `scope_backup.py`, and
  `scope_guard.py` keeps late work from writing to or messaging a deleted chat. Both files are
  byte-identical in all three bots.
- Backups: one JSON file per chat in the new volume `group-backups` (`/backups`, bot-router
  only), checked before anything is removed, expired after 90 days.
- Operator: `python group_backups.py chats | delete | list | restore | remove | log`. Messages
  about stuck jobs go to `RENTAL_OPERATOR_NUMBER`, or only to the log if it is not set.
- Free text: new kind `delete_group` in the chore and rental bots; it only leads to the
  router's question.
- After a restore, reminders and alerts from the time in between are not sent. For that, the
  chore bot's reminder times are now counted from when a reminder was due (spec 004 FR2, FR14).
- `broadcast_changelog.py` skips chats that are deleted, or being deleted or restored.

## 2026-12-30 – Page reader: switch to spec 015 after the trial (operator only)

No chat notices anything, so there is no message.

- Mac mini: Patchright 1.66.1 installed in `~/page-reader/.venv`; the spec 015 reader
  (`browser` field, `loads.json` ledger) staged in `~/page-reader/next/`.
- `next/switch.sh` waits for the trial (pid 3446, ends about 2026-12-31 21:16), keeps the old
  files in `before-015/`, puts the new ones in and reloads the LaunchAgent. Log:
  `~/page-reader/next/switch.log`. Not done now: the ledger's 1 load/hour cap could refuse the
  trial's hourly loads, which are 60 minutes apart.
- The plist's `PAGE_READER_HOST` becomes 192.168.178.109, so the rental bot can reach the reader
  (token still required; the mini's firewall is off, nothing changes outside the home network).

## 2026-12-30 – Rental bot: everyday wording; fewo-direkt prices prepared

### For the groups

Only the rental bot changed; chore and expense chats get no message.

```rentals-de
🔧 Ferienhaus-Bot versteht mehr Alltagssprache

📅 „Schaut mal, <Link> für 10 Leute vom 5.6. bis 19.6.2027“ übernimmt Daten und Gäste. Ein Link „für die Skireise“ bekommt die Daten der Reise.

👍 Auf Rückfragen reicht „passt“, „ok“, „klar“ oder „nö“. Wer mitten im Hinzufügen etwas anderes schreibt, bekommt eine normale Antwort; das Hinzufügen wartet.

🗑️ „Schmeiß das Chalet raus“ entfernt ein Haus, nach einer Rückfrage.

📝 „Nur 3 Schlafzimmer, nicht 4“ gilt jetzt als Schlafzimmerzahl. „Vergesst das mit dem Fernseher“ findet die passende Notiz, und „dürfen wir den Hund mitnehmen?“ beantwortet der Bot mit eurer Notiz dazu.

🧳 „Wir sind jetzt 8“ ändert die Reise, wenn ihr nur eine habt.
```

```rentals-en
🔧 Rental bot understands more everyday wording

📅 "Look, <link> for 10 people from 5 June to 19 June 2027" takes the dates and guests. A link "for the ski trip" gets the trip's dates.

👍 "ok", "sure", "sounds good" or "nope" answer the bot's questions. Writing something else in the middle of adding a house gets a normal answer; the add waits.

🗑️ "Throw out the chalet" removes a house, after asking you first.

📝 "only 3 bedrooms, not 4" now counts as the bedroom number. "forget the TV note" finds the right note, and "can we bring the dog?" is answered with your note about it.

🧳 "we're 8 now" changes the trip if you have only one.
```

### Under the hood

- Spec 007 FR4 / spec 015: `browser_sites.py` reads fewo-direkt through the page reader
  (`page_tiers.read_stay`), one stay per slot, 07:00-23:00 Berlin, each stay ~daily, asked stays
  first; answers in `page_answers` (shared per link, dates, guests); the poller takes price and
  availability from there (`apply_answer`), no good read for 3 days = failed read. Background
  thread in app.py (every 5 min). Off while `PAGE_READER_URL`/`PAGE_READER_TOKEN` are unset (as
  on the server today); the chat texts "you'll get them around HH:MM" and the "can't check, here's
  the link" reply only appear once it is on. Spec 015 tasks 1-9 merged from
  `feature/rental-rough-period`.
- Spec 012 FR3/FR23-25: `stay_text.py`, trips named in the text, `utils.yes_no`, pending add lets
  non-answers through, `remove_listing` kind (always confirmed), name prefixes, room-count notes,
  note lookup by word stems, read-only replies during a pending plan, one-trip default.
- User tests: scenarios 21-24 (everyday wording against the Mac mini LLM), fewo-direkt flow in 02
  with a fake page reader built from two real trial loads, `@clock`/`@background-read`.
  `user_tests/BUGS.md` lists bugs 14-25.

## 2026-12-30 – Rental bot: no false alarms when a website is down; fixes from the user tests

### For the groups

Only the rental bot changed; chore and expense chats get no message.

```rentals-de
🔧 Ferienhaus-Bot: weniger Fehlalarme, mehr Antworten

🌐 Ist eine Webseite mal nicht erreichbar, meldet der Bot das nicht mehr als „belegt“. Er behält die letzten Werte. Erst wenn sie 3-mal hintereinander nicht lesbar ist, sagt er einmal Bescheid.

📅 Daten gehen jetzt auch deutsch: 7.8.2027 oder 07.08.2027. Und „schaut mal, <Link> für 8 Leute vom 7.8. bis 21.8.2027“ übernimmt Daten und Gäste direkt.

❓ Fragen zu Casamundo-Häusern klappen jetzt, z. B. „wie viel kostet das Chalet pro Nacht?“ oder „hat das Chalet eine Sauna?“.

🧳 Kommt ein Haus in eine Reise mit anderen Daten, meldet der Bot bei der ersten Prüfung einmal die Preise für diese Daten.

📝 Notizen lesen sich jetzt normal, z. B. „Notiz gespeichert: Kamin kaputt“. „Notiz Haus 7“ bei nur 3 Häusern landet nicht mehr bei Haus 1, der Bot fragt nach.

🏠 fewo-direkt-Links lassen sich wieder hinzufügen. Den Preis liest der Bot dort noch nicht.
```

```rentals-en
🔧 Rental bot: fewer false alarms, more answers

🌐 When a website is down for a moment, the bot no longer reports the house as "booked". It keeps the last values. Only if it can't read the site 3 times in a row does it tell you, once.

📅 Dates also work the German way now: 7.8.2027. And "look, <link> for 8 people from 7 Aug to 21 Aug 2027" takes the dates and guests straight away.

❓ Questions about Casamundo houses now work, e.g. "how much is the chalet per night?" or "does the chalet have a sauna?".

🧳 When a house goes into a trip with other dates, the first check tells you its prices for those dates once.

📝 Notes read normally now, e.g. "Note saved: fireplace broken". "note for house 7" when there are only 3 houses no longer lands on house 1; the bot asks which one.

🏠 fewo-direkt links can be added again. The bot can't read their price yet.

💶 Prices in English chats are written €5,085.97 now.
```

### Under the hood

- Spec 007 FR7: `ScrapeResult.read_failed` (HomeToGo without an availability answer, a page that
  does not load). The poller then stores nothing (no `keep_last_known`, no history row, no
  `last_checked_at`) and counts `listings.failed_reads`; at 3 `PollOutcome.unreadable` sends
  `format_unreadable_message` once. Trip targets: a failed read saves no check state.
- Spec 007 FR3: `HomeToGoAdapter.matches` needs an offer id; `registry.scrape` re-detects a stored
  adapter that does not match the link (old fewo-direkt rows). Price still needs spec 015's browser.
- Spec 007 FR5: location only from `location_name`; `format_money` English `€5,085.97`.
- Spec 007 FR4: `utils.parse_date` also takes D.M.YYYY and D.M.YY; a free-text add passes the
  intent's start, end and guests to `add` (`action_plan._stay`).
- Spec 013 FR16a: the first check of a trip's dates compares with the listing row when it is the
  same stay, else reports `first_read` ("First check of … for these dates").
- Spec 012 FR1/FR3/FR6: `record_page_facts` also records API results without a page (title and
  place as page text); `listing_render.fact_label` names keys in de/en; free notes show their text;
  `show_value` gives German yes/no and decimals; "von einem Gruppenmitglied". An out-of-range house
  number resolves to `Ambiguous` and is never matched by `fuzzy_listing`.
- `free_text`: the `check` command's description gives "any news on the prices?" as an example.
- User tests: `HouseRentalTracker/user_tests/BUGS.md` lists the 13 bugs found and their state;
  new checks in scenarios 01, 05–08, 10, 14, 20; unit tests in `test_read_failures.py`.

## 2026-12-30 – Rental bot: the link is enough; Casamundo total price; real guest capacity

### For the groups

Only the rental bot changed; chore and expense chats get no message.

```rentals-de
🔧 Ferienhaus-Bot: Link genügt

🏠 Neues Haus? Einfach „hinzufügen <Link>“. Der Bot holt den Namen aus dem Inserat, z. B. „Familienorientiertes Chalet mit Garten“, und fragt gleich nach den Daten.

✏️ Anderer Name gewünscht? Während des Hinzufügens „name Sauna-Chalet“ schreiben.

💶 Bei Casamundo-Häusern zeigt der Bot jetzt auch den Gesamtpreis und die Reinigungsgebühr. Bei der nächsten Prüfung meldet er sie deshalb einmal als Änderung.

👥 Korrektur bei „mindestens X Gäste“: Der Bot hat bisher die gesuchte Gästezahl für die Größe des Hauses gehalten. Ein Haus für 6 galt so bei einer Reise für 8 als passend. Jetzt zählt nur, was im Inserat steht. Steht dort nichts, ist es „unbekannt“. Schreibt dann einfach z. B. „Notiz Haus 2: max. 8 Gäste“. Bei der nächsten Prüfung meldet der Bot, wo sich dadurch etwas ändert.
```

```rentals-en
🔧 Rental bot: the link is enough

🏠 New house? Just "add <link>". The bot takes the name from the listing, e.g. "Familienorientiertes Chalet mit Garten", and goes straight to the dates.

✏️ Want another name? Write "name Sauna Chalet" while adding.

💶 For Casamundo houses the bot now also shows the total price and the cleaning fee. Because of that, the next check reports them once as a change.

👥 Fix for "at least X guests": the bot took the number of guests you searched for as the size of the house, so a house for 6 counted as fitting a trip for 8. Now only what the listing says counts. If it says nothing, it's "unknown": just write e.g. "note for house 2: sleeps 8". The next check tells you where this changes a result.
```

### Under the hood

- Spec 007 FR2: `listing_name.py` reads the title (HomeToGo `rental-app-data`, else JSON-LD name,
  og:title, `<title>`), keeps the first clause (≤ 40 chars), drops the site name, adds "(place)"
  from a trailing "- place", rejects bot-check/error titles, and numbers duplicates. `add <link>`
  and the step-by-step link step skip the name question; `name <x>` works at every later step.
  No usable title: the old name question with the host as suggestion.
- Spec 007 FR4: `_parse_price_details` reads Casamundo's `content.priceDetails` (travelPrice,
  nightPrice, `FINAL_CLEANING` items). `bookingDetails` in the same answer hid it, so totals were
  always n/a. Existing Casamundo listings get one change message at the next check.
- Spec 007 FR4: no scraper sets `guests_max` to the searched guests any more (HomeToGo: None;
  JSON-LD: `occupancy` maxValue/value). `Storage._drop_searched_guest_counts` deletes every
  `max_guests` page fact once (bot_state `fix:capacity_was_search_guests`), invalidates facts
  derived from it and clears `listings.guests_max`. Notes are kept. Requirement results that
  move from met/not met to unknown are announced at the next check (spec 014 FR15).
- Spec 014 FR10: a note with one number next to a guest word ("max. 8 Gäste", "sleeps 8") is
  stored as `max_guests` (`listing_questions._capacity_answer`).
- New `HouseRentalTracker/user_tests/`: whole chats sent through `/internal/handle` and the
  scheduled poll, a fake web with the two real sample listings recorded, `@known` for bugs not
  fixed yet, `--llm` for free text. See its README.

## 2026-12-30 – Chore bot: a chore done several times

### For the groups

Only the chore bot changed; rental and expense chats get no message.

```chores-de
🔧 Putz-Bot: mehrmals erledigt

🔁 Du hast etwas mehrmals gemacht? Schreib es einfach so, z. B. „ich hab 4 mal die Spülmaschine ausgeräumt“. Der Bot fragt „'Spülmaschine' als erledigt markieren (4×)“, und nach „ja“ zählt es 4-mal in der Statistik.

🕒 Alle Einträge bekommen die aktuelle Uhrzeit. „rückgängig Spülmaschine“ nimmt einen davon zurück.
```

```chores-en
🔧 Chore bot: done several times

🔁 Did something more than once? Just say so, e.g. "I emptied the dishwasher 4 times". The bot asks "Mark 'Dishwasher' as done (4×)", and after "yes" it counts 4 times in the stats.

🕒 All entries get the current time. "undo done Dishwasher" takes back one of them.
```

### Under the hood

- Spec 006 FR17: new `times` slot for `mark_done` (prompt rule and example). `_llm_plan_action` puts
  `times` (2–20, else 1) into the plan; `_run_llm_plan` runs the done command that many times and
  stops early when a repeat fails (a one-time task is gone after its first done). Works in lists too.

## 2026-12-30 – Rental bot: trip settings and requirements

### For the groups

Only the rental bot changed; chore and expense chats get no message.

```rentals-de
🔧 Ferienhaus-Bot: Anforderungen pro Reise

📋 „einstellungen skifahren“ zeigt alles zu einer Reise auf einen Blick: Gäste, Daten oder Zeitraum, Startadresse und Anforderungen.

✅ Anforderungen festlegen, in eigenen Worten oder kurz:
• „Skifahren braucht mindestens 5 Schlafzimmer“
• „Skifahren: Fahrzeit unter 6 h“, „Sommer: Luftlinie höchstens 3000 km“
• „trip skifahren braucht sauna“, „trip skifahren ohne sauna“ (entfernen)
Die Gästezahl zählt automatisch als Anforderung.

🏠 Jedes Haus der Reise wird geprüft: ✓ erfüllt, ✗ nicht erfüllt oder ? unbekannt. Der Bot nimmt nur, was auf der Seite steht oder was ihr ihm sagt, und rät nie. Ihr seht das Ergebnis, wenn ihr ein Haus hinzufügt oder eine Anforderung ändert, mit „prüfe skifahren“ und als Zeile unter jedem Haus in der Liste. „Warum?“ zu einem Haus zeigt, woher es der Bot weiß.

💬 Ist etwas unbekannt, schreibt einfach z. B. „Haus 2 hat eine Sauna“.

🌙 Ändert sich nachts etwas (z. B. der Preis steigt über eure Grenze), meldet sich der Bot. Ändert ihr Gäste, Startadresse oder Daten, prüft er alle Häuser neu. Preise gelten dann als unbekannt, bis die nächste nächtliche Prüfung sie für die neuen Angaben gelesen hat.

🔤 Reisenamen müsst ihr nicht mehr genau treffen: „einstellungen familie 2027“ findet auch „2027-Familie“.
```

```rentals-en
🔧 Rental bot: requirements per trip

📋 "settings skiing" shows everything about a trip at a glance: guests, dates or window, start address and requirements.

✅ Set requirements in your own words or short:
• "skiing needs at least 5 bedrooms"
• "skiing: drive time under 6 h", "summer: straight-line distance at most 3000 km"
• "trip skiing need sauna", "trip skiing drop sauna" (remove)
The guest count counts as a requirement automatically.

🏠 Every house in the trip is checked: ✓ met, ✗ not met or ? unknown. The bot only uses what the page says or what you tell it, and never guesses. You see the result when you add a house or change a requirement, with "check skiing", and as a line under each house in the list. Ask "why" about a house to see where the bot got it from.

💬 If something is unknown, just write e.g. "house 2 has a sauna".

🌙 If something changes overnight (e.g. the price goes above your limit), the bot tells you. If you change the guests, start address or dates, it re-checks every house. Prices then count as unknown until the next nightly check has read them for the new settings.

🔤 Trip names no longer have to match exactly: "settings family 2027" also finds "2027-Family".
```

### Under the hood

- Spec 014 (FR1–FR23). New modules: `requirement_parse` (deterministic condition reader),
  `requirement_store` (`trip_requirement`, `trip_requirement_result`), `page_store` (`listing_page`,
  kept page text, no HTML), `requirement_llm` (`requirement_page_answer`, one LLM verdict per
  listing and question, quote must appear word for word, cached per text hash),
  `requirement_check` (pure `decide`, `check_house`/`check_trip`, `recheck_after_trip_change`,
  `after_poll`), `requirement_render` (de/en texts), `trip_match` (LLM pick of a trip name).
- The poller keeps each page's text; `app._run_poll` sends the requirement change alerts. No extra
  page loads anywhere.
- `trip_store.resolve_trip` asks the LLM only after the exact name match fails; creating or
  renaming a trip stays exact; at most one LLM call per short command.
- `trip_check_state.dates_stale` (new column) marks a price read made before a change of dates,
  window or guest count; reason `trip_changed`.
- `Storage.delete_listing` / `trip_store.delete_trip` delete the new rows explicitly; the four new
  tables move with the chat (spec 002). `action_plan` knows the four new kinds.
- Page-facts prompt reads every amenity and house rule; `rule:` false is kept as "no".
- Known limits: a German-only page term (e.g. "Skiraum") is not a page fact and falls back to the
  LLM answer on the kept text; a note like "Haus 2 hat 5 Schlafzimmer" does not answer a number
  requirement (write `bedrooms: 5`).
- 594 tests (`python -m unittest discover -p 'test_*.py'` in `HouseRentalTracker/`).

## 2026-12-30 – One local virtual env for scripts and tests (operator only)

No chat gets a message: nothing a user of a bot can notice changed.

Under the hood:
- New root `requirements.txt`: `paramiko` for the deploy and broadcast scripts plus every bot's
  `requirements.txt`. Build `.venv` (gitignored) once with
  `python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt`; `CLAUDE.md` now says to
  use it for scripts and tests instead of installing packages ad hoc.

## 2026-12-28 – Rental bot: a link in any sentence starts tracking

### For the groups

Only the rental bot changed; chore and expense chats get no message.

```rentals-de
🔧 Ferienhaus-Bot: Häuser per Link in eigenen Worten hinzufügen

🔗 Du kannst jetzt einfach schreiben „tracke folgendes Haus für Familie 2027 <Link>“ (oder ähnlich). Der Bot fängt dann an, das Haus hinzuzufügen, fragt wie gewohnt nach Name und Daten und legt es am Ende in die genannte Reise.

Bisher klappte das nur mit „für <Reise> <Link>“ oder „add <Link>“; bei anderen Formulierungen hat der Bot den Link für einen Hausnamen gehalten und nachgefragt.
```

```rentals-en
🔧 Rental bot: add houses by link in your own words

🔗 You can now just write "track this house for the summer trip <link>" (or similar). The bot starts adding the house, asks for a name and dates as usual, and puts it into the trip you named.

Before, this only worked as "for <trip> <link>" or "add <link>"; other wordings made the bot take the link for a house name and ask again.
```

### Under the hood

- Spec 013 FR10. New classifier kind `add_listing` in `free_text.py`; the link is taken from the
  message text (`_with_urls`), never from the model's copy, and a `trip_assign` whose house is a
  link becomes `add_listing`. `action_plan` runs it as `add für <trips> <link>`, so it goes through
  the same add flow; an unknown trip gets a create step and a confirmation first. Tests in
  `test_trip_add_flow.py` (`FreeTextAddTest`).

## 2026-12-28 – Deploy prunes old database backups (operator only)

No chat gets a message: nothing a user of a bot can notice changed.

Under the hood:
- `deploy_stack.py` now keeps the 10 newest timestamped backups of each database after taking a
  fresh one, and deletes the rest (spec 009 FR4). Hand-named backups such as
  `chores.db.bak-once-clean-20260820111742` are kept. A failed backup still stops the deploy
  before anything is pruned. Tested on the VM against throwaway volumes.
- Removed the leftover `HouseRentalTracker/docker-compose.yml` and `HouseChoreTracker/rental/`
  from `/home/signalbot/bots` on the VM (deploys upload but never delete).
- Deleted `/home/signalbot/HouseChoreTracker` on the VM, an unused June copy of the chore bot.
  `deploy_stack.py` no longer falls back to its `.env`; `restart_server.py` now restarts the live
  stack in `/home/signalbot/bots`, and `fix_stack_deploy.py` lost its step for the old folder.
  `docs/architecture.md` describes the current deploy.

## 2026-12-28 – Rental bot cleanup (operator only)

No chat gets a message: nothing a user of a bot can notice changed.

Under the hood:
- Deleted `HouseRentalTracker/docker-compose.yml`. The root `docker-compose.yml` is the only
  compose file for the rental bot (spec 009 FR1); the standalone one clashed with it on
  container name and port, and its volume would have opened an empty `rentals.db`.
- Deleted the empty `HouseChoreTracker/rental/` package that nothing imported.
- `TASKS.md`: marked the deploy file list and database backups as done (spec 009 FR4), and the old
  `projecthub_*` volumes and `/home/signalbot/ProjectHub` as already gone from the server.

## 2026-12-28 – Rental bot: trips with an open period

### For the groups

Only the rental bot changed; chore and expense chats get no message.

```rentals-de
📢 Neu beim Ferienhaus-Bot: Reisen mit ungefährem Zeitraum

🗓️ Wenn ihr das Datum noch nicht kennt, schreib es einfach so: „Datum für die Reise Familie 2027 soll irgendwann im Jahr 2027 sein, aber nicht Mai, Juni, Juli“. Der Bot merkt sich den Zeitraum und zeigt ihn in der Reiseliste („2027-01-01 – 2027-12-31, ohne Mai–Juli“).

ℹ️ Beobachtet werden Häuser weiterhin nur für feste Daten. Sobald ihr ein genaues Datum nennt („trip Familie 2027 dates 2027-09-05 - 2027-09-12“), ersetzt es den ungefähren Zeitraum.
```

```rentals-en
📢 New in the rental bot: trips with a rough period

🗓️ If you don't know the dates yet, just say so: "the dates for the Familie 2027 trip should be sometime in 2027, but not May, June, July". The bot remembers the period and shows it in the trip list ("2027-01-01 – 2027-12-31, not May–July").

ℹ️ Houses are still only watched for exact dates. As soon as you give exact dates ("trip Familie 2027 dates 2027-09-05 - 2027-09-12"), they replace the rough period.
```

### Under the hood

- Spec 013 FR23. `trips.window_start/window_end/window_skip` (added in
  `ensure_schema`), `trip_store.window_text`, `skip_months` in the classifier
  (`free_text.py`), `window` on `TripCreate`/`TripUpdate`. The watcher ignores
  it. Tests in `test_trip_free_text.py`. Not yet tried with the live model.

## 2026-12-28 – Rental bot: unclear messages are matched to a command

### For the groups

Only the rental bot changed; chore and expense chats get no message.

```rentals-de
📢 Neu beim Ferienhaus-Bot: Der Bot versteht jetzt auch freie Formulierungen

💬 Du musst den genauen Befehl nicht mehr kennen. „Was beobachten wir gerade?“ zeigt die Übersicht, „wie hat sich der Preis von Haus 2 verändert?“ den Verlauf, „schau mal nach Änderungen“ prüft sofort. Das gilt für übersicht, statistik, prüfen, webseiten, verlauf und hilfe, auch mehrere in einer Nachricht: „zeig die Übersicht und den Verlauf von Haus 2“ beantwortet der Bot nacheinander.

🧩 Auch Änderungen gehen frei und in mehreren Schritten: „Haus 2 in den Winter-Trip“ legt die Reise an, falls es sie noch nicht gibt, und fügt das Haus hinzu. Schreibst du einen Hausnamen falsch („Vila Sone“), sucht der Bot das ähnlichste Haus.

✅ Hat der Bot etwas deuten müssen oder sind es mehrere Änderungen, listet er die Schritte auf und fragt zuerst: antworte „ja“, „nein“ oder sag, was anders sein soll. Erst nach „ja“ ändert er etwas. Ist die Nachricht nur Gespräch, bleibt er still.
```

```rentals-en
📢 New in the rental bot: it now understands loose wording

💬 You no longer need to know the exact command. "What are we watching at the moment?" shows the overview, "how did the price of house 2 change?" the history, "check for changes" checks right away. This works for overview, stats, check, websites, history and help, even several in one message: "show the overview and the history of house 2" is answered one after the other.

🧩 Changes work in plain words and in several steps too: "put house 2 into the winter trip" creates the trip if it doesn't exist yet and then adds the house. If you misspell a house name ("vila sone"), the bot looks for the closest house.

✅ When the bot had to interpret something, or there are several changes, it lists the steps and asks first: answer "yes", "no", or say what should be different. It only changes something after "yes". If the message is just chat, it stays quiet.
```

### Under the hood

- Spec 012 FR21. New kind `command` in the shared classifier call (`free_text.py`),
  limited to `COMMANDS`; `commands._command_from_intent` re-runs `handle_command`
  with the canonical text. The model may list several commands (`commands`), run in order; one invalid entry voids all, unresolvable history refs are skipped. Same shape as the chore bot's `actions`, without its confirmation step since nothing is written. Tests in
  `test_listing_commands.py`.
- FR22/FR23. The classifier now answers `{"actions": [...]}` (flat answers still
  accepted); `free_text.classify_plan`. New `action_plan.py`: `build` fixes refs
  (`listing_resolver.fuzzy_listing`, difflib on trip names, inserts a `trip_new`
  step before an assign/move to an unknown trip), `needs_confirmation`, table
  `pending_plan (scope, sender)`, `handle_pending` (yes/no/correction via the
  model with `Context.previous_plan`). Single exact requests still run at once.
- Live check on the Mac mini (2026-12-28, `HouseRentalTracker/evals/run_intent_eval.py`):
  11/11. It also found that `LlmClient.complete` forced every call, intents
  included, into the page-extraction schema, so free text never worked live
  (3/11). Now `llm_extract.complete_json` asks for free-form JSON (intents,
  answer plans, page facts); the prompt's "2: " listing position is stripped
  from `listing_ref`.

## 2026-12-28 – Chore bot: skip a reminder once

### For the groups

Only the chore bot changed; rental and expense chats get no message.

```chores-de
📢 Neu beim Aufgaben-Bot: Erinnerung einmal überspringen

⏭️ Muss eine Aufgabe diese Woche nicht gemacht werden (z. B. Biokiste rausstellen)? Schreib „überspringe Biokiste“. Der Bot erinnert diesmal nicht daran und macht danach nach dem normalen Zeitplan weiter. Die Aufgabe bleibt bestehen und zählt nicht als erledigt, die Statistik ändert sich also nicht.

Auch frei: „Biokiste brauchen wir diese Woche nicht“.
```

```chores-en
📢 New in the chore bot: skip a reminder once

⏭️ Does a chore not need doing this week (e.g. putting out the organic waste bin)? Type "skip biokiste". The bot won't remind you this time and carries on with the normal schedule afterwards. The chore stays and does not count as done, so the stats don't change.

Or in plain words: "we don't need the biokiste this week".
```

### Under the hood

- Spec 004 FR13. New column `chores.skipped_at`; `Storage.skip_chore` sets it to
  the occurrence being skipped (or now, if overdue), `due_reminders` counts from
  the later of last completion and `skipped_at`, `mark_done` clears it. LLM
  intent `skip_chore` (same single call). `test_skip.py`.
- The live check of the free-text phrasing with the Mac mini model is still owed.

## 2026-12-28 – Rental bot: move a house between trips

### For the groups

Only the rental bot changed; chore and expense chats get no message.

```rentals-de
📢 Neu beim Ferienhaus-Bot: Haus in einen anderen Trip verschieben

🧳 Ein Haus, das schon in einem Trip ist, verschiebst du in einem Schritt: „trip verschieben 3 Skifahren nach Sommer“. Es kommt aus Skifahren heraus und in Sommer hinein, andere Trips des Hauses bleiben, und es wird weiter beobachtet. Ist das Haus nur in einem Trip, reicht „trip verschieben 3 Sommer“. Oder frei: „verschiebe Haus 3 von Skifahren in den Sommertrip“.

Ist das Haus in mehreren Trips und du nennst nicht, aus welchem, fragt der Bot nach und ändert nichts.
```

```rentals-en
📢 New in the holiday rental bot: move a house to another trip

🧳 A house that is already in a trip can be moved in one step: "trip move 3 Skiing to Summer". It leaves Skiing and joins Summer, the house's other trips stay, and it is still watched. If the house is in just one trip, "trip move 3 Summer" is enough. Or in plain words: "move house 3 from skiing to the summer trip".

If the house is in several trips and you don't say which one it leaves, the bot asks and changes nothing.
```

### Under the hood

- Spec 013 FR22. `trip_parse.TripMove`, `trip_store.move_between` (one
  transaction; false and no change when the house is not in the source trip),
  `trip_handlers._move`, classifier kind `trip_move` (same single LLM call), a
  line in the trip part of `help`.
- Spec 013 updated. The live check of the free-text phrasing with the Mac mini
  model is still owed, now also for "move house 3 from skiing to summer".

## 2026-12-28 – Rental bot: ask about a house, add notes, trips

### For the groups

Only the rental bot changed; chore and expense chats get no message.

```rentals-de
📢 Neu beim Ferienhaus-Bot

── Fragen zu Häusern und Notizen ──

🏠 Frag einfach nach einem Haus, z. B. „Wie viele Schlafzimmer hat Haus 3?“ oder „Gibt es dort eine Spülmaschine?“. Der Bot merkt sich alles, was auf der Inseratsseite steht, und antwortet daraus.

🔎 Steht etwas nicht auf der Seite, kann er es oft nachschlagen (z. B. „Wie weit ist es bis zum nächsten Skilift?“, „Wie lange fahren wir von München?“) oder ausrechnen (z. B. „Preis pro Person und Nacht?“). Er sagt immer dazu, woher die Angabe kommt: Inserat, Gruppennotiz, nachgeschlagen oder berechnet. Weiß er etwas nicht, sagt er das und rät nicht.

📝 Notizen: „Notiz Haus 3: Kamin ist kaputt“ speichert es für die Gruppe. Eine Gruppennotiz gilt vor der Seite. Zum Entfernen schreib z. B. „Lösche die Notiz Kamin für Haus 3“.

📋 „Was weißt du über Haus 3?“ zeigt alles, was der Bot zu dem Haus weiß, jeweils mit Herkunft und Datum.

Bei mehreren Häusern ohne Angabe fragt der Bot nach, welches du meinst. Nachrichten, die nichts mit den Häusern zu tun haben, ignoriert er weiter.

── Reisen (Trips) ──

🧳 Plant ihr mehrere Urlaube, legt für jeden einen Trip an, z. B. „trip neu Skifahren 14.-21.2. 6 Gäste ab München“. Datum, Gästezahl und Startadresse sind optional und lassen sich später ändern: „trip Skifahren datum 15.-22.2.“, „trip Skifahren gäste 5“, „trip Skifahren start Köln“, „trip Skifahren umbenennen Skiwoche“.

🏠 Unterkünfte zuordnen: „trip zuordnen 3 Skifahren“ (auch mehrere: „trip zuordnen 3 Skifahren, Sommer“) oder frei: „pack Haus 3 in den Sommertrip“. Wieder heraus: „trip entfernen 3 Skifahren“ oder „nimm Haus 1 aus Skifahren raus“. Die Unterkunft bleibt dabei immer beobachtet.

📋 „trips“ zeigt alle Trips mit Daten, Gästen, Startadresse und Anzahl Häuser. „liste Skifahren“ zeigt nur die Häuser dieses Trips. Die normale Liste ist erst gruppiert nach Trip, sobald es einen Trip gibt; ein Haus in zwei Trips steht unter beiden, der Rest unter „Kein Trip“.

🔔 Der Bot prüft jedes Haus für die Daten und die Gästezahl des Trips (bei mehreren Trips einmal pro Trip). Die Meldung beginnt dann mit „🧳 Trip 'Skifahren': 14.–21. Februar 2027 · 6 Gäste“. Ist ein Trip vorbei, schreibt der Bot das einmal und prüft dafür nichts mehr. Der Trip bleibt in der Liste, bis ihr ihn löscht.

➕ Neues Haus: „für Skifahren <Link>“ legt es gleich in den Trip. Ohne Angabe fragt der Bot, für welchen Trip es ist; antworte mit dem Namen oder „keine“.

🗑️ „trip löschen Skifahren“ fragt erst nach (ja/nein); die Häuser bleiben beobachtet. Ist der Bot unsicher, welchen Trip oder welches Haus du meinst, fragt er nach und ändert nichts.

Chats ohne Trips merken keinen Unterschied.
```

```rentals-en
📢 New in the holiday rental bot

── Questions about houses and notes ──

🏠 Just ask about a house, e.g. "How many bedrooms does house 3 have?" or "Is there a dishwasher?". The bot remembers everything the listing page says and answers from that.

🔎 If the page doesn't say, it can often look it up (e.g. "How far is the nearest ski lift?", "How long is the drive from Munich?") or work it out (e.g. "price per person per night?"). It always tells you where an answer comes from: listing page, group note, looked up or computed. If it doesn't know, it says so and doesn't guess.

📝 Notes: "note for house 3: fireplace is broken" saves it for the group. A group note wins over the page. To remove one, write e.g. "remove the fireplace note for house 3".

📋 "What do you know about house 3?" shows everything the bot knows about that house, each fact with its source and date.

With several houses and no name, the bot asks which one you mean. Messages that have nothing to do with the houses are still ignored.

── Trips ──

🧳 Planning several holidays? Create a trip for each, e.g. "trip new Skiing 14.-21.2. 6 guests from Munich". Dates, guest count and start address are optional and can be changed later: "trip Skiing dates 15.-22.2.", "trip Skiing guests 5", "trip Skiing start Cologne", "trip Skiing rename Ski week".

🏠 Put houses in a trip: "trip add 3 Skiing" (several at once: "trip add 3 Skiing, Summer") or in plain words: "put house 3 in the summer trip". To take one out: "trip remove 3 Skiing" or "take house 1 out of skiing". The house is always still watched.

📋 "trips" shows all trips with dates, guests, start address and number of houses. "list Skiing" shows only that trip's houses. Once there is a trip, the normal list is grouped by trip; a house in two trips appears under both, the rest under "No trip".

🔔 The bot checks each house for the trip's dates and guest count (once per trip if a house is in several). The alert then starts with "🧳 Trip 'Skiing': 14–21 February 2027 · 6 guests". When a trip is over the bot says so once and stops checking for it. The trip stays in the list until you delete it.

➕ New house: "for Skiing <link>" puts it straight into the trip. Without a trip the bot asks which trip it is for; reply with the name or "none".

🗑️ "trip delete Skiing" asks first (yes/no); the houses stay watched. If the bot is unsure which trip or house you mean, it asks and changes nothing.

Chats without trips notice no difference.
```

### Under the hood

- Spec 012: new `listing_fact` table (one row per fact, mark `page` / `note` /
  `looked_up` / `computed`), moved with the group (spec 002) and deleted when a
  listing is removed. `listing_facts` store functions take an open connection
  first and key by `scope_id`.
- Page facts are read on track and refreshed on every watcher check
  (`page_facts`, hooks in `poller`, `scrapers`, `scrape_types`); a read with no
  facts keeps the old ones. Stored lookups and calculations are dropped when a
  fact they were based on changes.
- Lookups (`lookups`) use Nominatim, OSRM, Overpass and Wikipedia (free, no key)
  services only, sending just the place and the thing looked up.
- `free_text` classifies free text (explicit note forms without the LLM, else
  one local-LLM call); `handle_command` ends with `listing_questions` before
  the group-silence fall-through. Drive time starts come from
  `start_points`, which delegates to `trip_planner` (spec 013), else the chat's
  `drive from`.
- Specs 012, 007 (FR14) and 002 (FR10) updated.

- Spec 013. New `trip_store` (tables `trips`, `trip_listings`,
  `trip_check_state`; store functions take an open connection first; FK cascade
  is not active, so `delete_trip` and `Storage.delete_listing` delete link and
  state rows explicitly; `start_geo` stored as `"lat,lon"`), `trip_parse` (short
  commands), `trip_handlers` (create, change, delete with a yes/no dialogue,
  assign, add flow with table `pending_add_trips`), `trip_planner` (check
  targets, ended trips, drive origin), `trip_render` (list per trip, grouped
  list only when the chat has trips) and `trip_free_text` (trip intents join
  the shared classifier of spec 012: one LLM call).
- The watcher runs one check per target; the own-dates state stays in the
  `listings` row, trip targets keep theirs in `trip_check_state`. Listings of a
  chat without trips take the old path. A trip is over the day after its end
  date; `app._run_poll` sends the notice once (`ended_notified`).
- Group move (spec 002) carries `trips`, `trip_listings`, `trip_check_state`
  and drops `pending_trip_question`, `pending_trip_delete`, `pending_add_trips`.
- `list <unknown name>` in a chat with trips now answers "unknown trip"; in a
  chat without trips it behaves as before.
- Still owed by hand before release: the live check of the free-text phrasings
  (FR1, FR3, FR7, FR10, FR20) with the Mac mini model.
- Specs 013 (as built), 007 (FR15-FR16) and 002 (FR11) updated.

## 2026-12-02 – Chore bot: faster again, and it leaves messages to others alone

### For the groups

Only the chore bot changed; rental, expense and festival chats get no message.

```chores-de
📢 Neu beim Haushalts-Bot

⚡ Wieder schneller: Antworten auf freie Nachrichten (z. B. „Bad ist sauber“) kommen jetzt nach etwa 1–2 Sekunden statt nach 5.

🙊 Nachrichten an andere Leute in der Gruppe, z. B. „@Max kannst du heute das Bad putzen?“, lässt der Bot jetzt eher in Ruhe. Wenn er dich daran erinnern soll, schreib es ihm direkt: „erinner uns morgen ans Bad“.

✂️ „ohne 2“ oder „nur 1 und 3“ bei Listen versteht er wieder zuverlässig.
```

```chores-en
📢 New in the chore bot

⚡ Faster again: replies to free-text messages (e.g. "bathroom is clean") now come after about 1–2 seconds instead of 5.

🙊 The bot is now less likely to react to messages meant for other people in the group, like "@Max can you clean the bathroom today?". If you want a reminder, ask the bot directly: "remind us tomorrow about the bathroom".

✂️ "without 2" or "only 1 and 3" on lists is understood reliably again.
```

### Under the hood

- Mac mini: `huihui_ai/qwen3.8-abliterated:27b-q4_K_M` (dense) replaced by
  IsValorum's Qwen3.8-35B-A3B Distill, APEX-I MiniPlus V2.1 abliterated GGUF
  (mixture of experts, ~3B active, 14.7 GB), served as
  `qwen3.8-35b-a3b-distill-abliterated:apex`. SHA-256 checked against
  Hugging Face. The 27B and `qwen3.6:35b` stay on disk as fallbacks.
- `llm_assist.SYSTEM_PROMPT`: asking a person to do a task is chatter unless it
  asks the bot to remind, add, change, complete or show; how often a chore is
  due is always field `schedule`; two examples (a chatter request to a person,
  a reminder request to the bot).
- Intent eval, two runs each (110 + 32 cases): single intent 100 %, slots 99 %,
  multi 100 %, chatter answered 0 %, subset 100 %, p50 1.6 s (27B: 99/98/95/0,
  subset 91 %, p50 4.9 s). Without the prompt change this model answered 6 %
  of chatter. 17 held-out messages: 16 right ("@Anna vergiss bitte morgen
  nicht den müll" still read as a one-time task). Layout eval 4/4 in the last
  two runs (one earlier run had one bad reply); hints ≤ 4.5 s.

## 2026-12-01 – Ollama updater: release lookup retries and logs the reason

### For the groups

Nothing changes in the chats; no chat gets a message.

### Under the hood

- `macmini/ollama-update.sh` had logged "could not read latest release" on most
  nights since 2026-11-12, almost always without a reason. The cause at 04:30 is
  not known (one night was a DNS error; by day the lookup works).
- It now reads `tag_name` with `jq` instead of a whitespace-exact `sed`, tries
  up to 5 times 20 s apart, checks the tag's form, and logs HTTP status, size,
  error and the start of the reply for each failed try.
- First run by hand: v0.40.16 → v0.40.19, structured output OK.

## 2026-12-01 – Chore bot: new AI model, slower free-text replies

### For the groups

Only the chore bot's free-text replies changed noticeably. The rental bot uses
the same model, but its checks run at night; rental, expense and festival chats
get no message.

```chores-de
📢 Neu beim Haushalts-Bot

🧠 Der Bot nutzt jetzt ein anderes KI-Modell, um normale Sätze zu verstehen.

⏳ Das merkst du: Antworten auf freie Nachrichten (z. B. „Bad ist sauber“) dauern jetzt etwa 5 Sekunden statt einer. Mehrere Sachen in einer Nachricht dauern länger, bei sehr vielen bis etwa 20 Sekunden.

✂️ Bei Listen mit Nummern prüf bitte kurz, ob der Bot „ohne 2“ oder „nur 1 und 3“ richtig verstanden hat. Das klappt etwas seltener als vorher.

⚡ Befehle, die der Bot direkt versteht (z. B. „liste“ oder „erledigt Bad“), werden wie immer sofort beantwortet.
```

```chores-en
📢 New in the chore bot

🧠 The bot now uses a different AI model to understand normal sentences.

⏳ What you will notice: replies to free-text messages (e.g. "bathroom is clean") now take about 5 seconds instead of one. Several things in one message take longer, up to about 20 seconds for very many.

✂️ With numbered lists, please check that the bot understood "without 2" or "only 1 and 3" correctly. That works a little less often than before.

⚡ Commands the bot understands directly (e.g. "list" or "done bathroom") are answered right away as always.
```

### Under the hood

- Mac mini: `qwen3.6:35b` (MoE, MLX) replaced by
  `huihui_ai/qwen3.8-abliterated:27b-q4_K_M` (dense, GGUF, Ollama's llama.cpp
  engine, 16.5 GB of model on the GPU; `qwen3.6:35b` stays on disk as the
  fallback). Spec 009 FR7.
- `LLM_MODEL` switched on the bots VM; `LLM_TIMEOUT_SECONDS` 20 → 25 (the
  router waits 30). `macmini/ollama-update.sh` smoke-tests the new model.
- Intent eval, one run (110 cases): single intent 99 % (target 100 %), single
  slots 98 %, multi 95 %, chatter answered 0 %, p50 4.9 s, p95 8.1 s; the
  8-action message took 16.8 s. Subset answers (32 cases) 91 %, below the 95 %
  target, 0 added numbers. Layout eval 4/4.
- Slower because the model is dense and llama.cpp re-processed the whole
  prompt on the requests checked in the log (hybrid attention). A cold request
  takes ~16 s.

## 2026-11-29 – Chore bot: several things in one message

### For the groups

Only the chore bot changed; rental, expense and festival chats get no message.

```chores-de
📢 Neu beim Haushalts-Bot

📝 Du kannst jetzt mehrere Sachen in eine Nachricht schreiben, z. B. „Bad und Küche sind sauber, und leg Staubsaugen alle 2 Wochen an“.

Der Bot zeigt dir eine nummerierte Liste, was er machen würde, und ändert erst etwas, wenn du antwortest:
✅ ja – alles machen
❌ nein – nichts machen
✂️ oder sag, was wegbleiben soll: „ohne 2“, „nur 1 und 3“, „ohne das mit Max“

Was er nicht versteht oder was es nicht gibt, steht darunter unter „Nicht übernommen“, mit dem Befehl, den du stattdessen schreiben kannst.
```

```chores-en
📢 New in the chore bot

📝 You can now put several things in one message, e.g. "bathroom and kitchen are clean, and add vacuuming every 2 weeks".

The bot shows a numbered list of what it would do and changes nothing until you answer:
✅ yes – do all of it
❌ no – do nothing
✂️ or say what to leave out: "without 2", "only 1 and 3", "without the one for Max"

Anything it did not understand or that does not exist is listed below under "Not taken", with the command you can type instead.
```

### Under the hood

- The model now answers with a list of actions (`actions` in the JSON
  schema, no upper limit); an old one-action answer is still read (spec 006
  FR3, FR11).
- Two or more actions become one stored batch (`pending_llm_actions`, intent
  `batch`): each entry is checked without writing, unknown chores and missing
  details go to "Nicht übernommen"; new chores in a batch get reminder 08:00,
  count in stats, no confirmation (FR11–FR13).
- `ja` runs the entries in order (shows last) and re-checks each one, failed
  entries get a `❌ n.` line; `nein` discards (FR16). Any other answer goes to
  a second, small model call that reads which numbers to keep; one unclear
  answer asks again, a second drops the list; a new request closes the list
  and is handled normally (FR14, FR15).
- A cold model during a subset answer leaves the batch untouched and the
  answer is replayed when the model is warm.
- Eval: 110 intent cases (24 with several actions) and 32 subset-answer cases
  (`evals/selection_cases.jsonl`); numbers in `specs/006-chore-llm-assist/notes.md`.

## 2026-11-25 – Chore bot: credit a chore to someone else in plain words

### For the groups

Only the chore bot changed; rental and expense groups get no message.

```chores-de
📢 Neu beim Haushalts-Bot

🙌 Hat jemand anderes eine Aufgabe erledigt, schreibt es einfach so: „Katrin hat den Kühlschrank geputzt“. Der Bot fragt kurz nach („'Kühlschrank putzen' als erledigt von Katrin markieren“), mit ja wird es Katrin gutgeschrieben.

Als Befehl geht es weiterhin: erledigt <Aufgabe> für <Name>
```

```chores-en
📢 New in the chore bot

🙌 If someone else did a chore, just say so: "Katrin took out the trash". The bot checks back ("Mark 'Take out the trash' as done by Katrin") and with yes it is credited to Katrin.

As a command it still works too: done <chore> for <name>
```

### Under the hood

- The LLM schema has a new `member` slot for `mark_done`, and the prompt now
  lists the chat's member names. The plan becomes `erledigt <chore> für
  <member>`; an unknown name gets `done_member_not_found` (spec 006 FR5).
- Found from the `llm_log` of 2026-11-24: "Katrin hat n Kühlschrank geputzt"
  was read as a plain `mark_done` and the name was dropped.
- Intent eval: 5 new cases with members; 100 % intent, 99 % slots, no
  chatter answered. "Asking another person to do something" is now named as
  chatter in the prompt, because the new examples had made the bot answer
  "kannst du morgen den müll mitnehmen? @Anna".

## 2026-11-25 – Chore bot: cold-start notice is back

### For the groups

Only the chore bot changed; rental and expense groups get no message.

```chores-de
📢 Kleine Korrektur vom Haushalts-Bot

⏳ Wacht die KI gerade erst auf, sagt der Bot wieder kurz Bescheid („Die KI startet gerade …“), auch hier in der Gruppe. Die Antwort kommt etwa eine halbe Minute später.
```

```chores-en
📢 A small correction from the chore bot

⏳ When the AI is just waking up, the bot tells you again ("The AI is starting up …"), here in the group too. The answer follows about half a minute later.
```

### Under the hood

- Reverted the 2026-11-24 change that left out the cold-start notice in
  groups: every chat again gets one `llm_warming` notice per cold start
  (spec 006 FR9). The direct-chat reminder fix from the same commit stays.

## 2026-11-24 – More admins, quieter bots, switching bots

### For the groups

The chore and rental bots changed; expense groups get no message.

```chores-de
📢 Neuigkeiten vom Haushalts-Bot

🔑 Admins können jetzt weitere Admins ernennen: admin hinzufügen <Name> · admin entfernen <Name> · admin liste (der letzte Admin bleibt immer). Nur Admins können einen Gruppenumzug starten.

🤫 Wacht die KI gerade erst auf, kündigt der Bot das in der Gruppe nicht mehr an – die Antwort kommt einfach etwas später, und bei normalen Unterhaltungen bleibt er ganz still.

🔄 Ein Admin kann diesen Chat mit admin bot wechseln auf den Ferienunterkunft-Bot umstellen. Eure Aufgaben bleiben gespeichert, zurückwechseln geht jederzeit.
```

```chores-en
📢 What's new in the chore bot

🔑 Admins can now make others admin: admin add <name> · admin remove <name> · admin list (the last admin always stays). Only admins can start a group move.

🤫 When the AI is just waking up, the bot no longer announces it in the group. The answer simply comes a bit later, and during normal conversation it stays completely quiet.

🔄 An admin can switch this chat to the rental watcher with admin switch bot. Your chores stay saved, and you can switch back anytime.
```

```rentals-de
📢 Neuigkeiten vom Ferienunterkunft-Bot

🤫 Der Bot bleibt jetzt still, wenn in der Gruppe einfach geschrieben wird – die Befehlsliste gibt es mit hilfe.

🔍 jetzt prüfen prüft nur noch eure eigenen Unterkünfte und ist dadurch schneller.

🌐 Mit webseite hinzufügen eingetragene Seiten gelten nur für eure Gruppe und werden wie alle anderen Seiten gelesen, notfalls mit unserem lokalen KI-Modell.
```

```rentals-en
📢 What's new in the rental watcher

🤫 The bot now stays quiet while people chat in the group. For the list of commands, send: help

🔍 check now only checks your own rentals, so it's faster.

🌐 Websites added with add website now belong to your group only and are read like every other page, with our local AI model if needed.
```

### Under the hood

- Specs for the whole stack in `specs/` (001–009); every open question
  answered and built.
- Router: `expenses` no longer offered in the job picker (existing expense
  chats keep working); `admin switch bot` / `admin bot wechseln`
  (`HouseBotRouter/job_switch.py`, table `job_switches`).
- Chore bot: direct-chat reminders and vacation notices go to that chat only
  (were sent to every stored contact); `admin add/remove/list`; `groups`
  command removed; cold-start notice only in direct chats.
- Rental bot: manual `check` reads only the asking group; unknown text in
  groups gets no reply; custom websites are per group and use the generic
  JSON-LD + LLM path instead of the HomeToGo adapter.
- `deploy_stack.py` uploads whole bot directories (minus tests, caches,
  `.env`, databases), backs up chores/rentals/router/expenses databases and
  stops if a backup fails; `python deploy_stack.py files` lists the upload.
- Deploy order: build while the old containers keep running, then
  `docker compose up -d`, which only recreates changed containers. Before
  this, all containers, including signal-api and whatsapp-api, were removed
  before the build, so the bots were offline for the whole build (about 7 min
  this time, mostly the rental image's Chromium layer).
- Rule (`CLAUDE.md`): every deployed change is announced to every chat of the
  changed bot. `broadcast_changelog.py` now also reaches direct chats (none
  exist yet), and it follows the router's current job, so a chat that was
  switched or moved only hears about the bot it uses now.

## 2026-11-12 – Chore bot: cold-start notice

### For the groups

Only the chore bot changed; rental and expense groups get no message.

```chores-de
📢 Kurze Info vom Putz-Bot

⏳ Kaltstart: Damit der Rechner nicht dauernd Strom und Speicher belegt, legt sich die KI nach ein paar Minuten ohne Nachrichten schlafen. Beim nächsten frei formulierten Satz (z. B. „spülmaschine ist ausgeräumt“) muss sie erst wieder geladen werden – das dauert etwa eine halbe Minute. Bisher ging die Nachricht dabei verloren; jetzt sagt der Bot kurz Bescheid und schickt die Antwort hinterher.

⚡ Befehle, die der Bot direkt versteht (z. B. „liste“ oder „erledigt Bad“), brauchen die KI nicht und kommen wie immer sofort an.
```

```chores-en
📢 A quick note from the chore bot

⏳ Cold start: so the computer doesn't use power and memory all the time, the AI goes to sleep after a few minutes without messages. For the next free-text message (e.g. "dishwasher is emptied") it first has to load again, which takes about half a minute. Until now that message got lost; now the bot tells you and sends the answer afterwards.

⚡ Commands the bot understands directly (e.g. "list" or "done bathroom") don't need the AI and are answered right away as always.
```

### Under the hood

- Cause: Ollama unloads the model after 5 min idle (`OLLAMA_KEEP_ALIVE=5m` on
  the Mac mini). A cold request takes ~24 s (10 s load + 14 s uncached
  prompt), over `LLM_TIMEOUT_SECONDS=20`, so the first message on 2026-11-12
  timed out and went unanswered.
- `llm_assist.LlmClient` checks `/api/ps` before each call; if the model isn't
  loaded (or other messages are already waiting for it) it raises `ModelCold`.
  A failed check counts as loaded.
- `app.py` answers `ModelCold` with the `llm_warming` notice (once per cold
  start), queues the message, and a worker thread re-runs it with
  `LLM_COLD_TIMEOUT_SECONDS` (default 120) and sends the reply itself (text
  only, no chart attachments).
- Free-text group chatter also triggers the LLM, so after an idle phase a
  plain chat message can produce the notice with no answer following.

## 2026-11-11 – Rental checks at night

### For the groups

Only the rental bot changed; chore and expense groups get no message.

```rentals-de
📢 Kurze Info vom Ferienunterkunft-Bot

🌙 Der Bot prüft eure Unterkünfte jetzt einmal pro Nacht (gegen 3 Uhr) statt morgens und abends. Hat sich bei Preis oder Verfügbarkeit etwas geändert, findet ihr die Nachricht also morgens in der Gruppe.

🔄 Wollt ihr zwischendurch den aktuellen Stand, schreibt einfach „jetzt prüfen“.
```

```rentals-en
📢 A quick note from the rental watcher

🌙 The bot now checks your rentals once a night (around 3 am) instead of morning and evening. If a price or availability changed, you'll find the message in the group in the morning.

🔄 Want the latest in between? Just write "check".
```

### Under the hood

- `POLL_TIMES=02:00` in `docker-compose.yml` (was `08:00,20:00`; the
  container clock is UTC, so 03:00 German time, 04:00 in summer). Keeps the
  rental bot's LLM page reads (~35 s, thinking on) away from daytime chore
  messages; the Mac mini's MLX engine serves one request at a time.
- Chore LLM timeout 8 s → 20 s (loading the model after 30 min idle takes
  ~9 s).

## 2026-11-11 – Chore bot understands free text

### For the groups

Only the chore bot changed; the rental and expense bots get no message.

```chores-de
📢 Neuigkeiten vom Haushalts-Bot

💬 Ihr müsst die Befehle nicht mehr genau kennen. Der Bot versteht jetzt auch normale Sätze, zum Beispiel:
• „bad ist sauber“
• „erinner mich morgen abend den vermieter anzurufen“
• „neue aufgabe staubsaugen alle 2 wochen“
• „was steht noch an?“

✅ Bevor er etwas einträgt oder ändert, fragt er nach („Habe ich das richtig verstanden?“), und ihr antwortet mit ja oder nein. Die gewohnten Befehle funktionieren weiter wie bisher.

🤫 Bei normalen Unterhaltungen in der Gruppe bleibt der Bot still.

🏠 Das Verstehen übernimmt unser eigenes KI-Modell, lokal bei uns zu Hause. Eure Nachrichten gehen an keinen externen KI-Dienst.
```

```chores-en
📢 News from the chore bot

💬 You no longer need to know the exact commands. The bot now understands normal sentences too, for example:
• "bathroom is clean"
• "remind me tomorrow evening to call the landlord"
• "new chore vacuum every 2 weeks"
• "what's left to do?"

✅ Before it adds or changes anything, it asks back ("Did I get that right?") and you answer yes or no. The usual commands keep working as before.

🤫 The bot stays quiet during normal conversation in the group.

🏠 The understanding is done by our own AI model, running locally at home. Your messages are not sent to any external AI service.
```

### Under the hood

- Chore bot LLM command assist switched on (`LLM_ENABLED=true`, all chats):
  free text that no parser understands goes to `qwen3.6:35b` on the Mac mini
  with a strict `json_schema` (slots optional) and thinking off; every slot is
  validated by the bot's own parsers, actions need a yes. Eval: intent 100 %,
  slots 96–98 %, 0 % chatter answered, p50 0.6 s.
- Prompt fixes: open tasks ("ohne termin") are `add_chore` + `none`; task names
  in short base form; "früh/morgens/nachmittags" times; "in 2 days" accepted
  for one-time tasks.
- Mac mini: Ollama switched from Homebrew to the official build (Homebrew's
  lacks xgrammar, so structured output on MLX answered 501), with a daily
  self-checking updater (`macmini/`). The rental bot now gets structured
  output too.

## 2026-11-11 – Rental bot reads more pages

### For the groups

When the rental scrapers can't find the price or availability on a page,
the bot now lets a local AI model (on the Mac mini at home) read the page
text. It only keeps values that literally appear on the page. The chore
groups got a short general note on request (the chore bot itself did not
change; sent separately with `--only chores`). Expense groups were not told.

Not in this release: the headless-browser step (`RENTAL_BROWSER_ENABLED`)
is built in but stays off until it has been tested on real sites.

```rentals-de
📢 Neuigkeiten vom Ferienunterkunft-Bot

🔍 Der Bot erkennt Preise und Verfügbarkeit jetzt auch auf Seiten, die er bisher nicht lesen konnte. Findet er dort nichts auf dem üblichen Weg, liest ein KI-Modell den Seitentext. Übernommen wird nur, was wirklich auf der Seite steht.

🏠 Das Modell läuft lokal bei uns, die Seiten gehen an keinen externen KI-Dienst.

Fehlt bei einer Unterkunft trotzdem noch der Preis, gebt gern Bescheid.
```

```rentals-en
📢 News from the rental watcher

🔍 The bot now finds prices and availability on pages it couldn't read before. When the usual way finds nothing, an AI model reads the page text. Only values that actually appear on the page are used.

🏠 The model runs locally on our own hardware; pages are not sent to any external AI service.

If a rental still shows no price, let us know.
```

```chores-de
📢 Kurze Info zu den Bots

🏠 Hinter den Bots läuft jetzt ein eigenes KI-Modell, lokal bei uns zu Hause. Als Erstes nutzt es der Ferienunterkunft-Bot, um Preise auf Webseiten zu lesen. Daten gehen dabei an keinen externen KI-Dienst.

🧹 Für den Haushalts-Bot ändert sich nichts, alles funktioniert wie gewohnt.
```

```chores-en
📢 A quick note about the bots

🏠 The bots now have their own AI model, running locally at home. The rental watcher is the first to use it, to read prices on web pages. No data is sent to any external AI service.

🧹 Nothing changes for the chore bot, everything works as before.
```

## 2026-11-10 – Open tasks without a schedule

### For the groups

Only the chore bot changed; the rental and expense bots get no message.

```chores-de
📢 Kleine Neuigkeit vom Haushalts-Bot

🛠️ Behoben: Eine Aufgabe ließ sich nicht anlegen, wenn es den gleichen Namen schon in einer anderen Gruppe gab („… konnte nicht angelegt werden“).

📝 Aufgaben ohne festen Termin gehen jetzt leichter: Auf „Wie oft ist … fällig?“ reicht ein „ohne“ (oder „ohne termin“, „kein termin“), und kleine Tippfehler wie „ohen“ versteht der Bot auch. Oder alles auf einmal: aufgabe Spüle putzen ohne
```

```chores-en
📢 A small update from the chore bot

🛠️ Fixed: a chore could not be added if another group already had a chore with the same name ("… could not be added").

📝 Chores without a fixed schedule are easier now: to "How often is … due?" just answer "no schedule" (or "none"), and small typos are understood too. Or all at once: add clean sink no schedule
```

### Under the hood

- Live `chores` table still had the original global `name TEXT NOT NULL
  UNIQUE` (it got `scope_id` via `ALTER TABLE`, so `_migrate_chores_schema`
  skipped it). `Storage._scope_chore_name_uniqueness` rebuilds it with
  `UNIQUE(scope_id, name)`, keeping all columns and ids.
- `parse_schedule` accepts "ohne", "ohne termin", "kein termin", trailing
  punctuation and one-letter typos of the "ohne/kein/no schedule" phrases.
  Answering the name question with "<Name> ohne" creates the open task.
- Replies with a usage hint or "did you mean" log the message text
  (`Not understood in <scope>: …`).

## 2026-10-23 – One person, one member

### For the groups

Only the chore and expense bots changed for their groups; the rental bot
gets no message.

```chores-de
📢 Kleine Neuigkeit vom Haushalts-Bot

🛠️ Behoben: Manchmal hat der Bot jemanden, den er schon kannte, noch einmal nach dem Namen gefragt. Danach gab es die Person doppelt, und ihre Statistik war aufgeteilt.

👤 Der Bot erkennt euch jetzt, wo möglich, an eurer Telefonnummer, und jeder Name kann in einer Gruppe nur einmal vergeben werden.
```

```chores-en
📢 A small update from the chore bot

🛠️ Fixed: the bot sometimes asked someone it already knew for their name again. That person then showed up twice, with their stats split in two.

👤 The bot now recognises you by your phone number where possible, and each name can only be taken once per group.
```

```expenses-de
📢 Kleine Neuigkeit vom Ausgaben-Bot

👤 Der Bot erkennt euch jetzt, wo möglich, an eurer Telefonnummer, und jeder Name kann in einer Gruppe nur einmal vergeben werden. So landet niemand doppelt in der Gruppe, und eure Ausgaben bleiben in einer Bilanz.
```

```expenses-en
📢 A small update from the expense bot

👤 The bot now recognises you by your phone number where possible, and each name can only be taken once per group. That way nobody ends up in the group twice, and your expenses stay in one balance.
```

### Under the hood

- Router hands the bots the phone number as sender in groups
  (`HouseBotRouter/identity.py`): WhatsApp `@c.us` ids, `@lid` ids (via
  WAHA's lids lookup) and Signal UUIDs (once signal-cli has sent both) map
  to `+<number>`; rows under an older id fold in via `/internal/merge_member`
  once per group, and moved members with the same number need no `ich bin`.
- Chore and expense bots refuse a display name another member of the group
  already has.
- Data fix in one chore group: Signal had switched one member from UUID to
  phone number, leaving two "Moritz" entries; merged into one.

## 2026-10-21 – WhatsApp

### For the groups

The bots are now reachable on WhatsApp too, and a group can move between
Signal and WhatsApp with its data. Each group's message names what moves
for its bot.

```chores-de
📱 Den Haushalts-Bot gibt es jetzt auch auf WhatsApp!

Lieber WhatsApp statt Signal? So zieht diese Gruppe um:
1. Ein Admin schreibt hier: umzug whatsapp
2. Erstellt eine WhatsApp-Gruppe und fügt den Bot hinzu: +49 1520 6685988
3. Schickt dort den Code, den der Bot hier nennt: umzug <Code>
4. Jede Person schreibt in der neuen Gruppe einmal: ich bin <Name>

Alle Aufgaben, der Verlauf und die Statistik ziehen mit um. Zurück zu Signal geht es genauso mit: umzug signal
Mehr dazu: anleitung 9
```

```chores-en
📱 The chore bot is now on WhatsApp too!

Prefer WhatsApp over Signal? This is how the group moves:
1. An admin writes here: move whatsapp
2. Create a WhatsApp group and add the bot: +49 1520 6685988
3. Send the code the bot gives you here, in the new group: move <code>
4. Everyone writes once in the new group: i am <name>

All chores, their history and the stats move along. Moving back to Signal works the same way: move signal
More: tutorial 9
```

```rentals-de
📱 Den Ferienunterkunft-Bot gibt es jetzt auch auf WhatsApp!

Lieber WhatsApp statt Signal? So zieht diese Gruppe um:
1. Ein Admin schreibt hier: umzug whatsapp
2. Erstellt eine WhatsApp-Gruppe und fügt den Bot hinzu: +49 1520 6685988
3. Schickt dort den Code, den der Bot hier nennt: umzug <Code>

Alle beobachteten Unterkünfte und Einstellungen ziehen mit um. Zurück zu Signal geht es genauso mit: umzug signal
```

```rentals-en
📱 The rental watcher is now on WhatsApp too!

Prefer WhatsApp over Signal? This is how the group moves:
1. An admin writes here: move whatsapp
2. Create a WhatsApp group and add the bot: +49 1520 6685988
3. Send the code the bot gives you here, in the new group: move <code>

All watched rentals and settings move along. Moving back to Signal works the same way: move signal
```

```expenses-de
📱 Den Ausgaben-Bot gibt es jetzt auch auf WhatsApp!

Lieber WhatsApp statt Signal? So zieht diese Gruppe um:
1. Ein Admin schreibt hier: umzug whatsapp
2. Erstellt eine WhatsApp-Gruppe und fügt den Bot hinzu: +49 1520 6685988
3. Schickt dort den Code, den der Bot hier nennt: umzug <Code>
4. Jede Person schreibt in der neuen Gruppe einmal: ich bin <Name>

Alle Ausgaben und die Bilanz ziehen mit um. Zurück zu Signal geht es genauso mit: umzug signal
```

```expenses-en
📱 The expense bot is now on WhatsApp too!

Prefer WhatsApp over Signal? This is how the group moves:
1. An admin writes here: move whatsapp
2. Create a WhatsApp group and add the bot: +49 1520 6685988
3. Send the code the bot gives you here, in the new group: move <code>
4. Everyone writes once in the new group: i am <name>

All expenses and balances move along. Moving back to Signal works the same way: move signal
```

## 2026-10-21

### For the groups

Sent to every set-up group, in its language. Each group only hears about
changes to its own bot; platform-wide changes (WhatsApp, group moves) are
not announced here. The blocks below are the exact messages;
`broadcast_changelog.py` sends them.

```chores-de
📢 Neuigkeiten vom Haushalts-Bot

🎓 Neu: die Anleitung. Schreib anleitung, und der Bot erklärt dir alle Abläufe Schritt für Schritt – vom Anlegen einer Aufgabe über Erinnerungen bis zum Urlaub.

💬 Alle Texte sind überarbeitet: verständlicher, und jeder Befehl, den der Bot vorschlägt, funktioniert jetzt auch. Wer nur einen Befehl schreibt (z.B. erledigt), bekommt eine kurze Erklärung dazu.

🕐 Uhrzeiten bei Erledigungen und in der Statistik stimmen jetzt mit eurer Ortszeit überein – vorher waren sie um 2 Stunden verschoben.

📊 admin statistik zeigt wieder die Statistik der Gruppe an.

Alle Befehle: hilfe
```

```chores-en
📢 What's new in the chore bot

🎓 New: the tutorial. Send tutorial and the bot explains every flow step by step – from adding a chore to reminders and vacations.

💬 All messages have been rewritten: clearer, and every command the bot suggests now actually works. Sending just a command (e.g. done) now gets you a short explanation.

🕐 Times for completed chores and in the stats now match your local time – before, they were off by 2 hours.

📊 admin stats shows the group's statistics again.

All commands: help
```

```rentals-de
📢 Neuigkeiten vom Ferienunterkunft-Bot

💬 Alle Texte sind überarbeitet: verständlicher, und wer nur einen Befehl schreibt (z.B. entfernen), bekommt eine kurze Erklärung dazu.

Alle Befehle: hilfe
```

```rentals-en
📢 What's new in the rental watcher

💬 All messages have been rewritten: clearer, and sending just a command (e.g. remove) now gets you a short explanation.

🌐 add website works now (it was mistaken for adding a rental link).

All commands: help
```

```expenses-de
📢 Neuigkeiten vom Ausgaben-Bot

🛠️ Ausgaben Schritt für Schritt erfassen (hinzufügen) funktioniert wieder – vorher brach es nach dem Betrag ab. Auch bilanz diagramm geht jetzt.

💬 Alle Texte sind überarbeitet: verständlicher, und wer nur einen Befehl schreibt (z.B. ausgegeben), bekommt eine kurze Erklärung dazu.

Alle Befehle: hilfe
```

```expenses-en
📢 What's new in the expense bot

🛠️ Adding an expense step by step (add) works again – before, it stopped after the amount. balances chart works now too.

💬 All messages have been rewritten: clearer, and sending just a command (e.g. spent) now gets you a short explanation.

All commands: help
```

### Under the hood

- WhatsApp connection via WAHA (`whatsapp-api`), routed through the same bots.
- Group migration between Signal and WhatsApp (`umzug` / `move`, `ich bin` /
  `i am`), backed by `scope_migration.py` in each bot and
  `HouseBotRouter/migrations.py`.
- Chore bot tutorial (`HouseChoreTracker/tutorial.py`).
- All German and English texts in the router and the three bots rewritten;
  advertised commands checked against the parsers; bare command words answer
  with their usage line.
- Fixes: expense guided add crashed after the amount; expense balance charts
  crashed; chore `admin statistik` showed the stats help; chore done messages
  and stats used UTC; rental `add website` never worked in English.
- Signal link monitor (`check_signal_link.sh`, cron on the host).
- grocery-bot decommissioned; `projecthub_` naming dropped.
