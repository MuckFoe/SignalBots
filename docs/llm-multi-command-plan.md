# Chore bot: several commands in one message (LLM batch, one confirmation)

**Status:** built 2026-11-29 · extends spec 006 (chore-llm-assist).
Decisions from 2026-11-29 are built in (see the end).

## Goal

One free-text message can hold any number of actions of any kind, for example:

> "Bad und Küche sind sauber, Müll hat Max rausgebracht. Neue Aufgabe Fenster
> putzen jeden Monat, und erinner mich morgen abend den Vermieter anzurufen.
> Die Aufgabe Keller kann weg."

The bot understands every action, shows them as **one numbered list** and asks
**one question**. There is never a separate question per action. The answer is:

- **yes** → every action runs,
- **no** → nothing runs,
- **anything else** → read by the LLM as a choice of a subset ("ohne das mit dem
  Müll", "nur 1 und 4", "alles außer löschen"). The bot shows the shorter list and
  asks yes/no again.

A message with one action works exactly as it does today.

## What the user sees

```
🤖 Ich habe 6 Dinge verstanden:
1. 'Bad putzen' als erledigt markieren
2. 'Küche' als erledigt markieren
3. 'Müll rausbringen' als erledigt von Max markieren
4. Neue Aufgabe: Fenster putzen · jeden Monat · Erinnerung 08:00
5. Einmalige Aufgabe: Vermieter anrufen · morgen · Erinnerung 19:00
6. 🗑️ 'Keller' löschen
Antworte ja (alle), nein (keine) oder sag, welche du nicht willst.
```

User: `ohne das mit max und nicht löschen`

```
🤖 Dann also diese 4:
1. 'Bad putzen' als erledigt markieren
2. 'Küche' als erledigt markieren
4. Neue Aufgabe: Fenster putzen · jeden Monat · Erinnerung 08:00
5. Einmalige Aufgabe: Vermieter anrufen · morgen · Erinnerung 19:00
Antworte ja oder nein.
```

User: `ja`

```
✅ 1. Bad putzen erledigt
✅ 2. Küche erledigt
✅ 4. Fenster putzen angelegt
✅ 5. Vermieter anrufen angelegt
Tipp: nächstes Mal einfach: erledigt Bad putzen · erledigt Küche · …
```

The numbers stay the same as in the first list, so "ohne 3" means the same thing
in every round.

## The answer to the list

### yes / no: read by the bot

`_confirmation_answer` as today (`ja`, `yes`, `ok`, `nein`, `no`, `abbrechen`, …).
No model call.

### Anything else: a subset, read by the LLM

A second, small LLM call (`llm_assist.select_subset`) with its own strict schema:

```json
{"kind": "selection" | "unclear" | "not_an_answer", "keep": [1, 2, 4, 5]}
```

The context is the numbered list (number + summary text) and the answer. The prompt
says: return the numbers to **keep**; "ohne / außer / nicht / except / without X"
removes X, "nur / only X" keeps only X; X can be a number, a range, a chore name, a
kind of action ("das Löschen", "die neuen Aufgaben") or a person ("das mit Max");
never add numbers that are not in the list.

The bot then checks the answer itself:

| LLM answer | Bot does |
|---|---|
| `selection`, `keep` = all numbers ("passt alles so") | shows the same list again and asks **yes/no**. Only a plain yes runs anything |
| `selection`, `keep` empty | same as **no**: "verworfen" |
| `selection`, a real subset | shows the shorter list, asks **yes/no** (the pending batch now holds only these) |
| `unclear` or numbers not in the list | asks again once ("Welche soll ich weglassen? Antworte ja, nein oder z. B. ohne 2"); a second miss drops the batch |
| `not_an_answer` (normal chat, a new request) | drops the batch silently, as today (FR6); the message is then handled as a normal new message |
| LLM off, timeout, cold | asks again once with "antworte ja oder nein", then drops |

Why the shorter list is confirmed again: the LLM never makes the bot act without
a `yes`. That rule holds for the subset too. A subset answer that is already
`yes`-shaped ("ja, aber ohne 3") is still a subset and gets the short list. Only a
plain yes runs anything.

Rounds: a subset answer can itself be answered with a further subset (each round
applies to the list currently shown). The retry rule counts only failed answers:
one retry, then drop. Same sender only; the 5 min expiry is renewed each round.

## Rules for building the list

1. **Every intent can be in a batch:** mark_done (also for another member),
   undo_done, add_chore, add_once, edit_chore, delete_chore, rename_chore,
   set_name, vacation, show.
2. **No limit** on the number of actions. (No `maxItems` in the schema. Long
   answers take longer, see Risks.)
3. **Each action is checked on its own** with the existing parsers, in the order of
   the message.
4. **Chores created earlier in the same batch count as existing.** Checking keeps a
   working list of chore names: an `add` puts its name in, a `rename` swaps it, a
   `delete` takes it out. "Neue Aufgabe Fenster … und Fenster ist erledigt" is two
   valid actions. The LLM prompt says such names may be used.
5. **Delete is a normal list entry** (`🗑️ 'X' löschen`). The batch `ja` is its
   confirmation; there is no second delete question.
6. **No action starts its own follow-up dialogue or its own question.** A batch
   action that is missing details today would start an interview (missing schedule,
   unknown chore, rename without a new name, vacation without a duration, edit
   without a value). In a batch it is listed under "⚠️ Nicht übernommen" with its
   reason and the command to type, and it is not part of the numbers. (An exception
   for one action, see 8.)
7. **Duplicates** (same intent and slots) are listed once.
8. **One action only** → today's path, unchanged: its confirm question, its guided
   setup, its delete question.
9. **`show` actions** are numbered like the others and run last, after the other
   chosen actions, so `liste` shows the result. A message with only `show` actions
   runs them at once, as today.
10. Chatter mixed into the message is ignored. In groups the
    `LLM_GROUP_MIN_CONFIDENCE` threshold applies to the message as a whole.

### Excluding an action that others depend on

After every subset round the kept actions are checked again (rule 4, in order). If
the user drops "Neue Aufgabe Fenster" but keeps "Fenster erledigt", the second one
moves to "⚠️ Nicht übernommen: 'Fenster' gibt es nicht (Nr. 4 weggelassen)" in the
shorter list. So whatever `yes` confirms can run.

## Execution

- After `yes` the actions run **in the list order, one by one**, through the
  existing `_execute_llm_plan`. A failure (chore deleted meanwhile, name taken)
  gives `❌ 3. <normal error text>`; the others still run.
- Not atomic, and the spec says so: whatever ran stays.
- One reply with one line per action. Replies that are lists or dicts (charts from
  `show`) are sent after the text, as today.
- Tip line: the exact commands joined with ` · `, at most 3, then `…`.

## Changes per file

### `HouseChoreTracker/llm_assist.py`

- **Main schema:** `actions: [{intent, slots}]` instead of top-level
  `intent`/`slots`; `kind`, `suggestions`, `confidence` stay. `kind = "action"`
  needs at least one action.
- `Interpretation.actions: list[Action]`; `.intent` and `.slots` stay as properties
  of the first action, so `_llm_fill_chore_setup` and the eval keep working.
- `parse_output`: checks each action (drops unknown intents, cleans slots per
  action as today). It also accepts the old single shape.
- **Prompt:** "A message can ask for several things. Return one action per thing,
  in message order. 'Bad und Küche sind sauber' is two mark_done. A chore that an
  earlier action in this message creates may be used as `chore`." Rewrite the
  examples to the new shape and add multi-action examples (several done, done + new,
  new + done of the same chore, delete + add, mixed with chatter). Dialogue mode:
  "exactly one action".
- **New** `SELECTION_SCHEMA`, `SELECTION_PROMPT`, `select_subset(client, items,
  answer, language) -> Selection | None` (same client, same fail-open, logged to
  `llm_log` with context `batch_select`).

### `HouseChoreTracker/commands.py`

- **Split `_llm_handle_intent`** into a pure check
  `_llm_plan_action(storage, action, sender, scope_id, language, chore_names)`.
  It returns `{plan, summary, command}` or `{reason, hint_command}` and writes
  nothing. `chore_names` is the working list from rule 4. `_llm_handle_intent`
  uses it and keeps today's single-action side effects (dialogue, confirm). The
  "what is missing" part of `_llm_advance_chore_setup` is factored out the same way.
  Chore lookups in the check go through the working list instead of
  `_canonical_chore_name` against storage only.
- Delete gets a plan type (`{"type": "delete", "chore": …}`) that
  `_execute_llm_plan` runs directly. It is only reachable from a confirmed batch;
  single delete keeps going through the edit dialogue.
- **`_llm_fallback`:** with more than one valid action → `_llm_batch(...)`. It
  stores `{"type": "batch", "items": [{n, plan, summary, command}], "skipped": [...],
  "retries": 0}` via `start_pending_llm_action(..., intent="batch", ...)` and
  replies with the numbered list.
- **Pending answer** (the `pending_llm_action` block in `handle_command`): for a
  batch, yes → `_execute_batch`; no → discarded; otherwise
  `_llm_batch_select(...)` as in the answer table. For `not_an_answer` the block
  clears the batch and falls through to normal handling (as today).
- `_execute_batch`: loop, `✅ / ❌` lines, `show` last, tip.
- **New texts** (de + en): `llm_batch_confirm`, `llm_batch_confirm_subset`,
  `llm_batch_skipped_header`, `llm_batch_skip_unknown_chore`, `…_no_member`,
  `…_incomplete`, `…_depends_on_left_out`, `llm_batch_retry`,
  `llm_batch_done_line`, `llm_batch_failed_line`, `llm_summary_delete`.
- No new table: the batch is stored in `pending_llm_actions.plan_json`.

### `HouseChoreTracker/app.py`

- The selection call can be cold like any other call. The existing cold-start queue
  covers it if `ModelCold` from `select_subset` is raised the same way. Check that
  the deferred worker replays the pending-batch answer correctly (test).

### `HouseChoreTracker/evals/`

- `intent_cases.jsonl`: migrate to `actions: [...]` (script), add ~30 multi cases:
  DE/EN, 2–8 actions, member credit, unknown chore, new + done of the same chore,
  delete in the middle, repeated chore, chatter mixed in.
- New `selection_cases.jsonl` (~30): list + answer → expected `keep` / kind. It
  covers numbers, ranges, names, kinds ("die neuen"), persons ("das mit Max"),
  "nur …", "ja aber ohne …", unrelated chat → `not_an_answer`.
- `run_intent_eval.py`: compares action lists (found / missed / extra), runs both
  case files. Targets before going live: single cases unchanged (intent 100 %,
  slots ≥ 96 %), multi cases ≥ 90 % fully right, selection ≥ 95 %, 0 % chatter
  answered, 0 selections that add a number not in the list.

### Tests (`test_llm_assist.py`, new `test_llm_batch.py`)

- `parse_output`: new shape, old shape, invalid action dropped, 15 actions kept.
- Flow with the fake client: 3 actions → list; `ja` → all; `nein` → none;
  subset → shorter list, then `ja` runs only those; subset of a subset; numbers stay
  the same; `unclear` → asked again, second `unclear` → dropped; `not_an_answer` →
  dropped and the message handled normally; another sender's `ja` → ignored.
- Rule 4: add + done of the same new chore → both listed and both run in order;
  excluding the add moves the done to "Nicht übernommen".
- Delete in a batch: listed, runs on `ja`, no edit-dialogue question.
- Incomplete action in a batch: listed as skipped, no dialogue started.
- Single action through the new schema: replies byte-identical to today (existing
  tests stay green unchanged).
- Failure during execution → the other actions still run.
- LLM off during selection → asked again, then dropped.

### Spec, changelog, rollout

- `specs/006-chore-llm-assist/spec.md`: FR3 (schema with `actions`), FR6 (batch:
  one question; yes / no / subset through the LLM, confirmed again), new FR11
  (batch rules, dependencies, execution) and FR12 (subset selection), with
  acceptance criteria; update the `specs/README.md` row. Same commit as the code.
- `CHANGELOG.md` with `chores-de` / `chores-en`: "Du kannst jetzt mehrere Sachen in
  eine Nachricht schreiben. Ich zeige dir alles als Liste: antworte ja, nein oder
  sag, was ich weglassen soll."
- Commit, push, `deploy_stack.py` + `verify`, broadcast dry run, `--send`.
- Before the prompt work: pull real messages from `llm_log` that held several
  actions (today they failed or caught only one) and make them eval cases.

## Order of work

1. Eval first: migrate the cases, add multi and selection cases, baseline against
   today's prompt.
2. `llm_assist.py`: schema, prompt, `parse_output`, `select_subset`; iterate on the
   prompt until the targets are met.
3. `commands.py` refactor (`_llm_plan_action`, working chore list), with no
   behaviour change; all existing tests green.
4. Batch path: `_llm_batch`, `_llm_batch_select`, `_execute_batch`, delete plan,
   texts, tests, cold-start check.
5. Spec 006 + changelog, deploy, broadcast.

## Risks

- **Latency with many actions:** the answer grows with each action (~40–60 tokens).
  10 actions might take 3–5 s instead of 0.6 s; very long messages could hit the
  20 s `LLM_TIMEOUT_SECONDS` and then fail open (no reply / suggestions). Measure in
  the eval, raise the timeout if needed. No hard limit, as decided.
- **Long lists in a chat:** fine on Signal/WhatsApp; the summaries stay one line
  each.
- **Subset misread by the LLM:** the shorter list is always shown and confirmed with
  a plain `yes`, so a misreading costs one round, never a wrong action.

## Decisions (2026-11-29)

1. Delete is allowed in a batch; the batch `yes` confirms it.
2. A failed answer is asked again once, then the batch is dropped.
3. Actions may use chores created earlier in the same batch; every command type is
   allowed.
4. No limit on the number of actions.
5. Exact commands one per line are not split by the bot; the LLM handles them.
6. One confirmation for the whole batch, never per action: all, a subset or none.
   yes/no is read directly; a subset is read by the LLM, shown as a new list and
   confirmed with yes/no.
