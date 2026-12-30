# EA-465 isolated Groq Qwen route

Configuration SHA-256: `533ac2f0ce35959010fc45f0d119bdb83ce9c76e59873bb6bbc17ee72d5b13eb`  
Source: pinned V7 `92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22`  
Output root: `data/grades/ea465_v7_alt_judge/groq_qwen38_free_v2/533ac2f0ce35959010fc45f0d119bdb83ce9c76e59873bb6bbc17ee72d5b13eb`

This route is not the authoritative GLM judge. Do not run live commands until a supervisor approves this exact config. The route uses Groq free-plan caps only, no retries inside a request, and a separate output root. It never overwrites NVIDIA/GLM or BeatAPI records. The original 7,041 validated V7 grades remain authoritative.

## Offline preparation

```powershell
python -B ea465_live.py prepare --provider groq
python -B ea465_live.py progress --provider groq
```

## Verify free plan and shared account scope

Set `GROQ_API_KEY` from the approved secret store. Set `GROQ_ORG` (or `GROQ_ACCOUNT_ID`) to the account/org identifier used by every local EA-465 process. Check the Groq Console shows Free plan and no paid fallback. The code enforces 10 RPM, 8,000 TPM, 100 RPD and 200,000 TPD in the existing `data/quota_state_groq.json`; it does not reset that state.

## Supervisor approval file

Only after the supervisor approves the pilot, create a local approval JSON. The org fingerprint binds it to the shared quota account without storing the org ID in the file.

```powershell
$org = $env:GROQ_ORG
if (-not $org) { $org = $env:GROQ_ACCOUNT_ID }
if (-not $env:GROQ_API_KEY -or -not $org) { throw 'Set GROQ_API_KEY and GROQ_ORG or GROQ_ACCOUNT_ID first' }
$orgHash = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($org))).ToLowerInvariant()
$pilotApproval = 'data/approvals/ea465_groq_qwen38_pilot.json'
New-Item -ItemType Directory -Force (Split-Path $pilotApproval) | Out-Null
@{ approved=$true; scope='pilot'; config_sha256='533ac2f0ce35959010fc45f0d119bdb83ce9c76e59873bb6bbc17ee72d5b13eb'; account_tier='free'; paid_fallback_disabled=$true; org_fingerprint_sha256=$orgHash; limits=@{ rpm=10; tpm=8000; rpd=100; tpd=200000 } } | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $pilotApproval -Encoding ascii
```

## Controlled pilot (20 verified controls)

```powershell
python -B ea465_live.py pilot --provider groq --live --confirm-free-tier --approval-file $pilotApproval
python -B ea465_live.py progress --provider groq
```

The pilot excludes both disputed figure controls. It includes internal choice, long answers, incorrect/irrelevant responses and strict verbatim evidence checks. The pilot manifest records that there are no teacher-verified partial-credit controls in the frozen control source.

## Production gate and commands

Production also requires a passing pilot and a separate supervisor approval with `scope='production'`. That approval must explicitly include `accepted_coverage_gaps=@('partial_credit')` because no verified partial-credit control is currently available. Omit that acceptance and production remains blocked.

```powershell
$productionApproval = 'data/approvals/ea465_groq_qwen38_production.json'
@{ approved=$true; scope='production'; config_sha256='533ac2f0ce35959010fc45f0d119bdb83ce9c76e59873bb6bbc17ee72d5b13eb'; account_tier='free'; paid_fallback_disabled=$true; org_fingerprint_sha256=$orgHash; limits=@{ rpm=10; tpm=8000; rpd=100; tpd=200000 }; accepted_coverage_gaps=@('partial_credit') } | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $productionApproval -Encoding ascii
python -B ea465_live.py main --provider groq --live --confirm-free-tier --approval-file $productionApproval
python -B ea465_live.py heldout --provider groq --live --confirm-free-tier --approval-file $productionApproval
```

The main and 2026 held-out phases use separate output/checkpoint directories. Resume by rerunning the same phase command. If a process stopped with an in-flight receipt, inspect it first; only then append `--retry-interrupted` to explicitly retry that uncertain request. Do not reset quotas.

The provider free plan allows at most 100 requests/day and 200,000 tokens/day. Current V7 prompts estimate 21,640,456 input tokens for 10,951 dispatchable jobs (two remain deferred), so the theoretical lower bound is 108.2 days from input tokens alone. At 256–512 completion tokens per job, planning estimates are 122–136 days. These are quota estimates, not measured throughput. Groq lists ~450+ generated tokens/second; account load, retries and actual output usage can extend completion.
