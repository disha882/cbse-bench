# Analysis Plan — CBSE-Bench First 500 (dated 2026-12-10)

## Scope
This document freezes the methodology for analysing the first 500-question benchmark run
(`data/runs/gemini-3.5-flash-lite/full500_fresh`) and for all subsequent evaluation runs
against the same frozen benchmark. No frozen input may be modified after this date.

## Frozen inputs
- Benchmark: `data/benchmark/v1/benchmark.jsonl`
  - SHA-256: `368de583ff3fc72e078f75271e2628bbdcc5b16dc9e361cdac5e4c4ac306a05b`
- Marking schemes: `data/benchmark/v1/marking_schemes.jsonl`
  - SHA-256: `aae8f51e364e51f21a31a8867b0b46b598d8198091e02cdacc0fd991fa62a424`
- Selection manifest: `data/benchmark/v1/selection_manifest.json` (seed 42, 500 selected)
- Auto-marker source: `auto_marker.py`, PROMPT_VERSION = `auto_marker_v3`
  - Source SHA-256: `07d9f117eabbeee93a2eb5177d570a6842ae46c451f8c125e62071fafe5d238c`
  - V3 individual prompt template SHA-256: `80352808e63a0fccf1424b9dab8434c95675104590e91c8c0039297a57cdc628`
  - V3 batch prompt template SHA-256: `05d8b3a8ae7e42c57f054686b374cc49b5066398bc620608225b541d002f50b0`
  - Prompt text must not be edited.
- Judge model: `gemini-3.1-flash-lite` (free-tier verified)
- Generation settings: temperature 0.0; max_output_tokens 2048 for judge; answer generation max_output_tokens 1024.
- Batch size: 5 (provisional).
- Random seed: 42 (for sample selection).

## Sample selection criteria (first 500)
- 500 unique question IDs from v1 benchmark (250 historical + 250 newest), stratified by subject (english 91, maths 139, science 139, sst 131), split, year, and question type.
- No unavailable visual assets; map_or_diagram excluded where assets missing.
- Answer run: model `gemini-3.5-flash-lite`, zero-budget (free tier), max_retries 3.

## Missing-answer and invalid-score handling
- Missing answers: recorded as `missing_answer` / `missing_scheme`; excluded from performance numerator but counted in coverage.
- Failed requests (non-success status): `failed_request`, excluded from performance.
- Blank answers: scored 0, counted as valid (counts_toward_performance true) for blank_answer.
- Mock answers: excluded from real performance.
- Invalid judge responses: `invalid_judge_response`, excluded; batch fallback to individual judging.
- Manual review: `manual_review` (ambiguous/visual), excluded from automated performance totals.
- Only records with `counts_toward_performance == true` enter marks-weighted and normalized scores.

## Scoring metrics
- Per-question normalized score = awarded_marks / max_marks.
- Marks-weighted score = sum(awarded_marks) / sum(max_marks) over valid records (percentage).
- Per-question mean awarded marks reported separately.
- Coverage = valid records / total benchmark questions.

## Minimum subgroup size
- Comparative analysis (by subject, type, split, year, mark band) requires subgroup n >= 15.
- Subgroups below 15 are reported descriptively only, not used for comparative inference.

## Teacher validation requirements
- Teacher review of all AI-judged scores with review_status != ok or flagged REVIEW.
- Teacher spot-check of at least 10% of ok scores per subject.
- Disputed scores adjudicated by a second teacher; final mark recorded with rationale.

## Independent judge validation requirements
- Cross-check a subset with an independent judge model; report agreement.
- Judge prompt (V3) frozen; no edits to marking policy or equivalence rules.

## Bootstrap comparison methodology
- For model/subgroup comparisons, use paired bootstrap (10,000 resamples) on per-question normalized scores.
- Report mean difference, 95% percentile CI, and two-sided p-value.
- Comparisons only where both arms have n >= 15 per subgroup.

## Final target
- Scale to 2,000 eligible questions and 10 models, preserving this methodology and frozen hashes.
- All new runs must record benchmark/marking hashes and prompt version.

## Consistency experiment (50-answer)
- Separate document/manifest: `data/runs/consistency50/consistency_manifest.json`.
- 50 unique, successful, AI-gradable answers selected via seeded rule (seed 42) from the first-500 pool.
- Three runs: Individual A (batch size 1), Individual B (batch size 1), Batch (batch size 5).
- Provisional batching gate: >= 47/50 exact agreement, interpreted with individual-run variability and disagreement magnitude.
- If unacceptable, recommend batch size 3 or individual grading.
PY
## Corrected dataset separation (2026-12-10)

- Main benchmark: `data/benchmark/v2` (500 questions; years 2022-2025 only).
- Held-out benchmark: `data/benchmark/heldout` (346 eligible 2026 questions).
- Frozen v1 remains unchanged for auditing: 176 (2024) + 74 (2025) + 250 (2026).
- 2026 questions are excluded from main benchmark selection, judge calibration, controlled evaluation, consistency experiments, prompt development, and preliminary leaderboard work.
- Safeguard: use `python build_benchmark.py --main-only` for main benchmark generation.
- Reusable Gemini answers for main benchmark: 121; new answers needed: 379.
- New 50-answer judge consistency sample: `data/runs/consistency50_main` (older-year answers only).
