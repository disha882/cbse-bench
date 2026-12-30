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
            "Leaderboard",
            "Local Models (Phase II)",
            "Subject & Type Analysis",
            "Failure Analysis",
            "Memorisation (Held-out)",
            "Answer Explorer",
            "Auto-marker & Human Validation",
            "Cost & Resources",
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
        _pages,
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


@st.cache_data(ttl=3600, show_spinner=False)
def _load_local_phase2_live_stats() -> dict:
    """Compute live Local Gemma 4 26B answer and grade counts from disk."""
    ans_path = DATA / "runs" / "local-gemma4-26b" / "full1670_main" / "answers.jsonl"
    rows = read_jsonl(ans_path)
    ok_rows = [r for r in rows if r.get("status") == "success"]
    lats = [float(r["latency_ms"]) / 1000.0 for r in ok_rows if r.get("latency_ms") is not None]
    avg_s = round(sum(lats) / len(lats), 2) if lats else 0.0
    total_min = round(sum(lats) / 60.0, 2) if lats else 0.0
    q_hr = round(3600.0 / avg_s) if avg_s > 0 else 0

    vercel_valid = 0
    for cp in (DATA / "grades" / "local_phase2_vercel").glob("**/completed/*.json"):
        rec = load_json(cp)
        if isinstance(rec, dict) and rec.get("status") == "valid":
            vercel_valid += 1

    sarvam_valid = sarvam_mr = 0
    for cp in (DATA / "grades" / "local_phase2_sarvam").glob("**/completed/*.json"):
        rec = load_json(cp)
        if not isinstance(rec, dict):
            continue
        if rec.get("status") == "valid":
            sarvam_valid += 1
        elif rec.get("status") == "manual_review":
            sarvam_mr += 1

    return {
        "processed": len(rows),
        "success": len(ok_rows),
        "avg_s": avg_s,
        "total_min": total_min,
        "q_hr": q_hr,
        "vercel_valid": vercel_valid,
        "sarvam_valid": sarvam_valid,
        "sarvam_mr": sarvam_mr,
    }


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

    live_local = _load_local_phase2_live_stats()
    c1, c2, c3 = st.columns(3)
    c1.metric(
        "Generated Answers (Main)",
        f"{live_local['success']:,} / 1,670",
        f"{round(100.0 * live_local['success'] / 1670, 1)}% successful ({live_local['processed']:,} processed)",
    )
    c2.metric(
        "Written AI Grades (Vercel + Sarvam)",
        f"{live_local['vercel_valid'] + live_local['sarvam_valid']:,}",
        f"{live_local['vercel_valid']} Vercel · {live_local['sarvam_valid']} Sarvam (+{live_local['sarvam_mr']} review)",
    )
    c3.metric(
        "Generation Time",
        f"{live_local['total_min']:.2f} min",
        f"{live_local['avg_s']:.2f} s/Q avg ({live_local['q_hr']} Q/hr)",
    )

    st.caption(
        "Counts above are computed live from `data/runs/local-gemma4-26b/full1670_main/answers.jsonl` "
        "and `data/grades/local_phase2_{vercel,sarvam}`; the tables below show the 5-model screening and 344-question strict common set."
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
        "Pairwise common sets: Local Gemma 4 26B vs Cloud Gemma (508 Qs): 97.83% vs 98.24% (-0.41 pp) | "
        "Local Gemma 4 26B vs Meta Muse Ember (429 Qs): 97.20% vs 98.53% (-1.33 pp) | "
        "Local Gemma 4 26B vs Gemini 3.5 Flash Lite (515 Qs): 97.49% vs 97.55% (-0.06 pp)."
    )

    col_s, col_t = st.columns(2)
    with col_s:
        st.markdown("#### 3. Local Gemma 4 26B Subject Performance & Latency")
        st.dataframe(
            pd.DataFrame([
                {"Subject": "Mathematics", "Valid / Total": "412 / 495 (83.2%)", "Score %": 97.80, "Avg Lat.": "11.49 s", "Q/hr": 313.4, "Fail %": "2.0% (10/495)"},
                {"Subject": "English", "Valid / Total": "84 / 133 (63.2%)", "Score %": 97.42, "Avg Lat.": "28.20 s", "Q/hr": 127.7, "Fail %": "14.3% (19/133)"},
                {"Subject": "Social Science", "Valid / Total": "350 / 520 (67.3%)", "Score %": 96.76, "Avg Lat.": "10.48 s", "Q/hr": 343.5, "Fail %": "1.8% (7/397)"},
                {"Subject": "Science", "Valid / Total": "321 / 522 (61.5%)", "Score %": 96.68, "Avg Lat.": "8.63 s", "Q/hr": 417.0, "Fail %": "3.3% (12/361)"},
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


@st.cache_data(ttl=3600, show_spinner=False)
def _load_human_vs_ai_pairs(human_mtime: float) -> list[dict]:
    """Load paired Human vs. GLM 5.3 Flash auto-marker scores (cached; blind identity map not exposed)."""
    root_dir = DATA / "teacher_validation" / "internal_human50"
    id_map = load_json(root_dir / "identity_map.json") or {}
    human_records = read_jsonl(root_dir / "human_grades.jsonl")
    sample_rows = read_jsonl(root_dir / "sample.jsonl")
    sample_by_eid = {s.get("eval_id"): s for s in sample_rows if s.get("eval_id")}
    if not human_records or not id_map:
        return []

    alias_to_key = {
        "Gemini": "gemini-3.5-flash-lite",
        "GPT120": "gpt-oss-120b",
        "GPT20": "gpt-oss-20b",
        "Mistral": "mistral-small-3.1",
    }
    ai_by_pair = {}
    for gdir in (DATA / "grades" / "glm-5.3-flash", DATA / "grades" / "production_v6_1"):
        for sp in gdir.glob("**/scores.jsonl"):
            for rec in read_jsonl(sp):
                if rec.get("counts_toward_performance") and rec.get("awarded_marks") is not None:
                    mk = MODEL_ID_TO_KEY.get(rec.get("evaluated_model_id"))
                    if mk and rec.get("question_id"):
                        ai_by_pair[(mk, rec["question_id"])] = float(rec["awarded_marks"])
    for cp in (DATA / "grades" / "ea465_v7_live").glob("**/completed/*.json"):
        rec = load_json(cp)
        if not isinstance(rec, dict) or rec.get("status") != "valid":
            continue
        g = rec.get("grade") or rec
        if g.get("awarded_marks") is not None:
            mk = MODEL_ID_TO_KEY.get(g.get("evaluated_model_id")) or rec.get("model")
            qid = g.get("question_id") or rec.get("question_id")
            if mk and qid:
                ai_by_pair[(mk, qid)] = float(g["awarded_marks"])

    paired_rows = []
    for r in sorted(human_records, key=lambda x: str(x.get("eval_id") or "")):
        if r.get("review_status") != "graded" or r.get("human_marks") is None:
            continue
        eid = r.get("eval_id")
        mkey = alias_to_key.get((id_map.get(eid) or {}).get("model"))
        qid = r.get("question_id")
        if (mkey, qid) in ai_by_pair:
            hm = float(r.get("human_marks") or 0.0)
            am = ai_by_pair[(mkey, qid)]
            mx = float(r.get("max_marks") or 0.0)
            s = sample_by_eid.get(eid, {})
            diff = round(am - hm, 2)
            err_pct = round(100.0 * abs(diff) / mx, 1) if mx > 0 else 0.0
            paired_rows.append({
                "Eval ID": eid,
                "Question ID": qid,
                "Subject": str(s.get("subject") or "—").title(),
                "Human Marks": hm,
                "AI Auto-Marker": am,
                "Max Marks": mx,
                "Diff (AI − Human)": diff,
                "Error %": err_pct,
            })
    return paired_rows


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
        overall_df = full_df.groupby("Model", as_index=False)[["Awarded", "Max"]].sum()
        overall_df["Overall %"] = (overall_df["Awarded"] / overall_df["Max"].replace(0, float("nan")) * 100.0).round(2)
        overall_df = overall_df.sort_values("Overall %", ascending=False)
        full_order = overall_df["Model"].tolist()
        full_overall_map = dict(zip(overall_df["Model"], overall_df["Overall %"]))

        tab_subj_m, tab_type_m = st.tabs(["Leaderboard by Subject", "Leaderboard by Question Type"])
        with tab_subj_m:
            s_piv = full_df.groupby(["Model", "Subject"], as_index=False)[["Awarded", "Max"]].sum()
            s_piv["Pct"] = (s_piv["Awarded"] / s_piv["Max"].replace(0, float("nan")) * 100.0).round(2)
            s_mat = s_piv.pivot(index="Model", columns="Subject", values="Pct").reindex(full_order).reset_index()
            s_mat.insert(1, "Overall %", s_mat["Model"].map(full_overall_map))
            st.dataframe(s_mat, use_container_width=True, hide_index=True)
        with tab_type_m:
            t_piv = full_df.groupby(["Model", "Type"], as_index=False)[["Awarded", "Max"]].sum()
            t_piv["Pct"] = (t_piv["Awarded"] / t_piv["Max"].replace(0, float("nan")) * 100.0).round(2)
            t_mat = t_piv.pivot(index="Model", columns="Type", values="Pct").reindex(full_order).reset_index()
            t_mat.insert(1, "Overall %", t_mat["Model"].map(full_overall_map))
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

        model_order = agg["Model"].tolist()
        overall_map = dict(zip(agg["Model"], agg["Score %"]))

        st.subheader("Leaderboard by Subject (Model × Subject Score %)")
        subj_piv = adf.groupby(["Model", "Subject"]).apply(
            lambda x: round(x["Awarded"].sum() / x["Max"].sum() * 100, 2) if x["Max"].sum() else 0.0
        ).unstack(fill_value="—").reindex(model_order).reset_index()
        subj_piv.insert(1, "Overall %", subj_piv["Model"].map(overall_map))
        st.dataframe(subj_piv, use_container_width=True, hide_index=True)

        st.subheader("Leaderboard by Question Type (Model × Type Score %)")
        type_piv = adf.groupby(["Model", "Type"]).apply(
            lambda x: round(x["Awarded"].sum() / x["Max"].sum() * 100, 2) if x["Max"].sum() else 0.0
        ).unstack(fill_value="—").reindex(model_order).reset_index()
        type_piv.insert(1, "Overall %", type_piv["Model"].map(overall_map))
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
    ]).sort_values("Total (N)", ascending=False).reset_index(drop=True)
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
    st.header("Auto-Marker & Human Validation")
    st.caption("Workflow: Question → Model Answer → Official Marking Scheme → Step-by-Step Evaluation → Human Validation")

    tab_human, tab_auto = st.tabs(["Human Validation (50-Sample Check)", "Auto-Marker Progress & Rubric Example"])

    with tab_human:
        human_records = [r for r in D["human_grades"] if r.get("review_status") in ("graded", "manual_review")]
        graded_records = [r for r in D["human_grades"] if r.get("review_status") == "graded" and r.get("human_marks") is not None]
        sample_rows = read_jsonl(DATA / "teacher_validation" / "internal_human50" / "sample.jsonl")
        sample_by_eid = {s.get("eval_id"): s for s in sample_rows if s.get("eval_id")}

        total_human_marks = sum(float(r.get("human_marks") or 0.0) for r in graded_records)
        total_human_max = sum(float(r.get("max_marks") or 0.0) for r in graded_records)
        avg_human_pct = round(100.0 * total_human_marks / total_human_max, 1) if total_human_max > 0 else 0.0
        subjects_covered = sorted({(sample_by_eid.get(r.get("eval_id")) or {}).get("subject") for r in graded_records} - {None, ""})

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Human Graded", f"{D['human_graded_count']} / 50")
        c2.metric("Completion", f"{round(100.0 * D['human_graded_count'] / 50.0)}%")
        c3.metric("Avg Human Score", f"{avg_human_pct}%" if graded_records else "—")
        c4.metric("Subjects Covered", len(subjects_covered))

        st.progress(min(1.0, D["human_graded_count"] / 50.0))
        st.caption("Blind internal human evaluation against official CBSE marking schemes (target: 90% within one mark; blind identity map is not exposed).")

        # --- Paired Human vs AI Auto-Marker Comparison ---
        hg_path = DATA / "teacher_validation" / "internal_human50" / "human_grades.jsonl"
        hg_mtime = hg_path.stat().st_mtime if hg_path.exists() else 0.0
        paired_rows = _load_human_vs_ai_pairs(hg_mtime) if graded_records else []
        if paired_rows:
                n_p = len(paired_rows)
                exact_n = sum(1 for row in paired_rows if abs(row["Diff (AI − Human)"]) < 1e-9)
                within1_n = sum(1 for row in paired_rows if abs(row["Diff (AI − Human)"]) <= 1.0 + 1e-9)
                mae_val = sum(abs(row["Diff (AI − Human)"]) for row in paired_rows) / n_p
                mean_err_pct = sum(row["Error %"] for row in paired_rows) / n_p

                st.subheader("Human vs. AI Auto-Marker Agreement")
                m1, m2, m3, m4 = st.columns(4)
                m1.metric("Paired Answers", f"{n_p} / 50")
                m2.metric("Within 1 Mark", f"{round(100.0 * within1_n / n_p, 1)}%", f"{within1_n}/{n_p}")
                m3.metric("Exact Match", f"{round(100.0 * exact_n / n_p, 1)}%", f"{exact_n}/{n_p}")
                m4.metric("Mean Error %", f"{mean_err_pct:.2f}%", f"MAE {mae_val:.3f}")

                st.dataframe(
                    pd.DataFrame(paired_rows).sort_values("Error %", ascending=False),
                    use_container_width=True,
                    hide_index=True,
                )

        if graded_records:
            human_table = []
            for r in sorted(graded_records, key=lambda x: str(x.get("eval_id") or "")):
                s = sample_by_eid.get(r.get("eval_id"), {})
                hm = float(r.get("human_marks") or 0.0)
                mx = float(r.get("max_marks") or 0.0)
                human_table.append({
                    "Eval ID": r.get("eval_id"),
                    "Question ID": r.get("question_id"),
                    "Subject": str(s.get("subject") or "—").title(),
                    "Type": str(s.get("type") or "—"),
                    "Human Marks": hm,
                    "Max Marks": mx,
                    "Score %": round(100.0 * hm / mx, 1) if mx > 0 else 0.0,
                })
            hdf = pd.DataFrame(human_table)
            st.subheader("Subject Summary (Blind 50-Answer Sample)")
            subj_rows = []
            for subj, grp in hdf.groupby("Subject"):
                sm_m = float(grp["Human Marks"].sum())
                sm_x = float(grp["Max Marks"].sum())
                subj_rows.append({
                    "Subject": subj,
                    "Questions": len(grp),
                    "Marks": f"{sm_m:.1f} / {sm_x:.1f}",
                    "Avg Score %": round(100.0 * sm_m / sm_x, 1) if sm_x > 0 else 0.0,
                })
            st.dataframe(pd.DataFrame(subj_rows), use_container_width=True, hide_index=True)

            with st.expander("All 50 Human-Graded Records", expanded=False):
                st.dataframe(hdf, use_container_width=True, hide_index=True)

            pick_eid = st.selectbox(
                "Inspect a human-graded answer",
                options=[row["Eval ID"] for row in human_table],
                index=0,
            )
            picked_grade = next((r for r in graded_records if r.get("eval_id") == pick_eid), None)
            picked_sample = sample_by_eid.get(pick_eid, {})
            if picked_grade and picked_sample:
                st.markdown(f"**{pick_eid} · {picked_sample.get('question_id')}** — Human Marks: **{picked_grade.get('human_marks')} / {picked_grade.get('max_marks')}**")
                st.write(picked_sample.get("question", ""))
                step_rows = []
                for idx, step in enumerate(picked_sample.get("marking_scheme") or []):
                    step_rows.append({
                        "Step": step.get("part") or f"Step {idx + 1}",
                        "Official Criterion": step.get("step", ""),
                        "Max": step.get("marks", 0),
                        "Awarded": (picked_grade.get("step_marks") or {}).get(str(idx), 0.0),
                    })
                if step_rows:
                    st.dataframe(pd.DataFrame(step_rows), use_container_width=True, hide_index=True)

    with tab_auto:
        st.subheader("GLM 5.3 Flash Primary Auto-Marker Progress")
        auto_rows = []
        for m in CANONICAL_MODELS:
            grades = D["glm"][m["key"]]["by_q"]
            valid = sum(1 for r in grades.values() if r.get("counts_toward_performance"))
            je = sum(1 for r in grades.values() if r.get("review_status") == "judge_error")
            auto_rows.append({
                "Model": m["name"],
                "Platform": m["platform"],
                "Valid Grades": valid,
                "Judge Errors": je,
                "Total Records": len(grades),
            })
        st.dataframe(pd.DataFrame(auto_rows), use_container_width=True, hide_index=True)

        st.subheader("Step-by-Step Auto-Marker Example")
        example_grade = None
        for m in CANONICAL_MODELS:
            for r in D["glm"][m["key"]]["by_q"].values():
                if r.get("counts_toward_performance") and r.get("per_step_evaluation"):
                    example_grade = r
                    break
            if example_grade:
                break
        if example_grade:
            st.caption(
                f"Question `{example_grade.get('question_id')}` · Awarded: "
                f"**{example_grade.get('awarded_marks')} / {example_grade.get('max_marks')}**"
            )
            ex_steps = [
                {
                    "Step": s.get("step", ""),
                    "Awarded": s.get("awarded_marks", s.get("awarded")),
                    "Max": s.get("max_marks"),
                    "Reason": s.get("reason", ""),
                }
                for s in (example_grade.get("per_step_evaluation") or [])
            ]
            st.dataframe(pd.DataFrame(ex_steps), use_container_width=True, hide_index=True)
        else:
            st.info("No valid GLM 5.3 Flash grade example available yet.")

        with st.expander("Technical Judge Run Details", expanded=False):
            if _progress_agg is not None:
                eval_rows = [
                    {
                        "Run": r["run_dir"],
                        "Judge": r["judge_model"],
                        "Judge platform": r["judge_platform"],
                        "Evaluated model": r["evaluated_model"],
                        "Records": r["records"],
                        "Valid": r["valid"],
                    }
                    for r in _progress_agg.eval_progress()
                ]
                if eval_rows:
                    st.dataframe(pd.DataFrame(eval_rows), use_container_width=True, hide_index=True)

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
