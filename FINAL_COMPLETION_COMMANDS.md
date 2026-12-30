# CBSE-Bench Final Completion Commands

Do not run these commands from the coding agent. Run them only in an approved terminal.

## A. Finish main generation

### Gemma 4 26B recovery subset
```bash
python run_model.py --provider gemini --model gemma-4-26b-a4b-it --benchmark scratchpad/recovery_gemma.jsonl --out-dir scratchpad/recovery_gemma_minimal --resume --retry-failed --zero-budget --confirm-free-tier --track-usage-only --max-output-tokens 8192 --temperature 0.0 --max-retries 3 --sleep 2 --thinking-level minimal
```

### MiniMax M3.1 Flash
```bash
python run_model.py --provider nvidia --model minimaxai/minimax-m3.1-flash --benchmark data/benchmark/v3_full2000/benchmark.jsonl --out-dir data/runs/nvidia/minimax-m3.1-flash/full2000 --resume --retry-failed --zero-budget --confirm-free-tier --max-output-tokens 8192 --temperature 0.0 --max-retries 3 --sleep 2
```

### Meta Muse Ember final missing question and upstream provenance
```bash
python run_model.py --provider openrouter --model meta/muse-ember-1.1:free --benchmark data/benchmark/v3_full2000/benchmark.jsonl --out-dir data/runs/meta-muse-ember-1.1-free/full2000_meta_upstream --resume --retry-failed --zero-budget --confirm-free-tier --max-output-tokens 8192 --temperature 0.0 --openrouter-upstream-provider meta --max-retries 3 --sleep 2
```

### Meta recovery with matching upstream route
```bash
python run_model.py --provider openrouter --model meta/muse-ember-1.1:free --benchmark scratchpad/recovery_meta.jsonl --out-dir scratchpad/recovery_meta_auto_route --resume --retry-failed --zero-budget --confirm-free-tier --max-output-tokens 8192 --temperature 0.0 --openrouter-upstream-provider meta --allow-upstream-route-migration --max-retries 3 --sleep 2
```

### Nemotron Lightning final six questions
```bash
python run_model.py --provider nvidia --model nvidia/nemotron-3.5-lightning-30b-a3b --benchmark data/benchmark/v3_full2000/benchmark.jsonl --out-dir data/runs/nvidia/nemotron-3.5-lightning/full2000 --resume --retry-failed --zero-budget --confirm-free-tier --track-usage-only --max-output-tokens 8192 --temperature 0.0 --max-retries 3 --sleep 2
```

## B. 2026 held-out generation

Use the launcher:
```powershell
.\run_heldout2026.ps1 -Workload all -Resume -RetryFailed
```

Or one model at a time:
```powershell
.\run_heldout2026.ps1 -Workload gemini-3.5-flash-lite -Resume -RetryFailed
```

Equivalent direct command pattern:
```bash
python run_model.py --provider gemini --model gemini-3.5-flash-lite --benchmark data/benchmark/v3_heldout2026/benchmark.jsonl --out-dir data/runs/gemini-3.5-flash-lite/heldout2026 --include-heldout --resume --retry-failed --zero-budget --confirm-free-tier --track-usage-only --max-output-tokens 1024 --temperature 0.0
```

All ten direct commands use the same benchmark and `--include-heldout`; only provider, model, output directory, and verified settings change.

## C. Evaluations

### Continue GLM production evaluation
```bash
python run_production_evaluation.py
```

### Retry manual-review cases once after the GLM phase
```bash
python auto_marker.py --benchmark data/benchmark/v2_scored/benchmark.jsonl --marking-schemes data/benchmark/v2_scored/marking_schemes.jsonl --answers data/runs/gemini-3.5-flash-lite/main500_v2/answers.jsonl --out-dir data/grades/glm-5.3-flash/gemini-3.5-flash-lite_initial --judge-provider nvidia --judge-model z-ai/glm-5.3-flash --evaluated-model gemini-3.5-flash-lite --resume --retry-manual-review --zero-budget --confirm-free-tier --max-retries 3 --sleep 2
```

### Secondary Groq evaluation
```bash
python auto_marker.py --benchmark data/benchmark/v2_scored/benchmark.jsonl --marking-schemes data/benchmark/v2_scored/marking_schemes.jsonl --answers data/runs/gemini-3.5-flash-lite/main500_v2/answers.jsonl --out-dir data/grades/gpt-oss-120b/gemini-3.5-flash-lite_initial --judge-provider groq --judge-model openai/gpt-oss-120b --evaluated-model gemini-3.5-flash-lite --resume --retry-failed --zero-budget --confirm-free-tier --quota-state data/quota_state_groq.json --max-retries 3 --sleep 2
```

### V3 evaluation pattern
```bash
python auto_marker.py --benchmark data/benchmark/v3_full2000/benchmark.jsonl --marking-schemes data/benchmark/v3_full2000/marking_schemes.jsonl --answers data/runs/gemini-3.5-flash-lite/full2000/answers.jsonl --out-dir data/grades/glm-5.3-flash/gemini-3.5-flash-lite_v3 --judge-provider nvidia --judge-model z-ai/glm-5.3-flash --evaluated-model gemini-3.5-flash-lite --resume --zero-budget --confirm-free-tier --max-retries 3 --sleep 2
```

## D. Monitoring
```bash
python terminal_monitor.py
```
PY
echo created
## Gemma 4 26B cross-provider recovery

Missing verified questions: 503.
- OpenRouter subset: scratchpad/recovery_gemma_openrouter.jsonl (40 questions)
- Cloudflare subset: scratchpad/recovery_gemma_cloudflare.jsonl (463 questions)
- Combined remaining subset: scratchpad/recovery_gemma_remaining.jsonl (503 questions)

Cloudflare (Workers Free, zero budget):
```powershell
$env:CLOUDFLARE_ACCOUNT_ID="your-account-id"
$env:CLOUDFLARE_API_TOKEN="your-api-token"
python run_model.py --provider cloudflare --model @cf/google/gemma-4-26b-a4b-it --benchmark scratchpad/recovery_gemma_cloudflare.jsonl --out-dir scratchpad/recovery_gemma_cloudflare --zero-budget --confirm-workers-free --track-usage-only --resume --retry-failed --max-output-tokens 8192 --temperature 0.0 --sleep 1.0 --request-timeout 120
```

OpenRouter (free tier only, paid fallback disabled):
```powershell
$env:OPENROUTER_API_KEY="your-openrouter-key"
python run_model.py --provider openrouter --model google/gemma-4-26b-a4b-it:free --benchmark scratchpad/recovery_gemma_openrouter.jsonl --out-dir scratchpad/recovery_gemma_openrouter --zero-budget --confirm-free-tier --track-usage-only --resume --retry-failed --max-output-tokens 8192 --temperature 0.0 --sleep 1.0 --request-timeout 120
```

Do not interrupt the active Gemma recovery process. The new directories are registered in progress_aggregation.py, so they count toward the existing Gemma leaderboard entry as mixed-provider coverage.
