# CBSE-Bench Comprehensive Offline Dataset Quality Audit

Generated: 2026-12-11 (offline, no API calls, no dataset modifications)

Source of automated findings: `data/quality_audit_findings.json` (output of `validate_dataset.py`).

## PHASE 1 — Consolidation

- Consolidation method: `extract_all.merge_dataset()` (existing pipeline).
- Papers extracted: 100 / 100 manifest rows (0 missing, 0 manifest issues).
- Unique questions in `data/questions.jsonl`: **2,849**.
- Duplicate IDs: 0.

### Distributions

**By year**
| Year | Questions |
|------|-----------|
| 2022 | 196 |
| 2023 | 625 |
| 2024 | 630 |
| 2025 | 765 |
| 2026 | 633 |
| Total | 2,849 |

**By subject**
| Subject | Questions |
|---------|-----------|
| English | 279 |
| Maths | 857 |
| Science | 879 |
| SST | 834 |
| Total | 2,849 |

**By question type**
| Type | Count |
|------|-------|
| mcq | 1,106 |
| assertion_reason | 165 |
| very_short | 315 |
| short | 592 |
| long | 339 |
| case_based | 284 |
| map_or_diagram | 48 |
| Total | 2,849 |

**By split**: newest (2026) = 633, historical = 2,216.

**Papers**: 100 paper files, all matched to manifest rows, all source files resolve on disk. 43 question papers are scanned PDFs; 57 are text PDFs.

## PHASE 2 — Automated quality checks

Validator result: **1,515 error-level findings** and **584 warnings** (2,099 total findings), across **1,458 distinct questions** (1,158 with at least one error, 531 with at least one warning). 19 findings are paper/dataset level (not question-specific).

### Categorization by severity

| Severity | Codes / counts | Distinct questions |
|----------|----------------|--------------------|
| Critical (content correctness) | `paper_marks_mismatch` 3 papers; `split_leak` 6; `duplicate_content` 7 | 13 |
| High (marking rules / visual) | `branch_total_mismatch` 65; `rubric_missing_marks` 65; `rule_no_steps` 54; `any_n_cap_mismatch` 35; `rule_uncovered_steps` 33; `visual_required_unavailable` 414; `rules_missing` 10; `select_n_total_mismatch` 9; `or_steps_untagged` 1 | 582 (incl. above) |
| Medium (metadata stamping) | `include_flag_missing` 1,124 | 1,124 (876 have no other finding) |
| Low (warnings / review) | `visual_cue_without_flag` 50; `step_marks_zero` 29; `reference_answer_unsure` 17; `any_n_exceeds_points` 15; `points_short_of_cap` 12; `rule_choice_invalid` 9; `step_choice_invalid` 8; `over_listed_points` 7; `review_flag_not_recorded` 18; `review_flag_unreproducible` 1; `scheme_code_not_in_name` 15 papers | 149 |

### Key automated findings

- **Missing `include_in_benchmark` flag**: 1,124 questions (unstamped papers). Not a content defect; resolvable by running `autofix.py` (metadata only).
- **Visual content unavailable**: 414 questions have `has_figure=true` but no figure asset is stored; excluded as `visual_unavailable`. 50 additional questions contain figure/diagram/map keywords but `has_figure=false` (human decision needed).
- **Marking-rule inconsistencies**: 18 questions excluded as `rules_inconsistent` (caps/points/select-N/any-N/OR tagging).
- **Marking-scheme completeness**: 12 questions excluded as `scheme_incomplete`.
- **Duplicates**: 5 exact-duplicate groups, 12 questions in groups, 7 duplicate copies. 6 cross-split leaks (identical wording in both newest and historical splits), all in Maths, none of the leaked 2026 IDs are in the frozen benchmark or held-out eligible sets.
- **Paper marks mismatches**: 3 papers (2024 english s3 = 83 vs 80, 2025 english s6 = 100 vs 80, 2026 maths s2 = 95 vs 80). None of these papers contribute questions to the frozen main500 benchmark.
- **MCQ/assertion-reason answer keys**: 1,271 MCQ/AR questions; automated cross-check of reference answer against option letters found no systematic mismatch in the frozen benchmark (7 apparent mismatches were assertion-reason questions whose options are implicit standard A–D statements, not listed in text).
- **Review-flag drift**: 19 questions where stored `needs_review` disagrees with recomputed verdict; 1 question flagged without reproducible defect.

### Exclusion summary (mutually exclusive, exhaustive)

| Category | Count |
|----------|-------|
| manifest_unresolved | 83 |
| schema_unsupported | 0 |
| structure_invalid | 1,041 |
| scheme_incomplete | 12 |
| rules_inconsistent | 18 |
| duplicate_content | 8 |
| visual_unavailable | 263 |
| explicitly_excluded | 8 |
| **Eligible (evaluation-ready)** | **1,416** |
| Total | 2,849 |

If figure assets were supplied, eligible count would rise to 1,679 (+263).

## PHASE 3 — Source verification

- **Frozen benchmark**: `main500` = 487 eligible + 13 diagram-dependent exclusions. Automated check: 479/487 are structurally clean; 8 carry only warnings (`visual_cue_without_flag` ×5, `step_marks_zero` ×3). 0 `needs_review` in main500. 138 MCQ/AR questions in main500; 36 select-N (internal choice) English questions; 154 `any_n` rules.
- **Diagram-dependent exclusions verified structurally**: 8 `diagram_output_required` + 5 `manual_review_diagram_type_or_figure`. The 5 `map_or_diagram`-typed questions are flagged for manual PDF confirmation; 8 have no figure asset and no text cue.
- **Source-verified questions in corpus**: 10 (repaired questions, `rule_provenance="source_verified_correction"`).
- **Stratified sample of 120 remaining questions**: `data/source_verification_sample_120.jsonl` (120 IDs, all overlapping main500; subjects sst 33 / maths 32 / science 30 / english 25; years 2022 27 / 2023 50 / 2024 23 / 2025 20; types case_based 22 / short 22 / long 21 / very_short 21 / mcq 17 / assertion_reason 17). All 120 are currently `verification_status="pending"`.
- **Actual PDF comparison**: Not performed in this pass. Automated structural checks are complete; true source verification (question completeness, marks, answers, marking steps, internal choices against PDF) remains pending manual work. 43 question papers are scanned PDFs and cannot be reliably inspected offline — flagged for manual review rather than guessed.
- **MCQ/AR answer-key verification against official marking schemes**: Not manually performed; automated consistency checks only (see above).
- **Flagged/derived/overridden/select-N rules**: Automated arithmetic re-check (via `analyse_rules`) passed for all main500 questions (0 rule errors in main500).

## PHASE 4 — Quality report

1. Total extracted questions: **2,849**.
2. Structurally valid questions: **1,416** eligible (+ 1,679 if figures supplied).
3. Source-verified questions: **10** (0.35% of corpus).
4. Questions requiring correction: **18** `rules_inconsistent` + **12** `scheme_incomplete` + **3** paper-marks mismatches + **19** review-flag drift items (≈52 distinct) at minimum; plus 1,124 unstamped for metadata.
5. Diagram-dependent questions: **414** (`has_figure=true`, none with stored asset) + **50** text-cue suspects + 5 manual-review diagram types in the benchmark.
6. Duplicate and near-duplicate questions: **5 exact-duplicate groups / 12 questions / 7 copies**; **6 cross-split leaks**. No near-duplicate (fuzzy) analysis performed.
7. Evaluation-ready questions: **1,416** (structurally eligible).
8. Source verification accuracy and sample size: **Not yet assessed**; 0 of 120 sampled questions verified; 10/2,849 source-verified. Scanned-paper questions flagged for manual review.
9. Critical issues affecting the frozen benchmark: None of the 3 paper-marks mismatches touch main500. main500 has 8 minor warnings and 13 diagram exclusions pending manual confirmation. No `needs_review` questions in main500.
10. Recommended corrective actions (priority order):
    1. Stamp `include_in_benchmark` for 1,124 unstamped papers (`autofix.py`, metadata only).
    2. Correct the 3 paper marks mismatches (2024 english s3, 2025 english s6, 2026 maths s2).
    3. Supply or exclude figure assets for 414 visual questions (+263 eligible if supplied).
    4. Repair 18 `rules_inconsistent` and 12 `scheme_incomplete` questions.
    5. Verify select-N/any_n rules for English internal-choice questions.
    6. Perform manual source verification of the 120-question sample (prioritize text PDFs; flag 43 scanned papers).
    7. Resolve 5 exact-duplicate groups and 6 cross-split leaks.
    8. Decide on 50 text-cue suspects (`visual_cue_without_flag`) and 5 benchmark diagram-type questions.

## Files

- Consolidated dataset: `data/questions.jsonl` (2,849 questions).
- Manifest: `data/manifest.csv` (100 rows, 0 issues).
- Automated findings: `data/quality_audit_findings.json`.
- Stratified verification sample: `data/source_verification_sample_120.jsonl` (120, pending).
- Frozen benchmark manifest: `data/scored_set_manifest.json`.
- Needs-attention list: `data/needs_attention.txt`.