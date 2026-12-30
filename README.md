# CBSE-Bench

India's public benchmark of real CBSE Class 10 board questions (**Maths, Science, Social Science, English**; 5 years: **2022–2025 Main [1,670 Qs] + 2026 Held-out [330 Qs]** = **2,000 questions**) with official step-by-step marking schemes, **50-answer teacher calibration**, **10 paid & open AI models**, subject/question-type leaderboards, Top 10 failing question types, and a **2026 held-out memorisation check**.

## Quickstart: Personal AI Key with Spend Cap & One-Command Rerun

1. Set your personal API key (e.g. OpenRouter / Vercel AI Gateway) and always run live jobs with an explicit spend cap (`--budget-usd`):
```powershell
$env:VERCEL_AI_GATEWAY_API_KEY = "<your-api-key>"
python ea465_local_vercel.py status --split main
```

2. **One-command offline reproduction & dashboard (`$0` API cost):**
```powershell
python ea465_or_resolution.py --write; python ea465_or_verification.py --write; python cbse_leaderboard.py --combined-glm --refresh; python -m streamlit run cbse_bench_site.py
```

Or using the cross-platform runner:
```bash
python run_all.py --launch
```

## Phase II: Local Model Feasibility Reports
- [CBSE-Bench_Phase2_Local_Model_Feasibility_Executive_Report.pdf](CBSE-Bench_Phase2_Local_Model_Feasibility_Executive_Report.pdf) (2-page summary)
- [CBSE-Bench_Phase2_Local_Model_Feasibility_Technical_Report.pdf](CBSE-Bench_Phase2_Local_Model_Feasibility_Technical_Report.pdf) (5-page technical report)

## Validate pipeline (offline)
```bash
python validate_production_evaluation_pipeline.py
```

## Production evaluation (GLM 5.3 Flash judge via NVIDIA NIM)

Evaluate all ten generation models. Resume is automatic (`--resume` is passed by the launcher).

Full eligible 2022-2025 benchmark:
```bash
python run_production_evaluation.py --v3
```

2026 held-out benchmark:
```bash
python run_production_evaluation.py --heldout
```

Manual-review retry pass:
```bash
python run_production_evaluation.py --v3 --retry-manual-review
```

## Aggregate results
```bash
python aggregate_production_evaluation.py
```

## OrcaRouter free provider for the GLM 5.3 Flash judge

GLM 5.3 Flash remains the only automated judge. OrcaRouter is an optional
OpenAI-compatible free route for the same model. Use only the free model id
`z-ai/glm-5.3-flash-free`; the paid id is rejected. Outputs stay isolated under
`data/results/attempt_detection_pilot_orcarouter/output/glm-5.3-flash-free/`.

PowerShell setup:
```powershell
$env:ORCAROUTER_API_KEY = "sk-orca-..."
```

Offline dry-run (no API calls):
```powershell
python auto_marker.py --benchmark data/results/attempt_detection_pilot/input/benchmark.jsonl --marking-schemes data/results/attempt_detection_pilot/input/marking_schemes.jsonl --answers data/results/attempt_detection_pilot/input/answers.jsonl --out-dir data/results/attempt_detection_pilot_orcarouter/output/dryrun --judge-model z-ai/glm-5.3-flash-free --judge-provider orcarouter --pilot 3 --dry-run --zero-budget --confirm-free-tier --quota-state data/results/attempt_detection_pilot_orcarouter/quota_state.json --max-cumulative-tokens 10000
```

Live three-case pilot validation (resumable, strict zero budget):
```powershell
python auto_marker.py --benchmark data/results/attempt_detection_pilot/input/benchmark.jsonl --marking-schemes data/results/attempt_detection_pilot/input/marking_schemes.jsonl --answers data/results/attempt_detection_pilot/input/answers.jsonl --out-dir data/results/attempt_detection_pilot_orcarouter/output/glm-5.3-flash-free --judge-model z-ai/glm-5.3-flash-free --judge-provider orcarouter --pilot 3 --resume --zero-budget --confirm-free-tier --quota-state data/results/attempt_detection_pilot_orcarouter/quota_state.json --rpm 10 --tpm 10000 --rpd 50 --tpd 10000 --max-cumulative-tokens 10000 --max-retries 2 --request-timeout 120 --max-output-tokens 2048 --temperature 0 --evaluated-model openai/gpt-oss-120b
```

## Dataset separation tests
```bash
python -m unittest test_dataset_separation
```

All commands use strict free-tier enforcement (`--zero-budget --confirm-free-tier`) and resume from existing checkpoints. No live API calls are made by the validation or aggregation scripts.

## One-Command Offline Reproduction & Dashboard (PowerShell)

Recompute the OR-resolution report, verify against local official marking schemes, refresh the Main & 2026 Held-out GLM leaderboards, run offline tests, and launch the full website (`$0` API cost):

```powershell
python ea465_or_resolution.py --write; python ea465_or_verification.py --write; python cbse_leaderboard.py --combined-glm --refresh; streamlit run cbse_bench_site.py
```

Offline test suite:
```powershell
python -m pytest test_ea465_dashboard.py tests/test_cbse_leaderboard.py tests/test_ea465_or_verification.py tests/test_ea465_or_resolution.py test_heldout_dashboard.py -v
```
