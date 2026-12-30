"""Isolated Groq Qwen 3.8 V7 judge route (pilot gated; no calls on import)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import auto_marker as marker
from ea465_objective import objective
import production_v6 as prod

PROVIDER = "groq"
MODEL = "qwen/qwen3.8-27b"
ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
CONFIG_VERSION = "groq_qwen38_free_v2"
LIMITS = {"rpm": 10, "tpm": 8000, "rpd": 100, "tpd": 200000}
OUTPUT_CAPS = (4096, 3072, 2048, 1536)
CONTROL_PATH = prod.ROOT / "data/controlled_answers_v5_verified.json"
CONTROL_SHA = "2b367d74e15eee00f2feaa6876a403f58a5de7d95a4d21ebf8cf837318d65ee3"

# Twenty teacher-verified labels from V5. The two disputed figure controls
# (2022-maths-s3-q12 and 2023-maths-s1-q32) are deliberately excluded.
PILOT_CASE_IDS = (
    "2024-maths-s2-q35__full_correct", "2024-maths-s2-q35__incorrect",
    "2024-maths-s2-q35__irrelevant",
    "2023-maths-s2-q38__full_correct", "2023-maths-s2-q38__incorrect",
    "2024-science-s4-q27__full_correct", "2024-science-s4-q27__incorrect",
    "2024-science-s4-q27__irrelevant", "2023-science-s1-q36__full_correct",
    "2023-science-s1-q36__incorrect", "2022-science-s1-q1__full_correct",
    "2022-science-s1-q1__incorrect", "2022-sst-s1-q7__full_correct",
    "2022-sst-s1-q7__incorrect", "2022-sst-s1-q7__irrelevant",
    "2023-sst-s2-q34__full_correct", "2023-sst-s2-q34__incorrect",
    "2023-science-s2-q38__full_correct", "2023-science-s2-q38__incorrect",
    "2024-english-s4-q1__full_correct",
)

EVALUATION_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["results"],
    "properties": {"results": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["question_id", "evaluations"],
        "properties": {
            "question_id": {"type": "string"},
            "evaluations": {"type": "array", "items": {
                "type": "object", "additionalProperties": False,
                "required": ["item", "awarded", "awarded_marks", "attempted", "evidence", "reason"],
                "properties": {
                    "item": {"type": "integer"}, "awarded": {"type": "boolean"},
                    "awarded_marks": {"type": ["number", "null"]},
                    "attempted": {"type": ["boolean", "null"]},
                    "evidence": {"type": ["string", "null"]}, "reason": {"type": "string"},
                },
            }},
        },
    }}},
}


def config():
    return {
        "version": CONFIG_VERSION, "provider": PROVIDER, "model": MODEL,
        "endpoint": ENDPOINT, "api_key_env": "GROQ_API_KEY",
        "quota_state": "data/quota_state_groq.json", "limits": LIMITS,
        "free_plan": "Groq Free Plan; no paid fallback; provider is authoritative hard stop",
        "temperature": 0, "reasoning_effort": "none", "reasoning_format": "hidden",
        "response_format": "strict_json_schema", "batch_size": 1,
        "output_caps": OUTPUT_CAPS, "timeout_seconds": 180, "max_retries": 0,
        "adaptive_output_policy": "smallest cap >= 384+48*item_count; otherwise largest within V7 ceiling and transmitted-prompt TPM budget",
        "evidence_policy": "attempted=true requires a nonempty verbatim candidate excerpt; every mark and response is V7 validated",
        "resume_policy": "checkpoint binding includes V7 job, candidate, rubric, prompt and request hashes; uncertain sends stop for explicit review",
        "v7_pin": "92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22",
        "judge_schema": marker.JUDGE_SCHEMA_VERSION,
        "scoring_engine": marker.SCORING_ENGINE_VERSION,
        "prompt_version": marker.PROMPT_VERSION,
        "pilot_case_ids": PILOT_CASE_IDS,
    }


CONFIG_SHA256 = prod.digest(config())
OUTPUT_ROOT = prod.ROOT / "data/grades/ea465_v7_alt_judge" / CONFIG_VERSION / CONFIG_SHA256


def pilot_cases(audit):
    rows = json.loads(prod.checked(CONTROL_PATH, CONTROL_SHA))
    by_id = {x["case_id"]: x for x in rows}
    if len(by_id) != len(rows):
        raise ValueError("duplicate controlled case id")
    cases = []
    for case_id in PILOT_CASE_IDS:
        x = by_id[case_id]
        qid = x["question_id"]
        if x.get("label_status") != "verified" or x.get("ambiguous_ground_truth") or x.get("human_review_required"):
            raise ValueError("pilot contains an unverified control")
        if x["max_marks"] != audit.schemes[qid]["marks"]:
            raise ValueError("pilot control rubric maximum mismatch")
        if objective(audit.questions[qid], audit.schemes[qid]):
            raise ValueError("objective scoring must not be sent to the AI judge")
        if qid in {"2022-maths-s3-q12", "2023-maths-s1-q32"}:
            raise ValueError("disputed figure control must remain excluded")
        cases.append(dict(case=x["case_id"], question_id=qid, answer=x["model_answer"],
                          expected=x["expected_marks"], max_marks=x["max_marks"],
                          control_sha256=prod.digest(x), rubric_sha256=prod.digest(audit.schemes[qid]),
                          label_status=x["label_status"], teacher_verified=True))
    if len(cases) != 20 or len({x["case"] for x in cases}) != 20:
        raise ValueError("pilot must have 20 unique verified cases")
    return cases


def request_body(prompt: str, max_completion_tokens: int):
    if max_completion_tokens not in OUTPUT_CAPS:
        raise ValueError("unsupported adaptive output cap")
    return {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        "max_completion_tokens": max_completion_tokens,
        "reasoning_effort": "none",
        "reasoning_format": "hidden",
        "stream": False,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "cbse_grade", "strict": True,
                            "schema": EVALUATION_SCHEMA},
        },
    }


def adaptive_cap(prompt: str, ceiling: int | None = None, item_count: int = 1):
    estimate = max(1, len(prompt) // 4)
    output_need = 384 + 48 * max(1, int(item_count))
    available = [cap for cap in reversed(OUTPUT_CAPS)
                 if (ceiling is None or cap <= ceiling) and estimate + cap <= LIMITS["tpm"]]
    adequate = [cap for cap in available if cap >= output_need]
    if adequate:
        cap = min(adequate)
        return cap, estimate + cap
    if available:
        # When the pinned V7 cap is below the heuristic, honor its ceiling and
        # let the strict finish-reason validator reject any genuinely truncated output.
        cap = max(available)
        return cap, estimate + cap
    return None, None


def validate_response(response, prompt_case_id, items, answer):
    if not isinstance(response, dict) or response.get("error"):
        raise ValueError("provider_error")
    if response.get("model") != MODEL or len(response.get("choices", [])) != 1:
        raise ValueError("judge_identity")
    choice = response["choices"][0]
    if choice.get("finish_reason") != "stop":
        raise ValueError("incomplete_response")
    content = choice.get("message", {}).get("content")
    if not isinstance(content, str) or not content:
        raise ValueError("empty_or_malformed_response")
    parsed = marker.parse_batch_judge_response(content, [prompt_case_id], {prompt_case_id: items})
    evaluations = parsed[prompt_case_id]
    for ev in evaluations:
        evidence = ev.get("evidence")
        if ev.get("attempted") is True and not evidence:
            raise ValueError("missing_attempt_evidence")
        if evidence and (not isinstance(evidence, str) or evidence not in answer):
            raise ValueError("unmatched_verbatim_evidence")
    return evaluations


def write_new(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as f:
            f.write(data)
    except FileExistsError:
        if path.read_bytes() != data:
            raise ValueError(f"refusing to overwrite an existing alternative-judge artifact: {path}")


def prepare_artifacts(audit):
    """Create immutable config and teacher-verified pilot manifest offline."""
    cases = pilot_cases(audit)
    config_path = OUTPUT_ROOT / "judge_config.json"
    manifest_path = OUTPUT_ROOT / "pilot_manifest.json"
    runbook_path = OUTPUT_ROOT / "RUNBOOK.md"
    write_new(config_path, json.dumps(config(), indent=2).encode())
    write_new(manifest_path, json.dumps({"config_sha256": CONFIG_SHA256,
        "control_source_sha256": CONTROL_SHA, "count": len(cases), "cases": cases,
        "coverage": {"subjects": ["maths", "science", "sst", "english"],
                     "partial_credit_controls": 0, "internal_choice_controls": 1,
                     "long_answer_controls": 1, "incorrect_or_irrelevant_controls": 11,
                     "figure_controls": 0},
        "production_gate_note": "No teacher-verified partial-credit gold case exists in this control source. Supervisor approval must explicitly accept this pilot coverage gap or attach an approved extension before production.",
        "note": "Teacher-verified labels; no live requests; all selected controls are nonblank."},
        indent=2, ensure_ascii=False).encode())
    runbook = f'''# EA-465 isolated Groq Qwen route

Configuration SHA-256: `{CONFIG_SHA256}`  
Source: pinned V7 `{config()["v7_pin"]}`  
Output root: `data/grades/ea465_v7_alt_judge/{CONFIG_VERSION}/{CONFIG_SHA256}`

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
if (-not $org) {{ $org = $env:GROQ_ACCOUNT_ID }}
if (-not $env:GROQ_API_KEY -or -not $org) {{ throw 'Set GROQ_API_KEY and GROQ_ORG or GROQ_ACCOUNT_ID first' }}
$orgHash = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($org))).ToLowerInvariant()
$pilotApproval = 'data/approvals/ea465_groq_qwen38_pilot.json'
New-Item -ItemType Directory -Force (Split-Path $pilotApproval) | Out-Null
@{{ approved=$true; scope='pilot'; config_sha256='{CONFIG_SHA256}'; account_tier='free'; paid_fallback_disabled=$true; org_fingerprint_sha256=$orgHash; limits=@{{ rpm=10; tpm=8000; rpd=100; tpd=200000 }} }} | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $pilotApproval -Encoding ascii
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
@{{ approved=$true; scope='production'; config_sha256='{CONFIG_SHA256}'; account_tier='free'; paid_fallback_disabled=$true; org_fingerprint_sha256=$orgHash; limits=@{{ rpm=10; tpm=8000; rpd=100; tpd=200000 }}; accepted_coverage_gaps=@('partial_credit') }} | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $productionApproval -Encoding ascii
python -B ea465_live.py main --provider groq --live --confirm-free-tier --approval-file $productionApproval
python -B ea465_live.py heldout --provider groq --live --confirm-free-tier --approval-file $productionApproval
```

The main and 2026 held-out phases use separate output/checkpoint directories. Resume by rerunning the same phase command. If a process stopped with an in-flight receipt, inspect it first; only then append `--retry-interrupted` to explicitly retry that uncertain request. Do not reset quotas.

The provider free plan allows at most 100 requests/day and 200,000 tokens/day. Current V7 prompts estimate 21,640,456 input tokens for 10,951 dispatchable jobs (two remain deferred), so the theoretical lower bound is 108.2 days from input tokens alone. At 256–512 completion tokens per job, planning estimates are 122–136 days. These are quota estimates, not measured throughput. Groq lists ~450+ generated tokens/second; account load, retries and actual output usage can extend completion.
'''
    write_new(runbook_path, runbook.encode())
    return config_path, manifest_path, runbook_path

