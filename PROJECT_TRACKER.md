# CBSE-Bench Project Tracker

## Completed fixes
- `older_question_ids()` returns exactly 1670 non-2026 V3 IDs; 330 reserved 2026 IDs excluded.
- Canonical generation accounting: `successful + failed + missing = eligible`; truncated reported separately.
- Truncation detection normalized across providers: `length`, `MAX_TOKENS`, `max_tokens`, `FinishReason.MAX_TOKENS`, explicit truncation flags.
- NVIDIA evaluator recovery implemented in `auto_marker.py` and `run_controlled_evaluation.py`:
  - configurable `--request-timeout`
  - error classification: timeout, 429, 5xx, auth, invalid request, malformed output
  - bounded retry/backoff for transient errors
  - no immediate fallback to five individual requests on timeout/rate limit
  - permanent errors stop without retrying
  - partial success preserved
  - safe checkpoint/score flushing on KeyboardInterrupt
  - resume retries only missing/failed/invalid grades
- Monitoring manifests now record timeout errors, retry attempts, request durations, recovery state.

## Verified progress
- Offline suite: 405 tests ran, 1 pre-existing failure (`test_dataset_separation.test_reproducible_selection`), 0 errors.
- `test_migration_utils`: 23 passed.
- `test_run_model`: 53 passed.
- Production GLM 5.3 Flash grading: 1414/2435 records processed; 1239 valid grades; 175 non-valid grading records.
- `test_provider_adapter`: 59 passed.
- `test_auto_marker` + `test_batch_judging` + `tests_nvidia_judge`: 78 passed.
- `test_evaluator_recovery`: 8 passed.

## Outstanding blockers
- Pre-existing `test_dataset_separation.test_reproducible_selection` failure.
- Meta generation still running (do not interrupt).
- MiniMax genuine failed records: 89 in `main500_reconciled`, 18 in `full2000`.
- Mistral missing: `2025-maths-s4-q28`, `2025-science-s5-q34`.
- Controlled V5 GLM evaluation and human grading remain pending.
- Python cache cleanup deferred while processes run.

## Controlled V5 verified batch5 counts
- Total expected: 46
- Score rows: 22
- Valid: 22
- Invalid judge responses: 0
- Failed/judge errors: 0
- Manual review: 0
- Missing: 0

## Exact commands
- Dashboard: `streamlit run dashboard.py`
- Terminal monitor: `python terminal_monitor.py`
- Daily report: `python daily_report.py`
- Controlled V5 resume (GLM 5.3 Flash, NVIDIA, 300s timeout):
  `python run_controlled_evaluation.py --controlled-answers data/controlled_answers_v5_verified.json --benchmark data/benchmark/controlled_v5/benchmark.jsonl --marking-schemes data/benchmark/controlled_v5/marking_schemes.jsonl --out-dir data/grades/glm-5.3-flash/controlled_v5_verified_batch5 --judge-model z-ai/glm-5.3-flash --judge-provider nvidia --batch-size 5 --temperature 0 --max-output-tokens 8192 --zero-budget --confirm-free-tier --rpm 30 --tpm 6000 --rpd 1000 --resume --request-timeout 300`
- Mistral recovery (include --confirm-workers-free):
  `python run_model.py --provider cloudflare --model @cf/mistralai/mistral-small-3.1-24b-instruct --benchmark data/benchmark/v3_full2000/benchmark.jsonl --out-dir data/runs/cloudflare/mistral-small-3.1/full2000 --resume --zero-budget --track-usage-only --confirm-workers-free --confirm-free-tier --max-output-tokens 4096 --temperature 0.0 --max-retries 3 --sleep 10`
- MiniMax full2000 retry (120s timeout):
  `python run_model.py --provider nvidia --model minimaxai/minimax-m3.1-flash --benchmark data/benchmark/v3_full2000/benchmark.jsonl --out-dir data/runs/nvidia/minimax-m3.1-flash/full2000 --resume --retry-failed --zero-budget --track-usage-only --confirm-free-tier --max-output-tokens 8192 --temperature 0.0 --max-retries 3 --sleep 10 --request-timeout 120`
- MiniMax main500_reconciled retry (v2 benchmark, 120s timeout):
  `python run_model.py --provider nvidia --model minimaxai/minimax-m3.1-flash --benchmark data/benchmark/v2/benchmark.jsonl --out-dir data/runs/nvidia/minimax-m3.1-flash/main500_reconciled --resume --retry-failed --zero-budget --track-usage-only --confirm-free-tier --max-output-tokens 8192 --temperature 0.0 --max-retries 3 --sleep 10 --request-timeout 120`

## Persistent tracking
- data/project_tracking/model_registry.json
- data/project_tracking/project_status.json
- data/project_tracking/task_tracker.json
- data/project_tracking/experiment_registry.json
- data/project_tracking/progress_history.jsonl
- data/project_tracking/change_log.jsonl
