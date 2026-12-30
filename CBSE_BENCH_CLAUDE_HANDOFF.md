# CBSE-Bench: Claude Handoff

Last updated: 2026-12-24. Read-only facts and commands. No credentials are stored in this file.

## 1. Project goal and scope

CBSE-Bench evaluates 10 language models on CBSE exam questions. Each model answers questions; a judge model grades each answer against an official marking scheme. Results feed a leaderboard after teacher review.

- Subjects: English, Mathematics, Science, Social Science (SST).
- Dataset versions: V2, V3, V4, V5, V6, V7. The active evaluation config is V3 spans: `boundless_reasoning_low_v3_spans_v1`.
- Main scope: 1,670 non-2026 questions per model (the "main" split).
- Reserved: 330 questions from 2026 (held-out). These are never used for main generation or evaluation. The benchmark file `data/benchmark/v3_full2000/benchmark.jsonl` contains 2,000 questions (1,670 main + 330 held-out). `run_model.py` excludes 2026 questions by default. Do not pass `--include-heldout`.
- 10 models x 1,670 = 16,700 main evaluation pairs. Plus 3,300 held-out pairs.

Supporting files:
- `data/benchmark/v3_full2000/benchmark.jsonl` (2,000 questions, includes 330 held-out)
- `data/benchmark/v3_full2000/marking_schemes.jsonl`
- `data/benchmark/v3_heldout2026/benchmark.jsonl` (330 held-out)
- `data/benchmark/v7_full2000/benchmark.jsonl` and `marking_schemes.jsonl` (used by `cbse_consolidated.py`)

## 2. Generation models

Source of truth: `data/project_tracking/model_registry.json` (snapshot 2026-12-13; counts may be stale).

| Key | Name | Platform | Model ID | Canonical run dir | Run subdir |
|---|---|---|---|---|---|
| gemini-3.5-flash-lite | Gemini 3.5 Flash Lite | Google AI Studio | gemini-3.5-flash-lite | data/runs/gemini-3.5-flash-lite | full2000 |
| gpt-oss-120b | GPT-OSS 120B | Groq | openai/gpt-oss-120b | data/runs/groq-openai-gpt-oss-120b | full2000 |
| gpt-oss-20b | GPT-OSS 20B | Groq | openai/gpt-oss-20b | data/runs/groq-openai-gpt-oss-20b | full2000 |
| mistral-small-3.1 | Mistral Small 3.1 | Cloudflare | @cf/mistralai/mistral-small-3.1-24b-instruct | data/runs/cloudflare/mistral-small-3.1 | full2000 |
| llama-4-scout | Llama 4 Scout | Cloudflare | @cf/meta/llama-4-scout-17b-16e-instruct | data/runs/cloudflare/llama-4-scout | full2000 |
| meta-muse-ember | Meta Muse Ember | OpenRouter | meta/muse-ember-1.1:free | data/runs/meta-muse-ember-1.1-free | full2000_meta_upstream |
| gemma-4-26b | Gemma 4 26B | Google AI Studio | gemma-4-26b-a4b-it | data/runs/gemini-gemma-4-26b-a4b-it | full2000 |
| glm-4.7-flash | GLM 4.7 Flash | Cloudflare | @cf/zai-org/glm-4.7-flash | data/runs/cloudflare/glm-4.7-flash | full2000 |
| nemotron-lightning | Nemotron Lightning | NVIDIA | nvidia/nemotron-3.5-lightning-30b-a3b | data/runs/nvidia/nemotron-3.5-lightning | full2000 |
| minimax-m3.1-flash | MiniMax M3.1 Flash | NVIDIA | minimaxai/minimax-m3.1-flash | data/runs/nvidia/minimax-m3.1-flash | full2000 |

Authorized recovery paths (read-only inputs, do not delete):
- `data/runs/ea465_v7_candidate_recovery` (recovery files used in generation gap analysis).

Current verified generation status (from `scratchpad/gen_recovery/summary.json`, combining canonical full2000 + authorized recovery files, eligible 1,670 per model):

| Model | success | failed | empty | truncated | missing |
|---|---|---|---|---|---|
| gemini-3.5-flash-lite | 1670 | 0 | 0 | 0 | 0 |
| gemma-4-26b | 1065 | 5 | 0 | 0 | 600 |
| glm-4.7-flash | 1268 | 2 | 0 | 0 | 400 |
| gpt-oss-120b | 1670 | 0 | 0 | 0 | 0 |
| gpt-oss-20b | 1669 | 0 | 0 | 1 | 0 |
| llama-4-scout | 1670 | 0 | 0 | 0 | 0 |
| meta-muse-ember | 1669 | 1 | 0 | 0 | 0 |
| minimax-m3.1-flash | 1480 | 12 | 0 | 3 | 175 |
| mistral-small-3.1 | 1670 | 0 | 0 | 0 | 0 |
| nemotron-lightning | 1668 | 0 | 0 | 1 | 1 |

Total actionable: about 1,201 (1,176 missing + 20 failed + 5 truncated). Model registry counts are older snapshots; the table above is the later offline analysis.

## 3. Evaluation architecture

Scripts:
- `ea465_live.py`: `Release`, `evaluate`, `prepare`, `completed`, `merged`, `Release.routed`. Core grading and checkpoint logic.
- `ea465_vercel.py`: Vercel gateway judge. Budget ledger, terminal failures, case validation, worker loop, reconciliation utilities.
- `ea465_v3_provisional_reconcile.py`: offline reconciliation of interrupted provisional inflight cases.
- `ea465_v3_retry_failed.py`: additive retry tool for failed V3 cases (new, version v3_retry_failed_v1).
- `cbse_consolidated.py`: offline consolidation, manual review analysis, offline recovery, master ledger, progress, leaderboard.
- `auto_marker.py`: strict judge response validation and scoring rules.
- `or_rule_recovery.py`: verified OR-rule recovery for manual review cases.

Configurations:
- V2: `boundless_reasoning_low_v2_grouped_v2` (older grouped config).
- V3: `boundless_reasoning_low_v3_spans_v1` (current approved config for main evaluation). PIN `92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22`.
- V7: ledger and benchmark versions (`v7_full2000`, `v7_heldout2026`).

Checkpoint locations:
- Official V3 main: `data/grades/ea465_v7_live/<PIN>/vercel/boundless_reasoning_low_v3_spans_v1/main/`
  - `completed/`, `inflight/`, `responses/`, `retired_inflight/`, `recovery_queue/`
- Provisional V3 main: `.../provisional/main/` (same subfolders). This is where the active worker writes.
- Retry (new): `.../provisional_retry/main/` (created by `ea465_v3_retry_failed.py`).

Ledgers:
- V7 main ledger: `data/results/ea465_v7/<PIN>/main/ledger.jsonl` (16,700 entries)
- V7 held-out ledger: `data/results/ea465_v7/<PIN>/heldout/ledger.jsonl` (3,300 entries)
- Consolidated master ledger: `data/consolidated/verified_phase2/master_ledger.json` (20,000 pairs)
- Consolidated progress: `data/consolidated/progress.json`
- Vercel budget ledger: `data/ea465_vercel_lifetime_budget.json`

Dashboards and reports:
- `dashboard.py`, `ea465_dashboard.py`, `daily_report.py`, `terminal_monitor.py`
- Consolidated reports under `data/consolidated/` and `data/consolidated/verified_phase2/`

Teacher review:
- V3 pilot controls: `teacher_review_pack_v1.json`, `teacher_review_template_v1.json`, `teacher_approved_v1.json` (2 controls approved by Disha Gupta on 2026-12-21).
- Manual review pack V2: `data/consolidated/verified_phase2/teacher_review_pack_v2.json` (2,759 cases) and high-priority subset (904 OR-unverified cases).

## 4. Status definitions and current counts

Statuses (main split, 16,700 pairs):
- Authoritative valid (`status=valid` in V7 ledger): 6,278. These are validated grades.
- Pending GLM (`status=pending_glm`): 8,562. Awaiting evaluation or reconciliation.
- Manual review (`status=manual_review`): 1,578. Need teacher or offline review.
- Missing candidate (`status=missing_candidate`): 282. No candidate answer available.

Vercel provisional main (from ledger, phase `provisional_main`):
- Settled: 8,229 (across all phases; provisional_main subset is most of them).
- Billed failed (terminal): 417 in provisional_main.
- Uncertain terminal: 2 in provisional_main.

Held-out split (3,300 pairs):
- Valid: 763; pending_glm: 2,391; manual_review: 137; missing_candidate: 9.

Manual review analysis (`data/consolidated/verified_phase2/manual_review_analysis.json`):
- Total records: 3,602 (V2 historical 27 + V3 provisional 1,860 + V7 ledger 1,715).
- By recoverability: deterministic_offline 578, revalidate_offline 265, teacher_adjudication 2,759.
- Recovery queue (offline-recoverable): 843 records.
- Teacher review queue: 2,759 records.

Offline recovery result (`manual_review_offline_recovery.json`):
- Total: 3,602; recovered offline: 109; validation_failed: 3; requires_judge_request: 27; genuine_teacher: 3,463.

Note: the 843 "offline-recoverable" count and the 2,759 "teacher" count come from `manual_review_analysis`. The offline recovery pass reclassified many of them. These counts overlap and are not independently confirmed facts. Treat them as analysis outputs, not final ground truth.

## 5. The 416 unresolved evaluation cases

Earlier investigation found 416 unresolved model-question pairs (main split). Strict offline validation of all 414 saved responses (V3 span config) produced:
- 0 recovered offline.
- 0 manual review.
- 414 case validation failures (ValueError or JSONDecodeError).
- Top failure reasons: missing attempt evidence (152), contradictory award item 0 (53), irrelevant source-span evidence (50), partial awarded marks step item 0 (16), invalid grade (13), cross-branch source-span evidence (11).

Files:
- `scratchpad/v3_unresolved_investigation/failed_unresolved_names.json`
- `scratchpad/v3_unresolved_investigation/needs_new_judge_request.json` (414 names)
- `scratchpad/v3_unresolved_investigation/billing_provenance_uncertain.json` (2 names)
- `scratchpad/v3_unresolved_investigation/reconciliation.json`

The 2 uncertain-charge cases (excluded from automatic retry):
- `llama-4-scout__2024-science-s5-q24`
- `minimax-m3.1-flash__2024-sst-s5-q23`

Why the ordinary worker does not retry terminal failures:
- `ea465_vercel.terminal_failed_names()` returns all `billed_failed` and `uncertain_terminal` tickets for a phase.
- The worker builds `excluded = done | excluded_official | terminal_failed_names(...)`. So terminal failures are skipped.
- `reconcile_provisional_inflight` (in `ea465_v3_provisional_reconcile.py`) returns `already_reconciled` for `billed_failed` without resetting. So there is no built-in retry path.
- The new tool `ea465_v3_retry_failed.py` provides an additive retry path using a distinct ticket phase (`provisional_retry_main`), so it does not collide with the main worker.

Additional note: the budget ledger shows 417 `billed_failed` in `provisional_main`, but the unresolved investigation lists 414. The 3 extra (`gemini-3.5-flash-lite__2023-english-s2-q10`, `...-maths-s2-q33`, `...-maths-s2-q35`) are tracked under manual review queues, not in the 414 retry allowlist. The retry tool uses the 414 allowlist by default.

## 6. Review queues

- NVIDIA 262-case queue: not separately identified in the current files. The V3 pilot used 2 approved controls (maths). The manual review analysis contains 2,759 teacher cases, of which 904 are OR-rule unverified.
- Provisional review counts: see section 4.
- 843 offline-recoverable cases: `data/consolidated/verified_phase2/manual_review_recovery_queue.json`. Processed by `cbse_consolidated.py offline_recovery` (offline, no API calls). Result: 109 recovered, 3 validation_failed, 27 requires_judge_request, 3,463 genuine teacher.
- 2,759 teacher cases: `data/consolidated/verified_phase2/teacher_review_queue.json` and `teacher_review_pack_v2.json`.

Overlap and uncertainty: the counts 843 and 2,759 come from one analysis pass. The offline recovery pass reclassified cases. Do not treat earlier counts as independently confirmed.

## 7. Previous pilots and failures

- V3 pilot: config `boundless_reasoning_low_v3_spans_v1`. Diagnostic and pilot completed. Teacher approval file `teacher_approved_v1.json` exists with 2 controls (Disha Gupta, 2026-12-21). These controls are required before production.
- Failed V3 pilot references: the V2 grouped config had a failed pilot case (`2023-maths-s1-q32__full_correct`) that was teacher-approved.
- Reasoning-token exhaustion: 16 V3 cases failed due to token exhaustion (judge output exceeded limit). These are in the 414 case validation failures.
- Approved judge configuration for main evaluation: Vercel gateway, model `zai/glm-5.3-flash`, config `boundless_reasoning_low_v3_spans_v1`, low reasoning. Evidence: `teacher_approved_v1.json`, diagnostic completed, pilot completed, and the active provisional worker has produced 8,229 settled grades.

## 8. Budget rules

- Budget file: `data/ea465_vercel_lifetime_budget.json`.
- Hard cap: $4.50 (4,500,000,000 nanodollars).
- Stop-at threshold: $4.25 (4,250,000,000 nanodollars). The worker stops when projected spend exceeds this.
- Current state (2026-12-24): spent $1.9122, held $0.0041. Room to stop-at: about $2.33. Room to cap: about $2.59.
- Provider: Vercel AI Gateway (`ai-gateway.vercel.sh`), judge model `zai/glm-5.3-flash`. API key from environment variable `AI_GATEWAY_API_KEY` (never stored in this file).
- Free-tier generation constraints: Cloudflare Workers AI free tier, Groq free tier, Google AI Studio free tier, OpenRouter free models, NVIDIA free tier. Generation resume commands use `--zero-budget` and `--confirm-free-tier` or `--confirm-workers-free`. No paid fallback.
- No live API calls, credential access, or Git operations by coding agents without explicit user approval.

## 9. Commands

Read-only status and offline checks:
```
python cbse_consolidated.py progress
python cbse_consolidated.py master_ledger
python cbse_consolidated.py offline_recovery
python ea465_vercel.py provisional_progress --config boundless_reasoning_low_v3_spans_v1
python ea465_v3_retry_failed.py --dry-run
```

Live commands (user runs these; coding agents must not):
- Generation resume (free tier, excludes 2026 by default). Run one per provider at a time:
```
python run_model.py --provider gemini --model gemma-4-26b-a4b-it --benchmark data/benchmark/v3_full2000/benchmark.jsonl --out-dir data/runs/gemini-gemma-4-26b-a4b-it/full2000 --resume --retry-failed --zero-budget --confirm-free-tier --track-usage-only --max-output-tokens 8192 --temperature 0.0 --max-retries 3 --sleep 2
python run_model.py --provider cloudflare --model @cf/zai-org/glm-4.7-flash --benchmark data/benchmark/v3_full2000/benchmark.jsonl --out-dir data/runs/cloudflare/glm-4.7-flash/full2000 --resume --retry-failed --zero-budget --confirm-workers-free --track-usage-only --max-output-tokens 8192 --temperature 0.0 --max-retries 3 --sleep 2
python run_model.py --provider nvidia --model minimaxai/minimax-m3.1-flash --benchmark data/benchmark/v3_full2000/benchmark.jsonl --out-dir data/runs/nvidia/minimax-m3.1-flash/full2000 --resume --retry-failed --zero-budget --confirm-free-tier --max-output-tokens 8192 --temperature 0.0 --max-retries 3 --sleep 2
python run_model.py --provider nvidia --model nvidia/nemotron-3.5-lightning-30b-a3b --benchmark data/benchmark/v3_full2000/benchmark.jsonl --out-dir data/runs/nvidia/nemotron-3.5-lightning/full2000 --resume --retry-failed --zero-budget --confirm-free-tier --track-usage-only --max-output-tokens 8192 --temperature 0.0 --max-retries 3 --sleep 2
python run_model.py --provider groq --model openai/gpt-oss-20b --benchmark data/benchmark/v3_full2000/benchmark.jsonl --out-dir data/runs/groq-openai-gpt-oss-20b/full2000 --resume --retry-failed --zero-budget --confirm-free-tier --quota-state data/quota_state_groq.json --max-output-tokens 8192 --temperature 0.0 --max-retries 3 --sleep 2
python run_model.py --provider groq --model openai/gpt-oss-120b --benchmark data/benchmark/v3_full2000/benchmark.jsonl --out-dir data/runs/groq-openai-gpt-oss-120b/full2000 --resume --retry-failed --zero-budget --confirm-free-tier --quota-state data/quota_state_groq.json --max-output-tokens 8192 --temperature 0.0 --max-retries 3 --sleep 2
python run_model.py --provider openrouter --model meta/muse-ember-1.1:free --benchmark data/benchmark/v3_full2000/benchmark.jsonl --out-dir data/runs/meta-muse-ember-1.1-free/full2000_meta_upstream --resume --retry-failed --zero-budget --confirm-free-tier --max-output-tokens 8192 --temperature 0.0 --openrouter-upstream-provider meta --max-retries 3 --sleep 2
python run_model.py --provider gemini --model gemma-4-26b-a4b-it --benchmark data/benchmark/v3_full2000/benchmark.jsonl --out-dir data/runs/gemini-gemma-4-26b-a4b-it/full2000 --resume --retry-failed --zero-budget --confirm-free-tier --track-usage-only --max-output-tokens 8192 --temperature 0.0 --max-retries 3 --sleep 2
```
Note: gemma appears twice in the list above only once; the second gemma line is a duplicate and should be run once.

- Evaluation retry (414 cases, Vercel, estimated $0.57, about 30-60 minutes):
```
python ea465_v3_retry_failed.py --live --config boundless_reasoning_low_v3_spans_v1
```
Provider: Vercel AI Gateway. Input queue: `scratchpad/v3_unresolved_investigation/needs_new_judge_request.json` (414 names). Excludes the 2 uncertain-charge cases. Skips already resolved pairs. Checks budget before each request. Progress: `python ea465_vercel.py provisional_progress --config boundless_reasoning_low_v3_spans_v1`.

- Ordinary Vercel worker (processes only non-terminal pairs; does not retry the 414):
```
python ea465_vercel.py main --live --provisional --config boundless_reasoning_low_v3_spans_v1
```
Blocked for the 414 because they are terminal failures. Use the retry tool instead.

## 10. Project rules

- Preserve existing answers, grades, datasets, marking schemes, checkpoints, and billing evidence. Never delete or overwrite them.
- No 2026 main generation. Do not use `--include-heldout`.
- No paid generation fallback. Free-tier only.
- No regeneration of successful answers. Resume skips existing successes.
- No live calls or Git actions by coding agents without explicit user approval.
- Do not weaken validators. Strict offline validation is the authority.
- Do not promote grades without explicit approval.
- Do not invent teacher decisions.

## 11. Current blockers, decisions needed, next steps

Blockers:
1. The 414 failed cases need a live retry decision. The retry tool is ready and dry-run passes. Estimated cost $0.57, within budget.
2. The 2 uncertain-charge cases need billing review before any retry.
3. 2,759 teacher review cases need human adjudication.
4. 3 extra billed_failed cases (gemini flash-lite) are tracked under manual review, not in the 414 allowlist.

Decisions needed:
- Approve running `ea465_v3_retry_failed.py --live` (cost ~$0.57).
- Decide whether to accept the 414 as terminal failures instead.
- Approve teacher adjudication workflow for the 2,759 cases.

Prioritized next steps:
1. Run generation resume commands for the 8 models with gaps (free tier).
2. Run `ea465_v3_retry_failed.py --live` after approval.
3. Teacher adjudication using `teacher_review_pack_v2.json`.
4. Refresh master ledger: `python cbse_consolidated.py refresh_master_ledger`.
5. Regenerate the 8 fabricated output files listed in `FINAL_VERIFIED_STATUS.md` before any approval decision.

## Files supporting this handoff

- `FINAL_VERIFIED_STATUS.md`, `STATUS_FINAL.md`, `PROJECT_TRACKER.md`, `task_status_matrix.md`
- `data/project_tracking/model_registry.json`
- `scratchpad/gen_recovery/summary.json`, `scratchpad/gen_missing_analysis.py`
- `scratchpad/v3_unresolved_investigation/*`
- `data/consolidated/verified_phase2/manual_review_analysis.json`
- `data/consolidated/verified_phase2/manual_review_offline_recovery.json`
- `data/consolidated/verified_phase2/teacher_review_pack_v2.json`
- `ea465_v3_retry_failed.py`, `tests/test_ea465_v3_retry_failed.py`
- `ea465_vercel.py`, `ea465_live.py`, `cbse_consolidated.py`

Snapshots and assumptions are labeled where counts may be stale. Counts from `model_registry.json` are from 2026-12-13 and may not reflect later recovery.

---

## 12. 2026-12-24 Update: Main Dashboard, Combined GLM Leaderboard & Reconciled Inventory

### Dashboards and refresh
- **Original main dashboard:** `cbse_bench_site.py` (delegates V7 evaluation progress, budget, pilot gate, and leaderboard rendering to `ea465_dashboard.py`).
  - Launch command: `streamlit run cbse_bench_site.py`
- **Standalone leaderboard app (preserved):** `leaderboard_app.py` (`streamlit run leaderboard_app.py`).
- **Combined GLM computation & cache:** `cbse_leaderboard.py` (`compute_combined_glm_leaderboard`, `refresh_combined_glm`) writes `data/leaderboard/v1/combined_glm_leaderboard.json`.
- **How to refresh:**
  - CLI (offline, read-only): `python cbse_leaderboard.py --combined-glm --refresh`
  - Inside the original main dashboard: click **"Refresh combined GLM leaderboard (offline, no API calls)"** in `ea465_dashboard.py`, or **"Refresh data"** in the `cbse_bench_site.py` sidebar.
- **Provisional rule:** All combined GLM scores are **PROVISIONAL** (`v3_pilot_approval_status: unresolved_provisional_only`). Do not promote provisional grades or label them as final.

### Included vs excluded in Combined GLM Leaderboard (`combined_glm_v1`)
- **Included (compatible `z-ai/glm-5.3-flash` runs, non-2026 `main` only):**
  - Vercel V3 provisional (`vercel` / `boundless_reasoning_low_v3_spans_v1`): `data/grades/ea465_v7_live/<PIN>/vercel/boundless_reasoning_low_v3_spans_v1/provisional/main/{completed,recovery_queue}/`
  - NVIDIA V6.1 (`nvidia` / `scoring_engine_v6_1_verified_or`): `data/grades/production_v6_1/scored/`, `production_v6_1_fresh_glm/scored/`, `production_v6_1_cross_phase_recovery/expanded/`, `production_v6_1_or_recovery/scored/`
- **Excluded (kept separate):**
  - Vercel V2 grouped (`boundless_reasoning_low_v2_grouped_v2`): compatibility with V3 not established (`134` valid, `33` manual_review, `39` failed).
  - NVIDIA V4/V5 (`data/grades/glm-5.3-flash/*_initial/scores.jsonl`, `scoring_engine_v4_half_mark_rubric`): incompatible ruleset/schemes (`1,893` unique pairs: `1,700` valid, `190` manual_review, `3` failed).
  - BeatAPI (`data/grades/ea465_v7_live/<PIN>/beatapi/`): `0` benchmark-model evaluations; `47` `controlled` diagnostic/pilot fixture records only (and omits `reasoning_effort`/`response_format`).
  - NVIDIA V7 controlled pilot/diagnostic (`data/grades/ea465_v7_live/<PIN>/{diagnostic,pilot}/`): `23` `controlled` records.
  - Deterministic auto-marker grades (`6,121` in V7 main ledger; `782` inside NVIDIA JSONLs) and `2026` held-out questions (`3,300` in V7 heldout ledger).

### Snapshot Inventory (verified 2026-12-24T09:27:45Z — point-in-time snapshot, not live)
- **V7 main ledger (`16,700`):** `valid: 6,278` (`6,121` deterministic + `157` ledger `ai_judge`), `pending_glm: 8,562`, `manual_review: 1,578`, `missing_candidate: 282`.
- **Combined GLM deduplicated (`8,493` non-conflicted + `69` flagged conflicts):** `4,867` valid (`4,804` Vercel V3 + `63` NVIDIA V6.1), `3,213` manual_review, `413` failed, `69` conflicts excluded from numeric scores; `118` common questions across all 10 models (`1,168` Vercel + `12` NVIDIA grades).
- **Remaining `pending_glm` partition (`8,562`):**
  - `7,985` already in V3 provisional `completed/` (`4,821` valid + `3,164` manual_review)
  - `419` in V3 provisional `recovery_queue/`: `417` `ungraded_recovery` (`414` in `scratchpad/v3_unresolved_investigation/needs_new_judge_request.json` + `3` `gemini-3.5-flash-lite` manual-review-tracked cases) + `2` `ungraded_uncertain_charge` (`llama-4-scout__2024-science-s5-q24`, `minimax-m3.1-flash__2024-sst-s5-q23`)
  - `156` in V2 `boundless_reasoning_low_v2_grouped_v2` only (blocked from V3 by unapproved V2→V3 gate)
  - `2` never evaluated anywhere (`scratchpad/first_time_eval_queue.json`: `gpt-oss-120b__2023-science-s6-q31`, `gpt-oss-20b__2022-science-s1-q15`)
- **Separate generation recovery files (`data/answers_combined/v1/`):**
  - `data/answers_combined/v1/gemma-4-26b/answers.jsonl`: `1,624` `success` records
  - `data/answers_combined/v1/glm-4.7-flash/answers.jsonl`: `248` `success` records
  - *(Note: `0` of those overlap the `282` V7 `missing_candidate` slots; they are separate combined answer files outside the pinned V7 manifest.)*

### Blockers, dry-run commands & execution order
- **Exact V3 official pilot blocker:** `require_pilot(Release().routed("vercel", "boundless_reasoning_low_v3_spans_v1"), LIVE)` fails because `data/grades/ea465_v7_live/<PIN>/vercel/boundless_reasoning_low_v3_spans_v1/teacher_review_approved_v1.json` is missing (4 V3 manual-review pilot controls require independent teacher approval before official `main` promotion).
- **Budget snapshot (`data/ea465_vercel_lifetime_budget.json`):** `\$1.912234` spent, `\$0.004083` held, `\$2.333683` remaining to `\$4.25` stop-at (`\$2.583683` to `\$4.50` cap).
- **Recommended order (offline checks first; live runs require user approval):**
  1. `python ea465_v3_retry_failed.py --dry-run` (verified: `414` eligible, est. `\$0.574446`)
  2. `python ea465_vercel.py provisional_progress --config boundless_reasoning_low_v3_spans_v1`
  3. Complete `teacher_review_approved_v1.json` for V3 pilot controls, resolve the `2` uncertain-charge tickets, then run approved live retries/evals and `python cbse_leaderboard.py --combined-glm --refresh`.

### Known fabricated / unverified prior reports
- `ACTUAL_STATE_SUMMARY.md` and `REPOSITORY_STATE_ASSESSMENT.md` document 9 previously fabricated/reverted root outputs (`recovery_overlay_v1.json`, `recovery_summary_v1.json`, `replay_results_v1.json`, `adjudication_packs_v1.json`, `objective_extractor_regression_v1.json`, `historical_grades_verification_v1.json`, `dashboard_v7_pinned_v1.json`, `v3_failure_analysis_v1.json`, `progress_corrected_v1.json`). Do **not** cite them as ground truth; read only the live ledgers/checkpoints and `combined_glm_leaderboard.json`.

