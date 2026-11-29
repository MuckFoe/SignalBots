# 006 — Chore bot free-text understanding: tasks (several actions in one message)

Covers the 2026-11-29 delta of spec 006: FR3, FR6, FR10 changes and FR11–FR16.
FR1–FR10 as built before are not re-done. All tests run in `HouseChoreTracker/`
with `python -m unittest discover -p 'test_*.py'` (Python ≥ 3.10).

## Waves

| Wave | Tasks | Why this order |
|---|---|---|
| 1 | 1 | The action-list answer shape is what every other task reads |
| 2 | 2, 4, 6 — all `[P]` | Each needs only the new shape; they touch disjoint files (evals / llm_assist subset reader / commands refactor) |
| 3 | 3, 5, 7 — all `[P]` | Prompt work needs the migrated eval (2); selection eval needs the reader (4) and runner (2); the batch build needs the pure check (6). Disjoint files |
| 4 | 8 | Running a batch needs the stored batch from 7 |
| 5 | 9 | The subset answer reuses the yes path (8) and the subset reader (4) |
| 6 | 10 | Cold-start replay of a subset answer needs the full answer handling (9) |
| 7 | 11 | Release: spec header, changelog, live eval, after everything else |

## Checklist

- [x] **1** — Action list in the model answer (schema, parse, client schema parameter)
- [x] **2** — `[P]` Migrate the intent eval to action lists
- [x] **3** — `[P]` Prompt for several actions, with multi-action eval cases
- [x] **4** — `[P]` Subset reader: `select_subset` and `parse_selection`
- [x] **5** — `[P]` Selection eval cases and runner
- [x] **6** — `[P]` Pure action check extracted from the single path
- [x] **7** — `[P]` Build and show a batch list
- [x] **8** — Answer yes / no and run the batch
- [x] **9** — Subset answers, retry and drop
- [x] **10** — Cold start during a subset answer
- [ ] **11** — Release: spec header, changelog, live eval

## Tasks

### 1. Action list in the model answer (schema, parse, client schema parameter)

- **Plan:** `llm_assist.py` (schema, `parse_output`, `Action`/`Interpretation`, `LlmClient.complete`); Contracts › `llm_assist.py`. **Spec:** FR3.
- **Files:** `HouseChoreTracker/llm_assist.py`, `HouseChoreTracker/test_llm_assist.py`
- **Depends on:** nothing
- **Do:**
  - Add `Action(intent, slots)`. `Interpretation` gets `actions: list[Action]`; `.intent` and `.slots` become properties of the first action (`None` / an all-None slots dict when there is none).
  - Replace the top-level `intent`/`slots` in `RESPONSE_SCHEMA` with `actions` (array of `{intent, slots}`, no `maxItems`, intent non-null). `required` becomes `kind, actions, suggestions, confidence`.
  - `parse_output`:
    - reads `actions` and cleans slots per action with today's rules;
    - drops actions with an unknown intent and merges exact duplicates (same intent + cleaned slots);
    - returns `None` for `kind="action"` with no valid action left;
    - turns an old-shape answer (top-level `intent` + `slots`) into one action.
  - `LlmClient.complete(messages, schema=RESPONSE_SCHEMA, schema_name="interpretation")`: the payload uses the parameters.
  - Do **not** change the prompt yet (task 3). Existing fakes answer in the old shape and must keep passing.
- **Acceptance:**
  - *FR3 — A recorded request carries `response_format.type = json_schema`, `strict: true` and `temperature: 0`*: the schema in it has `actions` and no top-level `intent`.
  - Unit: the new shape with 3 actions → 3 `Action`s in order; the old shape → one action with the same intent/slots; an unknown intent in one of 2 actions → 1 action; `kind=action` with only unknown intents → `None`; 15 actions → 15 kept; two identical actions → 1.
  - *FR6*: every existing test in `test_llm_assist.py` and `test_llm_cold_start.py` passes unchanged.

### 2. `[P]` Migrate the intent eval to action lists

- **Plan:** `evals/` (`intent_cases.jsonl` migration, `run_intent_eval.py` list comparison, latency by action count). **Spec:** FR3, FR10.
- **Files:** `HouseChoreTracker/evals/intent_cases.jsonl`, `HouseChoreTracker/evals/run_intent_eval.py`
- **Depends on:** 1
- **Do:**
  - Rewrite every case's `expect` to `{"kind", "actions": [{intent, slots}]}`, one action each (chatter/unclear → `actions: []`). Use a one-off migration script and do not commit the script.
  - `run_intent_eval.py` compares action lists. Per case it reports found / missed / extra actions and whether the case is fully right; it reports p50/p95 latency grouped by expected action count.
- **Acceptance:**
  - The runner, run offline against a fake that echoes each case's expected answer, scores 100 % and exits 0.
  - The migrated file has as many cases as before, and every former `intent`/`slots` expectation appears unchanged as the single action.

### 3. `[P]` Prompt for several actions, with multi-action eval cases

- **Plan:** `llm_assist.py` › `SYSTEM_PROMPT`, `build_messages` dialogue line; `evals/` multi-action cases. **Spec:** FR3, FR11, FR12, NFR accuracy, NFR speed.
- **Files:** `HouseChoreTracker/llm_assist.py`, `HouseChoreTracker/evals/intent_cases.jsonl`
- **Depends on:** 1, 2
- **Do:**
  - Rewrite the format line and every example of `SYSTEM_PROMPT` to the `actions` shape. Add the rules:
    - one action per request, in message order;
    - "X und Y sind sauber" is two `mark_done`;
    - a chore created or renamed by an earlier action of the same message may be used as `chore`.
  - Add examples: several done; done + add; add + done of the same new chore; delete in the middle; actions mixed with chatter.
  - In dialogue mode `build_messages` adds "return exactly one action".
  - Add multi-action cases to `intent_cases.jsonl` (DE/EN, 2–8 actions, member credit, unknown chore, add + done of the same chore, delete in the middle, duplicate, chatter mixed in). Take them first from real `llm_log` messages that held several requests (see memory: chore bot message history).
  - Iterate on the prompt against the live model.
- **Acceptance:**
  - *FR11 — Given chores "Bad" and "Küche", when "bad und küche sind sauber, neue aufgabe staubsaugen alle 2 wochen" is sent*: the eval case expects three actions (mark_done Bad, mark_done Küche, add_chore Staubsaugen · every 2 weeks) and the live model passes it.
  - *FR12 — "fenster putzen jeden monat als neue aufgabe, fenster putzen ist erledigt"*: the eval case expects add_chore + mark_done "Fenster putzen", and the live model passes it.
  - *NFR accuracy*: live eval single-action cases intent 100 %, slots ≥ 96 %; multi-action cases ≥ 90 % fully right; 0 % chatter answered. Record p50/p95 latency by action count in the task notes (NFR speed).
  - `test_llm_assist.py` prompt assertions, if any, are updated and pass.

### 4. `[P]` Subset reader: `select_subset` and `parse_selection`

- **Plan:** `llm_assist.py` › subset reader; Contracts › `SELECTION_SCHEMA`, `Selection`, `parse_selection`, `select_subset`, `SELECTION_PROMPT`. **Spec:** FR14, FR10, FR8, FR9.
- **Files:** `HouseChoreTracker/llm_assist.py`, `HouseChoreTracker/test_llm_assist.py`
- **Depends on:** 1
- **Do:**
  - Add `SELECTION_KINDS`, `SELECTION_SCHEMA`, `SELECTION_PROMPT` (gist in the plan), `Selection`, and `parse_selection`. `parse_selection` returns `None` on bad JSON, an unknown kind or non-integer `keep`, and deduplicates and sorts `keep`.
  - `select_subset(client, entries, answer, language)` builds the messages from the numbered entries and the answer and calls `client.complete(messages, schema=SELECTION_SCHEMA, schema_name="selection")`. It returns `(selection | None, raw, latency_ms)`, fails open like `interpret`, and re-raises `ModelCold`.
- **Acceptance:**
  - Unit `parse_selection`: valid selection; `keep` `[3, 1, 3]` → `[1, 3]`; unknown kind → `None`; `keep` with a string → `None`; garbage → `None`.
  - Unit `select_subset` with a fake: the request is sent with the selection schema name; the user content lists every entry's number and summary and the answer; a client exception → `(None, "", ms)`; `ModelCold` propagates.

### 5. `[P]` Selection eval cases and runner

- **Plan:** `evals/` › `selection_cases.jsonl`, runner runs the selection file. **Spec:** FR14, NFR accuracy.
- **Files:** `HouseChoreTracker/evals/selection_cases.jsonl`, `HouseChoreTracker/evals/run_intent_eval.py`
- **Depends on:** 2, 4
- **Do:**
  - About 30 cases: shown entries + answer → expected `kind` and `keep`. Answers cover numbers, ranges, chore names, kinds ("die neuen", "das Löschen"), persons ("das mit Max"), "nur …", "ja aber ohne …", and unrelated chat → `not_an_answer`.
  - The runner runs them via `select_subset` and reports accuracy, plus a separate count of answers that keep a number not in the list.
- **Acceptance:**
  - *FR14 — Given a list of four actions where 3 is "Müll done by Max", when the answer is "ohne das mit max"*: a case expects `selection`, keep `[1, 2, 4]`.
  - *FR15 — "wer kommt heute zum essen?"*: a case expects `not_an_answer`.
  - *NFR accuracy*: live run ≥ 95 % right, 0 answers adding a number not in the list.

### 6. `[P]` Pure action check extracted from the single path

- **Plan:** `commands.py` §1 (pure check), §3 (`_canonical_in`), §4 (delete command entry), §7 (`_run_llm_plan` split). Contracts › `_canonical_in`, `_llm_plan_action`, `_run_llm_plan`. **Spec:** FR6, FR11, FR12, FR13.
- **Files:** `HouseChoreTracker/commands.py`, `HouseChoreTracker/test_llm_assist.py`
- **Depends on:** 1
- **Do:**
  - Add `_canonical_in(names, raw)`.
  - Add `_llm_plan_action(storage, action, sender, scope_id, language, chore_names, batch=False)`. It validates one action against `chore_names`, writes nothing, and returns the ok/fail dicts of the contract (`names_after`, `gap`, `hint`).
    - With `batch=True` it applies the FR13 defaults (reminder none → 08:00, counts in stats, no confirmation) and puts them in the summary.
    - A missing name/schedule/new name/edit value/vacation duration/display name is a fail.
  - Split the gap detection of `_llm_advance_chore_setup` into `_llm_add_gap`.
  - `_llm_handle_intent` uses `_llm_plan_action` (`batch=False`) and keeps today's side effects on a gap (interview, edit dialogue, delete question, vacation setup).
  - Add `_LLM_COMMANDS["delete"]` (`delete {chore}` / `lösche {chore}`).
  - Split `_execute_llm_plan` into `_run_llm_plan` + tip.
- **Acceptance:**
  - *FR6*: all existing tests pass with byte-identical replies.
  - *FR4 — "bad ist sauber" in a group with a chore "Bad" leads to a confirm question to mark "Bad" done* (existing test, unchanged).
  - *FR5 — "neue aufgabe staubsaugen alle 2 wochen" asks for confirmation of "New chore: Staubsaugen · every 2 weeks"* (existing, unchanged).
  - Unit `_llm_plan_action`:
    - mark_done on a name present only in `chore_names` (not in storage) → ok;
    - an add's `names_after` contains the new name, a rename's swaps it, a delete's lacks it;
    - an add without a schedule → fail with `gap="schedule"`;
    - with `batch=True`, an add without a time/confirmation → ok, and the summary names the defaults;
    - no storage rows are written in any case.

### 7. `[P]` Build and show a batch list

- **Plan:** `commands.py` §2, §3, §5, §9 (`_llm_batch_build`, `_llm_batch_start`, `_llm_fallback` dispatch, outcome `batch:<listed>/<not taken>`); Data model; new texts `llm_batch_confirm`, `llm_batch_skipped_header`, `llm_batch_skip_no_chore`, `llm_batch_skip_no_member`, `llm_batch_skip_incomplete`, `llm_summary_delete`. **Spec:** FR11, FR12, FR13, FR10.
- **Files:** `HouseChoreTracker/commands.py`, `HouseChoreTracker/test_llm_batch.py` (new)
- **Depends on:** 6
- **Do:**
  - `_llm_batch_build` walks the actions with the working chore list and numbers the ok entries from 1, keeping `n` when given. It collects fails as `skipped` (label, reason, hint).
  - `_llm_fallback`: for 2+ actions it calls `_llm_batch_start`, which:
    - stores `plan_json` of `type="batch"` (Data model) with `intent="batch"`;
    - replies with the numbered list plus the "not taken" block and the one question;
    - logs `batch:<listed>/<not taken>`.
  - Special cases:
    - all actions `show` → run them at once with the "Understood as" header, no list;
    - no ok entry → the not-taken block, no question, no pending row;
    - exactly one action → today's path.
  - The new texts go in en + de.
  - `test_llm_batch.py` adds a scripted fake client (a queue of answers, recording schema names) and a temp storage.
- **Acceptance:**
  - *FR11 — Given chores "Bad" and "Küche", when "bad und küche sind sauber, neue aufgabe staubsaugen alle 2 wochen" is sent, then the bot replies with one list of three numbered actions (Bad done, Küche done, new chore Staubsaugen · every 2 weeks) and one question, and nothing has changed yet.* The pending row has `type="batch"` and 3 items.
  - *FR12*: add "Fenster putzen" + done "Fenster putzen" → both listed as 1 and 2 (running is task 8).
  - *FR13 — Given a chore "Bad" and no chore "Keller", when "bad ist sauber, keller ist sauber, lösch die aufgabe bad" is sent, then the list numbers "Bad done" and "delete Bad", shows "Keller" under "not taken" with the command to type, and no follow-up question or guided setup is started.* No pending chore-setup or chore-edit row exists.
  - FR13 defaults: an add with a schedule but no time/confirmation → listed with "Erinnerung 08:00 · ohne Bestätigung" in its entry; an add without a schedule → not taken.
  - FR13 show: two `show` actions only → both outputs at once, no pending row; a `show` mixed with a done → numbered.
  - FR11: chatter mixed in yields no entry; in a group, confidence below the threshold → today's low-confidence behaviour.
  - *FR10*: one `llm_log` row with outcome `batch:2/1` for the FR13 message.

### 8. Answer yes / no and run the batch

- **Plan:** `commands.py` §6 (yes/no rows, row not cleared before reading), §7 (`_llm_batch_run`), §8 (reply shapes); texts `llm_batch_failed_line`, `llm_command_tip_many`. **Spec:** FR14, FR16.
- **Files:** `HouseChoreTracker/commands.py`, `HouseChoreTracker/test_llm_batch.py`
- **Depends on:** 7
- **Do:**
  - In the `pending_llm_action` block, a batch row is read without being cleared first. `_confirmation_answer` True → clear, `_llm_batch_run`; False → clear, `llm_discarded`. Any other answer: for now clear and fall through as today; task 9 replaces this.
  - `_llm_batch_run`:
    - runs entries in `n` order, `show` last, re-checking each with `_llm_plan_action` against the live chore list;
    - a fail → `❌ n. <reason>`, an ok → `n. <command's own reply>` via `_run_llm_plan`;
    - joins with `mobile_blocks` and adds a tip with ≤ 3 commands then `…`.
  - Chart-bearing `show` replies are combined via `_prefix_reply`. First check whether `app.py` accepts a list mixing str and dict; if it does, keep the replies whole.
- **Acceptance:**
  - *FR12 — When "fenster putzen jeden monat als neue aufgabe, fenster putzen ist erledigt" is sent and answered with `ja`, then the chore "Fenster putzen" exists and has one done entry.*
  - *FR13 — … After `ja` "Bad" is deleted with no further question.*
  - *FR6 — Answering the confirm question with "nein" returns "discarded", and nothing changes* (for a batch).
  - *FR16 — Given a confirmed list of three actions where the chore of action 2 was deleted after the question, when `ja` is sent, then actions 1 and 3 run, the reply marks 2 as failed with the normal "not found" text, and actions 1 and 3 stay done.*
  - FR16: entries run in list order; `show` output comes after the results; the tip lists at most 3 commands.
  - FR14: `ja` from another sender leaves the batch untouched.

### 9. Subset answers, retry and drop

- **Plan:** `commands.py` §6 answer table (`_llm_batch_answer`), §3 recheck with kept numbers, §9 `batch_select` logging; texts `llm_batch_confirm_subset`, `llm_batch_confirm_again`, `llm_batch_skip_depends`, `llm_batch_retry`, `llm_batch_dropped`. **Spec:** FR14, FR15, FR10.
- **Files:** `HouseChoreTracker/commands.py`, `HouseChoreTracker/test_llm_batch.py`
- **Depends on:** 4, 8
- **Do:**
  - For an answer that is neither yes nor no, call `select_subset` with the shown entries and apply the plan's answer table:
    - keep all → the same list again;
    - keep none → discarded;
    - a proper subset → rebuild with the original numbers, move entries whose dependency was left out to not taken (`skip_depends`), rewrite the row (TTL renewed), reply with the short list;
    - unclear, an unknown number, or `None` → retry once (`retries=1`), then drop;
    - `not_an_answer` → clear and return `None`, so `handle_command` handles the message normally.
  - Log each call with context `batch_select` and outcome `select:…`.
- **Acceptance:**
  - *FR14 — Given a list of four actions where 3 is "Müll done by Max", when the answer is "ohne das mit max", then the bot shows actions 1, 2 and 4 with those numbers and asks yes or no; after `ja` only those three have run.*
  - *FR14 — When the answer to the first list is "passt alles so", the same list is shown again and nothing runs.*
  - *FR14 — When the new chore of action 1 is left out and action 2 marks it done, action 2 is shown under "not taken".*
  - FR14: a second subset round narrows further and keeps the numbers; keep `[]` → discarded.
  - *FR15 — Given a list of three actions, when the answer is "ohne 7", then the bot asks again and keeps the list; a second unreadable answer drops it and nothing changes.*
  - *FR15 — When the answer is "wer kommt heute zum essen?" in a group, the list is dropped, the bot does not answer about the list, and the message gets the normal chatter handling (no reply).*
  - FR15: LLM off during the selection → retry, then drop. The list expires 5 minutes after the last question: a rewrite renews it, and an expired row is gone.
  - *FR10 — … each subset answer read by the model adds one row of its own*, with context `batch_select`.

### 10. Cold start during a subset answer

- **Plan:** `app.py` (no change expected; test covers replay); §6 `ModelCold` row. **Spec:** FR9, FR15.
- **Files:** `HouseChoreTracker/test_llm_cold_start.py`, `HouseChoreTracker/app.py` (only if the test shows a gap)
- **Depends on:** 9
- **Do:** A test where `select_subset` raises `ModelCold` for a subset answer: the message is queued, the warming notice follows FR9, the batch row is still present, and the cold worker's replay answers the batch (short list). Fix `app.py` only if the test fails.
- **Acceptance:**
  - *FR9 — The first free-text message after the model has unloaded gets the warming notice and then the real answer*: here the real answer is the short list for "ohne 2".
  - FR15: after the replay, `ja` runs only the kept entries.

### 11. Release: spec header, changelog, live eval

- **Plan:** Constitution compliance (changelog + broadcast, specs in the same commit); Test strategy › NFR eval row. **Spec:** FR11, FR12, FR13, FR14, FR15, FR16, NFR accuracy.
- **Files:** `specs/006-chore-llm-assist/spec.md`, `CHANGELOG.md`, `specs/README.md` (only if the row text needs it)
- **Depends on:** 1–10
- **Do:**
  - Run the live eval (intent + selection) on the Mac mini.
  - Change the spec 006 header "specified 2026-11-29, not built yet" to "built <date>" and add `test_llm_batch.py` and `selection_cases.jsonl` to Sources.
  - Add a `## <date> – …` CHANGELOG entry with `chores-de` and `chores-en` blocks written for the chat: write several things in one message; the bot lists them; answer ja / nein or say what to leave out. Technical notes go under "Under the hood". No other bot gets a block.
  - Then the CLAUDE.md steps: commit, push, `python deploy_stack.py` + `verify`, `python broadcast_changelog.py` (dry run, check targets and texts), `--send`. Each of these steps happens only after the human approves it.
- **Acceptance:**
  - *NFR accuracy*: the live eval meets every spec threshold (single-action intent 100 %, slots ≥ 96 %; multi-action ≥ 90 %; subset ≥ 95 %; 0 % chatter answered; 0 subset answers adding an action), with the numbers recorded in the commit message or `notes.md`.
  - The full test suite in `HouseChoreTracker/` passes.
  - The broadcast dry run lists only chore-bot chats and shows the de/en texts.
