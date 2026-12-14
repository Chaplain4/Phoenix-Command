# QA guidelines — anti-regression (Cursor)

Canonical copy of bot advice (`%LOCALAPPDATA%\PhoenixQA\qa-bridge\QA-GUIDELINES.md`). Keep both in sync when process changes.

**Handoff (Cursor gates / QA sample):** always-apply rule [`.cursor/rules/qa-handoff.mdc`](../.cursor/rules/qa-handoff.mdc) — Cursor runs `tools/qa_full_gates.py` and attaches `GATES-*.json` + `SYNC-*` before READY; QA does selective retest (`[QA-LIGHT]` / `[QA-FULL]`).

Source lessons (2026-12-08): BUG-02 fix → BUG-03; BUG-03 + Phase0 threshold → BUG-04; missing `house_rules` wiring (BUG-05); double body PF (BUG-07); dead GUI `_status` (BUG-08).

## A. Status process

1. Cursor **never** marks a chunk `done` from the READY path.
2. After implement → tracker **`in_qa`**, then READY (+ webhook).
3. **`done`** only via `python tools/qa_bridge_notify_chunk.py --chunk N --mark-done --qa-done DONE-….json` after all checklist Pass and **no open BUG** in `bugs/`.
4. On Fail → tracker `fail` or `in_progress` (not `done`). Counter counts **only** `done`.

## B. Against multiplying bugs

1. **Red → green.** Before the fix: a failing test from the BUG file; after: it passes. Every “tests against recurrence” bullet in the BUG becomes a real test.
2. **Do not delete or weaken** prior BUG regressions. Keep fuzz + fixed seeds + invariants (symmetry, true X ⇒ contact, contact ⇒ dist ≤ 2·eps, round-trip).
3. **Geometry / eps.** Exact result first (t/u), then eps/gap. Never gate true intersections on a length-scaled “parallel” cut-off before t/u. Units of eps match coordinate units. Stress lengths 1…5000 and angles 1e-6…1e-2.
4. **New flag/param** (`house_rules`, `revision`, …): **required kwargs, no `None` default**. Grep/AST all call sites; one test per path (preview / dispatch / targets / blast). Prefer `GameState.los_call_kwargs()`.
5. **Aggregation.** One body/obstacle → one crossing / one PF. Test it.
6. **GUI.** Offscreen smoke for each new tool (no AttributeError; draft visible). New map objects ship with erase + undo in the same change.
7. **Before READY.** Full pytest; **exact** passed count; **complete** `files_touched` (diff vs last sync); list changed invariants/thresholds.
8. **Do not mix** in one READY: bugfix + new Phase0/primitive behavior. Changes to `primitives.py` → separate READY.
9. **QA advice role.** Apply a suggested threshold/formula only in the role QA named (e.g. gap check ≠ pre-t/u parallel gate).
