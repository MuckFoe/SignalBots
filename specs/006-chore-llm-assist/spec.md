# 006 — Chore bot: free-text understanding (LLM command assist)

**Status:** draft · written 2026-11-24 from the code
(`HouseChoreTracker/llm_assist.py`, `commands.py` `_llm_*`, `app.py` cold-start
queue). Design notes: `docs/llm-command-assist-plan.md`. Live since 2026-11-11,
cold-start handling since 2026-11-12 (CHANGELOG). Several actions in one
message (FR11–FR16) specified and built 2026-11-29; design notes:
`docs/llm-multi-command-plan.md`.

## Summary

A message that no parser understands goes to a local model on the Mac mini
(Ollama, Qwen3.8-35B-A3B distill abliterated, spec 009). The model only translates the message into
an intent and slots. The bot checks every slot with its own parsers, and it
asks before changing anything. Group chatter gets no reply. One message can
hold several actions: the bot lists them all and asks once, and the answer is
yes, no, or which ones to leave out.

## Functional requirements

- **FR1** — The assist runs only after every command parser and pending
  dialogue has declined the message. Known commands never reach the model.
- **FR2** — It is on only when `LLM_ENABLED` is true and `LLM_BASE_URL` and
  `LLM_MODEL` are set. If `LLM_SCOPES` is non-empty, only those scopes use it.
- **FR3** — The request goes to an OpenAI-compatible `/chat/completions` with
  temperature 0, thinking off, and a strict JSON schema: `kind`
  (action / unclear / chatter), a list of `actions` (each an `intent` with
  optional `slots`, in the order of the message), `suggestions` and
  `confidence`. An answer in the old single shape (`intent` + `slots`) is still
  read, as one action. Asking a person in the chat to do a task is chatter
  unless the message asks the bot to remind, add, change, complete or show
  something. The context sent is the chat language, the chat type, the
  names of existing chores and the display names of the chat's members.
- **FR4** — Intents: add_chore, add_once, mark_done, undo_done, edit_chore,
  delete_chore, rename_chore, set_name, vacation, show (list, list extended,
  history, my stats, group stats, help, vacation status), delete_group.
- **FR5** — Every slot is parsed by the bot's own parsers (schedule, time, chore
  name against the existing list). An unknown chore leads to "which chore do
  you mean?" with examples. A `mark_done` can carry a `member` slot ("Katrin
  hat den Kühlschrank geputzt"): it becomes `done <chore> for <member>` (spec
  003) and the summary names the member; an unknown name gets the
  "no member called …" reply and nothing is planned. Missing details continue the normal guided setup
  (spec 003, FR2/FR5) instead of guessing.
- **FR6** — Actions that change data are summarised ("Did I get that right?")
  and run only after `yes` from the same sender as their next message. Any other
  next message drops the plan. `show` runs at once, headed "Understood as:
  <command>". A tip names the exact command for next time. This FR covers a
  message with exactly one action; several actions follow FR11–FR16; a chore done several times follows FR17.
- **FR7** — Chatter in a group gets no reply. In a group, an answer with
  confidence below `LLM_GROUP_MIN_CONFIDENCE` (default 0.6) is treated as not
  understood. In a direct chat, chatter or `unclear` gets "did you mean" with up
  to 3 suggestions.
- **FR8** — Fail open: a timeout (`LLM_TIMEOUT_SECONDS`, code default 20 s), a
  bad answer or an unreachable server makes the bot behave as if the assist
  were off.
- **FR9** — Cold start. Before each call the bot asks Ollama (`/api/ps`)
  whether the model is loaded; a failed check counts as loaded. If it is not
  loaded, or messages are already waiting for it, the message is queued and the
  chat gets one "AI is starting up" notice per cold start, in groups and in
  direct chats. A worker then runs the message with `LLM_COLD_TIMEOUT_SECONDS`
  (default 120 s) and sends the reply itself, as text only.
- **FR10** — Every model call is logged to `llm_log` (scope, sender, text,
  context, raw output, outcome, latency) for the offline intent eval
  (`evals/`). This includes the call that reads a subset answer (FR14), with
  its own context so the eval can tell the two apart. FR8 and FR9 apply to that
  call too.
- **FR11** — Several actions. When the model finds more than one action in a
  message, the bot checks each one with its own parsers (FR5), in the order of
  the message, and answers with one numbered list of everything it will do and
  one question. Every intent of FR4 can be part of the list, and there is no
  limit on the number of actions. An action that appears twice with the same
  details is listed once. Chatter mixed into the message is ignored; in a
  group the confidence threshold (FR7) applies to the message as a whole.
- **FR12** — Actions build on each other. A chore that an earlier action of the
  same message creates or renames counts as existing for the actions after it,
  and a chore that an earlier action deletes no longer does. "New chore
  Windows … and Windows is done" is two valid actions that run in that order.
- **FR13** — One question, never one per action. Inside a list no action asks
  its own question or starts its own guided setup:
  - an action that is missing details or names an unknown chore or member is
    not numbered; it is shown under "not taken" with the reason and the
    command to type instead. Only a missing name or schedule (or new name,
    edit value, vacation duration, display name) counts as missing; the
    details the guided setup asks only when they are left out take defaults
    instead (reminder 08:00, counts in the stats, no confirmation needed), and
    the list entry shows them before the answer;
  - deleting a chore is a normal list entry, and the answer yes to the list is
    its confirmation;
  - `show` entries are numbered like the others and run after all other chosen
    actions, so a list shows the result. A message with only `show` actions
    runs them at once, as in FR6.
- **FR14** — Answering the list. Only the sender's next message counts, as in
  FR6.
  - `yes` runs every numbered action, `no` discards all of them. Both are read
    by the bot itself.
  - Any other answer is read by the model as a choice of which actions to
    keep: by number or range, by chore, by person, by kind of action ("without
    the deletes", "only 1 and 4", "everything except the one for Max"). The bot
    then shows the shorter list, with the numbers from the first list, and
    asks yes or no again. The shorter list can be narrowed again in the same
    way.
  - Only a plain `yes` makes anything happen. An answer that keeps everything
    shows the same list again with the yes/no question; one that keeps
    nothing counts as `no`. The model can never add an action that was not in
    the list.
  - After each round the kept actions are checked again (FR12). An action that
    needs one that was left out moves to "not taken" with that reason.
- **FR15** — A failed answer. When the answer clearly refers to the list but
  cannot be read as a choice (the model is unsure, it names numbers that are
  not in the list, or the model cannot be reached), the bot asks again once
  and keeps the list; after a second failure the list is dropped. An answer
  that is not about the list at all (normal chat, a new request) drops the
  list without a reply, and the message is then handled as a new message. The
  list expires 5 minutes after the last question.
- **FR16** — Running the list. After `yes` the chosen actions run in list
  order, one by one, exactly as each would run on its own. If one fails (the
  chore was deleted meanwhile, the name is taken), the bot says why in its
  line and the others still run; what has run stays done. The reply has one
  line per action (done or failed) and a tip with the exact commands for next
  time.
- **FR17** — Done several times. When the message says a chore was done more
  than once ("ich hab 4 mal die Spülmaschine ausgeräumt"), the model gives one
  `mark_done` action with `times` (digits) instead of repeating the action.
  The confirmation shows the count ("… als erledigt markieren (4×)") and `yes`
  saves that many completions, all with the current time, for the sender or
  the named member. Counts from 2 to 20 are taken; anything else counts once.
  A one-time task is gone after its first completion, so it counts once.
  `undo done` takes back one completion at a time.
- **FR18** — *(built 2026-12-31, spec 016)* Deleting the whole chat. A message
  that asks the bot to go for good and delete everything (`delete_group`)
  changes nothing here: the bot passes `{"action": "delete_group"}` to the
  router, which checks the admin rule and asks for confirmation. Next to other
  actions in the same message it is ignored, also in a list (FR11). When the
  model was cold, the router no longer waits, so the bot answers with the exact
  command `admin delete group` / `admin gruppe löschen` instead. It gives the
  same answer to "delete everything" / "lösche alles" typed as a command, unless
  a chore has that name.

## Non-functional requirements

- **Safety** — Nothing changes without a plain `yes` from the sender. A subset
  answer the model misreads costs one more round, never a wrong action.
- **Speed** — There is no hard limit on actions per message, so a very long
  message can take longer than the timeout (FR8); it then fails open like any
  other timeout. The intent eval measures latency for messages with many
  actions.
- **Accuracy before going live** — Intent eval: single-action cases no worse
  than today (intent 100 %, slots ≥ 96 %), messages with several actions
  ≥ 90 % fully right, subset answers ≥ 95 % right, 0 % chatter answered, no
  subset answer that adds an action.

## Out of scope

- Changing an action's details in the answer ("yes, but every 2 weeks"): the
  answer only chooses actions. To change one, answer no and send it again.
- Splitting a message of exact commands, one per line, without the model: such
  a message goes to the model like any other free text (FR1 is unchanged).
- Undoing all actions of a list when one fails: actions are independent.

## Acceptance criteria

- **FR1** — `list` gives the normal list, and `llm_log` gets no row.
- **FR2** — With `LLM_SCOPES=group:abc`, free text in another group gets the
  non-LLM behaviour.
- **FR3** — A recorded request carries `response_format.type = json_schema`,
  `strict: true` and `temperature: 0`.
- **FR4** — "bad ist sauber" in a group with a chore "Bad" leads to a confirm
  question to mark "Bad" done.
- **FR5** — "neue aufgabe staubsaugen alle 2 wochen" asks for confirmation of
  "New chore: Staubsaugen · every 2 weeks".
- **FR6** — Answering the confirm question with "nein" returns "discarded", and
  nothing changes.
- **FR7** — "haha nice" in a group gets no reply at all.
- **FR8** — With the Mac mini off, "bad ist sauber" gets the same reply as with
  the assist off.
- **FR9** — The first free-text message after the model has unloaded gets the
  warming notice and then the real answer, and a second message during the load
  gets no second notice.
- **FR10** — Each assisted message adds one `llm_log` row with its outcome,
  and each subset answer read by the model adds one row of its own.
- **FR11** — Given chores "Bad" and "Küche", when "bad und küche sind sauber,
  neue aufgabe staubsaugen alle 2 wochen" is sent, then the bot replies with one
  list of three numbered actions (Bad done, Küche done, new chore Staubsaugen ·
  every 2 weeks) and one question, and nothing has changed yet.
- **FR12** — When "fenster putzen jeden monat als neue aufgabe, fenster putzen
  ist erledigt" is sent and answered with `ja`, then the chore "Fenster putzen"
  exists and has one done entry.
- **FR13** — Given a chore "Bad" and no chore "Keller", when "bad ist sauber,
  keller ist sauber, lösch die aufgabe bad" is sent, then the list numbers
  "Bad done" and "delete Bad", shows "Keller" under "not taken" with the
  command to type, and no follow-up question or guided setup is started. After
  `ja` "Bad" is deleted with no further question.
- **FR14** — Given a list of four actions where 3 is "Müll done by Max", when
  the answer is "ohne das mit max", then the bot shows actions 1, 2 and 4 with
  those numbers and asks yes or no; after `ja` only those three have run. When
  the answer to the first list is "passt alles so", the same list is shown
  again and nothing runs. When the new chore of action 1 is left out and action
  2 marks it done, action 2 is shown under "not taken".
- **FR15** — Given a list of three actions, when the answer is "ohne 7", then
  the bot asks again and keeps the list; a second unreadable answer drops it
  and nothing changes. When the answer is "wer kommt heute zum essen?" in a
  group, the list is dropped, the bot does not answer about the list, and the
  message gets the normal chatter handling (no reply).
- **FR16** — Given a confirmed list of three actions where the chore of action 2
  was deleted after the question, when `ja` is sent, then actions 1 and 3 run,
  the reply marks 2 as failed with the normal "not found" text, and actions 1
  and 3 stay done.
- **FR17** — Given the chore Spülmaschine, when the model reads "4 mal
  spülmaschine ausgeräumt" as `mark_done` with `times` "4" and `ja` is sent,
  then 4 completions are saved and the reply starts with "4× ✅". With
  `times` "500" the confirmation shows no count and one completion is saved.
- **FR18** — When an admin writes "wir brauchen dich nicht mehr, lösch alles",
  then the router's confirmation question appears and nothing is deleted. "lösch
  die Küche" still deletes only that chore.

## Open questions

None. Decided 2026-11-25: every chat gets the cold-start notice (FR9). A change
on 2026-11-24 that left it out in groups was reverted the next day. This means
plain group chatter after an idle phase can still get the notice with no answer
after it, because the model then classifies the message as chatter. That is
accepted.

`.env.example` still says `LLM_TIMEOUT_SECONDS=8`, while the code default and
the deployed value are 20 s since 2026-11-11. The template needs updating;
this is a known fix, not an open question.

Decided 2026-11-29 for FR11–FR16: delete is allowed in a list; every intent
is allowed and the number of actions is not limited; actions can use chores
created earlier in the same message; a failed answer is asked again once, then
the list is dropped; one question for the whole list (all, a subset or none),
yes and no read by the bot, a subset read by the model and confirmed again;
exact commands one per line are not split by the bot.

## Sources

Tests: `test_llm_assist.py`, `test_llm_cold_start.py`, `test_llm_batch.py`,
`test_intent_eval.py`. Eval: `evals/intent_cases.jsonl`,
`evals/selection_cases.jsonl`, `evals/run_intent_eval.py` (intent 100 %, slots
96–98 %, 0 % chatter answered, p50 0.6 s on 2026-11-11; 2026-11-29 with
several actions: see `notes.md`).
