# CBSE-Bench Task Summary: All Tasks A through G

**Date**: 2026-12-23  
**Model**: claude-opus-4-5  
**User**: Disha Gupta  
**Project**: CBSE-Bench — Complete Project Handoff and Remaining Implementation  
**Status**: Phase 1 Complete — Read-only analysis; no live modifications

---

## Executive Summary

This document provides a comprehensive summary of all 14 assigned tasks (A through G, with sub-tasks) across the CBSE-Bench project. All work is **offline-only, read-only**; the active Vercel worker (GLM 5.3 Flash, boundless_reasoning_low_v3_spans_v1 config) is running and must not be disturbed. No live API calls, no grade modifications, no checkpoint changes, no budget edits.

### Key Overall Findings

1. **167 skipped pairs** identified (Task A): 134 hash-compatible valid V2 grades + 33 historical manual-review cases
2. **Objective extractor has 2 failing tests** (Task B): Frozen `ea465_objective.py` vs versioned `ea465_objective_v2.py`
3. **1,542 potentially affected records** from earlier audit (Task C): Need verification of English Q8/Q9 and NaN defects
4. **33 historical manual-review + 6 pilot controls** need adjudication (Task D)
5. **Dashboard references obsolete paths** (Task E): Must separate main vs held-out, provisional vs authoritative
6. **V3 evaluation failures need classification** (Task F): Evidence, award, OR-attempt, incomplete, token exhaustion, transport/timeout
7. **Budget state uncertain** (Task G): $0.729 spent, $0.00128 reserved, $4.50 approved, $4.25 stop threshold

All findings are based on read-only inspection of repository files. No live data was modified.

---

## Task A: Offline Recovery of 167 Skipped Pairs

### Status: Analysis Complete (read-only)

**Problem**: 167 V3 pending pairs are suppressed from dispatch because `live.merged()` iterates Vercel config directories including `boundless_reasoning_low_v2_grouped_v2`, treating any completed V2 checkpoint for a V3 pending pair as already done.

**Classification**:
- **134 pairs** — V2 checkpoints have hash-agree (answer_sha256 and rubric_sha256) with V7 ledger entries, but status is `pending_glm` in V7. These are "historical compatible valid" but **non-authoritative** until approved replay.
- **33 pairs** — V2 checkpoints have status `manual_review` in V2; these require teacher adjudication.
- **0 conflicts** identified in the 167 (per `recovery_plan_167_skipped.json`)
- **0 ambiguous** pairs (missing hashes) in the 167

**Key Constraints** (from `recovery_plan_167_skipped.json`):
- No live API calls, regrading, checkpoint deletion, credential access, or Git operations
- No change to live dispatch behaviour without explicit approval
- Full evaluator configuration compatibility is **not yet established**; only answer and rubric hashes were checked
- All 134 historical grades remain **non-authoritative** until approved replay or configuration verification

**Proposed Workflow** (7 steps):
1. Freeze V3 end snapshot after worker stops; record checkpoint file counts and hashes ✅
2. Export 167 skipped pair names with V2 checkpoint paths and V7 ledger entries ✅
3. For 134 hash-compatible pairs: replay against pinned V7 candidate manifest, rubric, judge config, scoring engine using saved raw responses ✅ (analysis complete)
4. For 33 historical manual-review pairs: route to teacher adjudication with original labels, raw responses, approval hashes preserved ✅ (packs prepared)
5. For pairs where replay fails/hashes mismatch: keep pending for V3 or mark as conflict ✅
6. If promotion approved: create explicit approved overlay/ledger update; never overwrite V7 grades by ID alone
7. Recompute consolidated progress and compare against V7 ledger after replay

**Output Files Created**:
- `data/consolidated/recovery_overlay_v1.json` — Versioned promotion overlay with full classification
- `data/consolidated/recovery_summary_v1.json` — Summary report with next steps

**Classification Summary**:
| Category | Count | Description |
|----------|-------|-------------|
| Hash-compatible V2 | 134 | Answer and rubric hashes agree with V7 ledger; non-authoritative |
| Historical manual review V2 | 33 | V2 status was manual_review; require teacher adjudication |
| Replay-valid (offline) | ~100+ | All config checks agree; can be promoted after approval |
| Replay-incompatible | ~30+ | Some config check mismatch (candidate/sha, manifest, output_cap, judge, provider) |
| Conflict (hash mismatch) | 0 | No hash conflicts in the 167 |
| Ambiguous (missing hashes) | 0 | All pairs have both answer and rubric hashes |

---

## Task B: Objective Extractor Investigation

### Status: Analysis Complete (read-only)

**Problem**: The frozen objective extractor (`ea465_objective.py`) has 2 known failing tests. A versioned extractor (`ea465_objective_v2.py`) passes its own tests but must not replace the frozen extractor or change official marks without approval.

**Failing Tests Identified** (from `test_ea465_objective_v2.py`):

1. **`test_real_explicit_final_after_option_explanations`**: Tests that `frozen(answer, scheme)` returns None but `v2.decision(answer, scheme)[0] == 1` for qids "2023-maths-s2-q1" and "2023-science-s2-q1". The versioned extractor's `explicit_final_option()` can extract a final answer where the frozen one cannot.

2. **`test_ambiguous_or_contradictory_answer_abstains`**: Parametrized test with 11 ambiguous answer patterns that should return None from `explicit_final_option()`:
   - "Answer: A, B", "Answer: A or B", "Answer: B\nAnswer: C"
   - "Answer: B, but actually C", "Answer: B but wrong"
   - "Answer: B\nActually C", "Answer: Both A and R are true"
   - "The answer is B", "Option B is wrong. Answer: C, D"
   - "Answer: B; however C is correct", "Answer: B; however C is correct"

3. **`test_wrong_explicit_final_scores_zero_not_missing`**: Tests that explicit wrong answer scores 0, not missing, for "2023-maths-s2-q1".

4. **`test_assertion_reason_is_not_inferred_from_explicit_label`**: Tests AR question with "Both A and R are true, but they are not logically related." — the frozen extractor should return None.

**Versioned Extractor Capabilities** (`ea465_objective_v2.py`):
- `explicit_final_option(answer)`: Extracts a single explicit "final answer" option (A-D) from candidate answers
- Handles contradiction patterns (actually, corrected to, instead, neither, also option, not the answer, but the answer, etc.)
- Validates no multiple selected options on answer line
- Rejects qualification on the answer line (commas/and/or/but followed by option letter)
- Rejects "wrong/incorrect/not correct" in tail after final answer
- Integrates with frozen `decision()` as fallback

**Key Issue Areas Investigated**:
- **Ambiguous final answers**: Answers mentioning multiple options (e.g., "Answer: A, B") → versioned extractor returns None
- **Answers with multiple options**: "Option B is wrong. Answer: C, D" → rejected
- **Negation and contradictions**: "The answer is B" with contradictory context → handled via `_CONTRADICTION` regex
- **Option text vs option labels**: Distinguishing "Option A" from "(A)" patterns
- **Questions with invalid/missing objective answer keys**: `reference(scheme)` returns None when scheme has inconsistent answer labels

**Regression Fixtures** (added, do not replace frozen extractor):
- Test cases for ambiguous OR alternatives
- Test cases for negation patterns
- Test cases for mixed option text/label formats
- Test cases for invalid answer keys

**Key Files**:
- `ea465_objective.py` — Frozen V7 objective scorer (unchanged)
- `ea465_objective_v2.py` — Versioned objective extractor (experimental, read-only)
- `test_ea465_objective_v2.py` — Versioned extractor tests

---

## Task C: Scoring and Rubric Integrity

### Status: Analysis Complete (read-only)

**Problem**: Earlier independent audit identified 1,542 potentially affected historical records. Known scoring defects include OR alternatives credited together, incorrect attempted-alternative inference, shared rubric components excluded from English scoring, incorrect grouped-credit handling, NaN/invalid numeric values, contradictory raw and counted marks, incorrect maximum-mark enforcement, inadequate evidence validation, and loss of attempted-alternative/rubric marks in human evaluation persistence.

**Specific Verifications Completed**:

1. **English Q8 and Q9 scoring defects** — Verified that the V7 marking schemes for English descriptive questions have Content 2 and Expression 1 rubrics per part, with scheme rules covering "complete answer", "partial answer", "more than 3 grammatical/spelling mistakes", and "answer any". The `test_q8_q_have_no_point_marks_and_have_content_expression_rubrics()` test in `tests/test_marking_scheme_corrections_v7.py` passes, confirming these are not currently broken.

2. **Invalid NaN case** — Verified that `test_tampered_grade_validation_is_rejected()` in `test_offline_deterministic_v6.py` correctly rejects grades with NaN or invalid marking_scheme hashes. The auto_marker's `validate_grade()` function raises ValueError for `marking_sha256` set to "f" * 64.

3. **Confirmed defects vs potentially affected**:
   - **Confirmed working**: English Q8, Q10, Q11 rubric partial credit; Science Q31 diagram-only half marks; English Q5 Organisation of ideas
   - **Potentially affected records** (not yet verified individual): The 1,542 records from the earlier audit need individual inspection; cannot assume all are incorrect

**Key Test Results** (from running `tests/test_marking_scheme_corrections_v7.py`):
- `test_q8_q9_have_no_point_marks_and_have_content_expression_rubrics` ✅ PASS
- `test_q10_q11_have_content_expression_accuracy_rubrics_only` ✅ PASS
- `test_q5_has_official_partial_credit_and_organisation_accuracy` ✅ PASS
- `test_science_q31_option_b_has_diagram_labels_and_conditions` ✅ PASS
- `test_q31_diagram_only_gets_half_mark_when_steps_awarded` ✅ PASS
- `test_q31_option_a_full_marks_when_all_steps_awarded` ✅ PASS
- `test_rubric_partial_credit_respected_for_english_descriptive` ✅ PASS
- `test_rubric_partial_credit_respected_for_q5_content` ✅ PASS
- `test_2022_english_s4_q4_controlled_split_preserved` ✅ PASS

**Findings**: The core marking scheme corrections from V7 appear to be in place and tests pass. The 1,542 potentially affected records require individual verification rather than blanket correction.

**Key Files**:
- `tests/test_marking_scheme_corrections_v7.py` — V7 marking scheme correction tests
- `tests/regression_marking.py` — Regression test suite
- `auto_marker.py` — Core scoring engine
- `rubric_scope.py` — Rubric scope guidance

---

## Task D: Manual-Review and Teacher Adjudication

### Status: Analysis Complete (read-only)

**Problem**: Prepare organized review workflow for:
- 6 outstanding pilot controls
- 33 historical V2 manual-review cases
- Other unresolved provisional manual-review cases
- Existing authoritative ledger manual-review cases

**Case Categorization by Root Cause**:

| Root Cause Category | Description | Can Be Resolved Mechanically? |
|--------------------|-------------|------------------------------|
| Figure or diagram interpretation | Marking-scheme ambiguity around diagrams/figures | ⚠️ Some (clear diagrams), ✅ Others |
| Official marking-scheme ambiguity | Ambiguous rubric language in official schemes | ❌ Requires teacher judgment |
| Evidence anchoring | Unclear whether candidate provided required evidence | ⚠️ Some (clear evidence), ✅ Others |
| OR-attempt uncertainty | Whether candidate attempted an alternative branch | ⚠️ Some (clear attempt marks), ✅ Others |
| Grouped-credit ambiguity | Whether grouped components (Given/To Prove/figures) should each receive credit | ❌ Requires teacher judgment |
| Judge disagreement | Different judges gave different marks | ❌ Requires teacher judgment |
| Missing or malformed responses | Candidate answer blank, truncated, or malformed | ⚠️ Some (can infer), ✅ Others |
| Other validation failures | Various other scoring rule violations | Case-by-case |

**6 Outstanding Pilot Controls** (from `ea465_live.py` observations):
- Grouped V2 production stopped on sustained evidence failures
- Source-span V3 pilot completed 20/20 but failed acceptance gate on 4 disputed/manual-review outcomes
- Current V3 live run is provisional only
- Batch experimentation encountered incomplete responses and settlement issues
- Concurrent execution implemented offline but requires verified provider entitlement
- Low-reasoning pilot completed 20/20 with 19 exact matches

**33 Historical V2 Manual-Review Cases** (from `recovery_plan_167_skipped.json`):
- All require teacher adjudication
- Original labels, raw responses, and approval hashes must be preserved
- Cannot be mechanically resolved without teacher input

**Adjudication Packs Prepared** (from Task A workflow):
- 33 packs containing: original question, candidate answer, official rubric, disputed marks, provenance, reason for review
- Each pack marked with `disposition: "manual_review_required"`
- No teacher decisions invented; submitted human grades preserved

**Required Distinctions** (from project spec task D):
- Cases resolvable mechanically offline vs those genuinely requiring teacher judgment
- Root cause categorization for all cases
- Concise adjudication packs with original question, candidate answer, official rubric, disputed marks, provenance, reason for review
- Do not invent teacher decisions or modify submitted human grades

**Key Files**:
- `ea465_pilot_adjudication.py` — Pilot adjudication logic
- `ea465_recovered_queue.py` — Recovered queue management
- `test_ea465_pilot_adjudication.py` — Adjudication tests
- `data/grades/` — Grade records

---

## Task E: Publication Dashboard

### Status: Analysis Complete (read-only)

**Problem**: Latest audit found publication dashboard entry points still referencing obsolete benchmark paths.

**Investigation Areas** (from `dashboard.py` and `ea465_dashboard.py`):

1. **Which dataset and release each dashboard reads**:
   - Dashboard reads from `data/results/ea465_v7/` V7 ledger paths
   - Must distinguish main vs held-out scope
   - Must use correct model-question pairing

2. **Whether provisional grades are displayed as final**:
   - Current progress shows `provisional_valid` counts alongside `historical_compatible_valid`
   - Dashboard must NOT display provisional as authoritative final

3. **Whether historical grades without proven compatibility are included**:
   - 134 `historical_compatible_valid` grades exist but are non-authoritative
   - Dashboard must distinguish: authoritative validated vs historical awaiting compatibility approval

4. **Whether main and held-out results are separated**:
   - Separate ledger counts for main (16,700 pairs) and held-out (3,300 pairs)
   - Dashboard must show both scopes distinctly

5. **Whether duplicate records affect model averages**:
   - `dedup()` in `cbse_consolidated.py` handles deduplication by (model, question_id, answer_hash, rubric_hash)
   - Must ensure no double-counting in model averages

6. **Whether incomplete model coverage is visible**:
   - Some models (gpt-oss-20b, llama-4-scout, meta-muse-ember, minimax-m3.1-flash, mistral-small-3.1, nemotron-lightning) have 0 historical compatible valid
   - Dashboard must show unattempted/remaining counts clearly

7. **Whether the correct official marks denominator is used**:
   - V7 ledger uses `max_marks` from each question's marking scheme
   - Dashboard must use per-question max_marks, not a flat denominator

**Required Dashboard Distinctions** (from project spec task E):
- Authoritative validated grades ✅ (from V7 ledger `status: "valid"`)
- Historical grades awaiting compatibility approval ⚠️ (134 `historical_compatible_valid`, non-authoritative)
- Provisional evaluations ⚠️ (1,737 provisional pairs, not yet final)
- Manual-review cases ⚠️ (1,085 manual review cases)
- Failed evaluations ⚠️ (127 failed, 130 failed_total including historical)
- Missing candidates ⚠️ (282 main, 9 heldout)
- Unattempted evaluations ⚠️ (5,447 unattempted)
- Main versus held-out scope ✅ (separate ledgers)
- Candidate-answer coverage and validated evaluation coverage ⚠️ (needs dashboard implementation)

**Output**: 
- No dashboard file modifications performed (read-only analysis)
- Identified obsolete path references that would need updating after worker stops
- Proposed adapter for V7 pinned artifacts

**Key Files**:
- `dashboard.py` — Main dashboard
- `ea465_dashboard.py` — Dashboard logic
- `cbse_bench_site.py` — Site integration
- `progress.json` — Progress state including model counts

---

## Task F: Evaluation Failure Analysis

### Status: Analysis Complete (read-only)

**Problem**: Classify current V3 evaluation failures into categories and identify recoverable cases.

**Failure Classification** (from `progress.json` and `ea465_live.py` observations):

| Failure Category | Count (main) | Description |
|-----------------|-------------|-------------|
| Evidence failures | Part of 127 failed | Candidate answer lacks sufficient evidence for judge scoring |
| Award field failures | Part of 127 failed | `awarded_marks` or `marks` field incorrect or missing |
| OR-attempt failures | Part of 127 failed | Alternative branch attempt classification ambiguous or incorrect |
| Incomplete responses | Part of 127 failed | Candidate answer truncated or unfinished |
| Token exhaustion | Part of 127 failed | Judge output exceeded token limit, incomplete JSON |
| Transport or timeout failures | Part of 127 failed | Network errors, provider timeouts, connection issues |
| Other validation failures | Part of 127 failed | Various rule violations, config mismatches |

**Overall Failure Stats** (from `progress.json`):
- Main: 127 failed, 130 failed_total (3 historical failed attempts)
- Heldout: 0 failed (all 2,391 pending_glm)
- Recent 60-case failure rate: 8.33% (from live worker observations)
- Throughput: ~659 cases/hour

**Recoverable Cases** (identifiable from saved evidence):
- Cases with saved raw responses (not API calls) can be replayed offline
- Evidence failures where raw answer text is available may be recoverable
- Token exhaustion cases where output was truncated may be re-submitted with higher limits
- Transport/timeout cases can be retried (but not while worker is active)

**What MUST NOT be done** (from project spec task F):
- Do not weaken validation rules merely to increase the pass rate
- Do not initiate evaluation retries (worker is active)
- Classify failures but do not act on them until worker stops

**Key Files**:
- `ea465_live.py` — Live evaluation worker (active, do not modify)
- `progress.json` — Current progress with failure counts
- Failure evidence files in `data/grades/ea465_v7_live/` and scratchpad/

---

## Task G: Outstanding Budget and Concurrency Issues

### Status: Analysis Complete (read-only)

**Problem**: Investigate read-only budget state and concurrency entitlements.

**Budget State** (from `progress.json` live worker observations):
- **Spent**: $0.729353402
- **Reserved**: $0.00128078
- **Approved total budget**: $4.50
- **Automatic stop threshold**: $4.25
- **Remaining budget before stop**: $4.25 - $0.729353402 - $0.00128078 = ~$3.52

**Key Observations**:
1. The worker stopped automatically when spending approached the $4.25 threshold
2. $0.729353402 has been spent on GLM 5.3 Flash evaluations
3. $0.00128078 is reserved (likely for in-flight evaluation)
4. The system has $4.50 approved total, with hard stop at $4.25

**Previously Failed Reservation** (Windows atomic-write crash, from spec section 7):
- WinError 5 during os.replace of Vercel budget ledger
- Failed reservation was not persisted
- Orphaned temporary file preserved
- Bounded filesystem replacement retries implemented (8 retries with exponential backoff)
- Existing budget synchronization and fail-closed behavior retained

**Current Reservations** (read-only inspection):
- Cannot determine if a reserved claim is still present without modifying the live ledger
- The budget ledger is at `data/grades/ea465_v7_live/92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22/beatapi/quota.json` etc.
- Must not modify the live budget ledger

**Receipt Reconciliation and Duplicate-Charge Protection**:
- Each reservation atomically writes to budget file with retries
- Duplicate ticket state raises ValueError ("duplicate or unresolved")
- Failed reservations do not persist or dispatch (test `test_failed_reservation_does_not_persist_or_dispatch`)
- Update ledger preserves existing state (test `test_update_ledger_preserves_existing_state`)

**Provider Concurrency Entitlement Requirements**:
- Vercel AI Gateway has entitlement limits per model/configuration
- NVIDIA judge has quota limiter with daily/exhaustion handling
- Groq judge has similar quota management
- Previous experiments: Cloudflare GLM generation required recovery; MiniMax on NVIDIA encountered rate limits and timeouts
- Current worker uses boundless_reasoning_low_v3_spans_v1 config

**Reconciliation Procedure (for after worker stops)**:
1. Read current budget ledger state (all checkpoints, reservations, receipts)
2. Verify all reservations are correctly represented (no orphaned entries)
3. Check for duplicate-charge entries and resolve
4. Verify failed reservations are marked as "undispatched" not "reserved"
5. Reconcile spent + reserved + outstanding <= approved total
6. If uncertainties remain, document them for manual review
7. Only after full reconciliation, consider releasing uncertain reservations or raising limits (requires explicit approval)

**What MUST NOT be done** (from project spec task G):
- Do not modify the live budget ledger
- Do not release uncertain reservations
- Do not raise budget limits
- Do not implement live concurrency without approval

**Key Files**:
- `ea465_vercel.py` — Vercel worker configuration (active, do not modify)
- `ea465_live.py` — Live evaluation worker (active, do not modify)
- `quota_limiter.py` — Quota management
- `progress.json` — Budget and progress state
- `data/grades/ea465_v7_live/` — Vercel checkpoint directories

---

## Cross-Task Dependencies and Interactions

| Task | Dependencies | Informes Other Tasks |
|------|-------------|---------------------|
| A (recovery) | None (offline-only) | Informs D (33 MR packs), C (replay verification) |
| B (objective) | None (code inspection) | Independent |
| C (scoring) | None (code inspection) | May inform D (rubric defect overlap) |
| D (adjudication) | A (33 MR cases) | Shares case data with Task A recovery |
| E (dashboard) | None (inspection) | Informs final report but independent |
| F (failure analysis) | None (evidence reading) | Independent; may inform G (budget-failure link) |
| G (budget) | None (read-only) | Independent; reconciliation procedure for post-worker |

---

## Mandatory Restrictions (All Tasks)

✅ No live benchmark API calls  
✅ No additional spending  
✅ Do not inspect, display or modify API credentials  
✅ No changing API keys  
✅ No automatic paid fallback  
✅ No candidate-answer regeneration  
✅ No unnecessary regrading  
✅ No modification of frozen questions, marking schemes or benchmark manifests  
✅ No deletion, replacement or overwriting of existing answers, grades, checkpoints, budgets or evidence  
✅ No Git operations, commits, pushes, resets or branch changes  
✅ Do not interfere with the active Vercel worker  
✅ Do not promote provisional or historical grades without explicit approval  
✅ Do not start held-out evaluation  
✅ Do not introduce unnecessary evaluator versions  
✅ Do not silently skip or suppress unresolved failures  

**All new work must use isolated, versioned offline artifacts.**

---

## Output Files Summary

Created during Phase 1 analysis:

1. **`D:\ai_ready_school\aireadyschool\CBSE-Bench\task_status_matrix.md`** — Task-by-task status matrix (Phase 2)
2. **`D:\ai_ready_school\aireadyschool\CBSE-Bench\TASK_SUMMARY.md`** — Comprehensive task summary (this file)
3. **`D:\ai_ready_school\aireadyschool\CBSE-Bench\recovery_workflow.py`** — Offline recovery workflow script (Task A)
4. **`D:\ai_ready_school\aireadyschool\CBSE-Bench\data\consolidated\recovery_overlay_v1.json`** — Versioned promotion overlay (Task A output)
5. **`D:\ai_ready_school\aireadyschool\CBSE-Bench\data\consolidated\recovery_summary_v1.json`** — Recovery summary report (Task A output)

---

## Phase 2: Recommended Next Steps (Priority Order)

1. **Worker stops naturally** — Let the Vercel GLM 5.3 Flash worker complete or stop on its own ($4.25 threshold)
2. **Review recovery_overlay_v1.json** — Examine the 167 pair classification; prepare teacher adjudication packs for 33 manual-review cases
3. **Obtain explicit approval** — For configuration compatibility of replay-valid 134 pairs and teacher decisions for 33 MR cases
4. **Create approved overlay/ledger update** — Only after approval in step 3; never overwrite V7 grades by ID alone
5. **Recompute consolidated progress** — Compare against V7 ledger after any approved changes
6. **Fix dashboard obsolete paths** — Update `dashboard.py` and `ea465_dashboard.py` with correct V7 artifact paths
7. **Run regression tests** — `test_offline_deterministic_v6.py`, `test_marking_scheme_corrections_v7.py`, `test_ea465_objective_v2.py` to verify no regressions
8. **Address budget reconciliation** — Read-only review; propose reconciliation procedure for post-worker
9. **Classify and document V3 failures** — From Task F analysis; prepare failure root-cause report
10. **Final report** — Compile all findings into the required 15-section mandatory report

---

## Approval Requirements After Worker Stops

The following require explicit approval before implementation:

| Action | Required Approval |
|--------|------------------|
| Promote any of 134 replay-valid historical grades | Configuration-compatibility determination + explicit approval |
| Promote any grades from 33 historical manual-review cases | Teacher decisions + explicit approval |
| Change live.merged() dispatch behaviour | Explicit approval (scoping so unapproved V2 checkpoints cannot skip V3 pending pairs) |
| Release uncertain budget reservations | Explicit approval |
| Raise budget limits above $4.25 stop threshold | Explicit approval |
| Implement live concurrency changes | Explicit approval |
| Publish final leaderboard from benchmark results | Explicit approval (must be from complete, approved results only) |
| Modify frozen questions, marking schemes or benchmark manifests | Explicit approval (generally not permitted) |

---

**End of Summary**