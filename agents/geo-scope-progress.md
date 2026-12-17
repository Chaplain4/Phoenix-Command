# Free-geometry / aim-drift — progress

Plan: `.cursor/plans/geo_slice1_chunks_19ee02f3.plan.md`  
Updated: `2026-12-17T13:56:43Z`

C1+C2 done. TECHDEBT (id 11) tracks MapInteractionController refactor (W1 overlays/gizmo in_qa; W2 pending). C3 in_progress.

## Side tracks (TECHDEBT)

- **#11** ✅ `done` — MapInteractionController / overlays / gizmo (TECHDEBT) (retest `retest-2026-12-14T10-32-58Z`)

| # | Slice | Status | Title | Z / ids | Done when | Retest |
|---|-------|--------|-------|---------|-----------|--------|
| **1** | 1 | ✅ `done` | geo core + schema 4 + house_rules + full_state | C1-chunk1, Z1-schema | pytest green; v3 empty geometry; round-trip; house_rules session-only; guest sync; parity baseline; schema4 reject | `chunk1-2026-12-08T11-17-18Z` |
| **2** | 1 | ✅ `done` | los + cover facade + slim editor; parity gate | Z1, Z2, Z3, Z12, Z20, Z21, Z-legacy | Z1–Z3, Z12, Z20, Z21, Z-legacy; criteria 1–6,12; baseline run without rewrite | `chunk2-2026-12-09T08-25-20Z` |
| **3** | 1 | ✅ `done` | weapon/body sweep + ready; Hip−6 / OneHand−4; block default | Z4, Z5a, Z5b, Z13, Z14, Z15, Z16, Z31 | sweep + change_weapon_ready + 4B penalties; corridor golden; no Aim gate / draw→compressed | `chunk3-2026-12-14T14-44-13Z` |
| **4** | 1 | ✅ `done` | token obstacles + NACK + arc + race; gates ×10 | Z19, Z22, Z23, Z24, Z32 | Z19, Z22–Z24, Z32 | `chunk4-2026-12-15T09-24-17Z` |
| **5** | 2 | ✅ `done` | Look/Fire Around + side PF | Z17 | Z17 | `chunk5-2026-12-16T08-33-49Z` |
| **6** | 2 | ✅ `done` | Aim gate shouldered/extended; draw→compressed; hotkeys | Z5c, Z25, Z26 | Z5c, Z25–Z26 | `chunk6-2026-12-16T12-29-51Z` |
| **7** | 2 | ✅ `done` | called + silhouette drift; left/right fix or θ | Z43, Z44, Z45, Z46, Z47, Z48, Z49, Z50, Z51, Z52, Z53, Z54 | Z43–Z54, A1–A17; left/right fixed before start | `chunk7-2026-12-16T16-35-54Z` |
| **8** | 3 | ✅ `done` | offset + hex capacity | Z6, Z7, Z9, Z10 | Z6–Z7, Z9–Z10 | `chunk8-2026-12-16T22-09-18Z` |
| **9** | 3 | ✅ `done` | friendly fire + stray simple | Z18, Z30 | Z18, Z30 (not Z50) | `chunk9-2026-12-17T13-31-17Z` |
| **10** | 4 | 🔧 `in_progress` | Phase 4/5 editor/doors/blast | Z8 | Z8 / later editor phases | `—` |
| **11** | TD | ✅ `done` | MapInteractionController / overlays / gizmo (TECHDEBT) | TECHDEBT-2026-12-08-refactor-chunk, TD-W1, TD-W2, BUG-2026-12-09-09, BUG-2026-12-09-10 | W1 rebuild_finished+restore_gizmo Pass; W2 gesture/history; -09/-10 closed or re-verified | `retest-2026-12-14T10-32-58Z` |

**10/11** chunks done (only `done`; in_qa/fail do not count).

## How to bump

```bash
# After implement → READY (sets in_qa, does NOT mark done)
python tools/qa_bridge_notify_chunk.py --chunk N --summary "…" --verify "…" --pytest "…"

# After QA DONE with all Pass and no open bugs:
python tools/qa_bridge_notify_chunk.py --chunk N --mark-done --qa-done path/to/DONE-….json
```

Statuses: pending → in_progress → in_qa → done | fail. READY never sets `done`.

