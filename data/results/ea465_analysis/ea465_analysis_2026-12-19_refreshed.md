# EA-465 Analysis Deliverables

**Status: PRELIMINARY** · as of 2026-12-19 · dataset `v6_verified_1` · judge `z-ai/glm-5.3-flash`.

These are preliminary analyses of validated grades. Missing grades are coverage gaps, not zero marks.

## 1–2. Subject and question-type leaderboards

The comparable cohort is the 5 models with complete processing coverage: gemini-3.5-flash-lite, gpt-oss-120b, gpt-oss-20b, mistral-small-3.1, llama-4-scout. All use the same 180 valid question IDs. Scores are marks-weighted percentages on that shared subset; ranks are descriptive, not significance claims. 
The 8-model intersection is n=14; the 10-model intersection is n=0.

### Subject-wise (paired common subset)

| Subject | Rank | Model | Common n | Marks % | Inference floor |
|---|---|---|---|---|---|
| english | 1 | gemini-3.5-flash-lite | 33 | 98.16 | n≥15 |
| english | 2 | mistral-small-3.1 | 33 | 90.99 | n≥15 |
| english | 3 | llama-4-scout | 33 | 89.71 | n≥15 |
| english | 4 | gpt-oss-120b | 33 | 79.6 | n≥15 |
| english | 5 | gpt-oss-20b | 33 | 74.45 | n≥15 |
| maths | 1 | gemini-3.5-flash-lite | 59 | 97.18 | n≥15 |
| maths | 2 | gpt-oss-120b | 59 | 94.72 | n≥15 |
| maths | 3 | llama-4-scout | 59 | 94.37 | n≥15 |
| maths | 4 | gpt-oss-20b | 59 | 89.79 | n≥15 |
| maths | 5 | mistral-small-3.1 | 59 | 82.39 | n≥15 |
| science | 1 | gemini-3.5-flash-lite | 33 | 98.18 | n≥15 |
| science | 2 | llama-4-scout | 33 | 97.27 | n≥15 |
| science | 3 | mistral-small-3.1 | 33 | 95.45 | n≥15 |
| science | 4 | gpt-oss-120b | 33 | 92.73 | n≥15 |
| science | 5 | gpt-oss-20b | 33 | 90.91 | n≥15 |
| sst | 1 | gemini-3.5-flash-lite | 55 | 98.18 | n≥15 |
| sst | 2 | llama-4-scout | 55 | 97.81 | n≥15 |
| sst | 3 | gpt-oss-120b | 55 | 97.08 | n≥15 |
| sst | 4 | gpt-oss-20b | 55 | 95.62 | n≥15 |
| sst | 5 | mistral-small-3.1 | 55 | 93.8 | n≥15 |

### Question-type-wise (paired common subset)

| Type | Rank | Model | Common n | Marks % | Inference floor |
|---|---|---|---|---|---|
| assertion_reason | 1 | gemini-3.5-flash-lite | 9 | 100.0 | descriptive |
| assertion_reason | 2 | llama-4-scout | 9 | 100.0 | descriptive |
| assertion_reason | 3 | gpt-oss-120b | 9 | 88.89 | descriptive |
| assertion_reason | 4 | mistral-small-3.1 | 9 | 88.89 | descriptive |
| assertion_reason | 5 | gpt-oss-20b | 9 | 77.78 | descriptive |
| case_based | 1 | gemini-3.5-flash-lite | 25 | 95.33 | n≥15 |
| case_based | 2 | gpt-oss-20b | 25 | 94.0 | n≥15 |
| case_based | 3 | gpt-oss-120b | 25 | 93.67 | n≥15 |
| case_based | 4 | llama-4-scout | 25 | 93.67 | n≥15 |
| case_based | 5 | mistral-small-3.1 | 25 | 93.33 | n≥15 |
| long | 1 | gemini-3.5-flash-lite | 11 | 98.33 | descriptive |
| long | 2 | llama-4-scout | 11 | 90.83 | descriptive |
| long | 3 | gpt-oss-120b | 11 | 86.67 | descriptive |
| long | 4 | mistral-small-3.1 | 11 | 82.5 | descriptive |
| long | 5 | gpt-oss-20b | 11 | 80.0 | descriptive |
| mcq | 1 | gemini-3.5-flash-lite | 38 | 97.87 | n≥15 |
| mcq | 2 | llama-4-scout | 38 | 97.87 | n≥15 |
| mcq | 3 | mistral-small-3.1 | 38 | 93.62 | n≥15 |
| mcq | 4 | gpt-oss-120b | 38 | 87.23 | n≥15 |
| mcq | 5 | gpt-oss-20b | 38 | 82.98 | n≥15 |
| short | 1 | gemini-3.5-flash-lite | 51 | 100.0 | n≥15 |
| short | 2 | llama-4-scout | 51 | 90.76 | n≥15 |
| short | 3 | mistral-small-3.1 | 51 | 88.87 | n≥15 |
| short | 4 | gpt-oss-120b | 51 | 83.4 | n≥15 |
| short | 5 | gpt-oss-20b | 51 | 77.52 | n≥15 |
| very_short | 1 | llama-4-scout | 46 | 97.55 | n≥15 |
| very_short | 2 | gemini-3.5-flash-lite | 46 | 96.57 | n≥15 |
| very_short | 3 | gpt-oss-120b | 46 | 93.14 | n≥15 |
| very_short | 4 | mistral-small-3.1 | 46 | 90.69 | n≥15 |
| very_short | 5 | gpt-oss-20b | 46 | 89.71 | n≥15 |

Model-specific subject/type profiles for all ten models are in the companion JSON. Those use each model’s own validated subset and should not be rank-compared.

## 3. Top ten recurring question-level mark-loss patterns

Patterns use only validated grades for the same 180 questions across the 5-model complete-processing cohort. A mark loss is awarded marks below the recorded maximum; it is not a semantic diagnosis.

| Subject | Type | Common questions | Question-model pairs losing marks | Questions affected | Models affected | Mean mark loss % |
|---|---|---|---|---|---|---|
| english | short | 16 | 39 | 13 | 4 | 16.34 |
| english | case_based | 10 | 21 | 5 | 5 | 7.2 |
| maths | long | 9 | 19 | 8 | 5 | 12.11 |
| maths | short | 16 | 14 | 8 | 4 | 9.38 |
| maths | very_short | 16 | 11 | 7 | 4 | 5.94 |
| english | very_short | 4 | 11 | 4 | 4 | 21.17 |
| sst | case_based | 15 | 11 | 4 | 5 | 3.67 |
| science | mcq | 12 | 9 | 3 | 5 | 15.0 |
| english | long | 2 | 6 | 2 | 3 | 13.75 |
| sst | short | 11 | 5 | 4 | 3 | 3.64 |

Most commonly under-scored question IDs in that same paired subset:

| Question | Year | Subject | Type | Models losing marks | Paired models | Mean awarded % |
|---|---|---|---|---|---|---|
| 2023-science-s4-q10 | 2023 | science | mcq | 5 | 5 | 0.0 |
| 2025-english-s3-q2 | 2025 | english | case_based | 5 | 5 | 72.0 |
| 2022-maths-s3-q12 | 2022 | maths | long | 5 | 5 | 75.0 |
| 2025-english-s2-q2 | 2025 | english | case_based | 5 | 5 | 78.0 |
| 2023-english-s5-q9 | 2023 | english | short | 4 | 5 | 51.67 |
| 2022-english-s1-q4 | 2022 | english | very_short | 4 | 5 | 60.0 |
| 2023-english-s2-q9 | 2023 | english | short | 4 | 5 | 66.67 |
| 2023-sst-s4-q23 | 2023 | sst | very_short | 4 | 5 | 70.0 |
| 2022-english-s3-q6 | 2022 | english | short | 4 | 5 | 72.5 |
| 2024-english-s5-q8 | 2024 | english | short | 4 | 5 | 76.67 |

Excluded-grade validation reasons remain in the JSON companion under `top_10_exclusion_patterns` and `top_10_excluded_grade_questions`; these describe evaluation-record quality, not model answer failures.

## 4. Older papers versus 2026 held-out

The older scored subset contains 487 eligible questions (2022-2025). The verified 2026 held-out set contains 330 eligible questions.
Validated held-out grades currently total 0. No older-versus-held-out score comparison is made without validated held-out grades and a comparable subject/type subset. Earlier held-out records remain excluded unless validated against the current release. Score differences alone would not prove memorisation.

### Older scored results and held-out coverage

| Model | Older eligible | Older valid | Older marks % | 2026 eligible | 2026 valid | 2026 missing |
|---|---|---|---|---|---|---|
| gemini-3.5-flash-lite | 487 | 287 | 97.29 | 330 | 0 | 330 |
| gpt-oss-120b | 487 | 292 | 85.5 | 330 | 0 | 330 |
| gpt-oss-20b | 487 | 288 | 80.15 | 330 | 0 | 330 |
| mistral-small-3.1 | 487 | 288 | 88.41 | 330 | 0 | 330 |
| llama-4-scout | 487 | 232 | 91.36 | 330 | 0 | 330 |
| meta-muse-ember | 487 | 233 | 97.04 | 330 | 0 | 330 |
| gemma-4-26b | 487 | 21 | 98.67 | 330 | 0 | 330 |
| glm-4.7-flash | 487 | 34 | 87.5 | 330 | 0 | 330 |
| nemotron-lightning | 487 | 0 | None | 330 | 0 | 330 |
| minimax-m3.1-flash | 487 | 0 | None | 330 | 0 | 330 |

## 5. Evaluation coverage and missing data

| Model | Eligible | Processed | Valid | Excluded | Missing | Valid coverage % | Marks % on valid |
|---|---|---|---|---|---|---|---|
| gemini-3.5-flash-lite | 487 | 487 | 287 | 200 | 0 | 58.93 | 97.29 |
| gpt-oss-120b | 487 | 487 | 292 | 195 | 0 | 59.96 | 85.5 |
| gpt-oss-20b | 487 | 487 | 288 | 199 | 0 | 59.14 | 80.15 |
| mistral-small-3.1 | 487 | 487 | 288 | 199 | 0 | 59.14 | 88.41 |
| llama-4-scout | 487 | 487 | 232 | 255 | 0 | 47.64 | 91.36 |
| meta-muse-ember | 487 | 338 | 233 | 105 | 149 | 47.84 | 97.04 |
| gemma-4-26b | 487 | 36 | 21 | 15 | 451 | 4.31 | 98.67 |
| glm-4.7-flash | 487 | 54 | 34 | 20 | 433 | 6.98 | 87.5 |
| nemotron-lightning | 487 | 0 | 0 | 0 | 487 | 0.0 | None |
| minimax-m3.1-flash | 487 | 0 | 0 | 0 | 487 | 0.0 | None |

Totals: 4870 eligible model-question slots; 2863 processed, 1675 valid, 1188 excluded, 2007 missing. Invalid status counts: failed_request: 2, judge_error: 18, manual_review: 448, ok: 717, truncated_answer: 3 excluded-record status counts.

## 6. Methodology and limitations

- Input benchmark and marking-scheme hashes are pinned in the JSON companion. Scored population: 487 older questions; held-out population: 330 questions from 2026.
- Grade inclusion follows `aggregate_production_v6`: current grades require production provenance and `current_allowed`; legacy grades require the recovery plan, verified batch mapping where applicable, and compatible historical marking schemes.
- Marks percentages use only validated grades and their recorded maximum marks. Coverage distinguishes valid, excluded, and missing records. Missing grades never enter score numerators or denominators.
- Paired leaderboards use identical valid question IDs for the five models with complete processing coverage. Other model profiles use differing subsets and are descriptive only. Subgroups under 15 are descriptive; no inferential tests were run.
- The scored older phase is a subset of the full 1,670 main questions. Held-out scores are included only when current-release validation passes; historical records that fail validation remain excluded.
- Coverage is incomplete, so these results are PRELIMINARY, not final leaderboard results. The available scores cannot establish memorisation, causal effects, or generalisation beyond the sampled questions.

## Artifacts

- `ea465_analysis_2026-12-19_refreshed.json` - complete tables and counts, including descriptive profiles for all models.
- `ea465_analysis_2026-12-19_refreshed.md` - this report.
