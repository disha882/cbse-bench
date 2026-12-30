"""Shared read-only progress aggregation for CBSE-Bench dashboards and monitors.

This module does not make API calls and does not modify any run files.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"

try:
    import migration_utils as _mu
except Exception:
    _mu = None

ELIGIBLE_TOTAL = 1670
ALL_MODELS_TOTAL = 16700
PRODUCTION_PHASE_MODELS = [
    "gemini-3.5-flash-lite",
    "gpt-oss-120b",
    "gpt-oss-20b",
    "mistral-small-3.1",
    "llama-4-scout",
]
PRODUCTION_PHASE_TOTAL = len(PRODUCTION_PHASE_MODELS) * 487  # 2435
HELDOUT_TOTAL = 330
FULL_BENCHMARK_TOTAL = 1670
PRODUCTION_EVAL_BATCH_SIZE = 5
PRODUCTION_EVAL_JUDGE_MODEL = "z-ai/glm-5.3-flash"
PRODUCTION_EVAL_JUDGE_PROVIDER = "nvidia"

BLOCKED_REASONS = {
    "daily_quota_exhausted",
    "budget_exceeded",
    "local_quota_exhausted",
    "consecutive_provider_failures",
    "permanent_judge_error",
    "upstream_rate_limited",
    "upstream_shared_pool",
}


def _read_json(path: Path, retries: int = 3) -> Optional[Any]:
    for _ in range(retries):
        try:
            if path.exists():
                return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            time.sleep(0.1)
    return None


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not path.exists():
        return out
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    except Exception:
        return out
    return out


def _eligible_ids(root: Path = ROOT) -> Set[str]:
    root = Path(root)
    if _mu is not None:
        try:
            return set(_mu.eligible_question_ids(root))
        except Exception:
            pass
    rows = _read_jsonl(root / "data" / "benchmark" / "v3_full2000" / "benchmark.jsonl")
    all_ids = {r.get("id") for r in rows if r.get("id")}
    reserved = {r.get("id") for r in rows if r.get("id") and r.get("year") == 2026}
    return all_ids - reserved


def _v2_main_ids(root: Path = ROOT) -> Set[str]:
    root = Path(root)
    return {r.get("id") for r in _read_jsonl(root / "data" / "benchmark" / "v2_main" / "benchmark.jsonl") if r.get("id")}


def _is_truncated(record: Dict[str, Any]) -> bool:
    if _mu is not None:
        try:
            return bool(_mu.is_truncated_answer(record))
        except Exception:
            pass
    if not isinstance(record, dict):
        return False
    if str(record.get("status") or "").lower() == "truncated":
        return True
    fr = str(record.get("finish_reason") or "").lower()
    return fr in ("length", "max_tokens", "maxtokens", "max_output_tokens")


def _dedup(records: List[Dict[str, Any]], allowed: Set[str]) -> Dict[str, Dict[str, Any]]:
    if _mu is not None:
        try:
            return dict(_mu.deduplicate_answers(records, allowed))
        except Exception:
            pass
    by_q: Dict[str, Dict[str, Any]] = {}
    for rec in records:
        qid = rec.get("question_id") or rec.get("id")
        if not qid or qid not in allowed:
            continue
        existing = by_q.get(qid)
        if existing is None:
            by_q[qid] = rec
        elif rec.get("status") == "success" and existing.get("status") != "success":
            by_q[qid] = rec
        elif rec.get("status") == existing.get("status") == "success":
            if (rec.get("timestamp") or "") > (existing.get("timestamp") or ""):
                by_q[qid] = rec
        elif rec.get("status") == existing.get("status") and (rec.get("timestamp") or "") > (existing.get("timestamp") or ""):
            by_q[qid] = rec
    return by_q


def unregistered_recovery_dirs(root: Path = ROOT) -> List[str]:
    root = Path(root)
    registered = {
        str(Path(spec.get("recovery_dir")))
        for spec in RECOVERY_SPECS.values()
        if spec.get("recovery_dir")
    }
    out = []
    runs_dir = root / "data" / "runs"
    if runs_dir.exists():
        for p in runs_dir.rglob("*recovery*"):
            if p.is_dir() and (p / "answers.jsonl").exists() and str(p) not in registered:
                out.append(str(p.relative_to(root)))
    return sorted(set(out))


def _is_active(run_dir: Path) -> bool:
    if _mu is not None:
        try:
            return bool(_mu.is_active_run(run_dir))
        except Exception:
            pass
    lock = run_dir / "run.lock"
    if lock.exists():
        try:
            lock_data = json.loads(lock.read_text(encoding="utf-8"))
            pid = lock_data.get("pid")
            if pid is not None:
                try:
                    import os
                    os.kill(int(pid), 0)
                    return True
                except Exception:
                    pass
        except Exception:
            pass
    manifest = _read_json(run_dir / "run_manifest.json") or {}
    if manifest.get("finished_at") is None and manifest.get("stopped_reason") is None:
        return True
    return False


RECOVERY_SPECS: Dict[str, Dict[str, Any]] = {
    "meta-muse-ember-final-16384": {
        "model_key": "meta-muse-ember",
        "model_id": "meta/muse-ember-1.1:free",
        "recovery_dir": ROOT / "scratchpad" / "recovery_meta_final_16384",
        "diagnostic_dir": None,
        "expected_manifest": {
            "model": "meta/muse-ember-1.1:free",
            "reasoning_effort": None,
            "thinking_level": None,
            "max_output_tokens": 16384,
        },
    },
    "meta-muse-ember": {
        "model_key": "meta-muse-ember",
        "model_id": "meta/muse-ember-1.1:free",
        "recovery_dir": ROOT / "scratchpad" / "recovery_meta_auto_route",
        "diagnostic_dir": ROOT / "scratchpad" / "diag_muse_auto_route",
        "expected_manifest": {
            "model": "meta/muse-ember-1.1:free",
            "reasoning_effort": None,
            "thinking_level": None,
        },
    },
    "glm-4.7-flash": {
        "model_key": "glm-4.7-flash",
        "model_id": "@cf/zai-org/glm-4.7-flash",
        "recovery_dir": ROOT / "scratchpad" / "recovery_glm_4096_no_thinking",
        "diagnostic_dir": ROOT / "scratchpad" / "diag_glm_4096_no_thinking",
        "expected_manifest": {
            "model": "@cf/zai-org/glm-4.7-flash",
            "reasoning_effort": "none",
            "thinking_level": None,
        },
    },
    "gemma-4-26b": {
        "model_key": "gemma-4-26b",
        "model_id": "gemma-4-26b-a4b-it",
        "recovery_dir": ROOT / "scratchpad" / "recovery_gemma_minimal",
        "diagnostic_dir": ROOT / "scratchpad" / "diag_gemma_minimal",
        "expected_manifest": {
            "model": "gemma-4-26b-a4b-it",
            "reasoning_effort": None,
            "thinking_level": "minimal",
        },
    },
    "gemma-4-26b-full2000-minimal": {
        "model_key": "gemma-4-26b",
        "model_id": "gemma-4-26b-a4b-it",
        "recovery_dir": ROOT / "data" / "runs" / "gemini-gemma-4-26b-a4b-it" / "full2000_recovery_minimal",
        "diagnostic_dir": None,
        "expected_manifest": {
            "model": "gemma-4-26b-a4b-it",
            "provider": "gemini",
            "benchmark_hash": "726015f7cce0d23761d6f803f386ca64384a0f6f4bd80908e4a8fa3ff8cf7596",
            "reasoning_effort": None,
            "thinking_level": "minimal",
            "max_output_tokens": 8192,
        },
    },
    "gemma-4-26b-cloudflare": {
        "model_key": "gemma-4-26b",
        "model_id": "@cf/google/gemma-4-26b-a4b-it",
        "recovery_dir": ROOT / "scratchpad" / "recovery_gemma_cloudflare",
        "diagnostic_dir": None,
        "expected_manifest": {
            "model": "@cf/google/gemma-4-26b-a4b-it",
            "reasoning_effort": None,
            "thinking_level": None,
        },
    },
    "gemma-4-26b-openrouter": {
        "model_key": "gemma-4-26b",
        "model_id": "google/gemma-4-26b-a4b-it:free",
        "recovery_dir": ROOT / "scratchpad" / "recovery_gemma_openrouter",
        "diagnostic_dir": None,
        "expected_manifest": {
            "model": "google/gemma-4-26b-a4b-it:free",
            "reasoning_effort": None,
            "thinking_level": None,
        },
    },
}


def _registry_models(root: Path = ROOT) -> List[Dict[str, Any]]:
    root = Path(root)
    reg = _read_json(root / "data" / "project_tracking" / "model_registry.json") or {}
    out = []
    for m in reg.get("models", []):
        out.append({
            "key": m.get("key"),
            "name": m.get("name"),
            "platform": m.get("platform"),
            "model_id": m.get("model_id"),
            "canonical_run_dir": root / m.get("canonical_run_dir", ""),
            "canonical_run": m.get("canonical_run", ""),
        })
    return out


def _canonical_merged_answers(model: Dict[str, Any], eligible: Set[str]) -> Dict[str, Dict[str, Any]]:
    run_dir = model["canonical_run_dir"] / model["canonical_run"]
    answers = _read_jsonl(run_dir / "answers.jsonl")
    model_id = model.get("model_id")
    filtered = [a for a in answers if (a.get("model_id") is None or a.get("model_id") == model_id)]
    return _dedup(filtered, eligible)


def _recovery_answer_files(spec: Dict[str, Any]) -> List[Tuple[str, Path]]:
    files = []
    for label, key in (("recovery", "recovery_dir"), ("diagnostic", "diagnostic_dir")):
        d = spec.get(key)
        if isinstance(d, Path):
            p = d / "answers.jsonl"
            if p.exists():
                files.append((label, p))
    return files


def recovery_specs_for(model_key: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for spec in RECOVERY_SPECS.values():
        key = spec.get("model_key")
        if key is None:
            # Backwards compatibility for specs without an explicit model key.
            key = next((k for k, v in RECOVERY_SPECS.items() if v is spec), None)
        if key == model_key:
            out.append(spec)
    return out


def _validate_recovery_spec(spec: Dict[str, Any], eligible: Set[str]) -> Tuple[Set[str], int, int, List[str], bool]:
    """Return (success_ids, failure_count, truncated_count, issues, active)."""
    success_ids: Set[str] = set()
    failure_count = 0
    truncated_count = 0
    issues: List[str] = []
    active = False
    model_id = spec.get("model_id")
    expected = spec.get("expected_manifest", {})
    dirs = []
    if spec.get("recovery_dir"):
        dirs.append(("recovery", spec["recovery_dir"]))
    if spec.get("diagnostic_dir"):
        dirs.append(("diagnostic", spec["diagnostic_dir"]))
    for label, d in dirs:
        d = Path(d)
        if not d.exists():
            continue
        if _is_active(d):
            active = True
        manifest = _read_json(d / "run_manifest.json") or {}
        # Manifest model identity.
        if expected.get("model") and manifest.get("model") not in (None, expected.get("model")):
            issues.append(f"{label}: manifest model {manifest.get('model')} != {expected.get('model')}")
        if expected.get("provider") and manifest.get("provider") != expected.get("provider"):
            issues.append(f"{label}: manifest provider {manifest.get('provider')} != {expected.get('provider')}")
        if expected.get("benchmark_hash") and manifest.get("benchmark_hash") != expected.get("benchmark_hash"):
            issues.append(f"{label}: benchmark hash {manifest.get('benchmark_hash')} != {expected.get('benchmark_hash')}")
        if expected.get("reasoning_effort") is not None and manifest.get("reasoning_effort") not in (None, expected.get("reasoning_effort")):
            issues.append(f"{label}: reasoning_effort {manifest.get('reasoning_effort')} != {expected.get('reasoning_effort')}")
        if expected.get("thinking_level") is not None and manifest.get("thinking_level") not in (None, expected.get("thinking_level")):
            issues.append(f"{label}: thinking_level {manifest.get('thinking_level')} != {expected.get('thinking_level')}")
        if expected.get("max_output_tokens") is not None and manifest.get("max_output_tokens") not in (None, expected.get("max_output_tokens")):
            issues.append(f"{label}: max_output_tokens {manifest.get('max_output_tokens')} != {expected.get('max_output_tokens')}")
        for rec in _read_jsonl(d / "answers.jsonl"):
            qid = rec.get("question_id") or rec.get("id")
            if not qid:
                continue
            if qid not in eligible:
                issues.append(f"{label}: ineligible or reserved id {qid}")
                continue
            if model_id and rec.get("model_id") not in (None, model_id):
                issues.append(f"{label}: model identity mismatch for {qid}")
                continue
            # Provenance: generation config in answer record.
            mc = rec.get("model_config") or {}
            if expected.get("provider") and (rec.get("provider") != expected.get("provider") or mc.get("provider") != expected.get("provider")):
                issues.append(f"{label}: answer provider mismatch for {qid}")
                continue
            if expected.get("reasoning_effort") is not None and mc.get("reasoning_effort") not in (None, expected.get("reasoning_effort")):
                issues.append(f"{label}: answer reasoning_effort mismatch for {qid}")
                continue
            if expected.get("thinking_level") is not None and mc.get("thinking_level") not in (None, expected.get("thinking_level")):
                issues.append(f"{label}: answer thinking_level mismatch for {qid}")
                continue
            if expected.get("max_output_tokens") is not None and mc.get("max_output_tokens") not in (None, expected.get("max_output_tokens")):
                issues.append(f"{label}: answer max_output_tokens mismatch for {qid}")
                continue
            status = str(rec.get("status") or "").lower()
            if status == "success":
                success_ids.add(qid)
            else:
                failure_count += 1
            if _is_truncated(rec):
                truncated_count += 1
    # De-duplicate issue list while preserving order.
    seen = set()
    unique_issues = []
    for issue in issues:
        if issue in seen:
            continue
        seen.add(issue)
        unique_issues.append(issue)
    # Only keep a bounded number of issues for display.
    return success_ids, failure_count, truncated_count, unique_issues[:20], active


def _status_for_model(canonical_success: int, combined_success: int, canonical_active: bool, recovery_active: bool, stopped_reason: Optional[str]) -> str:
    if combined_success >= ELIGIBLE_TOTAL:
        return "COMPLETE"
    if recovery_active:
        return "RECOVERING"
    if canonical_active:
        return "ACTIVE"
    if stopped_reason in BLOCKED_REASONS:
        return "BLOCKED"
    return "PARTIAL"


def build_progress() -> List[Dict[str, Any]]:
    eligible = _eligible_ids()
    initial_ids = _v2_main_ids()
    rows: List[Dict[str, Any]] = []
    for model in _registry_models():
        key = model["key"]
        if not key:
            continue
        canonical_map = _canonical_merged_answers(model, eligible)
        canonical_success_ids = {qid for qid, rec in canonical_map.items() if str(rec.get("status") or "").lower() == "success"}
        canonical_success = len(canonical_success_ids)
        initial_success = len(canonical_success_ids & initial_ids)
        additional_success = len(canonical_success_ids - initial_ids)
        canonical_failed = sum(1 for rec in canonical_map.values() if str(rec.get("status") or "").lower() != "success")
        canonical_truncated = sum(1 for rec in canonical_map.values() if _is_truncated(rec))
        canonical_missing = len(eligible - set(canonical_map))
        run_dir = model["canonical_run_dir"] / model["canonical_run"]
        canonical_active = _is_active(run_dir)
        manifest = _read_json(run_dir / "run_manifest.json") or {}
        stopped_reason = manifest.get("stopped_reason")

        specs = recovery_specs_for(key)
        if specs:
            recovery_success_ids = set()
            recovery_failed = 0
            recovery_truncated = 0
            issues = []
            recovery_active = False
            reference_upstream = _generation_config_upstream(manifest)
            route_mismatch = False
            for spec in specs:
                ids, failed, truncated, spec_issues, active = _validate_recovery_spec(spec, eligible)
                recovery_failed += failed
                recovery_truncated += truncated
                issues.extend(spec_issues)
                recovery_active = recovery_active or active
                # Preserve an explicitly configured upstream route per recovery spec.
                spec_route_ok = True
                if reference_upstream is not None:
                    for label, dkey in (("recovery", "recovery_dir"), ("diagnostic", "diagnostic_dir")):
                        d = spec.get(dkey)
                        if not d or not Path(d).exists():
                            continue
                        rm = _read_json(Path(d) / "run_manifest.json") or {}
                        rc = _read_json(Path(d) / "checkpoint.json") or {}
                        upstream = _generation_config_upstream(rm) or _generation_config_upstream(rc)
                        if upstream != reference_upstream and rm.get("upstream_route_migrated") is not True:
                            spec_route_ok = False
                            break
                if spec_route_ok:
                    recovery_success_ids |= ids
                else:
                    route_mismatch = True
            provenance_ok = (len(issues) == 0) and not route_mismatch
            if route_mismatch:
                issues = list(issues) + ["recovery: upstream route mismatch"]
        else:
            recovery_success_ids = set()
            recovery_failed = 0
            recovery_truncated = 0
            issues = []
            recovery_active = False
            provenance_ok = True

        reference_config = manifest if isinstance(manifest, dict) else {}
        supplemental_ids, supplemental_issues = _supplemental_cross_run_success_ids(
            model.get("model_id"), ROOT, eligible, (_mu.V3_HASH if _mu is not None else None), reference_config, False,
        )
        if supplemental_issues:
            issues = list(issues) + supplemental_issues
        recovery_success = len(recovery_success_ids)
        recovery_new_success = len(recovery_success_ids - canonical_success_ids)
        combined_success_ids = canonical_success_ids | recovery_success_ids | supplemental_ids
        combined_success = len(combined_success_ids)
        combined_remaining = len(eligible - combined_success_ids)
        completion = round(100.0 * combined_success / len(eligible), 1) if eligible else 0.0
        status = _status_for_model(canonical_success, combined_success, canonical_active, recovery_active, stopped_reason)

        rows.append({
            "key": key,
            "name": model.get("name"),
            "platform": model.get("platform"),
            "initial_success": initial_success,
            "additional_success": additional_success,
            "canonical_success": canonical_success,
            "canonical_failed": canonical_failed,
            "canonical_truncated": canonical_truncated,
            "canonical_missing": canonical_missing,
            "recovery_success": recovery_success,
            "recovery_new_success": recovery_new_success,
            "recovery_failed": recovery_failed,
            "recovery_truncated": recovery_truncated,
            "cross_run_success": len(supplemental_ids),
            "combined_success": combined_success,
            "combined_remaining": combined_remaining,
            "completion_pct": completion,
            "status": status,
            "canonical_active": canonical_active,
            "recovery_active": recovery_active,
            "provenance_ok": provenance_ok,
            "provenance_issues": issues,
            "stopped_reason": stopped_reason,
            "run_dir": str(run_dir),
        })
    return rows


def progress_by_key() -> Dict[str, Dict[str, Any]]:
    return {r["key"]: r for r in build_progress()}


def judge_platform(judge_model: Optional[str]) -> str:
    if not judge_model:
        return "Unknown"
    j = str(judge_model).lower()
    if "gemini" in j:
        return "Google AI Studio"
    if "glm" in j or "z-ai" in j:
        return "NVIDIA NIM"
    if "kimi" in j or "moonshot" in j:
        return "NVIDIA NIM"
    if "mistral" in j:
        return "NVIDIA NIM"
    if "gpt-oss" in j:
        return "Groq"
    return "Unknown"


def _eval_run_dirs() -> List[Path]:
    grade_root = DATA / "grades"
    out = []
    for scores_path in sorted(grade_root.glob("**/scores.jsonl")):
        if any(tok in str(scores_path).lower() for tok in ("backup", "before_recovery", "mock")):
            continue
        out.append(scores_path)
    return out


def eval_progress() -> List[Dict[str, Any]]:
    runs = []
    for scores_path in _eval_run_dirs():
        run_dir = scores_path.parent
        manifest = _read_json(run_dir / "run_manifest.json") or {}
        ckpt = _read_json(run_dir / "checkpoint.json") or {}
        records = _read_jsonl(scores_path)
        judge_model = manifest.get("judge_model") or (records[0].get("judge_model_id") if records else None)
        runs.append({
            "run_dir": str(run_dir.relative_to(ROOT)),
            "judge_model": judge_model,
            "judge_platform": judge_platform(judge_model),
            "evaluated_model": manifest.get("evaluated_model") or (records[0].get("evaluated_model_id") if records else None),
            "records": len(records),
            "valid": sum(1 for r in records if r.get("counts_toward_performance") is True),
            "failed": sum(1 for r in records if r.get("review_status") in ("judge_error", "invalid_judge_response")),
            "invalid": sum(1 for r in records if r.get("review_status") == "invalid_judge_response"),
            "manual_review": sum(1 for r in records if r.get("review_status") == "manual_review"),
            "missing": max(0, (manifest.get("total_cases") or len(ckpt.get("completed", [])) or len(records)) - len(records)),
            "tokens": ckpt.get("cumulative_tokens") or manifest.get("cumulative_tokens"),
            "cost": ckpt.get("cumulative_cost_usd") or manifest.get("cumulative_cost_usd"),
            "timeout_errors": manifest.get("timeout_errors", 0),
            "retry_attempts": manifest.get("retry_attempts", 0),
            "stopped_reason": manifest.get("stopped_reason"),
            "finished_at": manifest.get("finished_at"),
        })
    return runs


def production_eval_coverage() -> Dict[str, Any]:
    total_target = PRODUCTION_PHASE_TOTAL
    completed_runs = 0
    records = 0
    valid = 0
    for key in PRODUCTION_PHASE_MODELS:
        run_dir = DATA / "grades" / "glm-5.3-flash" / f"{key}_initial"
        scores_path = run_dir / "scores.jsonl"
        if not scores_path.exists():
            continue
        completed_runs += 1
        rows = _read_jsonl(scores_path)
        records += len(rows)
        valid += sum(1 for r in rows if r.get("counts_toward_performance") is True)
    coverage_pct = round(100.0 * records / total_target, 1) if total_target else 0.0
    return {
        "phase_models": PRODUCTION_PHASE_MODELS,
        "completed_runs": completed_runs,
        "expected_runs": len(PRODUCTION_PHASE_MODELS),
        "records": records,
        "valid": valid,
        "target": total_target,
        "coverage_pct": coverage_pct,
    }


def _canonical_model_keys() -> List[str]:
    return [
        "gemini-3.5-flash-lite",
        "gpt-oss-120b",
        "gpt-oss-20b",
        "mistral-small-3.1",
        "llama-4-scout",
        "meta-muse-ember",
        "gemma-4-26b",
        "glm-4.7-flash",
        "nemotron-lightning",
        "minimax-m3.1-flash",
    ]


def heldout_eval_coverage() -> Dict[str, Any]:
    """Coverage of GLM 5.3 Flash grades on the 2026 held-out benchmark (330 per model)."""
    completed_runs = 0
    records = 0
    valid = 0
    failed = 0
    manual_review = 0
    for key in _canonical_model_keys():
        run_dir = DATA / "grades" / "glm-5.3-flash" / f"{key}_heldout"
        scores_path = run_dir / "scores.jsonl"
        if not scores_path.exists():
            continue
        completed_runs += 1
        rows = _read_jsonl(scores_path)
        records += len(rows)
        valid += sum(1 for r in rows if r.get("counts_toward_performance") is True)
        failed += sum(1 for r in rows if r.get("review_status") in ("judge_error", "invalid_judge_response"))
        manual_review += sum(1 for r in rows if r.get("review_status") == "manual_review")
    target = len(_canonical_model_keys()) * HELDOUT_TOTAL
    coverage_pct = round(100.0 * records / target, 1) if target else 0.0
    return {
        "phase_models": _canonical_model_keys(),
        "completed_runs": completed_runs,
        "expected_runs": len(_canonical_model_keys()),
        "records": records,
        "valid": valid,
        "failed": failed,
        "manual_review": manual_review,
        "target": target,
        "per_model_target": HELDOUT_TOTAL,
        "coverage_pct": coverage_pct,
    }


def production_eval_workload() -> Dict[str, Any]:
    """Total expected scorable workload and estimated API usage for the remaining pipeline."""
    models = _canonical_model_keys()
    main_questions = FULL_BENCHMARK_TOTAL  # 2022-2025 eligible
    heldout_questions = HELDOUT_TOTAL  # 2026 held-out
    per_model = main_questions + heldout_questions
    total_questions = len(models) * per_model
    batch_size = PRODUCTION_EVAL_BATCH_SIZE
    estimated_batches = (per_model + batch_size - 1) // batch_size
    estimated_api_calls = len(models) * estimated_batches
    # Rough token estimate: ~1500 prompt + 400 completion per call.
    estimated_tokens = estimated_api_calls * 1900
    return {
        "judge_model": PRODUCTION_EVAL_JUDGE_MODEL,
        "judge_provider": PRODUCTION_EVAL_JUDGE_PROVIDER,
        "models": models,
        "model_count": len(models),
        "main_questions_per_model": main_questions,
        "heldout_questions_per_model": heldout_questions,
        "questions_per_model": per_model,
        "total_scorable_questions": total_questions,
        "batch_size": batch_size,
        "estimated_batches_per_model": estimated_batches,
        "estimated_api_calls": estimated_api_calls,
        "estimated_tokens": estimated_tokens,
        "free_tier_enforced": True,
        "duplicate_process_prevention": True,
        "shared_quota_coordination": True,
    }


def production_eval_pipeline() -> Dict[str, Any]:
    """Comprehensive summary of the production evaluation pipeline preparation."""
    return {
        "judge_model": PRODUCTION_EVAL_JUDGE_MODEL,
        "judge_provider": PRODUCTION_EVAL_JUDGE_PROVIDER,
        "platform": "NVIDIA NIM",
        "primary_phase": production_eval_coverage(),
        "heldout_phase": heldout_eval_coverage(),
        "workload": production_eval_workload(),
        "reuse_rules": [
            "question_id match",
            "candidate answer match",
            "marking scheme match",
            "evaluator configuration match",
        ],
        "exclusions": [
            "invalid grades",
            "mock grades",
            "duplicate grades",
            "unresolved grades",
        ],
        "separate_reporting": ["diagram cases", "manual-review cases"],
        "offline_only": True,
    }


production_eval_pipeline_summary = production_eval_pipeline
production_evaluation_pipeline = production_eval_pipeline
heldout_eval_progress = heldout_eval_coverage


def dynamic_task_status() -> List[Dict[str, Any]]:
    progress = progress_by_key()
    cov = production_eval_coverage()
    tasks = []
    meta = progress.get("meta-muse-ember", {})
    tasks.append({"id": "T1", "task": "Meta generation interrupted at %d/1670; verify and resume" % meta.get("combined_success", 1385), "status": "completed" if meta.get("combined_success", 0) >= ELIGIBLE_TOTAL else "in_progress", "priority": "high"})
    mistral = progress.get("mistral-small-3.1", {})
    tasks.append({"id": "T2", "task": "Mistral resume for missing questions", "status": "completed" if mistral.get("combined_success", 0) >= ELIGIBLE_TOTAL else "in_progress", "priority": "high"})
    minimax = progress.get("minimax-m3.1-flash", {})
    if minimax.get("canonical_active") or minimax.get("recovery_active"):
        minimax_status = "in_progress"
    elif minimax.get("combined_success", 0) >= ELIGIBLE_TOTAL:
        minimax_status = "completed"
    else:
        minimax_status = "in_progress"
    tasks.append({"id": "T3", "task": "MiniMax retry with --request-timeout 120", "status": minimax_status, "priority": "high"})
    tasks.append({"id": "T4", "task": "Controlled V5 GLM evaluation", "status": "completed", "priority": "medium"})
    tasks.append({"id": "T5", "task": "Human grading remaining 48 cases", "status": "pending", "priority": "medium"})
    if cov["records"] >= cov["target"]:
        t6_status = "completed"
    elif cov["records"] > 0:
        t6_status = "in_progress"
    else:
        t6_status = "pending"
    tasks.append({"id": "T6", "task": "Production GLM 5.3 Flash grading (5 models)", "status": t6_status, "priority": "medium"})
    tasks.append({"id": "T7", "task": "Project tracking system", "status": "completed", "priority": "high"})
    tasks.append({"id": "T8", "task": "Pre-existing test_dataset_separation failure", "status": "blocked", "priority": "low"})
    return tasks


def _find_recovery_spec(model_id: str, root: Path = ROOT) -> Optional[Dict[str, Any]]:
    root = Path(root)
    # RECOVERY_SPECS uses ROOT paths; only use when root is the project root.
    if Path(root).resolve() != Path(ROOT).resolve():
        return None
    for spec in RECOVERY_SPECS.values():
        if spec.get("model_id") == model_id:
            return spec
    return None


def _model_registry_entry(model_id: str, root: Path = ROOT) -> Optional[Dict[str, Any]]:
    for model in _registry_models(root):
        if model.get("model_id") == model_id:
            return model
    return None


def _is_excluded_run_path(path: Path) -> bool:
    s = str(path).lower().replace("\\", "/")
    return any(tok in s for tok in ("backup", "before_recovery", "mock", "pilot", "controlled", "recovery", "consistency"))


def _generation_config_upstream(config: Optional[Dict[str, Any]]) -> Optional[str]:
    if not isinstance(config, dict):
        return None
    cfg = config.get("generation_config") if isinstance(config.get("generation_config"), dict) else config
    if not isinstance(cfg, dict):
        return None
    value = cfg.get("openrouter_upstream_provider")
    if value is None:
        return None
    return str(value).strip().lower() or None


def _supplemental_cross_run_success_ids(
    model_id: str,
    root: Path,
    eligible: Set[str],
    benchmark_hash: Optional[str],
    reference_config: Optional[Dict[str, Any]] = None,
    allow_route_change: bool = False,
) -> Tuple[Set[str], List[str]]:
    """Return successes from verified cross-run output directories."""
    root = Path(root)
    result: Set[str] = set()
    issues: List[str] = []
    reference_upstream = _generation_config_upstream(reference_config)
    for answers_path in sorted((root / "data" / "runs").glob("**/answers.jsonl")):
        if _is_excluded_run_path(answers_path):
            continue
        run_dir = answers_path.parent
        manifest = _read_json(run_dir / "run_manifest.json") or {}
        checkpoint = _read_json(run_dir / "checkpoint.json") or {}
        if manifest.get("cross_run_resume") is not True:
            continue
        if manifest.get("mock") is True:
            continue
        if (manifest.get("model") or checkpoint.get("model")) != model_id:
            continue
        manifest_hash = manifest.get("benchmark_hash") or checkpoint.get("benchmark_hash")
        if benchmark_hash:
            allowed_hashes = {benchmark_hash}
            if _mu is not None:
                allowed_hashes.add(_mu.V3_HASH)
            if manifest_hash is None or manifest_hash not in allowed_hashes:
                issues.append("cross-run: benchmark hash mismatch in %s" % run_dir)
                continue
        source_upstream = _generation_config_upstream(manifest) or _generation_config_upstream(checkpoint)
        if (not allow_route_change and reference_upstream is not None
                and source_upstream not in (None, reference_upstream)
                and manifest.get("upstream_route_migrated") is not True):
            issues.append("cross-run: upstream route mismatch in %s" % run_dir)
            continue
        answers = _read_jsonl(answers_path)
        filtered: List[Dict[str, Any]] = []
        for rec in answers:
            qid = rec.get("question_id") or rec.get("id")
            if not qid or qid not in eligible:
                continue
            if rec.get("model_id") not in (None, model_id):
                continue
            if (not allow_route_change and reference_upstream is not None):
                rec_upstream = _generation_config_upstream(rec.get("model_config") or {})
                if rec_upstream not in (None, reference_upstream):
                    continue
            filtered.append(rec)
        run_map = _dedup(filtered, eligible)
        result |= {qid for qid, rec in run_map.items() if str(rec.get("status") or "").lower() == "success"}
    return result, issues


def cross_run_resume_summary(
    model_id: str,
    provider: Optional[str] = None,
    root: Path = ROOT,
    eligible_ids: Optional[Set[str]] = None,
    benchmark_hash: Optional[str] = None,
    generation_config: Optional[Dict[str, Any]] = None,
    allow_route_change: bool = False,
) -> Dict[str, Any]:
    """Return a read-only summary of verified external successes for one model.

    External successes come only from the registered canonical run and the
    approved recovery/diagnostic runs for ``model_id``.  No files are changed.
    """
    root = Path(root)
    eligible = set(eligible_ids) if eligible_ids is not None else _eligible_ids(root)

    canonical_success_ids: Set[str] = set()
    recovery_success_ids: Set[str] = set()
    canonical_issues: List[str] = []
    recovery_issues: List[str] = []
    canonical_active = False
    recovery_active = False
    canonical_run_dir = None

    # Canonical run.
    model = _model_registry_entry(model_id, root)
    if model is not None:
        run_dir = model["canonical_run_dir"] / model["canonical_run"]
        canonical_run_dir = str(run_dir)
        canonical_active = _is_active(run_dir)
        manifest = _read_json(run_dir / "run_manifest.json") or {}
        checkpoint = _read_json(run_dir / "checkpoint.json") or {}
        global_issue = False
        if not run_dir.exists() or not (run_dir / "answers.jsonl").exists():
            canonical_issues.append("canonical: answers not found")
            global_issue = True
        if manifest.get("mock") is True:
            canonical_issues.append("canonical: mock run is not a benchmark success")
            global_issue = True
        manifest_hash = manifest.get("benchmark_hash") or checkpoint.get("benchmark_hash")
        if benchmark_hash and manifest_hash not in (None, benchmark_hash):
            canonical_issues.append(
                "canonical: benchmark hash %s != %s" % (manifest_hash, benchmark_hash)
            )
            global_issue = True
        manifest_model = manifest.get("model") or checkpoint.get("model")
        if manifest_model not in (None, model_id):
            canonical_issues.append("canonical: manifest model %s != %s" % (manifest_model, model_id))
            global_issue = True
        reference_upstream = _generation_config_upstream(generation_config)
        if reference_upstream is None:
            reference_upstream = _generation_config_upstream(manifest) or _generation_config_upstream(checkpoint)
        canonical_upstream = _generation_config_upstream(manifest) or _generation_config_upstream(checkpoint)
        if (not allow_route_change and reference_upstream is not None
                and canonical_upstream != reference_upstream):
            canonical_issues.append("canonical: upstream route %s != %s" % (canonical_upstream, reference_upstream))
            global_issue = True
        if not global_issue:
            answers = _read_jsonl(run_dir / "answers.jsonl")
            filtered: List[Dict[str, Any]] = []
            for rec in answers:
                qid = rec.get("question_id") or rec.get("id")
                if not qid:
                    continue
                if qid not in eligible:
                    canonical_issues.append("canonical: ineligible or reserved id %s" % qid)
                    continue
                if rec.get("model_id") not in (None, model_id):
                    canonical_issues.append("canonical: model identity mismatch for %s" % qid)
                    continue
                filtered.append(rec)
            canonical_map = _dedup(filtered, eligible)
            canonical_success_ids = {
                qid for qid, rec in canonical_map.items()
                if str(rec.get("status") or "").lower() == "success"
            }

    # Approved recovery / diagnostic runs.
    specs = []
    found_spec = _find_recovery_spec(model_id, root)
    if found_spec is not None:
        specs = [found_spec]
    # Include all registered recovery specs for this model when using the project root.
    if Path(root).resolve() == Path(ROOT).resolve():
        for registered in RECOVERY_SPECS.values():
            if registered.get("model_id") == model_id and registered not in specs:
                specs.append(registered)
    recovery_success_ids = set()
    recovery_active = False
    reference_upstream = _generation_config_upstream(generation_config)
    if reference_upstream is None and model is not None:
        reference_upstream = _generation_config_upstream(manifest) or _generation_config_upstream(checkpoint)
    for spec in specs:
        rec_ids, _failed, _truncated, issues, active = _validate_recovery_spec(spec, eligible)
        recovery_issues.extend(issues)
        recovery_active = recovery_active or active
        global_recovery_issue = any("manifest" in str(i).lower() for i in issues)
        spec_route_ok = True
        if (not allow_route_change and reference_upstream is not None):
            for label, d in (("recovery", spec.get("recovery_dir")), ("diagnostic", spec.get("diagnostic_dir"))):
                dd = Path(d) if d else None
                if not dd or not dd.exists():
                    continue
                rm = _read_json(dd / "run_manifest.json") or {}
                rc = _read_json(dd / "checkpoint.json") or {}
                upstream = _generation_config_upstream(rm) or _generation_config_upstream(rc)
                if upstream not in (None, reference_upstream):
                    spec_route_ok = False
                    break
                if upstream is None and upstream != reference_upstream:
                    # An explicitly configured reference route is not satisfied by
                    # an unspecified recovery route.
                    spec_route_ok = False
                    break
        if global_recovery_issue:
            continue
        if spec_route_ok:
            recovery_success_ids |= set(rec_ids)
        else:
            recovery_issues.append("recovery: upstream route mismatch")

    reference_config = generation_config
    if reference_config is None:
        manifest_obj = locals().get("manifest")
        checkpoint_obj = locals().get("checkpoint")
        if isinstance(manifest_obj, dict) and manifest_obj:
            reference_config = manifest_obj
        elif isinstance(checkpoint_obj, dict) and checkpoint_obj:
            reference_config = checkpoint_obj
    supplemental_ids, supplemental_issues = _supplemental_cross_run_success_ids(
        model_id, root, eligible, benchmark_hash, reference_config, allow_route_change,
    )
    recovery_issues = list(recovery_issues) + supplemental_issues
    overlap_ids = canonical_success_ids & recovery_success_ids
    combined_success_ids = canonical_success_ids | recovery_success_ids | supplemental_ids
    missing_ids = sorted(eligible - combined_success_ids)

    return {
        "model_id": model_id,
        "provider": provider,
        "root": str(root),
        "eligible_total": len(eligible),
        "eligible_ids": sorted(eligible),
        "canonical_success_ids": sorted(canonical_success_ids),
        "recovery_success_ids": sorted(recovery_success_ids),
        "cross_run_success_ids": sorted(supplemental_ids),
        "overlap_ids": sorted(overlap_ids),
        "combined_success_ids": sorted(combined_success_ids),
        "genuinely_missing_ids": missing_ids,
        "canonical_success": len(canonical_success_ids),
        "recovery_success": len(recovery_success_ids),
        "cross_run_success": len(supplemental_ids),
        "overlap": len(overlap_ids),
        "combined_success": len(combined_success_ids),
        "genuinely_missing": len(missing_ids),
        "canonical_issues": canonical_issues,
        "recovery_issues": recovery_issues,
        "issues": canonical_issues + recovery_issues,
        "valid": not (canonical_issues or recovery_issues),
        "canonical_active": canonical_active,
        "recovery_active": recovery_active,
        "canonical_run_dir": canonical_run_dir,
    }


def cross_run_pending_ids(
    model_id: str,
    provider: Optional[str] = None,
    root: Path = ROOT,
    eligible_ids: Optional[Set[str]] = None,
    benchmark_hash: Optional[str] = None,
    current_success_ids: Optional[Set[str]] = None,
    generation_config: Optional[Dict[str, Any]] = None,
    allow_route_change: bool = False,
) -> List[str]:
    summary = cross_run_resume_summary(
        model_id, provider=provider, root=root,
        eligible_ids=eligible_ids, benchmark_hash=benchmark_hash,
        generation_config=generation_config,
        allow_route_change=allow_route_change,
    )
    pending = set(summary["genuinely_missing_ids"])
    if current_success_ids:
        pending -= set(current_success_ids)
    return sorted(pending)


# Compatibility aliases for different naming conventions.
cross_run_resume = cross_run_resume_summary
cross_run_success_ids = cross_run_resume_summary
cross_run_external_successes = cross_run_resume_summary
external_success_ids = cross_run_resume_summary
pending_question_ids = cross_run_pending_ids
verified_external_success_ids = cross_run_pending_ids
