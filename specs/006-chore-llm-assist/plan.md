# 006 — Plan: several actions in one message (FR3, FR6, FR10, FR11–FR16)

FR1–FR10 are built (spec 006 header). This plan covers only the delta from
2026-11-29: the action list in the model answer (FR3), the single-action scope
of FR6, logging of the subset call (FR10), and FR11–FR16.

No `memory/constitution.md` exists; the rules checked under *Constitution
compliance* are the repository `CLAUDE.md` and `HouseChoreTracker/CLAUDE.md`.

## Architecture

Two modules change; no new module, table, or env var.

```
handle_command (commands.py)
 ├─ pending_llm_actions row of type "batch"?  ──►  _llm_batch_answer      (FR14, FR15)
 │        yes ─► _llm_batch_run                                          (FR16)
 │        no  ─► "discarded"
 │        else ─► llm_assist.select_subset ─► new short list | retry | drop + fall through
 │
 └─ … every parser declines … ─► _llm_fallback
          llm_assist.interpret ─► Interpretation.actions                  (FR3)
          1 action   ─► _llm_handle_intent   (today's path, unchanged)    (FR6)
          2+ actions ─► _llm_batch_start                                  (FR11–FR13)
                          └─ _llm_plan_action per action, with a working chore list (FR12)
```

### `llm_assist.py`

- `RESPONSE_SCHEMA`: top-level `intent`/`slots` replaced by `actions`, an array
  of `{intent, slots}` with no `maxItems` (FR11: no limit). `intent` inside an
  action is non-null; chatter/unclear answer with `actions: []`.
- `SYSTEM_PROMPT`: the format line, intent list, and every example are rewritten
  to the `actions` shape. New text: one action per request, in message order;
  "X und Y sind sauber" is two `mark_done`; a chore created or renamed by an
  earlier action of the same message may be used as `chore` (FR12). New examples:
  several done; done + add; add + done of the same new chore; delete in the
  middle; actions mixed with chatter. Dialogue mode (`build_messages(dialogue=…)`)
  adds "return exactly one action".
- `parse_output` reads `actions`, cleans slots per action with today's rules,
  drops actions with an unknown intent, removes exact duplicates (same intent +
  same cleaned slots, FR11), and returns `None` for `kind="action"` with no valid
  action left. A top-level `intent` + `slots` (old shape) becomes one action (FR3).
- New subset reader (FR14): `SELECTION_SCHEMA`, `SELECTION_PROMPT`,
  `select_subset(...)`. Same client, same fail-open, same cold-start behaviour
  (raises `ModelCold` like `interpret`, FR9/FR10).
- `LlmClient.complete(messages, schema=RESPONSE_SCHEMA, schema_name="interpretation")`:
  the schema becomes a parameter so the subset call can use its own.

### `commands.py`

1. **Pure check, extracted from `_llm_handle_intent`** (FR11, FR12, FR13).
   `_llm_plan_action` validates one action against a given chore list and writes
   nothing. `_llm_handle_intent` keeps its side effects for the single path, so
   FR6 replies stay byte-identical. The gap detection of `_llm_advance_chore_setup`
   is split out as `_llm_add_gap(...)`, which returns the first missing step or
   `None`. The single path still starts the interview on a gap; the batch path
   turns the gap into "not taken".
2. **Required vs. defaulted details in a batch (FR13 "missing details").** A
   missing **name** or **schedule** is a gap, and so is a missing **new name**
   (rename), **field/value** (edit), **duration** (vacation) or **display name**
   (set_name). The three questions the single path asks only when the message
   leaves them out get defaults in a batch:
   - reminder time → none (the stored default applies, 08:00);
   - "counts in stats" → yes;
   - "must be confirmed" → no.

   The defaults appear in the list entry's summary ("· Erinnerung 08:00 · ohne
   Bestätigung") before `yes`. Without them almost every add in a batch would be
   "not taken". FR13 states these defaults (added 2026-11-29).
3. **Working chore list (FR12).** `_llm_batch_build(storage, actions, …)` starts
   from `storage.list_chores` names and walks the actions in order:
   - a valid `add_chore`/`add_once` appends its name;
   - `rename_chore`, and `edit_chore` with `field=name`, replace the name;
   - `delete_chore` removes it.

   Chore lookup goes through `_canonical_in(names, raw)`: today's
   `_canonical_chore_name` matching (case-insensitive exact), but against the
   list.
4. **Delete in a batch (FR13).** Plan
   `{"type": "command", "command": "lösche <chore>" | "delete <chore>"}`, using
   the existing direct delete command. A new `_LLM_COMMANDS["delete"]` entry
   supplies it. The single path still hands delete to the edit dialogue.
5. **`show` entries (FR13).** Numbered like the others, with a `show: true` flag,
   and run after all other chosen entries. If every action is `show`, they run at
   once with today's "Understood as" header, without a list. FR13 asks for no
   other case: a message with only invalid actions gets the "not taken" block and
   no question.
6. **The answer (FR14, FR15)**, in the `pending_llm_action` block of
   `handle_command`. For a row whose plan has `type="batch"`, the row is **not**
   cleared before the answer is read. A cold model can raise `ModelCold` in
   `select_subset`; the app then replays the same message later, and the batch must
   still be there for the replay. Order:
   - `_confirmation_answer` → `True`: clear the row, `_llm_batch_run`.
   - `_confirmation_answer` → `False`: clear the row, `llm_discarded`.
   - Otherwise `select_subset` with the entries currently shown, then:

   | result | action |
   |---|---|
   | `kind=selection`, every `keep` number is in the shown list, keep = all shown | same list again (`llm_batch_confirm_again`), row rewritten (TTL renewed), `retries` unchanged |
   | `kind=selection`, keep empty | clear, `llm_discarded` |
   | `kind=selection`, proper subset | re-run the build over the kept entries (FR14 recheck, see 3): entries that now fail move to "not taken" with `llm_batch_skip_depends`; rewrite the row; reply with the short list (`llm_batch_confirm_subset`). If every kept entry fails, reply with the not-taken block and clear |
   | `kind=unclear`, or a `keep` number not shown, or `select_subset` returns `None` (failed/off) | `retries == 0` → rewrite with `retries=1`, reply `llm_batch_retry`; else clear, reply `llm_batch_dropped` |
   | `kind=not_an_answer` | clear, fall through to normal handling of the message (FR15) |
   | `ModelCold` | propagate (the app queues and replays; the row is untouched) |

   The TTL is renewed by every rewrite (`start_pending_llm_action` upserts with
   5 min, FR15). The recheck uses `_llm_plan_action` on the stored original
   `intent` + `slots` of each kept entry, so dependencies are judged exactly as in
   the first build.
7. **Running (FR16).** `_llm_batch_run` walks the kept entries in list order
   (`show` last):
   - it re-runs `_llm_plan_action` for the entry against the **live** chore list
     (storage now reflects the earlier entries that ran), and on failure writes
     `❌ n. <reason>`, where the reason is the normal text, e.g. `not_found` or
     `already_exists`;
   - on success it runs the plan through `_run_llm_plan` (today's
     `_execute_llm_plan` without the tip) and writes `n. <the command's own
     reply>`.

   The command's own reply is used, not the summary, because some replies carry
   follow-ups for others (e.g. a done that needs confirmation).
   `_execute_llm_plan` = `_run_llm_plan` + tip, unchanged for the single path. The
   tip line lists the first 3 commands joined with ` · `, then `…`.
8. **Reply shapes.** Results are joined with `mobile_blocks`. A `show` reply that
   is a list or dict (charts) is combined with `_prefix_reply` (results first),
   as the single `show` path does today. A second chart-bearing `show` in the same
   batch is appended as its text only. Before building, check that the app
   accepts a list mixing str and dict; if it does, keep each reply whole.
9. **Logging (FR10).** One `llm_log` row per `interpret` call as today, with
   outcome `batch:<listed>/<not taken>` for 2+ actions. One row per
   `select_subset` call with context `batch_select` and outcome
   `select:all|none|subset|unclear|not_an_answer|failed`.

### `app.py`

No change expected. `ModelCold` from `select_subset` reaches the existing cold
queue the same way as from `interpret`, and the queued replay runs
`handle_command`, which finds the untouched batch row. A test covers it.

### `evals/`

- `intent_cases.jsonl`: `expect` moves to `{"kind", "actions": [{intent, slots}]}`;
  a one-off script migrates the existing cases (one action each). Add multi-action
  cases (DE/EN, 2–8 actions, member credit, unknown chore, add + done of the same
  chore, delete in the middle, duplicate, chatter mixed in), drawn first from real
  `llm_log` messages that held several requests.
- `selection_cases.jsonl` (new): shown entries + answer → expected `kind` and
  `keep`.
- `run_intent_eval.py`: compares action lists (found / missed / extra per case,
  case fully right), runs the selection file, and reports p50/p95 latency by
  action count (NFR speed). Pass thresholds are the spec's NFR accuracy numbers.

## Data model

No schema change. A batch lives in `pending_llm_actions` (one row per scope +
sender, upsert, 5 min TTL) with `intent = "batch"` and this `plan_json`:

```json
{
  "type": "batch",
  "retries": 0,
  "items": [
    {
      "n": 1,
      "intent": "mark_done",
      "slots": {"chore": "Bad putzen", "member": null},
      "plan": {"type": "command", "command": "erledigt Bad putzen"},
      "summary": "'Bad putzen' als erledigt markieren",
      "command": "erledigt Bad putzen",
      "show": false
    }
  ],
  "skipped": [
    {"label": "Keller", "reason": "keine Aufgabe 'Keller'", "hint": "liste"}
  ]
}
```

`items` holds only the entries currently shown; `n` keeps the number from the
first list. `slots` is stored so that the FR14 recheck and the FR16 recheck can
re-run `_llm_plan_action`. A single-action plan keeps today's shapes; a missing
`type="batch"` means single.

## Contracts

### `llm_assist.py`

```python
@dataclass
class Action:
    intent: str          # one of INTENTS
    slots: dict          # every SLOT_NAMES key, cleaned as today (None if absent)

@dataclass
class Interpretation:
    kind: str
    actions: list[Action]
    suggestions: list[str] = ...
    confidence: float = 0.0
    raw: str = ""
    latency_ms: int = 0
    @property
    def intent(self) -> str | None: ...   # actions[0].intent or None
    @property
    def slots(self) -> dict: ...          # actions[0].slots or all-None dict

RESPONSE_SCHEMA = {
  "type": "object",
  "properties": {
    "kind": {"type": "string", "enum": ["action", "unclear", "chatter"]},
    "actions": {"type": "array", "items": {
        "type": "object",
        "properties": {
          "intent": {"type": "string", "enum": [*INTENTS]},
          "slots": { ...as today... }},
        "required": ["intent", "slots"], "additionalProperties": False}},
    "suggestions": {"type": "array", "items": {"type": "string"}},
    "confidence": {"type": "number"}},
  "required": ["kind", "actions", "suggestions", "confidence"],
  "additionalProperties": False}

SELECTION_KINDS = ("selection", "unclear", "not_an_answer")
SELECTION_SCHEMA = {
  "type": "object",
  "properties": {
    "kind": {"type": "string", "enum": list(SELECTION_KINDS)},
    "keep": {"type": "array", "items": {"type": "integer"}}},
  "required": ["kind", "keep"], "additionalProperties": False}

@dataclass
class Selection:
    kind: str
    keep: list[int]      # deduplicated, sorted
    raw: str = ""
    latency_ms: int = 0

def parse_selection(raw: str | None) -> Selection | None: ...

def select_subset(
    client: object,
    entries: list[tuple[int, str]],   # (number, summary) as shown
    answer: str,
    language: str,
) -> tuple[Selection | None, str, int]:   # (selection, raw, latency ms); raises ModelCold

class LlmClient:
    def complete(self, messages: list[dict], schema: dict = RESPONSE_SCHEMA,
                 schema_name: str = "interpretation") -> str | None: ...
```

`select_subset` calls `client.complete(messages, schema=SELECTION_SCHEMA,
schema_name="selection")`. Test fakes for the subset call accept the keyword
arguments; the existing fakes are only called by `interpret`, which passes
`messages` alone, so they stay as they are.

`SELECTION_PROMPT` (gist): "A chore bot showed the user this numbered list and
asked yes/no. Return the numbers the user wants to KEEP. without/ohne/außer/
nicht/except X removes X; nur/only X keeps only X. X may be a number, a range,
a chore, a person, or a kind of action (deletes, new chores, done). Never
return a number that is not in the list. `unclear` if the answer is about the
list but you cannot tell which; `not_an_answer` if it is not about the list."

### `commands.py`

```python
def _canonical_in(names: list[str], raw: str) -> str | None: ...

def _llm_plan_action(
    storage: Storage, action: llm_assist.Action, sender: str, scope_id: str,
    language: str, chore_names: list[str],
) -> dict:
    # ok:   {"ok": True, "plan": dict, "summary": str, "command": str,
    #        "show": bool, "names_after": list[str]}
    # fail: {"ok": False, "label": str, "reason": str, "hint": str | None,
    #        "gap": str | None}   # gap: what the single path would ask for
    # Batch defaults (plan §2) are applied by the caller via batch=True:
    ...

def _llm_batch_build(
    storage, actions: list[llm_assist.Action], sender, scope_id, language,
    numbers: list[int] | None = None,     # keep original numbers on recheck
) -> tuple[list[dict], list[dict]]: ...   # (items, skipped)

def _llm_batch_start(storage, interpretation, sender, scope_id, group_id, language) -> tuple[str | list | dict, str]
def _llm_batch_answer(storage, pending_plan: dict, text, sender, scope_id, group_id, language) -> str | list | dict | None
    # None = not an answer: caller falls through to normal handling
def _llm_batch_run(storage, items: list[dict], sender, scope_id, group_id, language) -> str | list | dict
def _run_llm_plan(storage, plan, sender, scope_id, group_id, language) -> str | list | dict
```

`_llm_plan_action` takes `batch: bool = False`. With `True` it applies the
defaults of plan §2 instead of reporting those gaps.

### New texts (`en` + `de`)

`llm_batch_confirm` (header with count + entries + "yes / no / say which to
leave out"), `llm_batch_confirm_subset` ("then these N" + entries + "yes or
no"), `llm_batch_confirm_again`, `llm_batch_skipped_header`,
`llm_batch_skip_no_chore`, `llm_batch_skip_no_member`,
`llm_batch_skip_incomplete` (with the command to type),
`llm_batch_skip_depends` ("needs no. {n}, which was left out"),
`llm_batch_retry`, `llm_batch_dropped`, `llm_batch_failed_line`,
`llm_summary_delete`, `llm_command_tip_many`.

## Test strategy

New file `HouseChoreTracker/test_llm_batch.py`, driven by a fake client like
`test_llm_assist.py`: a queue of canned answers, so `interpret` and
`select_subset` answers are scripted per test. The fake records the schema name
of each call. Storage is a temp SQLite as in the existing tests. Unit tests for
the parsers live in `test_llm_assist.py`. The run command for both is
`python -m unittest discover -p 'test_*.py'` in `HouseChoreTracker/`.

| Spec | Test | Level |
|---|---|---|
| FR3 | `parse_output`: actions shape; old shape → one action; unknown intent dropped; `kind=action` with none left → `None`; 15 actions kept; duplicates merged. Recorded request has `json_schema` strict with `actions` | unit |
| FR6 | all existing `test_llm_assist.py` / `test_llm_cold_start.py` tests, with fakes answering in the new shape (one action): unchanged replies | integration |
| FR10 AC | one `llm_log` row per `interpret` and one per `select_subset`, context `batch_select` | integration |
| FR11 AC | chores Bad, Küche; three actions → one reply listing 1–3 + one question; storage unchanged; pending row `type=batch` | integration |
| FR12 AC | add "Fenster putzen" + done "Fenster putzen", `ja` → chore exists with one done entry; rename then edit by the new name works | integration |
| FR13 AC | done Bad, done Keller (unknown), delete Bad → 1 and 2 numbered, Keller under not taken with hint; no pending chore setup / edit row; `ja` → Bad deleted, no delete question. Add without schedule → not taken. Add without time/confirm → listed with defaults in summary. Only `show` actions → run at once, no list | integration |
| FR14 AC | "ohne das mit max" (fake keeps 1,2,4) → short list with numbers 1,2,4, then `ja` runs only those; keep = all → same list again, nothing ran; keep = [] → discarded; leaving out the add makes its done "not taken" (`skip_depends`); a second subset round narrows further | integration |
| FR14 | `parse_selection`: valid, wrong types, unknown kind → `None`; keep deduplicated/sorted | unit |
| FR15 AC | "ohne 7" (fake keeps [7]) → retry, row kept; second unclear → dropped, nothing changed; `not_an_answer` in a group → row gone, message handled normally (fake `interpret` answers chatter → no reply); another sender's `ja` → batch untouched; LLM off during selection → retry then drop; row expires 5 min after the last rewrite | integration |
| FR15 / FR9 | `select_subset` raising `ModelCold`: row still present, the replay through the cold worker answers the batch | integration (`test_llm_cold_start.py` style) |
| FR16 AC | three entries, chore of 2 deleted before `ja` → 1 and 3 ran, line 2 `❌` with `not_found` text, 1 and 3 stay done; order kept; `show` output after the results; tip lists ≤ 3 commands | integration |
| NFR accuracy, speed | `evals/run_intent_eval.py` against the Mac mini before deploy: thresholds from the spec, latency by action count | eval (manual, live model) |

## Constitution compliance

No `memory/constitution.md`. Checked against the repository rules instead:

- **Changelog + broadcast (CLAUDE.md):** user-visible change for the `chores`
  bot. The release adds a `## <date> – …` entry with `chores-de` and `chores-en`
  blocks written for the chat ("write several things in one message; answer yes,
  no, or what to leave out"), then commit, push, `deploy_stack.py` + `verify`,
  broadcast dry run, `--send`. No other bot gets a block.
- **Specs in the same commit:** spec 006 already carries FR11–FR16. When the
  code ships, the header line "specified 2026-11-29, not built yet" becomes
  "built <date>", in the same commit as the code.
- **Tests per bot folder, Python ≥ 3.10:** new tests live in
  `HouseChoreTracker/`, standard `unittest`, no new dependency.
- **Simplicity / surgical (`HouseChoreTracker/CLAUDE.md`):** no new table,
  module, env var or config. The single-action path is moved behind a pure check,
  not rewritten, and its replies stay byte-identical (FR6 tests).
  `LlmClient.complete` gains one parameter only because the subset call needs its
  own schema.
- **Batch defaults (plan §2):** confirmed by the human and written into FR13 on
  2026-11-29.
