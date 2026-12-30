# EA-465 Delivery Report

## Deterministic Offline Scoring (zero API calls)

| Phase | Questions (per model) | Models | New deterministic grades | Blank | MCQ |
|---|---|---|---|---|---|
| Scored | 487 | 10 | 457 | 15 | 442 |
| Expanded | 1,670 | 10 | 5,628 | 6 | 5,622 |
| Held-out (2026) | 330 | 10 | 754 | 2 | 752 |
| **Total** | **2,487** | **10** | **6,839** | **23** | **6,816** |

- All valid new grades are isolated overlays (not historical overwrites).
- Held-out phase kept separate (own overlay root and leaderboard).
- Reused validated historical grades without duplicate counting (scored phase: 1,675 historical + 457 deterministic + 25 OR recovery = 2,176 valid).

## Aggregation (valid / processed)
- Scored: 2,176 valid / 3,366 processed / 1,190 excluded.
- Expanded: 5,628 valid / 5,628 processed (no historical grades for this phase).
- Held-out: 754 valid / 754 processed.

## Remaining AI-Judge Workload (after offline scoring)
- Scored (fresh queue): 1,350 cases (subjective, GLM 5.3 Flash).
- Expanded: ~9,655 scorable subjective cases (plus 1,356 missing candidate answers, 1,370 ambiguous MCQ).
- Held-out: ~2,543 scorable subjective cases (plus 3 missing candidate answers, 148 ambiguous MCQ).
- Total AI-judge scorable: ~13,548 cases.

## ETA (based on configured NVIDIA quota limits, not measured throughput)
- TPM bottleneck: 6,000 tokens/min / ~1,900 tokens per request = ~3.16 requests/min.
- Scored fresh (batch size 1): 1,350 / 3.16 = ~427 min (~7.1 h).
- Expanded (batch size 5): 9,655 / 15.8 = ~611 min (~10.2 h).
- Held-out (batch size 5): 2,543 / 15.8 = ~161 min (~2.7 h).
- Total estimate: ~20 hours (shared quota, sequential models).

## Runnable Commands

Scored (fresh GLM queues):
```
python run_production_evaluation.py --fresh-queue --batch-size 1 --request-timeout 180
```

Expanded (1,670 eligible questions, all 10 models):
```
python run_production_evaluation.py --v3 --batch-size 5 --request-timeout 300
```

Held-out (330 questions, all 10 models, separate):
```
python run_production_evaluation.py --heldout --batch-size 5 --request-timeout 300
```

Single model example:
```
python run_production_evaluation.py --v3 --model gemini-3.5-flash-lite --batch-size 5 --request-timeout 300
```

## Notes
- GLM 5.3 Flash (z-ai/glm-5.3-flash) via NVIDIA NIM is the only judge.
- Zero budget enforced; no API calls made during this delivery.
- All changes are uncommitted.