# CBSE-Bench Daily Report
Generated: 2026-12-13T16:45:10Z

Eligible (non-2026): 1670 | Reserved 2026: 330

## Generation progress
| Model | Processed | Success | Failed | Truncated | Status |
|---|---:|---:|---:|---:|---|
| Gemini 3.5 Flash Lite | 1670 | 1670 | 0 | 0 | finished |
| GPT-OSS 120B | 1670 | 1670 | 0 | 3 | finished |
| GPT-OSS 20B | 1670 | 1670 | 0 | 5 | finished |
| Mistral Small 3.1 | 1668 | 1668 | 0 | 0 | finished |
| Llama 4 Scout | 1616 | 1613 | 3 | 0 | finished |
| Meta Muse Ember | 1017 | 1016 | 1 | 1 | finished |
| Gemma 4 26B | 924 | 897 | 27 | 0 | finished |
| GLM 4.7 Flash | 1175 | 1169 | 6 | 10 | finished |
| Nemotron Lightning | 1588 | 1578 | 10 | 4 | finished |
| MiniMax M3.1 Flash | 641 | 641 | 0 | 0 | finished |

## Blockers
- Pre-existing test_dataset_separation.test_reproducible_selection failure
- Meta generation running as PID 30248 (do not interrupt)
- Mistral missing 2 questions: 2025-maths-s4-q28, 2025-science-s5-q34
- MiniMax 89 failed in main500_reconciled, 18 failed in full2000
- Controlled V5 GLM evaluation and human grading pending

## Tasks
- [in_progress] T1: Meta generation (PID 30248) complete and verify
- [pending] T2: Mistral resume for 2 missing questions
- [pending] T3: MiniMax retry with --request-timeout 120 (full2000 + main500_reconciled)
- [pending] T4: Controlled V5 GLM evaluation
- [pending] T5: Human grading remaining 48 cases
- [pending] T6: Production GLM 5.3 Flash grading (5 models)
- [completed] T7: Project tracking system (this)
- [blocked] T8: Pre-existing test_dataset_separation failure
