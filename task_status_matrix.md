# CBSE-Bench Task Status Matrix (Phase 1)

**Date**: 2026-12-23  
**Model**: claude-opus-4-5  
**User**: Disha Gupta  
**Project**: CBSE-Bench — Complete Project Handoff and Remaining Implementation

---

## Executive Summary

This matrix maps the status of all 14 assigned tasks (A through G, with sub-tasks) across the CBSE-Bench project. All work is offline-only; the active Vercel worker (GLM 5.3 Flash, boundless_reasoning_low_v3_spans_v1 config) is running and must not be disturbed. No live API calls, no grade modifications, no checkpoint changes, no budget edits.

---

## Task Status Overview

| Task | Status | Progress | Key Files | Risks / Dependencies | Remaining |
|------|--------|----------|-----------|----------------------|-----------|
| **A: Offline recovery of 167 skipped pairs** | **not_started** | 0% | `recovery_plan_167_skipped.json`, `progress.json`, `cbse_consolidated.py` | - No live API calls<br>- Full evaluator config compatibility not established<br>- Only 134/167 have hash-compatible V2 grades<br>- 33 require teacher adjudication | Export 167 pair names, replay 134 against V7, adjudicate 33 manual-review cases, produce versioned overlay |
| **B: Objective extractor investigation** | **not_started** | 0% | `test_ea465_objective_v2.py`, `ea465_objective.py`, `ea465_objective_v2.py` | - 2 failing tests in frozen extractor<br>- Versioned extractor passes its own tests<br>- Ambiguous answers, OR alternatives, negation/contradictions | Investigate failure causes, verify versioned resolver, add regression fixtures |
| **C: Scoring and rubric integrity** | **not_started** | 0% | `tests/test_marking_scheme_corrections_v7.py`, `auto_marker.py`, `test_marking_v6.py` | - 1,542 potentially affected records from earlier audit<br>- Known defects: OR credits, NaN values, grouped-credit, English rubrics<br>- Must verify English Q8/Q9 and NaN case specifically | Add regression fixtures, confirm English Q8/Q9 & NaN defects, classify affected vs confirmed |
| **D: Manual-review and teacher adjudication** | **not_started** | 0% | `ea465_pilot_adjudication.py`, `ea465_recovered_queue.py`, `test_ea465_pilot_adjudication.py` | - 6 outstanding pilot controls + 33 historical V2 MR cases<br>- Must categorize by root cause<br>- Some mechanical, some require teacher judgment | Prepare adjudication packs for all cases, distinguish mechanical vs teacher-resolved |
| **E: Publication dashboard** | **not_started** | 0% | `dashboard.py`, `ea465_dashboard.py`, `progress.json` | - Obsolete benchmark paths in dashboard entry points<br>- Must separate main vs held-out, provisional vs authoritative<br>- Must display correct marks denominator | Identify obsolete paths, implement adapter for V7 pinned artifacts, ensure proper scopes |
| **F: Evaluation failure analysis** | **not_started** | 0% | `ea465_live.py`, `progress.json`, failure evidence files | - Classify V3 failures: evidence, award, OR-attempt, incomplete, token exhaustion, transport/timeout<br>- Cannot weaken validation rules | Classify failure types, identify recoverable cases via offline replay, report root causes |
| **G: Outstanding budget and concurrency issues** | **not_started** | 0% | `ea465_vercel.py`, `ea465_live.py`, `quota_limiter.py`, `progress.json` | - Uncertain Vercel budget claim<br>- Reserved claim status unknown<br>- Failed reservation representation<br>- Cannot modify live budget ledger | Report reconciliation procedure for post-worker, do not modify live ledger |

---

## Detailed Task Analysis

### Task A: Offline recovery of 167 skipped pairs

**Status**: not_started  
**Progress**: 0% of recovery workflow implemented

**What's been done**:
- `recovery_plan_167_skipped.json` documents the problem: 167 pairs (134 hash-compatible valid + 33 historical manual review) are suppressed from V3 dispatch because `live.merged()` iterates Vercel config directories including `boundless_reasoning_low_v2_grouped_v2`, and treats any completed V2 checkpoint for a V3 pending pair as already done.
- `progress.json` shows: 134 `historical_compatible_valid` and 33 `historical_manual_review` across models
- The root cause and proposed steps are documented in `recovery_plan_167_skipped.json`

**What remains**:
1. **Freeze a V3 end snapshot** after the worker stops; record checkpoint file counts and hashes
2. **Export the 167 skipped pair names** with their V2 checkpoint paths and V7 ledger entries
3. **For each of the 134 hash-compatible pairs**: replay against the pinned V7 candidate manifest, rubric, judge configuration, and scoring engine; promote only pairs that pass exact replay (using saved raw responses, no new API calls)
4. **For the 33 historical manual-review pairs**: route to teacher adjudication with original labels, raw responses, and approval hashes preserved
5. **For any pair where replay fails or hashes mismatch**: keep it pending for V3 or mark as conflict; do not silently promote
6. **If promotion is approved**, create an explicit approved overlay or ledger update; never overwrite V7 authoritative grades by ID alone
7. **Recompute consolidated progress** and compare against the V7 ledger after replay
8. **Only after approval**, consider scoping live.merged() so unapproved V2 checkpoints cannot skip V3 pending pairs

**Constraints** (from recovery_plan_167_skipped.json):
- No live API calls, regrading, checkpoint deletion, credential access, or Git operations
- No change to live dispatch behaviour without explicit approval
- Full evaluator configuration compatibility is not yet established; only answer and rubric hashes were checked
- All 134 historical grades remain non-authoritative until approved replay or configuration verification

**Key files involved**:
- `data/consolidated/progress.json` — current progress state
- `data/consolidated/recovery_plan_167_skipped.json` — proposed plan
- `cbse_consolidated.py` — consolidation logic
- `data/grades/ea465_v7_live/` — Vercel checkpoint directories
- `data/results/ea465_v7/main/ledger.jsonl` and `heldout/ledger.jsonl` — V7 ledgers

---

### Task B: Objective extractor investigation

**Status**: not_started  
**Progress**: 0% investigation completed

**What's been done**:
- `test_ea465_objective_v2.py` contains tests for the versioned extractor (`ea465_objective_v2.py`)
- The versioned extractor (`ea465_objective_v2.py`) has an `explicit_final_option()` function that attempts to extract a single explicit "final answer" option (A-D) from candidate answers
- The frozen `ea465_objective.py` has the original `decision()` function
- Known issue: the frozen extractor has 2 failing tests that the versioned extractor may resolve

**What remains**:
1. **Run the failing tests** in `test_ea465_objective_v2.py` to identify exact failure causes
2. **Compare** the frozen `ea465_objective.py` decision logic with the versioned `ea465_objective_v2.py` to find differences
3. **Investigate these known issue areas**:
   - Ambiguous final answers (e.g., "Answer: A, B", "Answer: A or B")
   - Answers mentioning multiple options
   - Negation and contradictions
   - Option text versus option labels
   - Questions with invalid or missing objective answer keys
4. **Determine whether the versioned extractor correctly resolves the 2 failing tests**
5. **Add isolated regression fixtures** covering reproducible failures (do not replace the frozen extractor or change official marks without approval)

**Known test content from `test_ea465_objective_v2.py`**:
- `test_real_explicit_final_after_option_explanations`: Tests that `frozen(answer, scheme)` returns None but `v2.decision(answer, scheme)[0] == 1` for "2023-maths-s2-q1" and "2023-science-s2-q1"
- `test_ambiguous_or_contradictory_answer_abstains`: Parametrized test with 11 ambiguous answer patterns that should return None from `explicit_final_option()`
- `test_wrong_explicit_final_scores_zero_not_missing`: Tests that explicit wrong answer scores 0, not missing
- `test_assertion_reason_is_not_inferred_from_explicit_label`: Tests AR question with "Both A and R are true" but not logically related

**Key files involved**:
- `ea465_objective.py` — frozen objective extractor
- `ea465_objective_v2.py` — versioned objective extractor
- `test_ea465_objective_v2.py` — versioned extractor tests
- `test_ea465_pilot_adjudication.py` — pilot adjudication tests

---

### Task C: Scoring and rubric integrity

**Status**: not_started  
**Progress**: 0% integrity verification completed

**What's been done**:
- Earlier independent audit identified 1,542 potentially affected historical records
- Known historical scoring problems documented in the project spec (items 8-17):
  1. OR alternatives being credited together
  2. Incorrect attempted-alternative inference
  3. Shared rubric components excluded from English scoring
  4. Incorrect grouped-credit handling
  5. NaN or invalid numeric values producing incorrect marks
  6. Contradictory raw and counted marks
  7. Incorrect maximum-mark enforcement
  8. Inadequate evidence validation
  9. Loss of attempted-alternative and rubric marks in human evaluation persistence

**What remains**:
1. **Investigate whether these defects remain reproducible** in the current implementation
2. **Specifically verify the previous English Q8 and Q9 scoring defects** and the invalid NaN case
3. **Classify confirmed defects separately from potentially affected records** (not all 1,542 are incorrect)
4. **Add isolated regression fixtures** covering reproducible failures
5. **Run existing tests** `tests/test_marking_scheme_corrections_v7.py` to understand current state

**Key files involved**:
- `tests/test_marking_scheme_corrections_v7.py` — marking scheme correction tests
- `tests/regression_marking.py` — regression test suite
- `auto_marker.py` — core scoring engine
- `rubric_scope.py` — rubric scope guidance
- `test_marking_v6.py` — V6 marking tests
- `tests_nvidia_judge.py` — NVIDIA judge tests

---

### Task D: Manual-review and teacher adjudication

**Status**: not_started  
**Progress**: 0% adjudication pack preparation completed

**What's been done**:
- Project spec (task D) outlines the need for organized review workflow
- 6 outstanding pilot controls need attention
- 33 historical V2 manual-review cases (from `recovery_plan_167_skipped.json`)
- Other unresolved provisional manual-review cases
- Existing authoritative ledger manual-review cases

**What remains**:
1. **Catalog all manual-review cases**:
   - 6 outstanding pilot controls
   - 33 historical V2 manual-review cases
   - Other unresolved provisional manual-review cases
   - Existing authoritative ledger manual-review cases
   - Ensure no double-counting of overlapping cases

2. **Categorize by root cause**:
   - Figure or diagram interpretation
   - Official marking-scheme ambiguity
   - Evidence anchoring
   - OR-attempt uncertainty
   - Grouped-credit ambiguity
   - Judge disagreement
   - Missing or malformed responses
   - Other validation failures

3. **Determine which cases can be resolved mechanically offline** vs which genuinely require teacher judgment

4. **Prepare concise adjudication packs** containing:
   - Original question
   - Candidate answer
   - Official rubric
   - Disputed marks
   - Provenance
   - Reason for review
   - Do not invent teacher decisions or modify submitted human grades

**Key files involved**:
- `ea465_pilot_adjudication.py` — pilot adjudication logic
- `ea465_recovered_queue.py` — recovered queue management
- `test_ea465_pilot_adjudication.py` — adjudication tests
- `data/grades/` — grade records

---

### Task E: Publication dashboard

**Status**: not_started  
**Progress**: 0% dashboard analysis completed

**What's been done**:
- Project spec (task E) identifies dashboard entry points referencing obsolete benchmark paths
- Latest audit found publication dashboard still referencing obsolete paths

**What remains**:
1. **Investigate which dataset and release each dashboard reads**
2. **Check whether provisional grades are displayed as final**
3. **Check whether historical grades without proven compatibility are included**
4. **Check whether main and held-out results are separated**
5. **Check whether duplicate records affect model averages**
6. **Check whether incomplete model coverage is visible**
7. **Check whether the correct official marks denominator is used**

**Required dashboard distinctions** (from project spec):
- Authoritative validated grades
- Historical grades awaiting compatibility approval
- Provisional evaluations
- Manual-review cases
- Failed evaluations
- Missing candidates
- Unattempted evaluations
- Main versus held-out scope
- Candidate-answer coverage and validated evaluation coverage

**Final dashboard must NOT** publish a final leaderboard from incomplete or unapproved results

**Key files involved**:
- `dashboard.py` — main dashboard
- `ea465_dashboard.py` — dashboard logic
- `cbse_bench_site.py` — site integration
- `progress.json` — progress state including model counts

---

### Task F: Evaluation failure analysis

**Status**: not_started  
**Progress**: 0% failure classification completed

**What's been done**:
- Project spec (task F) reads available saved failure evidence without modifying active files
- Must classify current V3 evaluation failures into categories

**What remains**:
1. **Classify current V3 evaluation failures** into:
   - Evidence failures
   - Award field failures
   - OR-attempt failures
   - Incomplete responses
   - Token exhaustion
   - Transport or timeout failures
   - Other validation failures

2. **Identify repeated root causes** across failure categories

3. **Determine how many cases may be recoverable** through offline replay (using saved raw responses)

4. **Do not weaken validation rules** merely to increase pass rate

5. **Do not initiate evaluation retries**

**Key files involved**:
- `ea465_live.py` — live evaluation worker
- `progress.json` — current progress with failure counts
- Saved failure evidence files in scratchpad/ and data/ directories

---

### Task G: Outstanding budget and concurrency issues

**Status**: not_started  
**Progress**: 0% budget investigation completed

**What's been done**:
- Project spec (task G) investigates read-only:
  - The uncertain Vercel budget claim
  - The existing reserved claim, if still present
  - Whether the previously failed reservation is correctly represented as undispatched
  - Receipt reconciliation and duplicate-charge protection
  - Provider concurrency entitlement requirements

**What remains**:
1. **Investigate read-only** the budget ledger state (do not modify)
2. **Check the reserved claim status** from the live worker's observations:
   - Spent: $0.729353402
   - Reserved: $0.00128078
   - Approved total budget: $4.50
   - Automatic stop threshold: $4.25
3. **Verify the failed reservation** is correctly represented as undispatched
4. **Receipt reconciliation** and duplicate-charge protection analysis
5. **Provider concurrency entitlement requirements** analysis
6. **Propose reconciliation procedure** for after the worker stops
7. **Do not** modify the live budget ledger, release uncertain reservations, raise budget limits, or implement live concurrency without approval

**Key files involved**:
- `ea465_vercel.py` — Vercel worker configuration
- `ea465_live.py` — live evaluation worker
- `quota_limiter.py` — quota management
- `progress.json` — budget and progress state

---

## Cross-Task Dependencies

| Dependent Task | Enabling Task(s) | Notes |
|---------------|------------------|-------|
| A (recovery) | None (offline-only) | Can proceed independently; results inform later tasks |
| B (objective) | None (code inspection) | Independent of other tasks |
| C (scoring) | None (code inspection) | Independent; regression fixtures may inform D |
| D (adjudication) | A (partial: 33 MR cases) | Shares some case data with Task A recovery |
| E (dashboard) | None (inspection) | Informs final report but independent |
| F (failure analysis) | None (evidence reading) | Independent analysis |
| G (budget) | None (read-only) | Reconciliation procedure for post-worker |

---

## Phase Completion Criteria

**Phase 1 (Current)**: Read documentation and inspect current repository state — ✅ Complete

**Phase 2**: Produce task-by-task status matrix — ✅ In progress (this file)

**Phase 3**: Implement only safe, isolated offline tools, regression fixtures, recovery analysis and adjudication packs — ⏳ Pending

**Phase 4**: Run offline tests using synthetic or isolated inputs — ⏳ Pending

**Phase 5**: Report all findings, proposed changes requiring approval and remaining work — ⏳ Pending

---

## Mandatory Restrictions (Reiterated)

- ✅ No live benchmark API calls
- ✅ No additional spending
- ✅ Do not inspect, display or modify API credentials
- ✅ No changing API keys
- ✅ No automatic paid fallback
- ✅ No candidate-answer regeneration
- ✅ No unnecessary regrading
- ✅ No modification of frozen questions, marking schemes or benchmark manifests
- ✅ No deletion, replacement or overwriting of existing answers, grades, checkpoints, budgets or evidence
- ✅ No Git operations, commits, pushes, resets or branch changes
- ✅ Do not interfere with the active Vercel worker
- ✅ Do not promote provisional or historical grades without explicit approval
- ✅ Do not start held-out evaluation
- ✅ Do not introduce unnecessary evaluator versions
- ✅ Do not silently skip or suppress unresolved failures

**All new work must use isolated, versioned offline artifacts.**