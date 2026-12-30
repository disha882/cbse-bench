"""CBSE-Bench public benchmark website (Streamlit).

Read-only: no API calls and no model inference. Auto-discovers saved runs,
answers and grades. Safe to refresh while generation/evaluation is running.
"""
from __future__ import annotations

import hashlib
import json
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import streamlit as st

try:
    import judge_comparison as jc
except Exception:
    jc = None

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
try:
    import migration_utils as _migration_utils
except Exception:
    _migration_utils = None

try:
    import progress_aggregation as _progress_agg
except Exception:
    _progress_agg = None

def _is_truncated_answer(record):
    if _migration_utils is not None:
        try:
            return _migration_utils.is_truncated_answer(record)
        except Exception:
            pass
    if not isinstance(record, dict):
        return False
    if str(record.get("status") or "").lower() == "truncated":
        return True
    fr = str(record.get("finish_reason") or "").lower()
    return fr in ("length", "max_tokens", "maxtokens", "max_output_tokens") or fr.startswith("length")

# ---------------------------------------------------------------------------
# Canonical participating models (always shown, even before files exist)
# ---------------------------------------------------------------------------
CANONICAL_MODELS: List[Dict[str, Any]] = [
    {"key": "gemini-3.5-flash-lite", "name": "Gemini 3.5 Flash Lite", "platform": "Google AI Studio", "model_id": "gemini-3.5-flash-lite"},
    {"key": "gpt-oss-120b", "name": "GPT-OSS 120B", "platform": "Groq", "model_id": "openai/gpt-oss-120b"},
    {"key": "gpt-oss-20b", "name": "GPT-OSS 20B", "platform": "Groq", "model_id": "openai/gpt-oss-20b"},
    {"key": "mistral-small-3.1", "name": "Mistral Small 3.1", "platform": "Cloudflare", "model_id": "@cf/mistralai/mistral-small-3.1-24b-instruct"},
    {"key": "llama-4-scout", "name": "Llama 4 Scout", "platform": "Cloudflare", "model_id": "@cf/meta/llama-4-scout-17b-16e-instruct"},
    {"key": "meta-muse-ember", "name": "Meta Muse Ember", "platform": "OpenRouter", "model_id": "meta/muse-ember-1.1:free"},
    {"key": "gemma-4-26b", "name": "Gemma 4 26B", "platform": "Google AI Studio", "model_id": "gemma-4-26b-a4b-it"},
    {"key": "glm-4.7-flash", "name": "GLM 4.7 Flash", "platform": "Cloudflare", "model_id": "@cf/zai-org/glm-4.7-flash"},
    {"key": "nemotron-lightning", "name": "Nemotron Lightning", "platform": "NVIDIA", "model_id": "nvidia/nemotron-3.5-lightning-30b-a3b"},
    {"key": "minimax-m3.1-flash", "name": "MiniMax M3.1 Flash", "platform": "NVIDIA", "model_id": "minimaxai/minimax-m3.1-flash"},
]
MODEL_ID_TO_KEY = {m["model_id"]: m["key"] for m in CANONICAL_MODELS}
# Provider-specific routed ID used by the existing Cloudflare Gemma run.
MODEL_ID_TO_KEY["@cf/google/gemma-4-26b-a4b-it"] = "gemma-4-26b"
MODEL_NAME = {m["key"]: m["name"] for m in CANONICAL_MODELS}
MODEL_PLATFORM = {m["key"]: m["platform"] for m in CANONICAL_MODELS}
MODEL_IDS = {m["model_id"] for m in CANONICAL_MODELS}

EXCLUDED_PATH_TOKENS = ("/pilot", "/mock", "consistency", "recovery", "controlled", "backup_")


def sha256_file(path: Path) -> Optional[str]:
    if not path.exists():
        return None
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def read_jsonl(path: Optional[Path]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not path or not Path(path).exists():
        return out
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
    except Exception:
        return out
    return out


def load_json(path: Optional[Path]) -> Any:
    if not path or not Path(path).exists():
        return None
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None


def _path_is_excluded(path: Path) -> bool:
    s = str(path).lower().replace("\\", "/")
    return any(tok in s for tok in EXCLUDED_PATH_TOKENS)


def _benchmark_ids(path: Path) -> set:
    return {r.get("id") for r in read_jsonl(path) if r.get("id")}


# Benchmark hashes (computed from files, not hardcoded where possible)
V2_MAIN_PATH = DATA / "benchmark" / "v2_main" / "benchmark.jsonl"
V2_MAIN_MS_PATH = DATA / "benchmark" / "v2_main" / "marking_schemes.jsonl"
V3_PATH = DATA / "benchmark" / "v3_full2000" / "benchmark.jsonl"
V3_MS_PATH = DATA / "benchmark" / "v3_full2000" / "marking_schemes.jsonl"
V2_SCORED_PATH = DATA / "benchmark" / "v2_scored" / "benchmark.jsonl"
V2_SCORED_MS_PATH = DATA / "benchmark" / "v2_scored" / "marking_schemes.jsonl"
HELDOUT_PATH = DATA / "benchmark" / "heldout" / "benchmark.jsonl"
HELDOUT_MS_PATH = DATA / "benchmark" / "heldout" / "marking_schemes.jsonl"
V3_HELDOUT_PATH = DATA / "benchmark" / "v3_heldout2026" / "benchmark.jsonl"

def sha256_variants(path: Path) -> set[str]:
    """Return raw, LF-normalized, and CRLF-normalized SHA-256 digests for text files."""
    if not path.exists():
        return set()
    data = path.read_bytes()
    lf = data.replace(b"\r\n", b"\n")
    crlf = lf.replace(b"\n", b"\r\n")
    return {
        hashlib.sha256(data).hexdigest(),
        hashlib.sha256(lf).hexdigest(),
        hashlib.sha256(crlf).hexdigest(),
    }


V2_MAIN_HASH = sha256_file(V2_MAIN_PATH)
V3_HASH = sha256_file(V3_PATH)
HELDOUT_HASH = sha256_file(HELDOUT_PATH)
V3_HELDOUT_HASH = sha256_file(V3_HELDOUT_PATH)
V2_MAIN_HASHES = sha256_variants(V2_MAIN_PATH)
V3_HASHES = sha256_variants(V3_PATH)
HELDOUT_HASHES = sha256_variants(HELDOUT_PATH)
V3_HELDOUT_HASHES = sha256_variants(V3_HELDOUT_PATH)


@st.cache_resource(ttl=3600, show_spinner=False)
def load_all() -> Dict[str, Any]:
    v3_rows = read_jsonl(V3_PATH)
    v3_ids = {r.get("id") for r in v3_rows if r.get("id")}
    v2_main_rows = read_jsonl(V2_MAIN_PATH)
    v2_main_ids = {r.get("id") for r in v2_main_rows if r.get("id")}
    v2_scored_rows = read_jsonl(V2_SCORED_PATH)
    v2_scored_ids = {r.get("id") for r in v2_scored_rows if r.get("id")}
    v3_ms = read_jsonl(V3_MS_PATH)
    v2_main_ms = read_jsonl(V2_MAIN_MS_PATH)
    v2_scored_ms = read_jsonl(V2_SCORED_MS_PATH)
    heldout_rows = read_jsonl(V3_HELDOUT_PATH)
    heldout_ids = {r.get("id") for r in heldout_rows if r.get("id")}
    older_ids = {r.get("id") for r in v3_rows if r.get("id") and r.get("year") != 2026}

    ms_by_id = {}
    for m in v3_ms + v2_main_ms + v2_scored_ms + read_jsonl(HELDOUT_MS_PATH):
        if m.get("id"):
            ms_by_id[m["id"]] = m

    # --- answer aggregation (initial 500 + extended 2000, dedup by qid) ---
    gen = {m["key"]: {"initial": {}, "full": {}, "heldout": {}, "runs": []} for m in CANONICAL_MODELS}
    for answers_path in sorted((DATA / "runs").glob("**/answers.jsonl")):
        if _path_is_excluded(answers_path):
            continue
        run_dir = answers_path.parent
        manifest = load_json(run_dir / "run_manifest.json") or {}
        checkpoint = load_json(run_dir / "checkpoint.json") or {}
        answers = read_jsonl(answers_path)
        model_id = manifest.get("model") or checkpoint.get("model")
        if model_id is None and answers:
            model_id = answers[0].get("model_id")
        key = MODEL_ID_TO_KEY.get(model_id)
        if key is None:
            continue
        if bool(manifest.get("mock")) or any(bool(a.get("mock")) for a in answers[:5]):
            continue
        run_path_s = str(run_dir).lower().replace("\\", "/")
        if any(tok in run_path_s for tok in EXCLUDED_PATH_TOKENS):
            continue
        if key == "meta-muse-ember" and "full2000_8192" not in run_path_s and "full2000" in run_path_s:
            continue
        bench_hash = manifest.get("benchmark_hash") or checkpoint.get("benchmark_hash")
        if bench_hash in V2_MAIN_HASHES:
            bucket = "initial"
            ids = v2_main_ids
        elif bench_hash in V3_HASHES:
            bucket = "full"
            ids = older_ids
        elif bench_hash in V3_HELDOUT_HASHES:
            bucket = "heldout"
            ids = heldout_ids
        else:
            continue

        by_q = gen[key][bucket]
        for a in answers:
            qid = a.get("question_id") or a.get("id")
            if qid not in ids:
                continue
            existing = by_q.get(qid)
            if existing is None:
                by_q[qid] = a
            elif a.get("status") == "success" and existing.get("status") != "success":
                by_q[qid] = a
            elif a.get("status") == existing.get("status"):
                if (a.get("timestamp") or "") > (existing.get("timestamp") or ""):
                    by_q[qid] = a
        run_total = len(answers)
        run_failed = sum(1 for a in answers if a.get("status") in ("failed", "error", "empty"))
        run_truncated = sum(1 for a in answers if _is_truncated_answer(a))
        gen[key]["runs"].append({
            "run_dir": str(run_dir),
            "bucket": bucket,
            "benchmark_hash": bench_hash,
            "provider": manifest.get("provider") or checkpoint.get("provider"),
            "model_id": model_id,
            "cumulative_cost_usd": manifest.get("cumulative_cost_usd", checkpoint.get("cumulative_cost_usd")),
            "cumulative_tokens": manifest.get("cumulative_tokens", checkpoint.get("cumulative_tokens")),
            "completed_total": checkpoint.get("completed_total", len(checkpoint.get("completed", []))),
            "stopped_reason": manifest.get("stopped_reason"),
            "max_output_tokens": manifest.get("max_output_tokens", checkpoint.get("max_output_tokens")),
            "temperature": manifest.get("temperature", checkpoint.get("temperature")),
            "reasoning_effort": manifest.get("reasoning_effort", checkpoint.get("reasoning_effort")),
            "thinking_level": manifest.get("thinking_level", checkpoint.get("thinking_level")),
            "total_answers": run_total,
            "failed_answers": run_failed,
            "truncated_answers": run_truncated,
        })

    # merged answers: prefer successful records; never let a newer failed/empty/truncated record override a previous success
    for m in CANONICAL_MODELS:
        key = m["key"]
        merged = dict(gen[key]["initial"])
        for qid, a in gen[key]["full"].items():
            existing = merged.get(qid)
            if existing is None:
                merged[qid] = a
            elif a.get("status") == "success" and existing.get("status") != "success":
                merged[qid] = a
            elif a.get("status") == "success" and existing.get("status") == "success" and (a.get("timestamp") or "") > (existing.get("timestamp") or ""):
                merged[qid] = a
        gen[key]["merged"] = merged

    # --- grade aggregation ---
    kimi = {m["key"]: {"by_q": {}, "records": [], "judge_model": None, "prompt_version": None} for m in CANONICAL_MODELS}
    gemini_hist = {m["key"]: {"by_q": {}, "records": [], "judge_model": None, "prompt_version": None} for m in CANONICAL_MODELS}
    glm = {m["key"]: {"by_q": {}, "records": [], "judge_model": None, "prompt_version": None} for m in CANONICAL_MODELS}

    for scores_path in sorted((DATA / "grades").glob("**/scores.jsonl")):
        if _path_is_excluded(scores_path):
            continue
        path_s = str(scores_path).lower().replace("\\", "/")
        if "meta-muse-ember" in path_s and "full2000_8192" not in path_s and "full2000" in path_s:
            continue
        records = read_jsonl(scores_path)
        if not records:
            continue
        # determine judge family
        first = records[0]
        judge_id = (first.get("judge_model_id") or first.get("judge_model") or "").lower()
        if "kimi" in path_s or "kimi" in judge_id:
            family = "kimi"
        elif "gemini" in judge_id or "scored_v1" in path_s:
            family = "gemini_hist"
        else:
            # unknown: skip unless explicitly gemini judge
            if "gemini" not in judge_id:
                continue
            family = "gemini_hist"

        store_family = kimi if family == "kimi" else gemini_hist
        for r in records:
            if r.get("mock") or r.get("answer_mock"):
                continue
            if r.get("scoring_engine_version") != "scoring_engine_v4_half_mark_rubric":
                continue
            mid = r.get("evaluated_model_id")
            key = MODEL_ID_TO_KEY.get(mid)
            if key is None:
                continue
            # require provenance
            if not any(r.get(k) for k in ("run_id", "generation_run_id", "answer_id", "answer_run_id", "generation_run", "grading_run_id", "eval_id")):
                continue
            qid = r.get("question_id")
            if qid is None:
                continue
            # bucket not required for grades; keep all
            by_q = store_family[key]["by_q"]
            existing = by_q.get(qid)
            if existing is None:
                by_q[qid] = r
            else:
                if r.get("counts_toward_performance") and not existing.get("counts_toward_performance"):
                    by_q[qid] = r
                elif r.get("counts_toward_performance") == existing.get("counts_toward_performance"):
                    if (r.get("timestamp") or "") > (existing.get("timestamp") or ""):
                        by_q[qid] = r
            store_family[key]["records"].append(r)
            if store_family[key]["judge_model"] is None:
                store_family[key]["judge_model"] = r.get("judge_model_id") or r.get("judge_model")
            if store_family[key]["prompt_version"] is None:
                store_family[key]["prompt_version"] = r.get("judge_prompt_version")

    # --- GLM 5.3 Flash (NVIDIA NIM) primary production grades ---
    glm_root = DATA / "grades" / "glm-5.3-flash"
    for scores_path in sorted(glm_root.glob("*_initial/scores.jsonl")):
        if _path_is_excluded(scores_path):
            continue
        records = read_jsonl(scores_path)
        if not records:
            continue
        first = records[0]
        judge_id = (first.get("judge_model_id") or first.get("judge_model") or "").lower()
        for r in records:
            if r.get("mock") or r.get("answer_mock"):
                continue
            if r.get("scoring_engine_version") != "scoring_engine_v4_half_mark_rubric":
                continue
            mid = r.get("evaluated_model_id")
            key = MODEL_ID_TO_KEY.get(mid)
            if key is None:
                continue
            qid = r.get("question_id")
            if qid is None:
                continue
            by_q = glm[key]["by_q"]
            existing = by_q.get(qid)
            if existing is None:
                by_q[qid] = r
            else:
                if r.get("counts_toward_performance") and not existing.get("counts_toward_performance"):
                    by_q[qid] = r
                elif r.get("counts_toward_performance") == existing.get("counts_toward_performance"):
                    if (r.get("timestamp") or "") > (existing.get("timestamp") or ""):
                        by_q[qid] = r
            glm[key]["records"].append(r)
            if glm[key]["judge_model"] is None:
                glm[key]["judge_model"] = r.get("judge_model_id") or r.get("judge_model")
            if glm[key]["prompt_version"] is None:
                glm[key]["prompt_version"] = r.get("judge_prompt_version")

    # --- V3 provisional GLM 5.3 Flash grades (overlay onto D["glm"] for analysis) ---
    excl_data = load_json(DATA / "consolidated" / "comparison_exclusions_v1.json") or {}
    excl_qids = set((excl_data.get("excluded_questions") or {}).keys())
    v3_glm_root = DATA / "grades" / "ea465_v7_live" / "92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22" / "vercel" / "boundless_reasoning_low_v3_spans_v1"
    for comp_dir in (
        v3_glm_root / "completed",
        v3_glm_root / "provisional" / "main" / "completed",
        v3_glm_root / "provisional_retry" / "main" / "completed",
        v3_glm_root / "provisional_first" / "main" / "completed",
        v3_glm_root / "provisional_main_mr" / "main" / "completed",
    ):
        if not comp_dir.is_dir():
            continue
        for cp in sorted(comp_dir.glob("*.json")):
            rec = load_json(cp)
            if not isinstance(rec, dict):
                continue
            b = rec.get("binding") or {}
            g = rec.get("grade") or {}
            pair_name = b.get("name") or cp.stem
            if "__" not in pair_name:
                continue
            mkey, qid = pair_name.split("__", 1)
            if mkey not in glm or qid.startswith("2026-") or qid in excl_qids:
                continue
            st_val = rec.get("status")
            norm = {
                "question_id": qid,
                "evaluated_model_id": mkey,
                "judge_model_id": b.get("judge") or "zai/glm-5.3-flash",
                "awarded_marks": g.get("awarded_marks"),
                "max_marks": g.get("max_marks"),
                "counts_toward_performance": st_val == "valid",
                "review_status": "ok" if st_val == "valid" else st_val,
                "provisional": True,
                "per_step_evaluation": g.get("per_step_evaluation") or [],
            }
            by_q = glm[mkey]["by_q"]
            existing = by_q.get(qid)
            if existing is None or (norm["counts_toward_performance"] and not existing.get("counts_toward_performance")):
                by_q[qid] = norm
            glm[mkey]["records"].append(norm)
            if glm[mkey]["judge_model"] is None:
                glm[mkey]["judge_model"] = norm["judge_model_id"]

    # Overlay V7 deterministic, MCQ recovery, and verified OR-resolved (main only, non-excluded)
    v7_main_p = DATA / "results" / "ea465_v7" / "92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22" / "main" / "ledger.jsonl"
    if v7_main_p.is_file():
        for l in v7_main_p.read_text(encoding="utf-8").splitlines():
            if not l.strip():
                continue
            r = json.loads(l)
            if r.get("status") == "valid" and r.get("method") == "deterministic":
                mkey, qid = r.get("model"), r.get("question_id")
                if mkey in glm and qid and not qid.startswith("2026-") and qid not in excl_qids:
                    if not (glm[mkey]["by_q"].get(qid) or {}).get("counts_toward_performance"):
                        glm[mkey]["by_q"][qid] = {
                            "question_id": qid, "evaluated_model_id": mkey,
                            "judge_model_id": "deterministic",
                            "awarded_marks": r.get("marks"), "max_marks": r.get("max_marks"),
                            "counts_toward_performance": True, "review_status": "ok",
                            "per_step_evaluation": [],
                        }
    mcq_p = DATA / "consolidated" / "mcq_deterministic_recovery_v1.json"
    if mcq_p.is_file():
        mcq_d = load_json(mcq_p) or {}
        for it in (mcq_d.get("main_2022_2025") or {}).get("recovered_items", []):
            mkey, qid = it.get("model"), it.get("question_id")
            if mkey in glm and qid and not qid.startswith("2026-") and qid not in excl_qids:
                if not (glm[mkey]["by_q"].get(qid) or {}).get("counts_toward_performance"):
                    glm[mkey]["by_q"][qid] = {
                        "question_id": qid, "evaluated_model_id": mkey,
                        "judge_model_id": "deterministic",
                        "awarded_marks": it.get("awarded_marks"), "max_marks": it.get("max_marks"),
                        "counts_toward_performance": True, "review_status": "ok",
                        "per_step_evaluation": [],
                    }
    or_p = DATA / "consolidated" / "or_max_resolution_v1.json"
    if or_p.is_file():
        import ea465_or_resolution as orr
        import ea465_or_verification as orv
        or_d = load_json(or_p) or {}
        for it in (or_d.get("main_2022_2025") or {}).get("resolved_items", []):
            mkey, qid = it.get("model"), it.get("question_id")
            if mkey in glm and qid and not qid.startswith("2026-") and qid not in excl_qids:
                if not (glm[mkey]["by_q"].get(qid) or {}).get("counts_toward_performance"):
                    for cdir in (v3_glm_root / "provisional" / "main" / "completed",
                                 v3_glm_root / "provisional_retry" / "main" / "completed",
                                 v3_glm_root / "provisional_first" / "main" / "completed"):
                        fp = cdir / f"{mkey}__{qid}.json"
                        if fp.is_file():
                            rec = load_json(fp) or {}
                            bucket, _ = orv.verify_or_item(it, rec, None, set(), excl_qids)
                            if bucket == "passes_all_checks":
                                ok, res_m, _ = orr.resolve_or_max_from_grade(rec.get("grade") or {})
                                if ok and res_m is not None:
                                    g = rec.get("grade") or {}
                                    glm[mkey]["by_q"][qid] = {
                                        "question_id": qid, "evaluated_model_id": mkey,
                                        "judge_model_id": "or_resolved",
                                        "awarded_marks": res_m, "max_marks": g.get("max_marks"),
                                        "counts_toward_performance": True, "review_status": "ok",
                                        "per_step_evaluation": g.get("per_step_evaluation") or [],
                                    }
                            break
    for mkey in glm:
        for eq in list(excl_qids):
            glm[mkey]["by_q"].pop(eq, None)

    # de-duplicate records lists by qid for counting (keep best)
    for family_store in (kimi, gemini_hist, glm):
        for key in family_store:
            best = family_store[key]["by_q"]
            family_store[key]["records"] = list(best.values())

    # --- human validation ---
    human_grades_path = DATA / "teacher_validation" / "internal_human50" / "human_grades.jsonl"
    human_grades = read_jsonl(human_grades_path)
    sample_manifest = load_json(DATA / "teacher_validation" / "internal_human50" / "sample_manifest.json") or {}
    human_graded_count = sum(1 for r in human_grades if r.get("review_status") == "graded")

    # --- source verification ---
    sv_rows = read_jsonl(DATA / "source_verification_120_results.jsonl")
    sv_counts = Counter(r.get("status", "unknown") for r in sv_rows)

    # --- counts from v3 ---
    v3_counts = load_json(DATA / "benchmark" / "v3_full2000" / "counts.json") or {}

    # --- diagram exclusions ---
    diagram_info = load_json(DATA / "proposed_diagram_exclusion_corrections.json") or {}

    # --- cost/manifest summary (best-effort, no live calls) ---
    # last refresh
    last_refresh = time.strftime("%Y-%m-%d %H:%M:%S")

    progress_rows = []
    if _progress_agg is not None:
        try:
            progress_rows = _progress_agg.build_progress()
        except Exception:
            progress_rows = []

    return {
        "v3_rows": v3_rows,
        "v3_ids": v3_ids,
        "v2_main_rows": v2_main_rows,
        "v2_main_ids": v2_main_ids,
        "v2_scored_rows": v2_scored_rows,
        "v2_scored_ids": v2_scored_ids,
        "heldout_rows": heldout_rows,
        "heldout_ids": heldout_ids,
        "marking_by_id": ms_by_id,
        "v3_ms": v3_ms,
        "gen": gen,
        "kimi": kimi,
        "glm": glm,
        "primary": glm,
        "gemini_hist": gemini_hist,
        "human_grades": human_grades,
        "sample_manifest": sample_manifest,
        "human_graded_count": human_graded_count,
        "sv_counts": sv_counts,
        "sv_rows": sv_rows,
        "v3_counts": v3_counts,
        "diagram_info": diagram_info,
        "progress": progress_rows,
        "source_papers": 100,
        "raw_extracted_questions": 2848,
        "last_refresh": last_refresh,
    }


def _status_counts_for_answers(ans_map: Dict[str, Any]) -> Dict[str, int]:
    succ = sum(1 for a in ans_map.values() if a.get("status") == "success")
    empty = sum(1 for a in ans_map.values() if a.get("status") == "empty")
    failed = sum(1 for a in ans_map.values() if a.get("status") not in ("success", "empty", "truncated") and a.get("status") is not None)
    trunc = sum(1 for a in ans_map.values() if _is_truncated_answer(a))
    missing = 0
    return {"total": len(ans_map), "success": succ, "empty": empty, "failed": failed, "truncated": trunc}


def _heldout_generation_counts(ans_map: Dict[str, Any], eligible_ids: set) -> Dict[str, int]:
    """Use terminal monitor's shared unique-question accounting for held-out generation."""
    if _migration_utils is not None:
        acct = _migration_utils.question_accounting(list(ans_map.values()), eligible_ids)
        return {
            "target": acct["eligible_total"], "processed": acct["processed"],
            "successful": acct["successful"], "failed": acct["failed"],
            "truncated": acct["truncated"],
            # Monitor's remaining metric is the success shortfall (includes retries).
            "remaining": max(0, acct["eligible_total"] - acct["successful"]),
        }
    # The loader already deduplicates by question ID using terminal's success-first policy.
    processed = len(ans_map)
    successful = sum(str(a.get("status") or "").lower() == "success" for a in ans_map.values())
    failed = processed - successful
    truncated = sum(_is_truncated_answer(a) for a in ans_map.values())
    return {"target": len(eligible_ids), "processed": processed, "successful": successful,
            "failed": failed, "truncated": truncated, "remaining": max(0, len(eligible_ids) - processed)}


def _valid_grades(store: Dict[str, Any], key: str) -> List[Dict[str, Any]]:
    return [r for r in store[key]["by_q"].values() if r.get("counts_toward_performance")]


def _retained_tokens(ans_map: Dict[str, Any]) -> int:
    return sum((a.get("token_usage") or {}).get("total") or 0 for a in ans_map.values())


def _retained_latency(ans_map: Dict[str, Any]) -> List[int]:
    return [a.get("latency_ms") for a in ans_map.values() if isinstance(a.get("latency_ms"), (int, float))]


# ---------------------------------------------------------------------------
# Page helpers
# ---------------------------------------------------------------------------
st.set_page_config(page_title="CBSE-Bench", layout="wide", page_icon="📊")
st.title("CBSE-Bench — Public Benchmark Website")
st.caption("CBSE Class 10 benchmark: official papers, rubric-based evaluation, held-out 2026 split. Read-only dashboard.")

with st.sidebar:
    st.header("Navigation")
    _pages = [
            "Overview",
            "Dataset",
            "Generation",
            "Leaderboard",
            "Local Models (Phase II)",
            "Subject & Type Analysis",
            "Failure Analysis",
            "Memorisation (Held-out)",
            "Answer Explorer",
            "Auto-marker & Human Validation",
            "Evaluator Comparison",
            "Cost & Resources",
            "Methodology",
            "Downloads",
        ]
    _default = 0
    try:
        _qp = st.query_params.get("page")
        if isinstance(_qp, list):
            _qp = _qp[0] if _qp else None
        if _qp in _pages:
            _default = _pages.index(_qp)
    except Exception:
        _default = 0
    page = st.radio(
        "Page",
        [
            "Overview",
            "Dataset",
            "Generation",
            "Leaderboard",
            "Local Models (Phase II)",
            "Subject & Type Analysis",
            "Failure Analysis",
            "Memorisation (Held-out)",
            "Answer Explorer",
            "Auto-marker & Human Validation",
            "Evaluator Comparison",
            "Cost & Resources",
            "Methodology",
            "Downloads",
        ],
        index=_default,
    )
    st.divider()
    st.header("Filters")
    bench_view = st.selectbox("Benchmark view", ["Full 2000", "Initial 500"], index=0)
    subject_filter = st.selectbox("Subject", ["All", "maths", "science", "sst", "english"], index=0)
    if st.button("Refresh data"):
        st.cache_data.clear()
        st.cache_resource.clear()
        st.rerun()
    st.caption("No API calls are made. Refresh reads newly saved files.")

D = load_all()
LAST_REFRESH = D["last_refresh"]

# Common derived
v3_rows = D["v3_rows"]
v3_ids = D["v3_ids"]
mark_by_id = D["marking_by_id"]

@st.cache_resource(ttl=3600, show_spinner=False)
def _load_main_and_heldout_glm() -> tuple[dict, dict]:
    from ea465_dashboard import load_or_compute_combined_glm, load_or_compute_heldout_glm
    return load_or_compute_combined_glm(), load_or_compute_heldout_glm(
        include_deterministic=True, include_or_resolved=True, include_mcq_recovery=True
    )


def _render_memorization_risk_comparison():
    """Render Main (2022–2025) vs 2026 Held-out comparison table with Mem-Risk Index."""
    from ea465_dashboard import (
        _mem_risk_cell_style,
        compute_memorization_index,
    )

    st.subheader("Main (2022–2025) vs 2026 Held-out Score Comparison (GLM + Det + OR, AI-graded)")
    main_glm, held_glm = _load_main_and_heldout_glm()
    main_by_m = {m["model"]: m for m in main_glm.get("models", [])}
    held_by_m = {m["model"]: m for m in held_glm.get("models", [])}
    mem_rows = []
    for m in CANONICAL_MODELS:
        mk = m["key"]
        mm = main_by_m.get(mk, {})
        hm = held_by_m.get(mk, {})
        m_scored = int(mm.get("scored_n", 0))
        m_pct = round(float(mm["pct"]), 2) if m_scored > 0 and mm.get("pct") is not None else None
        h_scored = int(hm.get("scored_n", hm.get("glm_valid_n", 0)))
        h_pct = round(float(hm["pct"]), 2) if h_scored > 0 and hm.get("pct") is not None else None
        delta = round(h_pct - m_pct, 2) if (m_pct is not None and h_pct is not None) else None
        mem_idx = compute_memorization_index(m_pct, h_pct, m_scored, h_scored)
        if delta is None:
            verdict = "⚪ Pending"
        elif delta <= -5.0:
            verdict = "🔴 Large Drop (<-5 pp)"
        elif delta <= -2.0:
            verdict = "🟡 Moderate Drop (-2 to -5 pp)"
        else:
            verdict = "🟢 Stable"
        mem_rows.append({
            "Model": m["name"],
            "Main Scored": mm.get("coverage", "0/1670"),
            "Main %": m_pct,
            "2026 Held-out Scored": f"{h_scored}/{hm.get('eligible', 330)}",
            "2026 %": h_pct,
            "Delta (pp)": delta,
            "Mem-Risk Index": mem_idx,
            "Verdict": verdict,
        })
    mem_df = pd.DataFrame(mem_rows)

    valid_deltas = [r for r in mem_rows if r["Delta (pp)"] is not None]
    if valid_deltas:
        avg_main = sum(r["Main %"] for r in valid_deltas) / len(valid_deltas)
        avg_2026 = sum(r["2026 %"] for r in valid_deltas) / len(valid_deltas)
        worst = min(valid_deltas, key=lambda r: r["Delta (pp)"])
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Avg 2022–2025 Main", f"{avg_main:.2f}%")
        k2.metric("Avg 2026 Held-out", f"{avg_2026:.2f}%", f"{avg_2026 - avg_main:+.2f} pp")
        k3.metric("Largest 2026 Drop", f"{worst['Delta (pp)']:+.2f} pp", worst["Model"])
        k4.metric("Models >5 pp Drop", str(sum(1 for r in valid_deltas if r["Delta (pp)"] <= -5.0)))

    mem_styler = (
        mem_df.style
        .set_properties(subset=["Main Scored", "Main %", "2026 Held-out Scored", "2026 %", "Mem-Risk Index", "Delta (pp)"], **{"text-align": "right"})
        .set_properties(subset=["Model"], **{"text-align": "left", "font-weight": "600"})
        .background_gradient(subset=["Main %", "2026 %"], cmap="Blues", vmin=0, vmax=100)
        .map(_mem_risk_cell_style, subset=["Mem-Risk Index"])
        .format({"Main %": "{:.2f}%", "2026 %": "{:.2f}%", "Mem-Risk Index": "{:.3f}", "Delta (pp)": "{:+.2f} pp"}, na_rep="N/A")
    )
    with st.container():
        st.dataframe(
            mem_styler,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Model": st.column_config.TextColumn("Model", width="large", pinned=True),
                "Main Scored": st.column_config.TextColumn("Main (N)", width="small"),
                "Main %": st.column_config.NumberColumn("Main %", width="small", format="%.2f%%"),
                "2026 Held-out Scored": st.column_config.TextColumn("2026 (N)", width="small"),
                "2026 %": st.column_config.NumberColumn("2026 %", width="small", format="%.2f%%"),
                "Mem-Risk Index": st.column_config.NumberColumn(
                    "Mem-Risk Index",
                    width="small",
                    format="%.3f",
                    help="2026 % / Main % (<0.85 moderate risk yellow; <0.70 high risk red)",
                ),
                "Delta (pp)": st.column_config.NumberColumn("Diff (2026 - Main)", width="small", format="%+.2f pp"),
                "Verdict": st.column_config.TextColumn("Status", width="medium"),
            },
        )
    chart_df = mem_df.dropna(subset=["Main %", "2026 %"], how="all")
    if not chart_df.empty:
        import plotly.express as px
        c_left, c_right = st.columns(2)
        with c_left:
            melted = chart_df.melt(
                id_vars=["Model"], value_vars=["Main %", "2026 %"],
                var_name="Split", value_name="Score %",
            ).dropna(subset=["Score %"])
            fig_mem = px.bar(
                melted, x="Model", y="Score %", color="Split", barmode="group",
                title="2022–2025 Main vs 2026 Held-out (%)",
                height=360,
            )
            fig_mem.update_yaxes(range=[80, 102])
            fig_mem.update_layout(margin=dict(l=20, r=20, t=45, b=20))
            st.plotly_chart(fig_mem, use_container_width=True)
        with c_right:
            delta_df = chart_df.dropna(subset=["Delta (pp)"]).sort_values("Delta (pp)")
            if not delta_df.empty:
                fig_delta = px.bar(
                    delta_df, x="Delta (pp)", y="Model", orientation="h",
                    color="Delta (pp)", color_continuous_scale="RdYlGn", range_color=[-5, 5],
                    title="Score Change on 2026 Held-out (pp vs Main)",
                    height=360,
                )
                fig_delta.add_vline(x=0, line_dash="dash", line_color="#475569")
                fig_delta.update_layout(margin=dict(l=20, r=20, t=45, b=20))
                st.plotly_chart(fig_delta, use_container_width=True)


def _render_local_phase2_feasibility():
    """Render concluded Phase II Local Model Feasibility & Comparative Evaluation."""
    st.subheader("Phase II: Local Model Feasibility & Comparative Evaluation (Preliminary)")
    st.caption(
        "Snapshot: 29 Dec 2026 17:12 IST | Study Concluded | "
        "Official Judge: Vercel zai/glm-5.3-flash (best-of-two option scoring applied equally across all compared models)"
    )
    st.info(
        "On a 344-question strict common set (same questions across all 4 models), Local Gemma 4 26B "
        "(RTX 5070 Ti, 16 GB VRAM) scored 98.07% (1,093.5 / 1,115.0), virtually tying Gemini 3.5 Flash Lite "
        "(98.16%, -0.09 pp) and trailing Cloud Gemma 4 26B (98.52%, -0.45 pp) and Meta Muse Ember 1.1 (99.01%, -0.94 pp). "
        "Local generation keeps prompts private with $0.00 generation API fees (~$0.15 est. electricity)."
    )

    c1, c2, c3 = st.columns(3)
    c1.metric("Generated Answers", "1,338 / 1,670", "80.1% Main coverage")
    c2.metric("Valid Local Grades", "1,167", "97.18% (2,516.0 / 2,589.0)")
    c3.metric("Generation Time", "264.75 min", "11.87 s/Q avg (303 Q/hr)")

    st.markdown(
        "**1,338 Generated Answers Reconciliation:** `1,167` valid (`616` automatic key-based + `386` Vercel direct valid + `165` best-of-two OR) "
        "+ `107` flagged for human review (`22` automatic abstentions + `85` written) + `29` deferred rejections + `35` pending."
    )

    st.markdown("#### 1. Five-Local-Model Screening (126 Objective + 40 Written)")
    st.dataframe(
        pd.DataFrame([
            {"Model & Effort": "Gemma 4 26B (default)", "Success / 126": "123 (97.6%)", "Valid-Set %": "94.87% (111/117)", "Full-Set %": "88.10%", "40-Q Written*": "95.08%", "Avg Time": "7.76 s", "Decision": "Selected"},
            {"Model & Effort": "Qwen3 8B (low)", "Success / 126": "121 (96.0%)", "Valid-Set %": "94.57% (87/92)", "Full-Set %": "69.05%", "40-Q Written*": "72.73%", "Avg Time": "27.56 s", "Decision": "Weak written"},
            {"Model & Effort": "Gemma 4 E4B (low)", "Success / 126": "107 (84.9%)", "Valid-Set %": "91.30% (84/92)", "Full-Set %": "66.67%", "40-Q Written*": "79.17%", "Avg Time": "14.02 s", "Decision": "Drops w/o think"},
            {"Model & Effort": "Gemma 4 12B (low)", "Success / 126": "68 (54.0%)", "Valid-Set %": "95.52% (64/67)", "Full-Set %": "50.79%", "40-Q Written*": "not measured", "Avg Time": "39.28 s", "Decision": "46% timeouts"},
            {"Model & Effort": "GPT-OSS 20B (med)", "Success / 126": "74 (58.7%)", "Valid-Set %": "87.50% (56/64)", "Full-Set %": "44.44%", "40-Q Written*": "71.21%", "Avg Time": "2.40 s", "Decision": "Low full-set"},
        ]),
        use_container_width=True,
        hide_index=True,
    )
    st.caption("*40-Q written screening graded provisionally by local qwen3.5:27b.")

    st.markdown("#### 2. Strict 4-Way Common Set (344 Main Questions, 1,115.0 Marks, Equal OR Policy)")
    st.dataframe(
        pd.DataFrame([
            {"Model": "Meta Muse Ember 1.1 (API)", "Overall %": 99.01, "Marks": "1,104.0 / 1,115.0", "English (41)": 97.99, "Maths (113)": 99.52, "Science (104)": 99.27, "SST (86)": 99.22},
            {"Model": "Cloud Gemma 4 26B (API)", "Overall %": 98.52, "Marks": "1,098.5 / 1,115.0", "English (41)": 98.53, "Maths (113)": 98.71, "Science (104)": 98.00, "SST (86)": 98.83},
            {"Model": "Gemini 3.5 Flash Lite (API)", "Overall %": 98.16, "Marks": "1,094.5 / 1,115.0", "English (41)": 96.52, "Maths (113)": 97.26, "Science (104)": 99.27, "SST (86)": 99.81},
            {"Model": "Local Gemma 4 26B (RTX 5070 Ti)", "Overall %": 98.07, "Marks": "1,093.5 / 1,115.0", "English (41)": 97.62, "Maths (113)": 98.71, "Science (104)": 98.18, "SST (86)": 97.67},
        ]),
        use_container_width=True,
        hide_index=True,
    )
    st.caption(
        "Pairwise common sets: Local vs Cloud Gemma (508 Qs): 97.83% vs 98.24% (-0.41 pp) | "
        "Local vs Meta Muse Ember (429 Qs): 97.20% vs 98.53% (-1.33 pp) | "
        "Local vs Gemini 3.5 Flash Lite (515 Qs): 97.49% vs 97.55% (-0.06 pp)."
    )

    col_s, col_t = st.columns(2)
    with col_s:
        st.markdown("#### 3. Local Subject Performance & Latency")
        st.dataframe(
            pd.DataFrame([
                {"Subject": "Science", "Valid / Total": "321 / 522 (61.5%)", "Score %": 96.68, "Avg Lat.": "8.63 s", "Q/hr": 417.0, "Fail %": "3.3% (12/361)"},
                {"Subject": "Social Science", "Valid / Total": "350 / 520 (67.3%)", "Score %": 96.76, "Avg Lat.": "10.48 s", "Q/hr": 343.5, "Fail %": "1.8% (7/397)"},
                {"Subject": "English", "Valid / Total": "84 / 133 (63.2%)", "Score %": 97.42, "Avg Lat.": "28.20 s", "Q/hr": 127.7, "Fail %": "14.3% (19/133)"},
                {"Subject": "Mathematics", "Valid / Total": "412 / 495 (83.2%)", "Score %": 97.80, "Avg Lat.": "11.49 s", "Q/hr": 313.4, "Fail %": "2.0% (10/495)"},
            ]),
            use_container_width=True,
            hide_index=True,
        )
    with col_t:
        st.markdown("#### 4. Question-Type Strengths & Weaknesses")
        st.dataframe(
            pd.DataFrame([
                {"Question Type": "Assertion-Reason", "Valid Qs": 86, "Marks": "79.0 / 86.0", "Score %": 91.86, "Imperfect": "7 (8.1%)"},
                {"Question Type": "Case-Based", "Valid Qs": 74, "Marks": "367.0 / 385.0", "Score %": 95.32, "Imperfect": "15 (20.3%)"},
                {"Question Type": "Long Answer", "Valid Qs": 97, "Marks": "480.5 / 499.0", "Score %": 96.29, "Imperfect": "16 (16.5%)"},
                {"Question Type": "Short Answer", "Valid Qs": 238, "Marks": "752.0 / 771.0", "Score %": 97.54, "Imperfect": "17 (7.1%)"},
                {"Question Type": "MCQ", "Valid Qs": 530, "Marks": "521.0 / 530.0", "Score %": 98.30, "Imperfect": "9 (1.7%)"},
                {"Question Type": "Very Short", "Valid Qs": 142, "Marks": "316.5 / 318.0", "Score %": 99.53, "Imperfect": "2 (1.4%)"},
            ]),
            use_container_width=True,
            hide_index=True,
        )

    st.markdown("#### 5. Fair Cost Comparison (Generation + Equivalent Grading API)")
    st.dataframe(
        pd.DataFrame([
            {"Route & Cost Basis": "Local Marginal (existing HW: elec ~$0.095/kWh + eval)", "2,000 Qs": "~$0.46", "10,000 Qs": "~$2.32", "100,000 Qs": "~$23.13"},
            {"Route & Cost Basis": "Local TCO @ 100% util (elec + $0.057/hr HW + eval)", "2,000 Qs": "~$0.84", "10,000 Qs": "~$4.20", "100,000 Qs": "~$41.93"},
            {"Route & Cost Basis": "Local TCO @ 50% util (elec + $0.114/hr HW + eval)", "2,000 Qs": "~$1.22", "10,000 Qs": "~$6.08", "100,000 Qs": "~$60.73"},
            {"Route & Cost Basis": "Local TCO @ 25% util (elec + $0.228/hr HW + eval)", "2,000 Qs": "~$1.97", "10,000 Qs": "~$9.84", "100,000 Qs": "~$98.33"},
            {"Route & Cost Basis": "Cloud Gemma 4 26B (ai.google.dev / openrouter.ai + eval)", "2,000 Qs": "$0.48", "10,000 Qs": "$2.40", "100,000 Qs": "$23.97"},
            {"Route & Cost Basis": "Gemini 3.5 Flash Lite (ai.google.dev/pricing + eval)", "2,000 Qs": "$0.51", "10,000 Qs": "$2.56", "100,000 Qs": "$25.54"},
            {"Route & Cost Basis": "Meta Muse Ember Paid (openrouter.ai/models + eval)", "2,000 Qs": "$1.14", "10,000 Qs": "$5.70", "100,000 Qs": "$56.97"},
        ]),
        use_container_width=True,
        hide_index=True,
    )
    st.caption(
        "Recommendation: Use local gemma4:26b on existing GPU hardware (~$2.32/10k Qs marginal) for offline batch workloads and "
        "privacy-sensitive generation; use lightweight cloud APIs (e.g., Gemini 3.5 Flash Lite at 2.01 s/Q) for live interactive student traffic."
    )


def _render_failure_analysis_tabs():
    """Render Failure Analysis split into Technical Infrastructure and Cognitive Failure Archetypes."""
    from ea465_dashboard import (
        build_cognitive_failure_clusters,
        build_config_correlation_rows,
        build_infra_heatmap_rows,
        get_recent_model_failures,
    )

    tab_infra, tab_cog = st.tabs(["Technical Infrastructure", "Cognitive Failure Archetypes"])

    with tab_infra:
        st.subheader("Infrastructure Failure Heatmap")
        infra_rows = build_infra_heatmap_rows(CANONICAL_MODELS, D["gen"], D["glm"])
        infra_df = pd.DataFrame(infra_rows)
        if not infra_df.empty:
            max_rate = max(10.0, float(infra_df["Failure Rate %"].max()))
            infra_styler = (
                infra_df.style
                .set_properties(
                    subset=["Total Answers", "Judge Errors", "API Failures", "Empty", "Truncated", "Failure Rate %"],
                    **{"text-align": "right"},
                )
                .set_properties(subset=["Model"], **{"text-align": "left", "font-weight": "600"})
                .set_properties(subset=["Alert"], **{"text-align": "center"})
                .background_gradient(subset=["Failure Rate %"], cmap="Reds", vmin=0.0, vmax=max_rate)
                .background_gradient(subset=["API Failures", "Truncated", "Empty", "Judge Errors"], cmap="Reds", vmin=0)
                .map(
                    lambda v: "background-color: #fde8e8; color: #9b1c1c; font-weight: 700;"
                    if isinstance(v, (int, float)) and v > 5.0 else "",
                    subset=["Failure Rate %"],
                )
                .format({"Failure Rate %": "{:.2f}%"})
            )
            with st.container():
                st.dataframe(
                    infra_styler,
                    use_container_width=True,
                    hide_index=True,
                    column_config={
                        "Model": st.column_config.TextColumn("Model", width="large", pinned=True),
                        "Total Answers": st.column_config.NumberColumn("Total Answers", width="small", format="%d"),
                        "Judge Errors": st.column_config.NumberColumn("Judge Errors", width="small", format="%d"),
                        "API Failures": st.column_config.NumberColumn("API Failures", width="small", format="%d"),
                        "Empty": st.column_config.NumberColumn("Empty", width="small", format="%d"),
                        "Truncated": st.column_config.NumberColumn("Truncated", width="small", format="%d"),
                        "Failure Rate %": st.column_config.NumberColumn(
                            "Failure Rate %", width="small", format="%.2f%%",
                            help="Models above 5.00% are highlighted in red",
                        ),
                        "Alert": st.column_config.TextColumn("Alert", width="small", help="🔴 >5% failure rate · 🟢 ≤5%"),
                    },
                )

        st.subheader("Active Model Debugger")
        model_name_to_key = {m["name"]: m["key"] for m in CANONICAL_MODELS}
        debug_model_name = st.selectbox(
            "Select a model to inspect its last 10 failed or truncated questions",
            options=[m["name"] for m in CANONICAL_MODELS],
            key="infra_active_model_debugger",
        )
        debug_failures = get_recent_model_failures(D["gen"][model_name_to_key[debug_model_name]]["merged"], limit=10)
        if debug_failures:
            with st.container():
                st.dataframe(
                    pd.DataFrame(debug_failures),
                    use_container_width=True,
                    hide_index=True,
                    column_config={
                        "Question ID": st.column_config.TextColumn("Question ID", width="medium", pinned=True),
                        "Status": st.column_config.TextColumn("Status", width="small"),
                        "Finish Reason": st.column_config.TextColumn("Finish Reason", width="small"),
                        "Reason": st.column_config.TextColumn("Reason", width="large"),
                        "Timestamp": st.column_config.TextColumn("Timestamp", width="medium"),
                    },
                )
        else:
            st.success(f"No failed or truncated questions recorded for {debug_model_name}.")

        st.subheader("Configuration Correlation")
        cfg_corr_rows = build_config_correlation_rows(CANONICAL_MODELS, D["gen"])
        if cfg_corr_rows:
            import plotly.express as px
            cfg_corr_df = pd.DataFrame(cfg_corr_rows)
            fig_corr = px.bar(
                cfg_corr_df,
                x="Setting",
                y="Failure Rate %",
                color="Truncation Rate %",
                color_continuous_scale="Reds",
                hover_data=["Runs", "Total Answers", "Failed", "Truncated", "Truncation Rate %"],
                title="Aggregate Failure Rate by Reasoning / Thinking Level",
                height=340,
            )
            fig_corr.update_layout(margin=dict(l=20, r=20, t=45, b=20))
            st.plotly_chart(fig_corr, use_container_width=True)
        else:
            st.info("No run configuration metadata available for correlation.")

    with tab_cog:
        st.subheader("Top 10 Types Every Model Fails (awarded_marks < max_marks)")
        q_meta_map = {q.get("id"): q for q in v3_rows if q.get("id")}
        cog_rows = build_cognitive_failure_clusters(CANONICAL_MODELS, D["glm"], q_meta_map)[:10]
        if cog_rows:
            cog_df = pd.DataFrame(cog_rows)
            cog_styler = (
                cog_df.style
                .set_properties(subset=["Models Evaluated", "Questions", "Failures (awarded < max)", "Avg Score %", "Marks Lost"], **{"text-align": "right"})
                .set_properties(subset=["Type"], **{"text-align": "left", "font-weight": "600"})
                .background_gradient(subset=["Avg Score %"], cmap="Reds_r", vmin=0.0, vmax=100.0)
                .format({"Avg Score %": "{:.2f}%", "Marks Lost": "{:.2f}"})
            )
            with st.container():
                st.dataframe(
                    cog_styler,
                    use_container_width=True,
                    hide_index=True,
                    column_config={
                        "Type": st.column_config.TextColumn("Question Type", width="large", pinned=True),
                        "Models Evaluated": st.column_config.NumberColumn("Models", width="small", format="%d"),
                        "Questions": st.column_config.NumberColumn("Questions", width="small", format="%d"),
                        "Failures (awarded < max)": st.column_config.NumberColumn("Failures", width="small", format="%d"),
                        "Avg Score %": st.column_config.NumberColumn("Avg Score %", width="small", format="%.2f%%"),
                        "Marks Lost": st.column_config.NumberColumn("Marks Lost", width="small", format="%.2f"),
                    },
                )
        else:
            st.info("No evaluated question-type breakdown available yet.")

        st.subheader("Top 10 Subject × Question-Type Failure Hotspots (Across All Models)")
        from collections import defaultdict as _dd
        st_hot = _dd(lambda: {"models": set(), "qids": set(), "failures": 0, "awarded": 0.0, "max": 0.0})
        for m in CANONICAL_MODELS:
            for r in D["glm"][m["key"]]["by_q"].values():
                if not r.get("counts_toward_performance"):
                    continue
                qid = r.get("question_id")
                qm = q_meta_map.get(qid, {})
                subj = qm.get("subject") or ((qid or "").split("-")[1] if "-" in (qid or "") else "unknown")
                qt = qm.get("type") or r.get("type") or "unknown"
                mx = float(r.get("max_marks") or 0.0)
                aw = float(r.get("awarded_marks") or 0.0)
                if mx <= 0:
                    continue
                b = st_hot[(str(subj), str(qt))]
                b["models"].add(m["name"])
                b["qids"].add(qid)
                if aw < mx:
                    b["failures"] += 1
                b["awarded"] += aw
                b["max"] += mx
        hot_rows = sorted([
            {
                "Subject · Type": f"{subj.title()} · {qt}",
                "Models": len(b["models"]),
                "Questions": len(b["qids"]),
                "Failures": b["failures"],
                "Avg Score %": round(100.0 * b["awarded"] / b["max"], 2),
                "Marks Lost": round(b["max"] - b["awarded"], 2),
            }
            for (subj, qt), b in st_hot.items() if b["max"] > 0
        ], key=lambda x: (x["Avg Score %"], -x["Marks Lost"]))[:10]
        if hot_rows:
            st.dataframe(pd.DataFrame(hot_rows), use_container_width=True, hide_index=True)

        st.subheader("Lowest-scoring questions (GLM 5.3 Flash)")
        low_rows = []
        for m in CANONICAL_MODELS:
            for r in D["glm"][m["key"]]["by_q"].values():
                if not r.get("counts_toward_performance"):
                    continue
                maxm = float(r.get("max_marks") or 0)
                awarded = float(r.get("awarded_marks") or 0)
                ratio = (awarded / maxm) if maxm else 0
                low_rows.append({"Model": m["name"], "Question": r.get("question_id"), "Awarded": awarded, "Max": maxm, "Ratio": round(ratio, 3)})
        if low_rows:
            ldf = pd.DataFrame(low_rows).sort_values("Ratio").head(10)
            st.dataframe(ldf, use_container_width=True, hide_index=True)
        else:
            st.info("No valid grades yet.")

        st.subheader("Repeated reasoning mistakes / missing rubric points")
        missed = Counter()
        for m in CANONICAL_MODELS:
            for r in D["glm"][m["key"]]["by_q"].values():
                if not r.get("counts_toward_performance"):
                    continue
                for step in r.get("per_step_evaluation", []) or []:
                    if step.get("awarded") is False:
                        missed[step.get("step", "unknown")] += 1
        if missed:
            mdf = pd.DataFrame({"Missed rubric step": list(missed.keys()), "Count": list(missed.values())}).sort_values("Count", ascending=False).head(15)
            st.dataframe(mdf, use_container_width=True, hide_index=True)
        else:
            st.info("No step-level missed-point data yet.")


# ============================================================
# Overview
# ============================================================
if page == "Overview":
    st.header("What is CBSE-Bench?")
    st.write(
        "CBSE-Bench is a public benchmark of real CBSE Class 10 board examination questions "
        "with official marking schemes. It measures how well AI models solve authentic exam "
        "questions using step-by-step rubric-based marking."
    )
    st.subheader("Why official marking schemes matter")
    st.write(
        "Official marking schemes define the exact points examiners award. Automated evaluation "
        "against these rubrics gives reproducible, auditable scores instead of subjective impressions."
    )
    st.subheader("Benchmark Design & 4-Step Methodology")
    st.markdown(
        "- **Subjects & 5-Year Scope:** Maths, Science, Social Science, and English across **2022–2026** Class 10 CBSE papers (**2,000 questions**: `1,670` Main 2022–2025 + `330` Held-out 2026), with a 500-question baseline check-in.\n"
        "- **Step-by-Step Auto-Marker & 50-Answer Teacher Check:** Evaluates answers against official CBSE marking schemes step by step, calibrated against 50 teacher-marked answers across **10 paid and open models**.\n"
        "- **Leaderboards & Failure Modes:** Ranked by subject and question type (`MCQ`, `Assertion-Reason`, `Very Short`, `Short`, `Long`, `Case-Based`, `Map/Diagram`), highlighting the **Top 10 question types every model fails**.\n"
        "- **Memorisation Trap Check:** Keeps **2026 Held-out (330 Qs)** separate from **2022–2025 Main (1,670 Qs)** to detect score drops on unseen newest-year papers."
    )

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Subjects", "4")
    c2.metric("Exam years", "2022-2026")
    c3.metric("Total questions", len(v3_rows))
    c4.metric("Participating models", len(CANONICAL_MODELS))
    c5, c6, c7, c8 = st.columns(4)
    c5.metric("Source papers", D["source_papers"])
    c6.metric("Raw extracted questions", D["raw_extracted_questions"])
    c7.metric("Selected benchmark", len(v3_rows))
    c8.metric("Held-out 2026", D["v3_counts"].get("by_split", {}).get("newest", 330))

    with st.expander("All 10 participating models & API platforms", expanded=False):
        mdf = pd.DataFrame([{"Model": m["name"], "API platform": m["platform"]} for m in CANONICAL_MODELS])
        st.dataframe(mdf, use_container_width=True, hide_index=True)

    try:
        from ea465_dashboard import render
        render(st)
    except Exception as exc:
        st.error(f"Could not load the interactive leaderboard: {exc}")

    st.subheader("Historical Kimi grades (separate)")
    for m in CANONICAL_MODELS:
        key = m["key"]
        grades = D["kimi"][key]["by_q"]
        if grades:
            valid = sum(1 for r in grades.values() if r.get("counts_toward_performance"))
            st.write(f"{m['name']}: {valid} valid grades, {len(grades)} records")

    st.caption(f"Last refreshed: {LAST_REFRESH}")

# ============================================================
# Dataset
# ============================================================
elif page == "Dataset":
    st.header("Dataset dashboard")
    df = pd.DataFrame(v3_rows)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Raw extracted questions", D["raw_extracted_questions"])
    c2.metric("Source papers", D["source_papers"])
    c3.metric("Selected benchmark", len(v3_rows))
    c4.metric("Diagram exclusions", D["diagram_info"].get("verified_count", 13))

    if not df.empty:
        if "subject" in df.columns:
            fig = px_bar_subject = None
            import plotly.express as px
            fig = px.bar(df["subject"].value_counts().reset_index(), x="subject", y="count", title="Subject distribution")
            st.plotly_chart(fig, use_container_width=True)
        if "year" in df.columns:
            import plotly.express as px
            fig = px.bar(df["year"].value_counts().sort_index().reset_index(), x="year", y="count", title="Year distribution")
            st.plotly_chart(fig, use_container_width=True)
        if "type" in df.columns:
            import plotly.express as px
            fig = px.pie(df, names="type", title="Question-type distribution")
            st.plotly_chart(fig, use_container_width=True)
        if "marks" in df.columns:
            import plotly.express as px
            fig = px.histogram(df, x="marks", title="Marks distribution")
            st.plotly_chart(fig, use_container_width=True)

    st.subheader("Split distribution")
    split_df = pd.DataFrame({"split": ["older (2022-2025)", "newest (2026)"], "count": [1670, 330]})
    import plotly.express as px
    fig = px.pie(split_df, names="split", values="count", title="Older vs held-out newest")
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("Initial 500 / Main 1670 / Held-out 330")
    st.write(f"Initial 500 subset questions: {len(D['v2_main_ids'])}")
    st.write(f"Main older-year questions: {sum(1 for r in v3_rows if r.get('split') == 'older')}")
    st.write(f"Reserved newest-year questions: {sum(1 for r in v3_rows if r.get('split') == 'newest')}")
    st.write(f"Scored subset (diagram exclusions applied): {len(D['v2_scored_ids'])}")

    st.subheader("Source verification status (120 sampled)")
    sv = D["sv_counts"]
    if sv:
        sdf = pd.DataFrame({"status": list(sv.keys()), "count": list(sv.values())})
        import plotly.express as px
        fig = px.bar(sdf, x="status", y="count", title="Source verification status")
        st.plotly_chart(fig, use_container_width=True)
        st.caption("Preliminary automated matches are distinguished from fully verified. Not all extracted questions are manually verified.")

    st.subheader("Searchable questions and marking schemes")
    q_subj = st.selectbox("Subject", ["All", "maths", "science", "sst", "english"], key="dq_subj")
    q_year = st.selectbox("Year", ["All"] + sorted({str(q.get("year")) for q in v3_rows}), key="dq_year")
    q_type = st.selectbox("Type", ["All"] + sorted({str(q.get("type")) for q in v3_rows}), key="dq_type")
    filtered = []
    for q in v3_rows:
        if q_subj != "All" and str(q.get("subject")) != q_subj:
            continue
        if q_year != "All" and str(q.get("year")) != q_year:
            continue
        if q_type != "All" and str(q.get("type")) != q_type:
            continue
        filtered.append(q)
    st.write(f"Matching questions: {len(filtered)}")
    if filtered:
        sel = st.selectbox("Question", [q.get("id") for q in filtered[:500]], key="dq_sel")
        q = next((x for x in filtered if x.get("id") == sel), None)
        if q:
            st.markdown("**Question**")
            st.write(q.get("question"))
            st.write("Marks:", q.get("marks"), "Type:", q.get("type"), "Year:", q.get("year"), "Split:", q.get("split"))
            ms = mark_by_id.get(sel)
            if ms:
                st.markdown("**Official marking scheme**")
                st.json(ms.get("marking_scheme"))
                if ms.get("reference_answer"):
                    st.write("Reference answer:", ms.get("reference_answer"))

# ============================================================
# Generation
# ============================================================
elif page == "Generation":
    st.header("Model generation dashboard")
    rows = []
    progress_rows = D.get("progress", [])
    progress_by_key = {r["key"]: r for r in progress_rows}
    for m in CANONICAL_MODELS:
        key = m["key"]
        g = D["gen"][key]
        init = _status_counts_for_answers(g["initial"])
        full = _status_counts_for_answers(g["full"])
        held_generation = _heldout_generation_counts(g["heldout"], D["heldout_ids"])
        merged = g["merged"]
        merged_counts = _status_counts_for_answers(merged)
        pr = progress_by_key.get(key, {})
        canonical_success = pr.get("canonical_success", merged_counts["success"])
        initial_success = pr.get("initial_success", init["success"])
        additional_success = pr.get("additional_success", max(0, canonical_success - initial_success))
        recovery_success = pr.get("recovery_success", 0)
        combined_success = pr.get("combined_success", canonical_success)
        remaining = pr.get("remaining", max(0, 1670 - combined_success))
        completion = pr.get("completion_pct", round(100.0 * combined_success / 1670, 1) if 1670 else 0.0)
        nontruncated_success = sum(
            1 for a in merged.values()
            if a.get("status") == "success"
            and not _is_truncated_answer(a)
        )
        status = pr.get("status", "Inactive")
        canonical_failed = pr.get("canonical_failed", merged_counts["failed"])
        recovery_failed = pr.get("recovery_failed", 0)
        canonical_truncated = pr.get("canonical_truncated", merged_counts["truncated"])
        recovery_truncated = pr.get("recovery_truncated", 0)
        canonical_missing = pr.get("canonical_missing", max(0, 1670 - merged_counts["total"]))
        recovery_active = pr.get("recovery_active", False)
        provenance_ok = pr.get("provenance_ok", True)
        issues = pr.get("provenance_issues", [])
        rows.append({
            "Model": m["name"],
            "API platform": m["platform"],
            "Combined successful answers": combined_success,
            "Target": 1670,
            "Remaining": pr.get("combined_remaining", remaining),
            "Completion %": completion,
            "Status": status,
            "Initial unique successes": initial_success,
            "Additional unique successes": additional_success,
            "Canonical successes": canonical_success,
            "Canonical failures": canonical_failed,
            "Canonical truncated": canonical_truncated,
            "Canonical missing": canonical_missing,
            "Recovery successes": recovery_success,
            "Recovery failures": recovery_failed,
            "Recovery truncated": recovery_truncated,
            "Combined remaining detail": pr.get("combined_remaining", remaining),
            "Provenance OK": provenance_ok,
            "Provenance issues": ", ".join(issues),
            "Held-out records": held_generation["processed"],
            "Held-out target": held_generation["target"],
            "Held-out success": held_generation["successful"],
            "Held-out failed": held_generation["failed"],
            "Held-out truncated": held_generation["truncated"],
            "Held-out remaining": held_generation["remaining"],
            "Held-out completion %": round(100.0 * held_generation["successful"] / held_generation["target"], 1) if held_generation["target"] else 0.0,
            "Held-out provenance": "; ".join(sorted({f"{run.get('provider') or 'unknown'}: {run.get('model_id') or 'unknown'}" for run in g["runs"] if run.get("bucket") == "heldout"})),
            "Retained tokens": _retained_tokens(merged),
            "Recovery active": recovery_active,
        })
    gdf = pd.DataFrame(rows)
    display_cols = ["Model", "API platform", "Combined successful answers", "Target", "Remaining", "Completion %", "Status"]
    gen_display = gdf[display_cols].copy()
    gen_display["Status"] = gen_display["Status"].map(
        lambda s: "🟢" if str(s).lower() in ("complete", "completed", "done", "active") else ("🟡" if "recover" in str(s).lower() else "⚪")
    )
    gen_styler = (
        gen_display.style
        .set_properties(subset=["Combined successful answers", "Target", "Remaining", "Completion %"], **{"text-align": "right"})
        .set_properties(subset=["Model"], **{"text-align": "left", "font-weight": "600"})
        .set_properties(subset=["Status"], **{"text-align": "center"})
        .background_gradient(subset=["Completion %"], cmap="Blues", vmin=0, vmax=100)
        .format({"Completion %": "{:.2f}%"}, na_rep="—")
    )
    with st.container():
        st.dataframe(
            gen_styler,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Model": st.column_config.TextColumn("Model", width="large", pinned=True),
                "API platform": st.column_config.TextColumn("API platform", width="small"),
                "Combined successful answers": st.column_config.NumberColumn("Answered", width="small", format="%d"),
                "Target": st.column_config.NumberColumn("Target", width="small", format="%d"),
                "Remaining": st.column_config.NumberColumn("Remaining", width="small", format="%d"),
                "Completion %": st.column_config.NumberColumn("Completion %", width="small", format="%.2f%%"),
                "Status": st.column_config.TextColumn("Status", width="small", help="🟢 Complete/Active · 🟡 Recovering · ⚪ Inactive"),
            },
        )

    st.caption("Generation completion above is answer coverage only. Evaluation completion is separate and is shown in the evaluation sections.")
    st.subheader("Generation progress")
    for r in rows:
        pct = r["Completion %"] / 100.0 if r["Completion %"] else 0.0
        st.write(f"{r['Model']}: {r['Combined successful answers']} / 1670 ({r['Completion %']}%)")
        st.progress(min(1.0, max(0.0, pct)))

    # Overall progress indicator
    total_combined = sum(r.get("combined_success", 0) for r in progress_rows) if progress_rows else int(gdf["Combined successful answers"].sum())
    st.metric("Combined successful answers across all models", f"{total_combined} / 16700", delta=f"{round(100.0*total_combined/16700,1)}%")
    st.caption("Mixed-configuration coverage: canonical and recovery answers are unioned by question ID; recovery settings differ from canonical generation settings.")
    if any(not r.get("Provenance OK", True) for r in rows):
        st.warning("Recovery provenance issues detected. See terminal monitor for details.")

    with st.expander("Detailed generation counts, provenance and token usage"):
        detail_cols = [
            "Model", "Initial unique successes", "Additional unique successes", "Canonical successes",
            "Canonical failures", "Canonical truncated", "Canonical missing", "Recovery successes",
            "Recovery failures", "Recovery truncated", "Combined successful answers", "Combined remaining detail",
            "Provenance OK", "Provenance issues", "Retained tokens", "Recovery active",
        ]
        st.dataframe(gdf[detail_cols], use_container_width=True, hide_index=True)

    st.subheader("2026 held-out generation (separate from main 1,670)")
    st.caption("Unique generation outcomes only. Remaining is the success shortfall, including failed or truncated answers; held-out grading/evaluation coverage is reported separately.")
    held_df = pd.DataFrame([
        {
            "Model": r["Model"],
            "Held-out successful answers": r["Held-out success"],
            "Failed": r["Held-out failed"],
            "Truncated": r["Held-out truncated"],
            "Target": r["Held-out target"],
            "Remaining": r["Held-out remaining"],
            "Completion %": r["Held-out completion %"],
            "Provider / actual model ID": r["Held-out provenance"],
        }
        for r in rows
    ])
    st.dataframe(held_df, use_container_width=True, hide_index=True)
    for r in rows:
        st.write(f"{r['Model']} held-out: {r['Held-out success']} / {r['Held-out target']} ({r['Held-out completion %']}%)")
        st.progress(min(1.0, max(0.0, r["Held-out completion %"] / 100.0)))

    from ea465_dashboard import render
    render(st)

    import plotly.express as px
    if not gdf.empty:
        fig = px.bar(gdf, x="Model", y="Combined successful answers", title="Successful generated answers (merged, deduplicated)")
        st.plotly_chart(fig, use_container_width=True)
        fig = px.bar(gdf, x="Model", y="Retained tokens", title="Retained token usage (merged records)")
        st.plotly_chart(fig, use_container_width=True)

    st.subheader("Configuration differences between runs")
    cfg_rows = []
    for m in CANONICAL_MODELS:
        for run in D["gen"][m["key"]]["runs"]:
            cfg_rows.append({
                "Model": m["name"],
                "Bucket": run["bucket"],
                "Max output tokens": run.get("max_output_tokens"),
                "Temperature": run.get("temperature"),
                "Reasoning effort": run.get("reasoning_effort"),
                "Thinking level": run.get("thinking_level"),
                "Stopped reason": run.get("stopped_reason"),
            })
    if cfg_rows:
        st.dataframe(pd.DataFrame(cfg_rows), use_container_width=True, hide_index=True)
    else:
        st.info("No generation runs discovered yet.")

    st.subheader("Infrastructure vs academic failures")
    st.write("Infrastructure failures (API/transport) are tracked separately from incorrect academic answers.")
    fail_rows = []
    for m in CANONICAL_MODELS:
        merged = D["gen"][m["key"]]["merged"]
        for status in ("failed", "empty", "truncated"):
            pass
        infra = sum(1 for a in merged.values() if a.get("status") in ("failed", "error") or (a.get("http_status") or 0) >= 400)
        fail_rows.append({"Model": m["name"], "Infra/API failures": infra, "Empty responses": sum(1 for a in merged.values() if a.get("status") == "empty"), "Truncated": sum(1 for a in merged.values() if _is_truncated_answer(a))})
    st.dataframe(pd.DataFrame(fail_rows), use_container_width=True, hide_index=True)

# ============================================================
# Leaderboard
# ============================================================
elif page == "Leaderboard":
    from ea465_dashboard import render
    tab_lb, tab_mem, tab_fail, tab_local = st.tabs(
        ["Leaderboard", "Memorization Risk", "Failure Analysis", "Local Models (Phase II)"]
    )
    with tab_lb:
        render(st)
    with tab_mem:
        _render_memorization_risk_comparison()
    with tab_fail:
        _render_failure_analysis_tabs()
    with tab_local:
        _render_local_phase2_feasibility()

elif page == "Local Models (Phase II)":
    _render_local_phase2_feasibility()

elif page == "Subject & Type Analysis":
    st.header("Subject-wise and question-type analysis")
    # Build Subject & Question-Type Leaderboards across all 10 models (unfiltered overview)
    q_meta_lookup = {q.get("id"): q for q in v3_rows if q.get("id")}
    all_valid_rows = []
    for m in CANONICAL_MODELS:
        for r in D["glm"][m["key"]]["by_q"].values():
            if not r.get("counts_toward_performance"):
                continue
            qid = r.get("question_id")
            meta = q_meta_lookup.get(qid)
            if meta is None:
                import re
                ym = re.match(r"(\d{4})-", qid or "")
                meta = {
                    "subject": (qid or "").split("-")[1] if "-" in (qid or "") else None,
                    "type": r.get("type"),
                    "year": int(ym.group(1)) if ym else None,
                }
            all_valid_rows.append({
                "Model": m["name"],
                "Subject": str(meta.get("subject") or "unknown"),
                "Type": str(meta.get("type") or "unknown"),
                "Year": meta.get("year"),
                "Awarded": float(r.get("awarded_marks") or 0.0),
                "Max": float(r.get("max_marks") or 0.0),
            })

    if all_valid_rows:
        full_df = pd.DataFrame(all_valid_rows)
        tab_subj_m, tab_type_m = st.tabs(["Leaderboard by Subject", "Leaderboard by Question Type"])
        with tab_subj_m:
            s_piv = full_df.groupby(["Model", "Subject"], as_index=False)[["Awarded", "Max"]].sum()
            s_piv["Pct"] = (s_piv["Awarded"] / s_piv["Max"].replace(0, float("nan")) * 100.0).round(2)
            s_mat = s_piv.pivot(index="Model", columns="Subject", values="Pct").reset_index()
            st.dataframe(s_mat, use_container_width=True, hide_index=True)
        with tab_type_m:
            t_piv = full_df.groupby(["Model", "Type"], as_index=False)[["Awarded", "Max"]].sum()
            t_piv["Pct"] = (t_piv["Awarded"] / t_piv["Max"].replace(0, float("nan")) * 100.0).round(2)
            t_mat = t_piv.pivot(index="Model", columns="Type", values="Pct").reset_index()
            st.dataframe(t_mat, use_container_width=True, hide_index=True)

    st.divider()
    st.subheader("Filtered Leaderboard")
    model_sel = st.selectbox("Model", ["All evaluated"] + [m["name"] for m in CANONICAL_MODELS], index=0)
    subject_sel = st.selectbox("Subject", ["All", "maths", "science", "sst", "english"], key="sa_subj")
    type_sel = st.selectbox("Type", ["All"] + sorted({str(q.get("type")) for q in v3_rows}), key="sa_type")
    year_sel = st.selectbox("Year", ["All"] + sorted({str(q.get("year")) for q in v3_rows}), key="sa_year")

    # Build table from GLM 5.3 Flash grades (provisional V3 + compatible initial runs)
    analysis_rows = []
    for m in CANONICAL_MODELS:
        for r in D["glm"][m["key"]]["by_q"].values():
            if not r.get("counts_toward_performance"):
                continue
            qid = r.get("question_id")
            meta = None
            for q in v3_rows:
                if q.get("id") == qid:
                    meta = q
                    break
            if meta is None:
                # fallback
                import re
                ym = __import__("re").match(r"(\d{4})-", qid or "")
                meta = {"subject": (qid or "").split("-")[1] if "-" in (qid or "") else None,
                        "type": r.get("type"), "year": int(ym.group(1)) if ym else None}
            if subject_sel != "All" and str(meta.get("subject")) != subject_sel:
                continue
            if type_sel != "All" and str(meta.get("type")) != type_sel:
                continue
            if year_sel != "All" and str(meta.get("year")) != year_sel:
                continue
            if model_sel not in ("All evaluated", m["name"]):
                continue
            analysis_rows.append({
                "Model": m["name"],
                "Subject": meta.get("subject"),
                "Type": meta.get("type"),
                "Year": meta.get("year"),
                "Awarded": r.get("awarded_marks"),
                "Max": r.get("max_marks"),
            })
    if analysis_rows:
        adf = pd.DataFrame(analysis_rows)
        # aggregate by model first
        agg = adf.groupby("Model").apply(lambda x: pd.Series({
            "Questions": int(len(x)),
            "Marks": round(float(x["Awarded"].sum()), 2),
            "Max": round(float(x["Max"].sum()), 2),
            "Score %": round(float(x["Awarded"].sum()) / float(x["Max"].sum()) * 100, 2) if x["Max"].sum() else 0.0,
        })).reset_index().sort_values("Score %", ascending=False).reset_index(drop=True)
        agg.insert(0, "Rank", range(1, len(agg) + 1))
        agg_styler = (
            agg.style
            .set_properties(subset=["Rank", "Questions", "Marks", "Max", "Score %"], **{"text-align": "right"})
            .set_properties(subset=["Model", "Score %"], **{"font-weight": "600"})
            .set_properties(subset=["Model"], **{"text-align": "left"})
            .background_gradient(subset=["Score %"], cmap="Blues", vmin=0, vmax=100)
            .format({"Rank": "{:.0f}", "Questions": "{:.0f}", "Marks": "{:.2f}", "Max": "{:.2f}", "Score %": "{:.2f}%"})
        )
        with st.container():
            st.dataframe(
                agg_styler,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Rank": st.column_config.NumberColumn("Rank", width="small", pinned=True, format="%d"),
                    "Model": st.column_config.TextColumn("Model", width="large", pinned=True),
                    "Questions": st.column_config.NumberColumn("Total (N)", width="small", format="%d"),
                    "Marks": st.column_config.NumberColumn("Marks", width="small", format="%.2f"),
                    "Max": st.column_config.NumberColumn("Max", width="small", format="%.2f"),
                    "Score %": st.column_config.NumberColumn("Score %", width="small", format="%.2f%%"),
                },
            )
        import plotly.express as px
        fig = px.bar(agg, x="Model", y="Score %", title="Score % by model (filtered)")
        st.plotly_chart(fig, use_container_width=True)
        with st.expander(f"Inspect {len(adf)} individual graded records"):
            st.dataframe(adf, use_container_width=True, hide_index=True)

        st.subheader("Leaderboard by Subject (Model × Subject Score %)")
        subj_piv = adf.groupby(["Model", "Subject"]).apply(
            lambda x: round(x["Awarded"].sum() / x["Max"].sum() * 100, 2) if x["Max"].sum() else 0.0
        ).unstack(fill_value="—").reset_index()
        st.dataframe(subj_piv, use_container_width=True, hide_index=True)

        st.subheader("Leaderboard by Question Type (Model × Type Score %)")
        type_piv = adf.groupby(["Model", "Type"]).apply(
            lambda x: round(x["Awarded"].sum() / x["Max"].sum() * 100, 2) if x["Max"].sum() else 0.0
        ).unstack(fill_value="—").reset_index()
        st.dataframe(type_piv, use_container_width=True, hide_index=True)
    else:
        st.info("No evaluated data for the selected filters yet. All 10 models are listed but pending scores are not treated as zero.")

    # All 10 models presence table
    st.subheader("All 10 models (including pending)")
    pres = pd.DataFrame([
        {
            "Model": m["name"],
            "Platform": m["platform"],
            "Total (N)": len(D["glm"][m["key"]]["by_q"]),
            "Status": "🔵" if D["glm"][m["key"]]["by_q"] else "⚪",
        }
        for m in CANONICAL_MODELS
    ])
    pres_styler = (
        pres.style
        .set_properties(subset=["Total (N)"], **{"text-align": "right"})
        .set_properties(subset=["Model"], **{"text-align": "left", "font-weight": "600"})
        .set_properties(subset=["Status"], **{"text-align": "center"})
    )
    with st.container():
        st.dataframe(
            pres_styler,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Model": st.column_config.TextColumn("Model", width="large", pinned=True),
                "Platform": st.column_config.TextColumn("Platform", width="small"),
                "Total (N)": st.column_config.NumberColumn("GLM grades", width="small", format="%d"),
                "Status": st.column_config.TextColumn("Status", width="small", help="🔵 Evaluated · ⚪ Pending"),
            },
        )

# ============================================================
# Failure Analysis
# ============================================================
elif page == "Failure Analysis":
    st.header("Failure analysis")
    _render_failure_analysis_tabs()

# ============================================================
# Memorisation
# ============================================================
elif page == "Memorisation (Held-out)":
    st.header("Memorisation Analysis: Older (2022–2025) vs Held-Out (2026)")
    st.write(
        "Older papers (2022–2025: 1,670 questions) may appear in model pre-training data. "
        "The newest 2026 papers (330 questions) are kept separate; a sharp drop on 2026 indicates potential memorisation."
    )

    _render_memorization_risk_comparison()

    st.divider()
    with st.expander("Detailed 2026 Held-Out Leaderboard & Subject Split"):
        counts = D["v3_counts"].get("by_subject_split", {})
        if counts:
            rows = []
            for subj, sp in counts.items():
                rows.append({"Subject": subj, "Main (2022–2025)": sp.get("older", 0), "Held-out (2026)": sp.get("newest", 0)})
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
        from ea465_dashboard import render
        render(st, ("heldout",))

    st.caption(
        "A drop in newest-year performance may indicate memorisation or distribution differences; "
        "it does not prove training-data contamination."
    )

# ============================================================
# Answer Explorer
# ============================================================
elif page == "Answer Explorer":
    st.header("Answer comparison explorer")
    model_opts = [m["key"] for m in CANONICAL_MODELS]
    model_labels = {m["key"]: m["name"] for m in CANONICAL_MODELS}
    m1 = st.selectbox("Model A", model_opts, format_func=lambda k: model_labels[k], index=0)
    m2 = st.selectbox("Model B (compare)", ["None"] + model_opts, format_func=lambda k: "None" if k == "None" else model_labels[k], index=0)

    subj = st.selectbox("Subject", ["All", "maths", "science", "sst", "english"], key="ae_subj")
    year = st.selectbox("Year", ["All"] + sorted({str(q.get("year")) for q in v3_rows}), key="ae_year")
    qtype = st.selectbox("Question type", ["All"] + sorted({str(q.get("type")) for q in v3_rows}), key="ae_type")
    ae_scope = st.selectbox(
        "Question coverage filter",
        [
            "Answered by all 10 API models + Local Gemma",
            "Answered by all 10 API models",
            "All questions",
        ],
        index=0,
        key="ae_scope",
    )

    loc_succ_qids = set()
    loc_ans_path_ae = ROOT / "data" / "runs" / "local-gemma4-26b" / "full1670_main" / "answers.jsonl"
    if ae_scope == "Answered by all 10 API models + Local Gemma" and loc_ans_path_ae.is_file():
        for line in loc_ans_path_ae.read_text(encoding="utf-8", errors="replace").splitlines():
            if '"success"' in line:
                try:
                    cand_r = json.loads(line)
                    if cand_r.get("status") == "success" and cand_r.get("question_id"):
                        loc_succ_qids.add(cand_r["question_id"])
                except Exception:
                    pass

    def _has_api_answer(key, qid):
        if qid in D["gen"][key]["merged"]:
            return (D["gen"][key]["merged"][qid] or {}).get("status") == "success"
        for bucket in ("initial", "full", "heldout"):
            if qid in D["gen"][key][bucket]:
                return (D["gen"][key][bucket][qid] or {}).get("status") == "success"
        return False

    filtered = []
    for q in v3_rows:
        qid_cand = q.get("id")
        if subj != "All" and str(q.get("subject")) != subj:
            continue
        if year != "All" and str(q.get("year")) != year:
            continue
        if qtype != "All" and str(q.get("type")) != qtype:
            continue
        if ae_scope != "All questions":
            if not all(_has_api_answer(m_k, qid_cand) for m_k in model_opts):
                continue
            if ae_scope == "Answered by all 10 API models + Local Gemma" and qid_cand not in loc_succ_qids:
                continue
        filtered.append(q)
    st.write(f"Matching questions: {len(filtered)}")
    qids = [q.get("id") for q in filtered] if filtered else []
    sel_qid = st.selectbox("Question ID", qids) if qids else None
    if not sel_qid:
        st.info("No questions match the selected filters.")
    show_all_models = st.checkbox("Show all models' answers for this question", value=True)
    q = next((x for x in v3_rows if x.get("id") == sel_qid), None)

    def get_answer(key, qid):
        merged = D["gen"][key]["merged"]
        if qid in merged:
            return merged[qid]
        # search all buckets
        for bucket in ("initial", "full", "heldout"):
            if qid in D["gen"][key][bucket]:
                return D["gen"][key][bucket][qid]
        return None

    def get_kimi_grade(key, qid):
        return D["glm"][key]["by_q"].get(qid)

    if q:
        st.markdown("**Question**")
        st.write(q.get("question"))
        st.write("Max marks:", q.get("marks"), "Type:", q.get("type"), "Year:", q.get("year"), "Split:", q.get("split"))
        ms = mark_by_id.get(sel_qid)
        if ms:
            st.markdown("**Official marking scheme**")
            st.json(ms.get("marking_scheme"))
            if ms.get("reference_answer"):
                st.write("Reference answer:", ms.get("reference_answer"))

        for key, label in [(m1, "Model A")]:
            r = get_answer(key, sel_qid)
            st.markdown(f"**{label}: {model_labels[key]}**")
            if r:
                st.write("Status:", r.get("status"))
                st.write(r.get("answer"))
                st.write("Tokens:", r.get("token_usage"))
                st.write("Latency ms:", r.get("latency_ms"))
                st.write("Config:", r.get("model_config"))
                st.write("Finish reason:", r.get("finish_reason"))
            else:
                st.info("No answer")
        if m2 != "None":
            r = get_answer(m2, sel_qid)
            st.markdown(f"**Model B: {model_labels[m2]}**")
            if r:
                st.write("Status:", r.get("status"))
                st.write(r.get("answer"))
                st.write("Tokens:", r.get("token_usage"))
            else:
                st.info("No answer")

        # grades
        for key in ([m1] + ([m2] if m2 != "None" else [])):
            g = get_kimi_grade(key, sel_qid)
            if g:
                st.write(f"GLM 5.3 Flash grade ({model_labels[key]}): {g.get('awarded_marks')} / {g.get('max_marks')} ({g.get('review_status')})")
            else:
                st.write(f"GLM 5.3 Flash grade ({model_labels[key]}): Pending Evaluation")
            # historical gemini
            hg = D["gemini_hist"][key]["by_q"].get(sel_qid)
            if hg:
                st.write(f"Historical Gemini grade ({model_labels[key]}): {hg.get('awarded_marks')} / {hg.get('max_marks')} (experimental)")

        if show_all_models:
            st.subheader("All Models & How They Answered This Question")
            # Load Local Gemma 4 26B answer & grade on-demand for sel_qid
            loc_ans_row = None
            loc_ans_path = ROOT / "data" / "runs" / "local-gemma4-26b" / "full1670_main" / "answers.jsonl"
            if loc_ans_path.is_file():
                for line in loc_ans_path.read_text(encoding="utf-8", errors="replace").splitlines():
                    if sel_qid in line:
                        try:
                            cand_r = json.loads(line)
                            if cand_r.get("question_id") == sel_qid:
                                if loc_ans_row is None or cand_r.get("status") == "success":
                                    loc_ans_row = cand_r
                        except Exception:
                            pass
            loc_grade_text = "Pending"
            v_loc_base = ROOT / "data" / "grades" / "local_phase2_vercel" / "gemma4-26b" / "main"
            for sub_dir in ("or_resolved", "completed", "deterministic", "manual_review"):
                gp = v_loc_base / sub_dir / f"{sel_qid}.json"
                if gp.is_file():
                    try:
                        gr = json.loads(gp.read_bytes())
                        aw = gr.get("awarded_marks") if sub_dir in ("deterministic", "or_resolved") else (gr.get("grade") or {}).get("awarded_marks")
                        mx = gr.get("max_marks") if sub_dir in ("deterministic", "or_resolved") else (gr.get("grade") or {}).get("max_marks")
                        loc_grade_text = f"{aw} / {mx} ({gr.get('status')}, {sub_dir})"
                    except Exception:
                        pass
                    break

            summary_rows = []
            model_cards = []
            for m_item in CANONICAL_MODELS:
                mk, mn = m_item["key"], m_item["name"]
                ans_r = get_answer(mk, sel_qid)
                gr = get_kimi_grade(mk, sel_qid)
                st_str = (ans_r or {}).get("status", "missing")
                lat_ms = (ans_r or {}).get("latency_ms")
                lat_s = round(lat_ms / 1000.0, 2) if isinstance(lat_ms, (int, float)) else None
                gr_str = f"{gr.get('awarded_marks')} / {gr.get('max_marks')} ({gr.get('review_status')})" if gr else "Pending"
                summary_rows.append({"Model": mn, "Status": st_str, "Latency (s)": lat_s, "Grade": gr_str})
                model_cards.append((mn, st_str, gr_str, (ans_r or {}).get("answer") or ""))

            # Append Local Gemma 4 26B
            loc_st = (loc_ans_row or {}).get("status", "missing")
            loc_lat_ms = (loc_ans_row or {}).get("latency_ms")
            loc_lat_s = round(loc_lat_ms / 1000.0, 2) if isinstance(loc_lat_ms, (int, float)) else None
            summary_rows.append({"Model": "Local Gemma 4 26B (RTX 5070 Ti)", "Status": loc_st, "Latency (s)": loc_lat_s, "Grade": loc_grade_text})
            model_cards.append(("Local Gemma 4 26B (RTX 5070 Ti)", loc_st, loc_grade_text, (loc_ans_row or {}).get("answer") or ""))

            st.dataframe(pd.DataFrame(summary_rows), use_container_width=True, hide_index=True)
            for mn, st_str, gr_str, ans_txt in model_cards:
                with st.expander(f"{mn} — {st_str} | Grade: {gr_str}", expanded=(mn == "Local Gemma 4 26B (RTX 5070 Ti)")):
                    if ans_txt:
                        st.write(ans_txt)
                    else:
                        st.info("No answer available for this question.")

        st.write("Source paper reference:", q.get("source") if q.get("source") else v3_rows and "v3_full2000")

    st.subheader("Demonstration examples (all four subjects)")
    for subj in ["maths", "science", "sst", "english"]:
        qs = [q for q in v3_rows if str(q.get("subject")) == subj]
        if not qs:
            continue
        q0 = qs[0]
        st.markdown(f"**{subj.title()} example: {q0.get('id')}**")
        st.write(q0.get("question")[:300])
        # find first model with success answer
        for m in CANONICAL_MODELS:
            r = get_answer(m["key"], q0.get("id"))
            if r and r.get("status") == "success":
                st.text_area(f"{m['name']} answer", r.get("answer", ""), height=120, key=f"demo_{subj}_{m['key']}")
                break

# ============================================================
# Auto-marker & Human Validation
# ============================================================
elif page == "Auto-marker & Human Validation":
    st.header("Auto-marker and human validation")
    st.write("Workflow: Question → Model Answer → Official Marking Scheme → Step-by-Step Evaluation → Awarded Marks → Human Validation")

    st.subheader("GLM 5.3 Flash primary evaluation progress")
    for m in CANONICAL_MODELS:
        grades = D["glm"][m["key"]]["by_q"]
        valid = sum(1 for r in grades.values() if r.get("counts_toward_performance"))
        je = sum(1 for r in grades.values() if r.get("review_status") == "judge_error")
        st.write(f"{m['name']}: {valid} valid, {je} judge errors, {len(grades)} records")

    st.subheader("Judge runs and API platforms")
    if _progress_agg is not None:
        eval_rows = []
        for r in _progress_agg.eval_progress():
            eval_rows.append({
                "Run": r["run_dir"],
                "Judge": r["judge_model"],
                "Judge platform": r["judge_platform"],
                "Evaluated model": r["evaluated_model"],
                "Records": r["records"],
                "Valid": r["valid"],
            })
        if eval_rows:
            st.dataframe(pd.DataFrame(eval_rows), use_container_width=True, hide_index=True)

    st.subheader("Historical Gemini experiments (separate)")
    for m in CANONICAL_MODELS:
        grades = D["gemini_hist"][m["key"]]["by_q"]
        if grades:
            valid = sum(1 for r in grades.values() if r.get("counts_toward_performance"))
            st.write(f"{m['name']}: {valid} valid, {len(grades)} records (experimental)")

    st.subheader("Step-wise evaluation example")
    example_grade = None
    for m in CANONICAL_MODELS:
        for r in D["glm"][m["key"]]["by_q"].values():
            if r.get("counts_toward_performance"):
                example_grade = r
                break
        if example_grade:
            break
    if example_grade:
        st.json({
            "question_id": example_grade.get("question_id"),
            "awarded": example_grade.get("awarded_marks"),
            "max": example_grade.get("max_marks"),
            "per_step": example_grade.get("per_step_evaluation", [])[:5],
        })
    else:
        st.info("No valid GLM 5.3 Flash grade example available yet.")

    st.subheader("Human validation progress")
    st.write(f"Graded: {D['human_graded_count']} / 50")
    st.write("Target agreement: 90% within one mark. Agreement metrics (MAE, exact/within-one) will be computed "
             "when sufficient paired human/auto grades exist.")
    st.progress(D["human_graded_count"] / 50.0 if 50 else 0.0)
    st.caption("Internal human evaluation is not presented as qualified teacher validation. "
               "Blind evaluation identity map is not exposed.")

# ============================================================
# Evaluator Comparison
# ============================================================
elif page == "Evaluator Comparison":
    st.header("Evaluator (judge) comparison")
    st.write("Compares saved judge pilots. Each judge remains separate; marks are not averaged across judges.")
    pilot_root = DATA / "grades" / "judge_pilots"
    judges = {}
    if pilot_root.exists():
        for judge_dir in sorted(pilot_root.iterdir()):
            if not judge_dir.is_dir():
                continue
            for model_dir in sorted(judge_dir.iterdir()):
                sp = model_dir / "scores.jsonl"
                if sp.exists():
                    judges[f"{judge_dir.name} / {model_dir.name}"] = (sp, model_dir)
    if not judges:
        st.info("No judge pilot scores found yet. Run the GLM 5.3 Flash and Mistral Large 4 pilots first.")
    else:
        rows = []
        loaded = {}
        for name, (sp, model_dir) in judges.items():
            records = read_jsonl(sp)
            loaded[name] = records
            manifest = load_json(model_dir / "run_manifest.json")
            valid = sum(1 for r in records if r.get("counts_toward_performance"))
            failed = sum(1 for r in records if r.get("review_status") in ("judge_error", "invalid_judge_response", "failed_request"))
            subj = [r for r in records if str(r.get("scoring_method", "")).lower() != "deterministic"]
            subj_valid = sum(1 for r in subj if r.get("counts_toward_performance"))
            tokens = sum((r.get("token_usage") or {}).get("total", 0) for r in records)
            cost = sum(float(r.get("estimated_cost_usd", 0) or 0) for r in records)
            latency = None
            if manifest and manifest.get("started_at") and manifest.get("finished_at"):
                try:
                    from datetime import datetime
                    s = datetime.strptime(manifest["started_at"], "%Y-%m-%dT%H:%M:%SZ")
                    f = datetime.strptime(manifest["finished_at"], "%Y-%m-%dT%H:%M:%SZ")
                    latency = round((f - s).total_seconds(), 1)
                except Exception:
                    latency = None
            rows.append({
                "Judge": name,
                "Records": len(records),
                "Valid": valid,
                "Failed": failed,
                "Subjective success rate": (round(100.0 * subj_valid / len(subj), 1) if subj else None),
                "Tokens": tokens,
                "Estimated cost (USD)": round(cost, 4),
                "Latency (s)": latency,
            })
        st.dataframe(pd.DataFrame(rows), use_container_width=True)

        if len(loaded) >= 2 and jc is not None:
            st.subheader("Pairwise agreement")
            result = jc.compare_judges({n: recs for n, recs in loaded.items()})
            pw_rows = []
            for key, val in result.get("pairwise", {}).items():
                pw_rows.append({
                    "Comparison": key,
                    "Common questions": val.get("common_questions"),
                    "Exact agreement": val.get("exact_agreement"),
                    "Exact %": val.get("exact_agreement_pct"),
                    "Within one mark": val.get("within_one_mark"),
                    "Within one %": val.get("within_one_mark_pct"),
                    "Mean abs. difference": val.get("mean_absolute_difference"),
                    "Rubric-level agreement %": val.get("rubric_level_agreement_pct"),
                })
            if pw_rows:
                st.dataframe(pd.DataFrame(pw_rows), use_container_width=True)

        human_path = DATA / "teacher_validation" / "internal_human50" / "human_grades.jsonl"
        human = read_jsonl(human_path)
        if human and jc is not None and len(loaded) >= 1:
            st.subheader("Comparison against human-graded answers")
            hc_rows = []
            # Use direct human comparison helper.
            for name, recs in loaded.items():
                hc = jc._human_comparison(recs, human)
                if hc:
                    hc_rows.append({"Judge": name, **hc})
            if hc_rows:
                st.dataframe(pd.DataFrame(hc_rows), use_container_width=True)
            else:
                st.caption("No overlapping human-graded questions yet.")

    st.subheader("Secondary judge: GPT-OSS 120B (Groq)")
    st.write("Available GPT-OSS 120B secondary judge results are shown separately from the GLM primary leaderboard.")
    groq_files = sorted((DATA / "grades" / "gpt-oss-120b").glob("**/scores.jsonl"))
    groq_files = [p for p in groq_files if "backup" not in str(p).lower()]
    if not groq_files:
        st.info("No GPT-OSS 120B (Groq) scores found.")
    else:
        g_rows = []
        for sp in groq_files:
            recs = read_jsonl(sp)
            valid = sum(1 for r in recs if r.get("counts_toward_performance"))
            failed = sum(1 for r in recs if r.get("review_status") in ("judge_error", "invalid_judge_response", "failed_request"))
            g_rows.append({
                "File": str(sp.relative_to(ROOT)),
                "Records": len(recs),
                "Valid": valid,
                "Failed/unresolved": len(recs) - valid,
                "Judge errors": failed,
            })
        st.dataframe(pd.DataFrame(g_rows), use_container_width=True)

        st.subheader("Common-question comparison: GLM primary vs GPT-OSS 120B (Groq)")
        cmp_rows = []
        for sp in groq_files:
            recs = read_jsonl(sp)
            by_model = {}
            for r in recs:
                if r.get("counts_toward_performance"):
                    by_model.setdefault(r.get("evaluated_model_id"), {})[r.get("question_id")] = r
            for mid, qmap in by_model.items():
                key = MODEL_ID_TO_KEY.get(mid)
                if key is None:
                    continue
                glm_q = {qid: rr for qid, rr in D["glm"][key]["by_q"].items() if rr.get("counts_toward_performance")}
                common = sorted(set(qmap) & set(glm_q))
                if not common:
                    continue
                diffs = [abs(float(qmap[q].get("awarded_marks", 0)) - float(glm_q[q].get("awarded_marks", 0))) for q in common]
                exact = sum(1 for d in diffs if d < 1e-9)
                within = sum(1 for d in diffs if d <= 1.0 + 1e-9)
                cmp_rows.append({
                    "Secondary file": str(sp.relative_to(ROOT)),
                    "Evaluated model": mid,
                    "Common valid questions": len(common),
                    "Exact agreement": exact,
                    "Exact %": round(100.0 * exact / len(common), 2),
                    "Within one mark": within,
                    "Within one %": round(100.0 * within / len(common), 2),
                    "Mean abs. difference": round(sum(diffs) / len(diffs), 4),
                })
        if cmp_rows:
            st.dataframe(pd.DataFrame(cmp_rows), use_container_width=True)
        else:
            st.info("No overlapping valid question IDs between GLM primary and GPT-OSS 120B secondary yet.")

    st.subheader("Same-family bias check")
    st.warning("Potential same-family bias: GLM 5.3 Flash judge vs benchmark participant GLM 4.7 Flash; "
               "Mistral Large 4 judge vs benchmark participant Mistral Small 3.1. Compare these judges against "
               "Kimi and the available human grades before drawing conclusions.")

# ============================================================
# Cost & Resources
# ============================================================
elif page == "Cost & Resources":
    st.header("Cost and resource tracking")
    rows = []
    for m in CANONICAL_MODELS:
        merged = D["gen"][m["key"]]["merged"]
        lats = _retained_latency(merged)
        rows.append({
            "Model": m["name"],
            "Platform": m["platform"],
            "Retained tokens": _retained_tokens(merged),
            "Avg latency ms": (round(sum(lats) / len(lats), 1) if lats else None),
            "Answer records": len(merged),
        })
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    st.caption("Token and latency figures above reflect retained answer records.")

# ============================================================
# Methodology
# ============================================================
elif page == "Methodology":
    st.header("Methodology and reproducibility")
    st.write("**Dataset source and extraction:** Official CBSE PDFs collected per manifest.csv; questions extracted to JSON.")
    st.write("**Benchmark selection:** v3_full2000 contains 2,000 questions: 1,670 older (2022-2025) + 330 held-out (2026).")
    st.write("**Model configuration:** Each run manifest stores model, provider, max output tokens, temperature, reasoning/thinking settings.")
    st.write("**Initial/main/held-out splits:** Initial 500 subset is contained in the 1,670 older-year questions; 330 newest-year are reserved.")
    st.write("**Marking scheme extraction:** Official marking schemes parsed to step-level rubrics.")
    st.write("**Automated evaluation:** GLM 5.3 Flash via NVIDIA NIM is the primary evaluator; historical Gemini/Kimi experiments are separate.")
    st.write("**Human validation:** 50-sample blind internal evaluation; target 90% agreement within one mark.")
    st.write("**Fair model comparison:** Use common evaluated subsets and disclose coverage; pending models are not scored as zero.")
    st.write("**Known limitations:** Partial evaluation coverage; 58/120 source-verification rows pending, 7 unreadable; held-out coverage is reported separately in V7.")
    st.write("**Reproducibility:** No README.md is present in the repository, so the original one-command reproducibility requirement is not currently fulfilled. "
             "Safe local dashboard launch (no paid inference):")
    st.code("streamlit run cbse_bench_site.py", language="powershell")

# ============================================================
# Downloads
# ============================================================
elif page == "Downloads":
    st.header("Downloads")
    summary_path = DATA / "results" / "summary.json"
    if summary_path.exists():
        st.download_button("Download summary.json", summary_path.read_bytes(), file_name="summary.json")
    if v3_rows:
        st.download_button("Download benchmark CSV", pd.DataFrame(v3_rows).to_csv(index=False).encode(), file_name="benchmark_v3.csv")
    if D["v3_ms"]:
        st.download_button("Download marking schemes CSV", pd.DataFrame(D["v3_ms"]).to_csv(index=False).encode(), file_name="marking_schemes_v3.csv")
    st.caption(f"Last refreshed: {LAST_REFRESH}")

st.sidebar.caption(f"Last refreshed: {LAST_REFRESH}")
