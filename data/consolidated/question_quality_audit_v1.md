# CBSE-Bench Question Quality Audit (`question_quality_audit_v1`)

**Generated:** `2026-12-24T21:20:00+05:30`  
**Scope:** All `2,000` frozen questions (`1,670` Main 2022–2025 + `330` Held-out 2026).  
**Safety:** Read-only audit. Frozen datasets, active queues, dashboards, saved answers, grades, and checkpoints were **not** modified.

## Summary

- **Confirmed defective questions:** **`13`** (`8` in 2022–2025 Main, `5` in 2026 Held-out)
- **Affected saved model answers:** **`126`** (`77` Main + `49` Held-out)
- **Affected existing evaluations:** **`87`** (`27` V3 GLM `valid`, `40` V3 GLM `manual_review`, `10` deterministic `authoritative_validated`, `10` other `manual_review`)

---

## Findings Table

| Question ID | Subject | Year | Status | Missing / Suspicious Content | Saved Answers Affected | Evaluations Affected | Proposed Correction (Non-Destructive) |
|---|---|---:|---|---|---:|---|---|
| `2023-sst-s1-q18` | `sst` | 2023 | Confirmed | Only `(D) Democratic Government`; stem & options (A)–(C) missing (`32_1_1 SOCIAL SCIENCE.pdf` p. 17). | 10 | 6 `authoritative_validated`, 4 `manual_review` | Add to `comparison_exclusions_v1.json`; restore full Q18 in future dataset version. |
| `2023-sst-s1-q20` | `sst` | 2023 | Confirmed | Only `(D) Finance`; stem & options (A)–(C) missing (`32_1_1 SOCIAL SCIENCE.pdf` p. 17). | 10 | 4 `authoritative_validated`, 6 `manual_review` | Add to `comparison_exclusions_v1.json`; restore full Q20 in future dataset version. |
| `2024-english-s1-q6` | `english` | 2024 | Confirmed | Truncated mid-sentence (`patched up their`); missing rest of (A), subquestions `(i)–(iv)`, and (B) (`2_1_1_English L & L.pdf` pp. 11–12). | 10 | 7 V3 GLM `valid`, 3 V3 GLM `manual_review` | Add to `comparison_exclusions_v1.json`; restore full extracts & subquestions in future version. |
| `2024-english-s2-q5` | `english` | 2024 | Confirmed | `(a)` has `[Table showing Year, Population...]` placeholder; `(b)` omits bottle-comparison table (`2_2_1_English L & L.pdf` p. 10). | 10 | 2 V3 GLM `valid`, 8 V3 GLM `manual_review` | Add to `comparison_exclusions_v1.json`; transcribe both tables in future version. |
| `2024-maths-s1-q36` | `maths` | 2024 | Confirmed | Placeholder `[Passage describing a mathematical problem involving quadratic equations]` + abbreviated subquestions (`30-1-1(Mathematics Standard).pdf` p. 14). | 10 | 4 V3 GLM `valid`, 6 V3 GLM `manual_review` | Add to `comparison_exclusions_v1.json`; restore full passage & subquestions in future version. |
| `2024-maths-s1-q37` | `maths` | 2024 | Confirmed | Placeholder `[Passage with frequency distribution table]`; BINGO table & full wording missing (`30-1-1(Mathematics Standard).pdf` p. 15). | 10 | 1 V3 GLM `valid`, 9 V3 GLM `manual_review` | Add to `comparison_exclusions_v1.json`; restore BINGO table & prompt in future version. |
| `2025-maths-s4-q35` | `maths` | 2025 | Confirmed | Placeholder `[Insert table with Age/Intervals and Frequency]` + wrong stem (`400 neon lamps` vs patients discharged in `30-4-1_Mathematics Standard.pdf` p. 13). | 9 | 3 V3 GLM `valid`, 6 V3 GLM `manual_review` | Add to `comparison_exclusions_v1.json`; restore official Q35 stem & table in future version. |
| `2025-maths-s5-q36` | `maths` | 2025 | Confirmed | Placeholder `[Passage regarding circular flower bed and square land with radius 35m]` (`30-5-1_Mathematics Standard.pdf` p. 18). | 8 | 8 V3 GLM `manual_review` | Add to `comparison_exclusions_v1.json`; restore full farmer circular-land prompt in future version. |
| `2026-english-s1-q1` | `english` | 2026 | Confirmed | Placeholder `(Passage about pancakes)` (`2-1-1_English (Lang. & Lit.).pdf` pp. 1–4). | 10 | 10 V3 GLM `valid` (already flagged invalid) | Already in `comparison_exclusions_v1.json`; restore in future version. |
| `2026-english-s1-q2` | `english` | 2026 | Confirmed | Placeholder `(Passage about internet reactions)` (`2-1-1_English (Lang. & Lit.).pdf` pp. 4–6). | 10 | 0 | Already excluded from runnable queue; restore in future version. |
| `2026-english-s1-q3` | `english` | 2026 | Confirmed | Missing all 12 grammar tasks `I–XII` (`2-1-1_English (Lang. & Lit.).pdf` pp. 7–9). | 10 | 0 | Already excluded from runnable queue; restore in future version. |
| `2026-english-s1-q6` | `english` | 2026 | Confirmed | Truncated extracts `(A)` and `(B)` + missing subquestions (`2-1-1_English (Lang. & Lit.).pdf` pp. 12–13). | 10 | 0 | Already excluded from runnable queue; restore in future version. |
| `2026-english-s1-q7` | `english` | 2026 | Confirmed | Truncated extracts `(A)` and `(B)` + missing subquestions (`2-1-1_English (Lang. & Lit.).pdf` pp. 13–14). | 9 | 0 | Already excluded from runnable queue; restore in future version. |
