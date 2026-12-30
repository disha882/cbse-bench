# EA-465 handover

## Status

- V2 integration is implemented in an isolated BeatAPI output tree: `data/grades/ea465_v7_live/<V7 pin>/beatapi/beatapi_free_v2_no_unsupported_reasoning_controls/`.
- V1 outputs and failure records are retained. The V2 pilot gate requires its own V2 manifest and completed results; V1 records cannot satisfy it.
- Latest V2 pilot: **19/20 replay-valid completions**, one mismatch (`2022-maths-s3-q12__full_correct`), and one control still incomplete (`2023-maths-s1-q32__full_correct`). Five saved invalid-response attempts for the remaining case were truncated at the 4,096-token completion cap. No inflight records were visible. Production remains **NO-GO**.
- BeatAPI free route configuration keeps GLM 5.3 Flash as judge, omits unsupported reasoning/JSON parameters, and clamps production output caps at or below the pinned queue caps. Quota/checkpoints are isolated by provider and V2 configuration.
- Prompt asks for concise grading reasons while preserving the complete official rubric, evidence requirements and strict validation.

## Exact pending tasks

1. When authorized, run the V2 diagnostic and fresh 20-case pilot; inspect every mismatch or rejection. Do not promote V2 until all controls pass.
2. Resume the V2 pilot safely if incomplete. After it passes, run main only; run 2026 held-out separately.
3. Monitor BeatAPI reliability and published free-tier quota behavior. No provider throughput has been measured for V2.
4. The one-case compact diagnostic is diagnostic only. Before any compact configuration can be promoted, teacher-resolve both figure-dependent controls, then independently pass all 20 verified controls under one explicitly versioned compact configuration; do not combine V2 and compact grades in one pilot gate.

## Modified files

- `ea465_beatapi.py` — V2 route/config version and free-only request shape.
- `ea465_live.py` — V2 path isolation, prompt/request provenance, queue-cap clamp, V2 manifest gate and resume behavior.
- `auto_marker.py` — clearer attempted-work evidence guidance and concise reason instruction.
- `test_ea465_live.py` — V2 configuration, isolation, gate and mocked behavior regressions.
- `test_ea465_transport_probe.py` — V2 prompt/request regression.
- `ea465_dashboard.py` — display-only version-aware checkpoint selection; stale rows are excluded and reported, while live validation remains strict.
- `test_ea465_dashboard.py` — stale checkpoint regressions for NVIDIA/BeatAPI and main/held-out dashboard paths.
- `ea465_compact_retry_preview.py` — offline-only compact request preview for the exhausted q32 control; not wired into live execution or V2 acceptance.
- `test_ea465_compact_retry_preview.py` — compact request preservation, size, free-route shape and configuration isolation tests.
- `ea465_compact_retry_diagnostic.py` — one-confirmation, one-send diagnostic with the V2 shared quota/cooldown/lock, strict V7 validation, and isolated raw-result storage.
- `test_ea465_compact_retry_diagnostic.py` — mocked single-send, quota-stop, strict evidence rejection, result provenance and duplicate-send prevention.
- Versioned figure adjudication notes are in `data/grades/ea465_v7_live/<V7 pin>/beatapi/beatapi_free_v2_no_unsupported_reasoning_controls/pilot/adjudication/` for `2022-maths-s3-q12` and `2023-maths-s1-q32`.
- `data/grades/ea465_v7_live/<V7 pin>/beatapi/beatapi_free_v2_no_unsupported_reasoning_controls/pilot/adjudication/2022-maths-s3-q12__full_correct_v1.md` — teacher adjudication request; original control label and grade are unchanged.

## Unresolved issues

- V2 pilot is blocked by the one mismatch and one incomplete case. The five q32 invalid attempts returned `finish_reason=length`, `completion_tokens=4096`, `reasoning_tokens=4095`, and no final content; they were rejected, not treated as grades.
- `2023-sst-s2-q34__full_correct` and the previously failed `2022-sst-s1-q7__incorrect` now have completed records. Only `2023-maths-s1-q32__full_correct` is outstanding.
- The figure control adjudication note asks whether the stored answer omitted a required drawing. The verified 4/4 label is unchanged pending teacher review.
- Saved completion-file timestamps span about 88.9 minutes for 18 completed cases (about 12.1 completions/hour). This includes idle/restart gaps and is not pure inference throughput. The free route has no verified high-volume quota guarantee; published pacing is one request/minute.
- Concise final reasons may reduce response JSON tokens, but cannot guarantee reduced internal reasoning-token use. No supported free-route reasoning control was verified.
- Two oversized main cases remain safely deferred: `2023-science-s6-q31` and `2022-science-s1-q15`.

## Offline verification

Latest targeted mocked run: **48 passed** (compact diagnostic/preview, dashboard, transport and live suites).

```powershell
python -B -m pytest -q -p no:cacheprovider test_ea465_live.py test_ea465_stream_probe.py test_ea465_transport_probe.py --tb=short
python -B run_production_evaluation.py prepare --provider beatapi
python -B run_production_evaluation.py progress --provider beatapi
```

## Safe commands (only after live evaluation is authorized)

```powershell
$secret = Read-Host "BeatAPI key" -AsSecureString
$env:BEATAPI_API_KEY = [System.Net.NetworkCredential]::new("", $secret).Password

# Diagnostic, then the isolated 20-control pilot
python -B run_production_evaluation.py diagnostic --provider beatapi --live --confirm-free-tier
python -B run_production_evaluation.py pilot --provider beatapi --live --confirm-free-tier

# Only after the V2 pilot passes
python -B run_production_evaluation.py main --provider beatapi --live --confirm-free-tier
python -B run_production_evaluation.py heldout --provider beatapi --live --confirm-free-tier
python -B run_production_evaluation.py progress --provider beatapi --watch 60

# Resume uses the same command; add this only for a confirmed stale inflight send:
# --retry-interrupted
Remove-Item Env:BEATAPI_API_KEY
```

## Critical constraints

- GLM 5.3 Flash remains the only judge; no paid fallback or alternate model.
- Never overwrite or delete V1 grades, raw responses, failures, candidate answers or manifests.
- Do not reset quotas, bypass the V2 pilot gate or retry an uncertain inflight request without inspection.
- Keep main and 2026 held-out outputs separate; all grades must pass unified V7 validation before aggregation.
