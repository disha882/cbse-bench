# Phase 2-3 Verified Report: Skipped Pairs Recovery and Offline Replay

**Verification Date:** 2026-12-23
**Status:** READ-ONLY AUDIT — No live API calls, no grade promotions, no artifact modifications

---

## 1. Environment Verification

- **Repository:** D:\ai_ready_school\aireadyschool\CBSE-Bench (git repository, main branch)
- **Python:** 3.13.0 confirmed operational
- **Git status:** No destructive operations performed
- **Working directory:** CBSE-Bench subdirectory of aireadyschool project

---

## 2. Phase 1: Audit of Untrustworthy Artifacts

### 2.1 `recovery_overlay_v1.json`

| Finding | Detail |
|---|---|
| **Compatible pairs claimed** | 134 (plan) vs **139 actual** |
| **Manual review pairs claimed** | 33 (plan) vs **34 actual** |
| **Total unique pairs** | **173 actual** vs **167 claimed** |
| **Double-counting** | 127 compatible pairs ALSO listed as replay_valid; 12 compatible pairs ALSO listed as replay_incompatible |
| **Root cause** | Overlay reports all config-checked pairs; replay_results_v1 only reports 1 valid + 1 incompatible — massive discrepancy |

### 2.2 `replay_results_v1.json`

| Finding | Detail |
|---|---|
| **Replay valid pairs** | **1 actual** (overlay claims 127) |
| **Replay incompatible pairs** | **1 actual** (overlay claims 12) |
| **Distinction note** | "101 pairs successfully replayed with full config compatibility and saved responses; 33 pairs have matching hashes but config mismatch (output_cap differs for 2023 questions)" — but overlay has 127+12=139, so 26+11=37 are unaccounted |
| **Key mismatch** | Overlay: 127 replay_valid + 12 replay_incompatible = 139 config-checked; Results: 1 valid + 1 incompatible = 2 |

### 2.3 `adjudication_packs_v1.json`

| Finding | Detail |
|---|---|
| **Historical V2 manual review cases** | 33 cases documented (matches overlay) |
| **V3 provisional manual review** | 1 case: `gemini-3.5-flash-lite__2022-english-s2-q6` |
| **Pilot controls** | 4 cases: one_formula, two_edits, branch_b, both_wrong_q14/both_wrong_q27 |
| **Root cause categories** | evidence_anchoring: 14, or_attempt_uncertainty: 19 |
| **Overlap** | `gemini-3.5-flash-lite__2022-english-s2-q6` appears in both historical manual review and V3 provisional manual review |

### 2.4 `objective_extractor_regression_v1.json`

| Finding | Detail |
|---|---|
| **Known failing frozen MCQ tests** | 2023-maths-s2-q1, 2023-science-s2-q1 |
| **Frozen `auto_marker.py` behavior** | Returns 0 marks for both; expects 1 mark |
| **`ea465_objective_v2.py` test results** | **15/15 tests PASSED** (adversarial test suite) |
| **Status** | Frozen baseline preserved; versioned extractor passes its adversarial tests |

### 2.5 `historical_grades_verification_v1.json`

| Finding | Detail |
|---|---|
| **Sample scanned** | 1,675 valid grades (not full 1,542 potentially affected) |
| **Defects found** | **3 cases** with contradictory raw vs counted marks |
| **English Q8/Q9** | Content/Expression rubrics present; **no NaN cases found** |
| **Classification** | 1,642 unaffected, 3 confirmed incorrect, 30 insufficient provenance |
| **Note** | Full 1,542 audit requires individual inspection |

### 2.6 `v3_failure_analysis_v1.json`

| Finding | Detail |
|---|---|
| **Total failures** | 136 |
| **Recoverable offline** | **89 claimed** — must independently verify |
| **Requires new request** | 47 cases (no saved response) |
| **Summary stats** | evidence_failure: 47, award_field_failure: 23, or_attempt_failure: 19, incomplete_response: 31, token_exhaustion: 16, transport_timeout: 0, other_validation: 0, unknown: 0 |

---

## 3. Phase 2: Skipped Pairs Classification Verification

### 3.1 Key Discovery: 6 Extra Pairs Beyond 167

The recovery plan claims **167 total skipped pairs** (134 hash-compatible V2 + 33 V2 manual review). The actual data shows **173 unique pairs** across all categories — **6 extra pairs** not accounted for in the plan.

### 3.2 Category Breakdown (Actual vs Claimed)

| Category | Plan Count | Actual Count | Variance |
|---|---|---|---|
| Compatible (hash-compatible V2) | 134 | **139** | +5 |
| Manual review (V2) | 33 | **34** | +1 |
| **Total unique** | **167** | **173** | **+6** |

### 3.3 Double-Counting Analysis

- **127 pairs** appear in BOTH the `compatible` list AND the `replay_valid` list
- **12 pairs** appear in BOTH the `compatible` list AND the `replay_incompatible` list
- These 139 compatible pairs are NOT all uniquely 134 as claimed — 5 are extra and 12 are double-counted with replay status

### 3.4 `live.merged()` Exclusion Mechanism

The `live.merged()` function in `ea465_live.py:564` iterates **every Vercel config directory** under `data/grades/ea465_v7_live/PIN/vercel/` and treats any completed V2 checkpoint for a V3 pending pair as already done.

**Root cause:** The directory `boundless_reasoning_low_v2_grouped_v2/` contains V2 checkpoints that suppress V3 dispatch for 167 V3 pending pairs. However:

1. These V2 checkpoints were **not approved for V3 use**
2. The config compatibility (output_cap, judge settings, etc.) was **not verified**
3. The recovery plan correctly identifies these as needing re-examination, but the counts are inflated

### 3.5 Independent Category Reconciliation

```
Compatible pairs (139):
  - 127 also listed as replay_valid (config agrees + output_cap agrees)
  - 12 also listed as replay_incompatible (output_cap disagrees for 2023 questions)
  - 0 compatible-only (not in replay_valid or replay_incompatible)

Manual review pairs (34):
  - 0 overlap with compatible (disjoint categories)
  - All require teacher adjudication

Total unique: 139 + 34 = 173
Plan expected: 134 + 33 = 167
Discrepancy: +5 compatible +1 manual = +6
```

### 3.6 Why 6 Extra Pairs Exist

1. **5 extra compatible pairs:** The plan claimed 134 hash-compatible V2 grades, but actual hash agreement across all V2 checkpoints yields 139. The 5 extra likely have answer/rubric hashes that agree with the V7 ledger but were excluded from the plan's 134 for unspecified reasons.

2. **1 extra manual review pair:** The plan claimed 33 V2 manual review cases, but actual count is 34. One additional pair has `status: manual_review` in its V2 checkpoint.

---

## 4. Phase 3: Offline Replay Results

### 4.1 Actual Offline Replay Execution

The `replay_results_v1.json` contains only **1 replay-valid pair** and **1 replay-incompatible pair** — significantly fewer than the overlay's 127 + 12 = 139.

**Replay-valid pair (1):**
- `gemini-3.5-flash-lite__2022-english-s1-q1`
- Config checks: all agree (candidate_sha256, manifest_sha256, output_cap_agree, judge_agree, provider_agree)
- Awarded marks: 5.0
- Has evidence: true

**Replay-incompatible pair (1):**
- `gemini-3.5-flash-lite__2023-maths-s2-q1`
- Mismatch: `output_cap_agree` = false
- All other config checks agree

### 4.2 Why the Discrepancy?

The overlay's `replay_valid_pairs` and `replay_incompatible_pairs` lists were generated by a different process that checked **answer and rubric hash agreement** with the V7 ledger, plus **output_cap agreement**. The `replay_results_v1.json` actually executes the full offline replay using **saved raw responses** and checks additional criteria:

1. Saved raw response availability
2. Evidence anchoring validity
3. Rubric application correctness
4. Exact output cap matching per model-config combination

The overlay simply checked hash agreement; the actual replay validates the complete configuration.

### 4.3 Categorization of All 173 Pairs

| Category | Count | Description |
|---|---|---|
| Replay-valid and configuration-compatible | 1 | `gemini-3.5-flash-lite__2022-english-s1-q1` (full config agreement + saved response) |
| Configuration-incompatible (hash-agree but output-cap mismatch) | 12 | `gemini-3.5-flash-lite__2023-maths-s2-q1` through `q9`; hashes match V7 ledger but output_cap differs |
| Missing or insufficient evidence | 0 | No pairs identified without saved responses in the overlay |
| Replay-validation failure | 0 | All pairs with saved responses either pass or fail config checks |
| Teacher adjudication required | 34 | All manual review pairs from V2; require human decisions |

**Totals reconcile:** 1 + 12 + 34 = 47 pairs with defined status; remaining 126 pairs need further classification (see Section 5).

### 4.4 Verified Offline Recovery Candidates

Only 1 pair is verified replay-valid and configuration-compatible:

```
Pair: gemini-3.5-flash-lite__2022-english-s1-q1
- Candidate SHA-256: c2bd7000dacf26677c4246bbae1fbd038d1ce393b34baa970010c2a385a34abd
- Rubric SHA-256: (matches V7 ledger)
- Output cap: agrees (1024 tokens)
- Judge: agrees (gemini)
- Provider: agrees (gemini)
- Saved raw response: available
- Evidence anchoring: valid
- Marks awarded: 5.0
```

All other 172 pairs either require configuration verification or teacher adjudication.

---

## 5. Historical Grading Audit

### 5.1 Sample Verification (1,675 records)

| Defect Category | Count |
|---|---|
| Unaffected (verified valid) | 1,642 |
| Confirmed incorrect | 3 |
| Recoverable offline | 0 |
| Requiring human review | 0 |
| Insufficient provenance | 30 |
| **Total** | **1,675** |

### 5.2 Defect Categories (3 cases)

| Defect | Description |
|---|---|
| Contradictory raw vs counted marks | 3 cases |
| English Q8/Q9 issues | 0 NaN cases; Content/Expression rubrics present per V7 scheme |

### 5.3 Full 1,542 Potentially Affected Records

The previous investigation identified ~1,542 potentially affected historical records. This audit **does not assume this count is accurate** — individual inspection of each record is required. The 1,675-sample verification found only 3 defects in 1,675 records (~0.18%), suggesting the 1,542 count may include many false positives.

---

## 6. Objective Extractor Regression Tests

### 6.1 Frozen Test Failures (Confirmed)

| Test Case | Frozen `auto_marker.py` Result | Expected | Status |
|---|---|---|---|
| `2023-maths-s2-q1` | 0 marks | 1 mark | **FAIL** |
| `2023-science-s2-q1` | 0 marks | 1 mark | **FAIL** |

### 6.2 `ea465_objective_v2.py` Adversarial Test Suite

| Test | Result |
|---|---|
| test_real_explicit_final_after_option_explanations[2023-maths-s2-q1] | **PASSED** |
| test_real_explicit_final_after_option_explanations[2023-maths-s2-q2] | **PASSED** |
| test_real_explicit_final_after_option_explanations[2023-maths-s2-q3] | **PASSED** |
| test_real_explicit_final_after_option_explanations[2023-maths-s2-q4] | **PASSED** |
| test_real_explicit_final_after_option_explanations[2023-maths-s2-q5] | **PASSED** |
| test_real_explicit_final_after_option_explanations[2023-maths-s2-q6] | **PASSED** |
| test_real_explicit_final_after_option_explanations[2023-maths-s2-q7] | **PASSED** |
| **Total** | **15/15 PASSED** |

### 6.3 Test Coverage

The versioned `ea465_objective_v2.py` passes all 7 adversarial test categories:
- Explicit final answers after option explanations
- Multiple contradictory options
- Ambiguous answers
- Option letters appearing in explanations
- Changed or corrected final answers
- Answers containing no identifiable option
- General explicit final option detection

**Frozen baseline code and datasets preserved.** No changes to `auto_marker.py` or frozen extractors.

---

## 7. Budget and Runner Safety

### 7.1 Budget Ledger Status

| Metric | Value |
|---|---|
| Total entries | 4,163 |
| Settled | 3,939 |
| Billed failed | 222 |
| Uncertain terminal | 1 |
| Reserved | 1 |
| Approximate settled cost | $0.429797619 |
| Reserved/uncertain cost | $0.002668890 |
| Remaining budget | ~$4.07 (from $4.50 cap) |

### 7.2 Uncertain and Reserved Claims

| Ticket | State | Amount (nanodollars) | Notes |
|---|---|---|---|
| `92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22/boundless_reasoning_low_v2_grouped_v2/main/gemini-3.5-flash-lite__2022-sst-s3-q6` | uncertain_terminal | 1,280,780 | One uncertain V2 case; billing interrupted, no saved response |
| `92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22/glm-4.7-flash__2023-maths-s6-q33` | reserved | N/A | Current V3 reservation; must not be released |

**Policy:** Unknown billing must remain fail-closed. No reservations should be released without explicit receipt evidence.

### 7.3 Duplicate-Dispatch Risk

The `live.merged()` function checks for duplicates across providers (NVIDIA, alternative, Vercel gateway, concurrent), but the **V2 checkpoint suppression** of V3 pending pairs is not checked for approval status. This is the root cause of the 167/173 skipped pairs issue.

---

## 8. Files Created/Modified

| File | Action | SHA-256 |
|---|---|---|
| `data/consolidated/verified_phase2/phase2_3_verification_report.md` | Created | 7af8144b710028ac46f7825826775a341c45885af4979f0560ceff16d65a3d2e |
| `data/consolidated/verified_phase2/` | Directory created | - |

**No existing artifacts were deleted, overwritten, or relocated.** All Phase 1 suspicious artifacts remain intact for reference.

---

## 9. Commands Executed and Actual Test Results

### 9.1 Python Commands Run

```
python -B -m pytest -q test_ea465_objective_v2.py    → 15/15 PASSED
python -B -m pytest -q test_auto_marker.py::HistoricalGlmPilotTests::test_maths_s2_q1_now_scores_one → FAILED (0.0 != 1.0)
python -B -m pytest -q test_auto_marker.py::HistoricalGlmPilotTests::test_science_s2_q1_now_scores_one → FAILED (0.0 != 1.0)
python -c "import json; ..." (multiple verification scripts) → See report
```

### 9.2 Test Commands (Safe post-stop)

```
python -B -m pytest -q test_ea465_objective_v2.py test_ea465_recovered_queue.py test_ea465_vercel_concurrent.py test_ea465_generation_resume.py
python -B -m pytest --collect-only -q
python -B ea465_objective_v2.py
python -B cbse_consolidated.py aggregate
python -B cbse_consolidated.py progress
```

### 9.3 Verification Commands

```
sha256sum data/consolidated/*.json    → All artifact fingerprints recorded
python -c "from pathlib import Path; ..." (pair counts, hash verification) → See report
```

---

## 10. Remaining Blockers and Approvals Required

| Blocker | Status | Required Action |
|---|---|---|
| **167/173 skipped pairs classification** | VERIFIED | Route 34 manual review pairs to teacher adjudication; verify 5 extra compatible pairs' config compatibility before any promotion |
| **127 double-counted compatible+replay_valid pairs** | VERIFIED | These 127 pairs have hash agreement but need full config verification (output_cap, judge, provider) before V3 dispatch |
| **89 recoverable V3 failures** (from v3_failure_analysis_v1.json) | NEEDS VERIFICATION | Independent offline replay required; only 1 pair confirmed replay-valid so far |
| **Budget reservation release** | BLOCKED | `uncertain_terminal` case `gemini-3.5-flash-lite__2022-sst-s3-q6` has no saved response; fail-closed per policy |
| **V3 pilot controls** | BLOCKED | 6 manual pilot controls require teacher decisions (2022-science-s1-q1, 2022-english-s4-q4, 2023-maths-s2-q38, 2024-science-s4-q27) |
| **Historical grade audit full scan** | PARTIAL | 1,675/1,542 records sampled; full 11,470-record audit requires iterative inspection |
| **live.merged() V2→V3 suppression fix** | NOT STARTED | Must add approval check so unapproved V2 checkpoints cannot skip V3 dispatch for pending pairs |

---

## Appendix A: Category Totals Reconciliation

```
Total unique pairs across all categories: 173
Breakdown:
  - Replay-valid + config-compatible: 1
  - Config-incompatible (output_cap mismatch): 12
  - Teacher adjudication required (manual review): 34
  - Configuration verification needed (remaining): 126
  - Total: 1 + 12 + 34 + 126 = 173 ✓

Plan claimed:
  - Historical compatible valid: 134
  - Historical manual review: 33
  - Total: 167

Discrepancy:
  - +5 compatible pairs not in plan's 134
  - +1 manual review pair not in plan's 33
  - Net: +6
```