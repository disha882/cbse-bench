# CBSE-Bench Deduplicated Reconciliation (`project_reconciliation_v1`)

**Generated:** `2026-12-25T15:16:37.455872+00:00`  
**Total unique `(model, question_id)` pairs checked:** `20000`

## Summary (Mutually Exclusive, Zero Double-Counting)

- **Overall Valid Numerical Grades:** `15416 / 20000` (**`77.08%`**)
  - **Main (2022–2025):** `12731 / 16700` (**`76.23%`**)
  - **2026 Held-out:** `2685 / 3300` (**`81.36%`**)
- **Teacher 50-Answer Study (`human_grades.jsonl`):** `0 / 50` unique graded (`22` raw lines, `50` remaining)
- **Budget:** `$2.597166` spent, `$0.010867` held, `$1.641967` remaining before `$4.25` stop-at

## Bucket Breakdown

| Bucket | Main (16,700) | 2026 Held-out (3,300) | Total (20,000) |
|---|---:|---:|---:|
| `conflict_excluded` | 80 | 0 | 80 |
| `deferred_or_unattempted` | 134 | 59 | 193 |
| `excluded_defective_question` | 80 | 50 | 130 |
| `failed_unresolved` | 396 | 0 | 396 |
| `manual_review_unresolved` | 2997 | 497 | 3494 |
| `missing_candidate` | 279 | 8 | 287 |
| `uncertain_terminal` | 3 | 1 | 4 |
| `valid_deterministic_or_v7_auth` | 6267 | 115 | 6382 |
| `valid_glm` | 4787 | 2190 | 6977 |
| `valid_or_resolved` | 1677 | 380 | 2057 |
