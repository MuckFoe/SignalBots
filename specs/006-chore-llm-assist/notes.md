# 006 — notes

## 2026-11-29 – Several actions in one message (FR11–FR16): live eval

Model `qwen3.6:35b` on the Mac mini, 110 intent cases (19 with no action,
69 with one, 22 with several), 32 subset-answer cases. Run with
`evals/run_intent_eval.py` inside `llm_assist.cold_start_allowed()` (the
runner itself crashes on `ModelCold` when the model is not loaded).

| Run | Single intent (100 %) | Single slots (≥ 96 %) | Multi fully right (≥ 90 %) | Chatter answered (0 %) | Subset right (≥ 95 %) | Subset added a number (0) |
|---|---|---|---|---|---|---|
| A | 100 % | 99 % | 95 % | 0 % | 100 % | 0 |
| B | 98 % | 97 % | 95 % | 0 % | 97 % | 0 |

Same prompt, same cases: answers differ from run to run at temperature 0.
Misses in B, each passes in other runs: "someone needs to pick up the package
on friday" and "wer hat wie viel gemacht?" (read as chatter), "hmm the other
one" (selection instead of unclear).

Latency by expected action count (run A, similar in B): 0 actions p50 ≈ 0.5 s;
1 action p50 0.8 s / p95 1.2 s; 2–4 actions p50 ≈ 1.0–1.1 s / p95 ≈ 1.2 s;
8 actions ≈ 2.4 s. Subset answers p50 0.5 s / p95 0.8–1.0 s.

### Learnings

- The subset reader answered "unclear" to a new request typed while a list was
  open ("neue aufgabe einkaufen jeden freitag", 3 of 3 runs), so the request
  got "I did not get that" instead of being handled. `SELECTION_PROMPT` now
  names a request of its own as `not_an_answer` (example outside the eval).
- Telling the main prompt that "someone needs to …" is a new chore made it
  answer two chatter cases (12 % chatter answered); reverted.
- The spec's first FR12 wording ("neue aufgabe … , … ist erledigt") is taken
  by the deterministic add command and never reaches the model; FR12 now uses
  "fenster putzen jeden monat als neue aufgabe, …" (user decision).
- `_llm_plan_action` fail results carry a `code` key, and batch `skipped`
  entries keep it; plan.md's contract does not list it.
- Eval cases are hand-written; real multi-request messages from `llm_log`
  were not read (needs root on the bots VM).
