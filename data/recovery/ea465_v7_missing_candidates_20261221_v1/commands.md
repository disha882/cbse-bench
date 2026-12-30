# EA-465 V7 missing-candidate generation

Free-tier precondition: confirm each provider account is actually on its free tier with billing disabled/free-plan enforcement. Do not use paid fallback.
First pass: run the command as written. Resume after interruption with the same command plus `--retry-failed --retry-truncated` (only this new recovery output is touched).
Recovered answers remain an isolated overlay until candidate reconciliation creates a new versioned manifest; do not edit the pinned V7 manifest.

## gemini-3.5-flash-lite / main (24)

First pass:
```powershell
python -B run_model.py --provider gemini --model "gemini-3.5-flash-lite" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/gemini-3.5-flash-lite__main.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/gemini-3.5-flash-lite/main" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state.json" --confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000
```

Resume failed/truncated only:
```powershell
python -B run_model.py --provider gemini --model "gemini-3.5-flash-lite" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/gemini-3.5-flash-lite__main.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/gemini-3.5-flash-lite/main" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state.json" --confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000 --retry-failed --retry-truncated
```

## gemma-4-26b / heldout (3)

First pass:
```powershell
python -B run_model.py --provider gemini --model "gemma-4-26b-a4b-it" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/gemma-4-26b__heldout.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/gemma-4-26b/heldout" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state.json" --include-heldout --confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000
```

Resume failed/truncated only:
```powershell
python -B run_model.py --provider gemini --model "gemma-4-26b-a4b-it" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/gemma-4-26b__heldout.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/gemma-4-26b/heldout" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state.json" --include-heldout --confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000 --retry-failed --retry-truncated
```

## gemma-4-26b / main (46)

First pass:
```powershell
python -B run_model.py --provider gemini --model "gemma-4-26b-a4b-it" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/gemma-4-26b__main.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/gemma-4-26b/main" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state.json" --confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000
```

Resume failed/truncated only:
```powershell
python -B run_model.py --provider gemini --model "gemma-4-26b-a4b-it" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/gemma-4-26b__main.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/gemma-4-26b/main" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state.json" --confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000 --retry-failed --retry-truncated
```

## glm-4.7-flash / main (7)

First pass:
```powershell
python -B run_model.py --provider cloudflare --model "@cf/zai-org/glm-4.7-flash" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/glm-4.7-flash__main.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/glm-4.7-flash/main" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state.json" --confirm-workers-free
```

Resume failed/truncated only:
```powershell
python -B run_model.py --provider cloudflare --model "@cf/zai-org/glm-4.7-flash" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/glm-4.7-flash__main.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/glm-4.7-flash/main" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state.json" --confirm-workers-free --retry-failed --retry-truncated
```

## gpt-oss-120b / main (3)

First pass:
```powershell
python -B run_model.py --provider groq --model "openai/gpt-oss-120b" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/gpt-oss-120b__main.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/gpt-oss-120b/main" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state_groq.json" --confirm-free-tier --rpm 5 --tpm 8000 --rpd 100 --tpd 200000
```

Resume failed/truncated only:
```powershell
python -B run_model.py --provider groq --model "openai/gpt-oss-120b" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/gpt-oss-120b__main.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/gpt-oss-120b/main" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state_groq.json" --confirm-free-tier --rpm 5 --tpm 8000 --rpd 100 --tpd 200000 --retry-failed --retry-truncated
```

## gpt-oss-20b / heldout (1)

First pass:
```powershell
python -B run_model.py --provider groq --model "openai/gpt-oss-20b" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/gpt-oss-20b__heldout.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/gpt-oss-20b/heldout" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state_groq.json" --include-heldout --confirm-free-tier --rpm 5 --tpm 8000 --rpd 100 --tpd 200000
```

Resume failed/truncated only:
```powershell
python -B run_model.py --provider groq --model "openai/gpt-oss-20b" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/gpt-oss-20b__heldout.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/gpt-oss-20b/heldout" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state_groq.json" --include-heldout --confirm-free-tier --rpm 5 --tpm 8000 --rpd 100 --tpd 200000 --retry-failed --retry-truncated
```

## gpt-oss-20b / main (5)

First pass:
```powershell
python -B run_model.py --provider groq --model "openai/gpt-oss-20b" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/gpt-oss-20b__main.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/gpt-oss-20b/main" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state_groq.json" --confirm-free-tier --rpm 5 --tpm 8000 --rpd 100 --tpd 200000
```

Resume failed/truncated only:
```powershell
python -B run_model.py --provider groq --model "openai/gpt-oss-20b" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/gpt-oss-20b__main.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/gpt-oss-20b/main" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state_groq.json" --confirm-free-tier --rpm 5 --tpm 8000 --rpd 100 --tpd 200000 --retry-failed --retry-truncated
```

## minimax-m3.1-flash / heldout (2)

First pass:
```powershell
python -B run_model.py --provider nvidia --model "minimaxai/minimax-m3.1-flash" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/minimax-m3.1-flash__heldout.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/minimax-m3.1-flash/heldout" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state_nvidia.json" --include-heldout --confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000
```

Resume failed/truncated only:
```powershell
python -B run_model.py --provider nvidia --model "minimaxai/minimax-m3.1-flash" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/minimax-m3.1-flash__heldout.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/minimax-m3.1-flash/heldout" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state_nvidia.json" --include-heldout --confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000 --retry-failed --retry-truncated
```

## minimax-m3.1-flash / main (190)

First pass:
```powershell
python -B run_model.py --provider nvidia --model "minimaxai/minimax-m3.1-flash" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/minimax-m3.1-flash__main.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/minimax-m3.1-flash/main" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state_nvidia.json" --confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000
```

Resume failed/truncated only:
```powershell
python -B run_model.py --provider nvidia --model "minimaxai/minimax-m3.1-flash" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/minimax-m3.1-flash__main.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/minimax-m3.1-flash/main" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state_nvidia.json" --confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000 --retry-failed --retry-truncated
```

## mistral-small-3.1 / heldout (2)

First pass:
```powershell
python -B run_model.py --provider cloudflare --model "@cf/mistralai/mistral-small-3.1-24b-instruct" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/mistral-small-3.1__heldout.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/mistral-small-3.1/heldout" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state.json" --include-heldout --confirm-workers-free
```

Resume failed/truncated only:
```powershell
python -B run_model.py --provider cloudflare --model "@cf/mistralai/mistral-small-3.1-24b-instruct" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/mistral-small-3.1__heldout.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/mistral-small-3.1/heldout" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state.json" --include-heldout --confirm-workers-free --retry-failed --retry-truncated
```

## mistral-small-3.1 / main (2)

First pass:
```powershell
python -B run_model.py --provider cloudflare --model "@cf/mistralai/mistral-small-3.1-24b-instruct" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/mistral-small-3.1__main.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/mistral-small-3.1/main" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state.json" --confirm-workers-free
```

Resume failed/truncated only:
```powershell
python -B run_model.py --provider cloudflare --model "@cf/mistralai/mistral-small-3.1-24b-instruct" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/mistral-small-3.1__main.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/mistral-small-3.1/main" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state.json" --confirm-workers-free --retry-failed --retry-truncated
```

## nemotron-lightning / heldout (1)

First pass:
```powershell
python -B run_model.py --provider nvidia --model "nvidia/nemotron-3.5-lightning-30b-a3b" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/nemotron-lightning__heldout.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/nemotron-lightning/heldout" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state_nvidia.json" --include-heldout --confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000
```

Resume failed/truncated only:
```powershell
python -B run_model.py --provider nvidia --model "nvidia/nemotron-3.5-lightning-30b-a3b" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/nemotron-lightning__heldout.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/nemotron-lightning/heldout" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state_nvidia.json" --include-heldout --confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000 --retry-failed --retry-truncated
```

## nemotron-lightning / main (5)

First pass:
```powershell
python -B run_model.py --provider nvidia --model "nvidia/nemotron-3.5-lightning-30b-a3b" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/nemotron-lightning__main.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/nemotron-lightning/main" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state_nvidia.json" --confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000
```

Resume failed/truncated only:
```powershell
python -B run_model.py --provider nvidia --model "nvidia/nemotron-3.5-lightning-30b-a3b" --benchmark "data/recovery/ea465_v7_missing_candidates_20261221_v1/benchmarks/nemotron-lightning__main.jsonl" --out-dir "data/runs/ea465_v7_candidate_recovery/20261221_v1/nemotron-lightning/main" --resume --max-output-tokens 4096 --temperature 0.0 --max-retries 2 --sleep 5 --zero-budget --quota-state "data/quota_state_nvidia.json" --confirm-free-tier --rpm 1 --tpm 8192 --rpd 10 --tpd 20000 --retry-failed --retry-truncated
```
