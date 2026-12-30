# CBSE-Bench production v6.1 fresh GLM 5.3 Flash commands
# Run from the repository root in PowerShell.
# Set the NVIDIA API key in this session only. Never commit the key.
$env:NVIDIA_API_KEY = "<your-nvidia-api-key>"

# 0. Offline preflight (no API call).
python prepare_fresh_v6.py --verify-only

# 1. One-case NVIDIA GLM 5.3 Flash connectivity and scoring diagnostic.
# This uses the shared zero-budget quota state and an isolated output folder.
python auto_marker.py `
  --benchmark data/results/production_v6_1_fresh_glm/scored/diagnostic/benchmark.jsonl `
  --marking-schemes data/results/production_v6_1_fresh_glm/scored/diagnostic/marking_schemes.jsonl `
  --answers data/results/production_v6_1_fresh_glm/scored/diagnostic/answers.jsonl `
  --out-dir data/results/production_v6_1_fresh_glm/scored/diagnostic/run `
  --judge-provider nvidia `
  --judge-model z-ai/glm-5.3-flash `
  --pilot 1 --resume --zero-budget --confirm-free-tier --track-usage-only `
  --rpm 30 --tpm 6000 --rpd 1000 `
  --quota-state data/quota_state_nvidia.json `
  --batch-size 1 --max-retries 3 --request-timeout 180 `
  --max-output-tokens 8192 --temperature 0

# 2. Resumable fresh production evaluation for each model.
# Each command reuses the same NVIDIA quota state and skips completed cases.

# meta-muse-ember: 112 fresh cases
python run_production_evaluation.py --fresh-queue `
  --model meta-muse-ember --batch-size 1 --request-timeout 180

# gemma-4-26b: 313 fresh cases
python run_production_evaluation.py --fresh-queue `
  --model gemma-4-26b --batch-size 1 --request-timeout 180

# glm-4.7-flash: 293 fresh cases
python run_production_evaluation.py --fresh-queue `
  --model glm-4.7-flash --batch-size 1 --request-timeout 180

# nemotron-lightning: 348 fresh cases
python run_production_evaluation.py --fresh-queue `
  --model nemotron-lightning --batch-size 1 --request-timeout 180

# minimax-m3.1-flash: 284 fresh cases
python run_production_evaluation.py --fresh-queue `
  --model minimax-m3.1-flash --batch-size 1 --request-timeout 180
