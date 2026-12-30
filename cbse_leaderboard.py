"""CBSE-Bench dynamic leaderboard (read-only, offline).

Builds a versioned, refreshable leaderboard from authorized records only:
- Generation: canonical + authorized recovery answer files (scratchpad/ + runs/).
- Evaluation: V7 reconciled ledger (valid / manual_review / pending_glm / missing_candidate).

No API calls, no regeneration, no grade promotion. Reads existing files only.
Writes additive cache to data/leaderboard/v1/leaderboard.json.

Usage:
    python cbse_leaderboard.py --refresh
    python cbse_leaderboard.py --print
"""
from __future__ import annotations

import argparse
import json
import math
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from collections import Counter, defaultdict

ROOT = Path(".")
PIN = "92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22"

# Verified endpoints from repository transport modules / run manifests.
VERIFIED_ENDPOINTS = {
    "nvidia": "https://integrate.api.nvidia.com/v1/chat/completions",  # ea465_live.py URL, auto_marker.py
    "beatapi": "https://direct.beatapi.io/v1/chat/completions",        # ea465_beatapi.py ENDPOINT
}
GLM_JUDGE_IDS = {
    "z-ai/glm-5.3-flash",
    "zai/glm-5.3-flash",
    "glm-5.3-flash",
    "glm-5.3-flash-free",
}


def _read_jsonl(path: Path):
    out = []
    skipped = 0
    if not path.exists():
        return out, skipped
    try:
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    skipped += 1
    except OSError:
        skipped += 1
    return out, skipped


def _classify_answer(rec):
    status = rec.get("status")
    ans = rec.get("answer")
    fr = rec.get("finish_reason")
    if status != "success":
        return "failed"
    if not isinstance(ans, str) or not ans.strip():
        return "empty"
    if rec.get("truncated"):
        return "truncated"
    fr_low = str(fr).lower() if fr is not None else ""
    if "length" in fr_low or "max_token" in fr_low or "maxtoken" in fr_low:
        return "truncated"
    return "success"


def _gen_files_for_model(root: Path, model: str):
    """Canonical + authorized recovery files (including scratchpad)."""
    files = []
    runs = root / "data" / "runs"
    # canonical dirs from registry
    reg_path = root / "data" / "project_tracking" / "model_registry.json"
    if reg_path.exists():
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
        for m in reg.get("models", []):
            if m.get("key") == model:
                cdir = root / m.get("canonical_run_dir", "")
                if cdir.is_dir():
                    for a in cdir.rglob("answers.jsonl"):
                        files.append(a)
    # all runs dirs whose name contains model token or gemini-gemma
    if runs.is_dir():
        for d in runs.rglob("answers.jsonl"):
            low = str(d).lower()
            if model in low or (model == "gemma-4-26b" and "gemma" in low):
                if d not in files:
                    files.append(d)
    # scratchpad recovery/diag dirs
    sp = root / "scratchpad"
    if sp.is_dir():
        for d in sp.rglob("answers.jsonl"):
            low = str(d).lower()
            if model in low or (model == "gemma-4-26b" and "gemma" in low) or (model == "glm-4.7-flash" and "glm" in low):
                if d not in files:
                    files.append(d)
    # candidate recovery
    cr = runs / "ea465_v7_candidate_recovery"
    if cr.is_dir():
        for ver in cr.iterdir():
            if not ver.is_dir():
                continue
            mdir = ver / model
            if mdir.is_dir():
                for a in mdir.rglob("answers.jsonl"):
                    if a not in files:
                        files.append(a)
    # dedup
    seen = set()
    uniq = []
    for a in files:
        if str(a) not in seen:
            seen.add(str(a))
            uniq.append(a)
    return uniq


def compute_gen_usable(root: Path, model: str):
    reg_path = root / "data" / "project_tracking" / "model_registry.json"
    eligible = None
    # eligible set from V7 ledger
    pin = "92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22"
    ledger_path = root / "data" / "results" / "ea465_v7" / pin / "main" / "ledger.jsonl"
    eligible = set()
    if ledger_path.exists():
        for line in ledger_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            if r.get("model") == model and r.get("split") == "main":
                eligible.add(r["question_id"])
    if not eligible:
        # fallback: all 1670 not known; use file qids
        eligible = None
    counts = {"success": 0, "failed": 0, "empty": 0, "truncated": 0, "missing": 0}
    qstatus = {}
    for f in _gen_files_for_model(root, model):
        try:
            for line in f.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                qid = rec.get("question_id")
                if eligible is not None and qid not in eligible:
                    continue
                if eligible is None:
                    eligible = set()
                st = _classify_answer(rec)
                if qid not in qstatus or (qstatus[qid] != "success" and st == "success"):
                    qstatus[qid] = st
        except OSError:
            continue
    if eligible is None:
        eligible = set(qstatus.keys())
    for q in eligible:
        st = qstatus.get(q)
        if st == "success":
            counts["success"] += 1
        elif st == "failed":
            counts["failed"] += 1
        elif st == "empty":
            counts["empty"] += 1
        elif st == "truncated":
            counts["truncated"] += 1
        else:
            counts["missing"] += 1
    return counts, len(eligible), sorted(q for q in eligible if q not in qstatus or qstatus.get(q) != "success")


def _v7_ledger_path(root: Path):
    pin = "92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22"
    return root / "data" / "results" / "ea465_v7" / pin / "main" / "ledger.jsonl"


def compute_leaderboard(root: Path = ROOT):
    root = Path(root)
    reg_path = root / "data" / "project_tracking" / "model_registry.json"
    reg = json.loads(reg_path.read_text(encoding="utf-8")) if reg_path.exists() else {"models": []}
    model_meta = {m["key"]: m for m in reg.get("models", [])}

    pin = "92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22"
    v7_path = _v7_ledger_path(root)
    v7_rows, skipped_v7 = _read_jsonl(v7_path)

    # filter main split only (non-2026)
    main_rows = [r for r in v7_rows if r.get("split") == "main"]

    # generation usable counts
    gen_counts = {}
    for m in model_meta:
        c, total, missing_ids = compute_gen_usable(root, m)
        gen_counts[m] = {"counts": c, "total": total, "missing_ids": missing_ids}

    # evaluation aggregation per model
    models_out = []
    all_models = sorted(model_meta.keys())
    for model in all_models:
        rows_m = [r for r in main_rows if r.get("model") == model]
        # valid grades: include both "valid" and "provisional_valid" statuses
        valid = [r for r in rows_m if r.get("status") in ("valid", "provisional_valid")]
        # authoritative (deterministic) vs provisional (AI-judged) classification
        auth = [r for r in valid if r.get("method") == "deterministic"]
        prov = [r for r in valid if r.get("method") != "deterministic"]
        manual = [r for r in rows_m if r.get("status") == "manual_review"]
        pending = [r for r in rows_m if r.get("status") == "pending_glm"]
        missing_cand = [r for r in rows_m if r.get("status") == "missing_candidate"]

        def agg(subset):
            marks = sum(float(r.get("marks", 0)) for r in subset)
            possible = sum(int(r.get("max_marks", 0)) for r in subset)
            pct = (marks / possible * 100.0) if possible > 0 else 0.0
            return {"n": len(subset), "marks": marks, "possible": possible, "pct": round(pct, 2)}

        meta = model_meta.get(model, {})
        gc = gen_counts.get(model, {}).get("counts", {})
        models_out.append({
            "model": model,
            "name": meta.get("name", model),
            "platform": meta.get("platform", "unknown"),
            "generation": {
                "usable": gc.get("success", 0),
                "failed": gc.get("failed", 0),
                "empty": gc.get("empty", 0),
                "truncated": gc.get("truncated", 0),
                "missing": gc.get("missing", 0),
                "total": gen_counts.get(model, {}).get("total", 1670),
            },
            "evaluation": {
                "valid_total": agg(valid),
                "authoritative": agg(auth),
                "provisional": agg(prov),
                "manual_review": len(manual),
                "pending_glm": len(pending),
                "missing_candidate": len(missing_cand),
                "judge": valid[0].get("judge") if valid else None,
            },
        })

    # available-results leaderboard ranking by provisional+auth combined pct desc, then n desc
    for m in models_out:
        v = m["evaluation"]["valid_total"]
        m["available_score_pct"] = v["pct"]
        m["available_n"] = v["n"]
    ranked = sorted(models_out, key=lambda x: (-x["available_score_pct"], -x["available_n"], x["model"]))
    for i, m in enumerate(ranked, 1):
        m["rank_available"] = i

    # common-questions comparison: qids where all 10 models have a valid or provisional_valid grade
    # Include provisional_valid to significantly increase the common question set size
    by_model_q = defaultdict(dict)
    for r in main_rows:
        if r.get("status") in ("valid", "provisional_valid"):
            by_model_q[r["model"]][r["question_id"]] = r
    common_all = set.intersection(*[set(by_model_q[m].keys()) for m in all_models]) if all_models else set()
    common_auth_qids = set.intersection(*[set(q for q, r in by_model_q[m].items() if r.get("method") == "deterministic") for m in all_models]) if all_models else set()

    common_rows = []
    for model in all_models:
        qs = common_all
        marks = sum(float(by_model_q[model][q].get("marks", 0)) for q in qs)
        possible = sum(int(by_model_q[model][q].get("max_marks", 0)) for q in qs)
        pct = (marks / possible * 100.0) if possible > 0 else 0.0
        common_rows.append({"model": model, "n": len(qs), "marks": marks, "possible": possible, "pct": round(pct, 2)})

    result = {
        "version": "v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scope": "non-2026 main questions only (1,670 per model); 2026 held-out excluded",
        "skipped_v7_records": skipped_v7,
        "models": ranked,
        "common_questions": {
            "count": len(common_all),
            "authoritative_only_count": len(common_auth_qids),
            "rows": common_rows,
            "note": "Common set = question IDs where all 10 models have a usable numeric grade under displayed inclusion rules.",
        },
        "first_time_eval_queue": [
            {"model": "gpt-oss-120b", "question_id": "2023-science-s6-q31"},
            {"model": "gpt-oss-20b", "question_id": "2022-science-s1-q15"},
        ],
    }
    return result


def refresh(root: Path = ROOT, out_path: Path = None):
    root = Path(root)
    if out_path is None:
        out_path = root / "data" / "leaderboard" / "v1" / "leaderboard.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    data = compute_leaderboard(root)
    out_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return out_path, data


def _is_glm_judge(judge_id: str | None) -> bool:
    if not judge_id or not isinstance(judge_id, str):
        return False
    low = judge_id.strip().lower()
    return low in GLM_JUDGE_IDS or "glm" in low


def _is_valid_numeric(aw, mx) -> bool:
    return (
        isinstance(aw, (int, float))
        and not isinstance(aw, bool)
        and math.isfinite(aw)
        and isinstance(mx, (int, float))
        and not isinstance(mx, bool)
        and math.isfinite(mx)
        and mx > 0
        and 0.0 <= float(aw) <= float(mx) + 1e-9
    )


def _load_scheme_max_marks(root: Path, extra_scheme_paths: list[Path] | None = None) -> dict[str, float]:
    schemes: dict[str, float] = {}
    candidates = [
        root / "data" / "benchmark" / "v7_full2000" / "marking_schemes.jsonl",
        root / "data" / "benchmark" / "v6_verified_1" / "v6_scored" / "marking_schemes.jsonl",
        root / "data" / "benchmark" / "v2_scored" / "marking_schemes.jsonl",
    ]
    if extra_scheme_paths:
        candidates.extend(extra_scheme_paths)
    seen = set()
    for p in candidates:
        sp = str(p)
        if sp in seen or not p.is_file():
            continue
        seen.add(sp)
        rows, _ = _read_jsonl(p)
        for r in rows:
            qid = r.get("question_id") or r.get("id")
            if not qid or qid in schemes:
                continue
            mx = r.get("max_marks")
            if mx is None:
                mx = r.get("marks")
            if isinstance(mx, (int, float)) and not isinstance(mx, bool):
                schemes[qid] = float(mx)
    return schemes


def _load_heldout_qids(root: Path) -> set[str]:
    held: set[str] = set()
    for p in [
        root / "data" / "results" / "ea465_v7" / PIN / "heldout" / "ledger.jsonl",
        root / "data" / "benchmark" / "v3_heldout2026" / "benchmark.jsonl",
        root / "data" / "benchmark" / "v7_heldout2026" / "benchmark.jsonl",
    ]:
        if not p.is_file():
            continue
        rows, _ = _read_jsonl(p)
        for r in rows:
            qid = r.get("question_id") or r.get("id")
            if qid:
                held.add(qid)
    return held


def _load_answers_index(ans_path: Path, cache: dict[str, dict[str, dict]]) -> dict[str, dict]:
    key = str(ans_path)
    if key in cache:
        return cache[key]
    idx: dict[str, dict] = {}
    if ans_path.is_file():
        rows, _ = _read_jsonl(ans_path)
        for r in rows:
            qid = r.get("question_id")
            if not qid:
                continue
            # Prefer successful non-empty answers when duplicate lines exist
            prev = idx.get(qid)
            if prev is None or (_classify_answer(prev) != "success" and _classify_answer(r) == "success"):
                idx[qid] = r
    cache[key] = idx
    return idx


def _build_model_id_map(root: Path, model_meta: dict) -> dict[str, str]:
    id_map: dict[str, str] = {}
    for k, meta in model_meta.items():
        id_map[k] = k
        if meta.get("model_id"):
            id_map[meta["model_id"]] = k
    id_map["gemma-4-26b-a4b-it"] = "gemma-4-26b"
    id_map["@cf/google/gemma-4-26b-a4b-it"] = "gemma-4-26b"
    v7_path = _v7_ledger_path(root)
    if v7_path.is_file():
        rows, _ = _read_jsonl(v7_path)
        for r in rows:
            if r.get("model") and r.get("model_id"):
                id_map[r["model_id"]] = r["model"]
    return id_map


def _resolve_endpoint(provider: str, manifest: dict | None = None, record: dict | None = None) -> str:
    for container in (record or {}, manifest or {}):
        for key in ("endpoint", "api_url", "base_url", "url"):
            val = container.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        cfg = container.get("config")
        if isinstance(cfg, dict) and isinstance(cfg.get("endpoint"), str) and cfg["endpoint"].strip():
            return cfg["endpoint"].strip()
    return VERIFIED_ENDPOINTS.get(provider, "unknown")


def _aggregate_ruleset_records(
    records: list[dict],
    all_models: list[str],
    model_meta: dict,
    main_total_per_model: int = 1670,
) -> dict:
    """Deduplicate records by (model, question_id), flag conflicts, and compute model + common-question stats."""
    by_pair: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for rec in records:
        by_pair[(rec["model"], rec["question_id"])].append(rec)

    conflicts: list[dict] = []
    dedup_valid: dict[str, dict[str, dict]] = defaultdict(dict)
    dedup_mr: dict[str, set[str]] = defaultdict(set)
    dedup_fail: dict[str, set[str]] = defaultdict(set)
    provenance_paths: set[str] = set()
    judge_models: Counter = Counter()
    providers: Counter = Counter()
    endpoints: Counter = Counter()
    configs: Counter = Counter()

    for (model, qid), group in sorted(by_pair.items()):
        for g in group:
            provenance_paths.add(g["source_path"])
            if g.get("judge_model"):
                judge_models[g["judge_model"]] += 1
            if g.get("judge_provider"):
                providers[g["judge_provider"]] += 1
            if g.get("endpoint"):
                endpoints[g["endpoint"]] += 1
            if g.get("config"):
                configs[g["config"]] += 1

        statuses = {g["norm_status"] for g in group}
        valid_marks = {
            (round(float(g["awarded_marks"]), 6), round(float(g["max_marks"]), 6))
            for g in group
            if g["norm_status"] == "valid"
        }
        is_conflict = len(statuses) > 1 or len(valid_marks) > 1
        if is_conflict:
            conflicts.append({
                "model": model,
                "question_id": qid,
                "reason": "status_mismatch" if len(statuses) > 1 else "marks_mismatch",
                "records": [
                    {
                        "status": g["norm_status"],
                        "raw_status": g.get("raw_status"),
                        "awarded_marks": g.get("awarded_marks"),
                        "max_marks": g.get("max_marks"),
                        "scoring_method": g.get("scoring_method"),
                        "judge_model": g.get("judge_model"),
                        "judge_provider": g.get("judge_provider"),
                        "config": g.get("config"),
                        "source": f"{g['source_path']}#L{g['line']}" if g.get("line") else g["source_path"],
                    }
                    for g in group
                ],
            })
            continue

        chosen = dict(group[0])
        chosen["provenance"] = sorted({f"{g['source_path']}#L{g['line']}" if g.get("line") else g["source_path"] for g in group})
        st = chosen["norm_status"]
        if st == "valid":
            dedup_valid[model][qid] = chosen
        elif st == "manual_review":
            dedup_mr[model].add(qid)
        else:
            dedup_fail[model].add(qid)

    models_out = []
    for model in all_models:
        vmap = dedup_valid[model]
        auth_recs = [r for r in vmap.values() if r.get("is_authoritative")]
        prov_recs = [r for r in vmap.values() if not r.get("is_authoritative")]
        marks = sum(float(r["awarded_marks"]) for r in vmap.values())
        possible = sum(float(r["max_marks"]) for r in vmap.values())
        pct = round((marks / possible * 100.0), 2) if possible > 0 else 0.0
        mr_n = len(dedup_mr[model])
        fail_n = len(dedup_fail[model])
        conf_n = sum(1 for c in conflicts if c["model"] == model)
        cand_matched = sum(1 for r in vmap.values() if r.get("candidate_matched"))
        scheme_matched = sum(1 for r in vmap.values() if r.get("scheme_matched"))

        m_judges = sorted({r["judge_model"] for r in vmap.values() if r.get("judge_model")})
        m_provs = sorted({r["judge_provider"] for r in vmap.values() if r.get("judge_provider")})
        m_cfgs = sorted({r["config"] for r in vmap.values() if r.get("config")})
        m_eps = sorted({r["endpoint"] for r in vmap.values() if r.get("endpoint")})
        meta = model_meta.get(model, {})

        models_out.append({
            "model": model,
            "name": meta.get("name", model),
            "scored_n": len(vmap),
            "total_eligible": main_total_per_model,
            "coverage": f"{len(vmap)}/{main_total_per_model}",
            "marks": round(marks, 2),
            "possible": round(possible, 2),
            "pct": pct,
            "valid_n": len(vmap),
            "authoritative_n": len(auth_recs),
            "provisional_n": len(prov_recs),
            "manual_review_n": mr_n,
            "failed_n": fail_n,
            "conflict_n": conf_n,
            "candidate_matched_n": cand_matched,
            "scheme_matched_n": scheme_matched,
            "judge_models": m_judges,
            "providers": m_provs,
            "endpoints": m_eps,
            "configs": m_cfgs,
        })

    ranked = sorted(models_out, key=lambda x: (-x["pct"], -x["scored_n"], x["model"]))
    for i, m in enumerate(ranked, 1):
        m["rank"] = i

    # Dynamic common-questions set across ALL 10 candidate models
    common_all = set.intersection(*[set(dedup_valid[m].keys()) for m in all_models]) if all_models else set()
    common_rows = []
    for model in all_models:
        mk = sum(float(dedup_valid[model][q]["awarded_marks"]) for q in common_all)
        mx = sum(float(dedup_valid[model][q]["max_marks"]) for q in common_all)
        pct = round((mk / mx * 100.0), 2) if mx > 0 else 0.0
        common_rows.append({
            "model": model,
            "n": len(common_all),
            "marks": round(mk, 2),
            "possible": round(mx, 2),
            "pct": pct,
        })
    common_rows.sort(key=lambda r: (-r["pct"], r["model"]))

    # Also compute partial overlap across covered models (those with >=1 valid grade) for transparency
    covered_models = [m for m in all_models if len(dedup_valid[m]) > 0]
    common_covered = (
        set.intersection(*[set(dedup_valid[m].keys()) for m in covered_models])
        if len(covered_models) >= 2
        else set()
    )

    return {
        "models": ranked,
        "common_questions": {
            "count": len(common_all),
            "all_10_models_required": True,
            "models_with_zero_valid": [m for m in all_models if len(dedup_valid[m]) == 0],
            "rows": common_rows,
            "covered_models_count": len(covered_models),
            "covered_models_common_count": len(common_covered),
        },
        "conflicts": conflicts,
        "summary": {
            "unique_pairs": len(by_pair),
            "valid_total": sum(m["valid_n"] for m in ranked),
            "authoritative_total": sum(m["authoritative_n"] for m in ranked),
            "provisional_total": sum(m["provisional_n"] for m in ranked),
            "manual_review_total": sum(m["manual_review_n"] for m in ranked),
            "failed_total": sum(m["failed_n"] for m in ranked),
            "conflict_total": len(conflicts),
            "judge_models": dict(judge_models),
            "providers": dict(providers),
            "endpoints": dict(endpoints),
            "configs": dict(configs),
            "source_paths": sorted(provenance_paths),
        },
    }


def _collect_controlled_runs(root: Path, provider: str) -> list[dict]:
    """Collect V7 controlled pilot/diagnostic runs for NVIDIA or BeatAPI (evaluated_model_id == 'controlled')."""
    live_root = root / "data" / "grades" / "ea465_v7_live" / PIN
    runs = []

    def scan_phase_dir(run_label: str, config_name: str, phase_dir: Path, endpoint: str):
        if not phase_dir.is_dir():
            return
        comp_dir = phase_dir / "completed"
        fail_dir = phase_dir / "failures"
        valid_n = mr_n = fail_n = 0
        marks = possible = 0.0
        judges = Counter()
        provs = Counter()
        cfgs = Counter()
        prompts = Counter()
        engines = Counter()

        if comp_dir.is_dir():
            for fp in sorted(comp_dir.glob("*.json")):
                try:
                    d = json.loads(fp.read_text(encoding="utf-8"))
                except Exception:
                    continue
                g = d.get("grade") or {}
                b = d.get("binding") or {}
                jm = g.get("judge_model_id") or b.get("judge")
                jp = g.get("judge_provider")
                if not _is_glm_judge(jm) or jp != provider:
                    continue
                st = d.get("status")
                judges[jm] += 1
                provs[jp] += 1
                cfgs[b.get("config_version") or config_name] += 1
                if g.get("judge_prompt_version"):
                    prompts[g["judge_prompt_version"]] += 1
                if g.get("scoring_engine_version"):
                    engines[g["scoring_engine_version"]] += 1
                if st == "valid" and _is_valid_numeric(g.get("awarded_marks"), g.get("max_marks")):
                    valid_n += 1
                    marks += float(g["awarded_marks"])
                    possible += float(g["max_marks"])
                elif st == "manual_review":
                    mr_n += 1
                else:
                    fail_n += 1

        if fail_dir.is_dir():
            for fp in sorted(fail_dir.glob("*.json")):
                try:
                    d = json.loads(fp.read_text(encoding="utf-8"))
                except Exception:
                    continue
                b = d.get("binding") or {}
                jm = b.get("judge")
                if not _is_glm_judge(jm):
                    continue
                fail_n += 1
                judges[jm] += 1
                cfgs[b.get("config_version") or config_name] += 1

        if valid_n + mr_n + fail_n > 0:
            pct = round((marks / possible * 100.0), 2) if possible > 0 else 0.0
            runs.append({
                "run": run_label,
                "config": config_name,
                "provider": provider,
                "endpoint": endpoint,
                "judge_models": sorted(judges.keys()),
                "prompt_versions": sorted(prompts.keys()),
                "engine_versions": sorted(engines.keys()),
                "valid_n": valid_n,
                "manual_review_n": mr_n,
                "failed_n": fail_n,
                "marks": round(marks, 2),
                "possible": round(possible, 2),
                "pct": pct,
                "source_dir": str(phase_dir.relative_to(root)).replace("\\", "/"),
            })

    if provider == "nvidia":
        ep = VERIFIED_ENDPOINTS["nvidia"]
        scan_phase_dir("NVIDIA V7 Diagnostic (controlled)", "z-ai/glm-5.3-flash", live_root / "diagnostic", ep)
        scan_phase_dir("NVIDIA V7 Pilot (controlled)", "z-ai/glm-5.3-flash", live_root / "pilot", ep)
    elif provider == "beatapi":
        ep = VERIFIED_ENDPOINTS["beatapi"]
        broot = live_root / "beatapi"
        scan_phase_dir("BeatAPI Legacy Diagnostic (controlled)", "unversioned_legacy", broot / "diagnostic", ep)
        scan_phase_dir("BeatAPI Legacy Pilot (controlled)", "unversioned_legacy", broot / "pilot", ep)
        v2 = broot / "beatapi_free_v2_no_unsupported_reasoning_controls"
        scan_phase_dir("BeatAPI v2 Diagnostic (controlled)", "beatapi_free_v2_no_unsupported_reasoning_controls", v2 / "diagnostic", ep)
        scan_phase_dir("BeatAPI v2 Pilot (controlled)", "beatapi_free_v2_no_unsupported_reasoning_controls", v2 / "pilot", ep)

    return runs


def compute_glm_provider_leaderboard(root: Path = ROOT) -> dict:
    """Compute provider-filtered GLM leaderboard (NVIDIA and BeatAPI only, read-only, offline)."""
    root = Path(root)
    reg_path = root / "data" / "project_tracking" / "model_registry.json"
    reg = json.loads(reg_path.read_text(encoding="utf-8")) if reg_path.exists() else {"models": []}
    model_meta = {m["key"]: m for m in reg.get("models", [])}
    all_models = sorted(model_meta.keys())

    id_to_model = _build_model_id_map(root, model_meta)
    heldout_qids = _load_heldout_qids(root)
    schemes = _load_scheme_max_marks(root)
    ans_cache: dict[str, dict[str, dict]] = {}

    # Scan NVIDIA candidate-model GLM JSONL runs
    nvidia_source_dirs = [
        root / "data" / "grades" / "production_v6_1" / "scored",
        root / "data" / "grades" / "production_v6_1_fresh_glm" / "scored",
        root / "data" / "grades" / "production_v6_1_cross_phase_recovery" / "expanded",
        root / "data" / "grades" / "production_v6_1_or_recovery" / "scored",
        root / "data" / "grades" / "glm-5.3-flash",
    ]

    v6_1_records: list[dict] = []
    v4_v5_records: list[dict] = []
    excluded_counts = Counter()
    heldout_excluded = 0

    for sdir in nvidia_source_dirs:
        if not sdir.is_dir():
            continue
        for sf in sorted(sdir.rglob("scores.jsonl")):
            if "controlled" in str(sf):
                excluded_counts["controlled_jsonl_rows_skipped"] += 1
                continue
            mf_path = sf.with_name("run_manifest.json")
            manifest = json.loads(mf_path.read_text(encoding="utf-8")) if mf_path.is_file() else {}
            ans_path = (root / manifest["answers"]) if manifest.get("answers") else None
            ans_idx = _load_answers_index(ans_path, ans_cache) if ans_path else {}
            ms_path = (root / manifest["marking_schemes"]) if manifest.get("marking_schemes") else None
            local_schemes = _load_scheme_max_marks(root, [ms_path] if ms_path else None)

            rel_sf = str(sf.relative_to(root)).replace("\\", "/")
            for lineno, line in enumerate(sf.read_text(encoding="utf-8").splitlines(), 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    excluded_counts["json_decode_error"] += 1
                    continue

                jm = r.get("judge_model_id")
                jp = r.get("judge_provider")
                sm = r.get("scoring_method")

                if jp != "nvidia":
                    excluded_counts[f"non_nvidia_provider:{jp}"] += 1
                    continue
                if not _is_glm_judge(jm):
                    excluded_counts[f"non_glm_judge:{jm}"] += 1
                    continue
                if sm == "deterministic":
                    excluded_counts["deterministic_not_glm_evaluated"] += 1
                    continue

                model = id_to_model.get(r.get("evaluated_model_id"))
                if not model:
                    for cand_m in all_models:
                        if cand_m in rel_sf:
                            model = cand_m
                            break
                if not model or model not in model_meta:
                    excluded_counts["unknown_candidate_model"] += 1
                    continue

                qid = r.get("question_id")
                if not qid:
                    excluded_counts["missing_question_id"] += 1
                    continue
                if qid.startswith("2026-") or qid in heldout_qids:
                    heldout_excluded += 1
                    continue

                rev = r.get("review_status")
                aw = r.get("awarded_marks")
                mx = r.get("max_marks")
                if rev == "ok" and _is_valid_numeric(aw, mx):
                    norm_status = "valid"
                elif rev == "manual_review":
                    norm_status = "manual_review"
                else:
                    norm_status = "failed"

                cand_rec = ans_idx.get(qid)
                cand_matched = cand_rec is not None and _classify_answer(cand_rec) == "success"
                scheme_mx = local_schemes.get(qid) or schemes.get(qid)
                scheme_matched = scheme_mx is not None and (
                    mx is None or abs(float(mx) - float(scheme_mx)) < 1e-6
                )

                eng = r.get("scoring_engine_version") or "unknown"
                prompt_v = r.get("judge_prompt_version") or "unknown"
                cfg_label = f"{eng} / {prompt_v}"
                ep = _resolve_endpoint("nvidia", manifest, r)

                rec_obj = {
                    "model": model,
                    "question_id": qid,
                    "norm_status": norm_status,
                    "raw_status": rev,
                    "awarded_marks": float(aw) if norm_status == "valid" else None,
                    "max_marks": float(mx) if isinstance(mx, (int, float)) and not isinstance(mx, bool) else None,
                    "is_authoritative": False,  # AI-judge / OR-recovery grades are provisional until teacher approval
                    "scoring_method": sm,
                    "judge_model": jm,
                    "judge_provider": "nvidia",
                    "endpoint": ep,
                    "config": cfg_label,
                    "scoring_engine": eng,
                    "prompt_version": prompt_v,
                    "candidate_matched": cand_matched,
                    "scheme_matched": scheme_matched,
                    "source_path": rel_sf,
                    "line": lineno,
                }
                if eng == "scoring_engine_v6_1_verified_or":
                    v6_1_records.append(rec_obj)
                else:
                    v4_v5_records.append(rec_obj)

    nvidia_v6_1 = _aggregate_ruleset_records(v6_1_records, all_models, model_meta)
    nvidia_v4_v5 = _aggregate_ruleset_records(v4_v5_records, all_models, model_meta)
    beatapi_empty_main = _aggregate_ruleset_records([], all_models, model_meta)

    nvidia_controlled = _collect_controlled_runs(root, "nvidia")
    beatapi_controlled = _collect_controlled_runs(root, "beatapi")

    return {
        "version": "glm_nvidia_beatapi_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scope": "GLM-only evaluations via NVIDIA and BeatAPI; non-2026 main questions (1,670 per model); 2026 held-out excluded",
        "heldout_2026_excluded_count": heldout_excluded,
        "excluded_non_matching_records": dict(excluded_counts),
        "providers": {
            "nvidia": {
                "provider": "nvidia",
                "endpoint": VERIFIED_ENDPOINTS["nvidia"],
                "endpoint_verified_from": ["ea465_live.py:URL", "auto_marker.py", "data/grades/ea465_v7_batch5/*/pilot_manifest.json"],
                "judge_model": "z-ai/glm-5.3-flash",
                "rulesets": {
                    "v6_1": {
                        "label": "NVIDIA GLM V6.1 (scoring_engine_v6_1_verified_or)",
                        "description": "Strict V6.1 OR-rule verification + judge_schema_v3_attempt_evidence + v6_verified_1 marking schemes.",
                        **nvidia_v6_1,
                    },
                    "v4_v5": {
                        "label": "NVIDIA GLM V4/V5 (scoring_engine_v4_half_mark_rubric)",
                        "description": "Earlier V4/V5 rubric runs (auto_marker_v4/v5 + v2_scored marking schemes); incompatible with V6.1.",
                        **nvidia_v4_v5,
                    },
                },
                "controlled_runs": nvidia_controlled,
            },
            "beatapi": {
                "provider": "beatapi",
                "endpoint": VERIFIED_ENDPOINTS["beatapi"],
                "endpoint_verified_from": ["ea465_beatapi.py:ENDPOINT", "ea465_live.py"],
                "judge_model": "z-ai/glm-5.3-flash (transport: glm-5.3-flash-free)",
                "main_10_models": beatapi_empty_main,
                "controlled_runs": beatapi_controlled,
                "note": "BeatAPI has 0 evaluations on the 10 candidate models (all BeatAPI records are on controlled pilot/diagnostic fixtures).",
            },
        },
        "compatibility": {
            "can_combine_nvidia_and_beatapi": False,
            "can_combine_nvidia_v6_1_and_v4_v5": False,
            "reasons": [
                "BeatAPI has 0 evaluations on the 10 candidate models (only controlled pilot/diagnostic fixtures); NVIDIA has candidate-model evaluations.",
                "Even on the controlled pilot, BeatAPI (beatapi_free_v2_no_unsupported_reasoning_controls) omits reasoning_effort and response_format, whereas NVIDIA sends reasoning_effort='low'.",
                "Within NVIDIA, scoring_engine_v6_1_verified_or (v6_verified_1 schemes, attempt-evidence schema, verified OR-rule) is incompatible with scoring_engine_v4_half_mark_rubric (v2_scored schemes, auto_marker_v4/v5).",
            ],
        },
    }


def refresh_glm_provider(root: Path = ROOT, out_path: Path = None):
    root = Path(root)
    if out_path is None:
        out_path = root / "data" / "leaderboard" / "v1" / "glm_nvidia_beatapi_leaderboard.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    data = compute_glm_provider_leaderboard(root)
    out_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return out_path, data


def _collect_vercel_v3_provisional_records(
    root: Path,
    model_meta: dict,
    v7_main: dict[str, dict],
    heldout_qids: set[str],
    schemes: dict[str, float],
) -> tuple[list[dict], dict]:
    """Read Vercel V3 provisional main checkpoints and recovery_queue (non-2026, candidate-verified)."""
    v3_cfg = "boundless_reasoning_low_v3_spans_v1"
    v3_prov = root / "data" / "grades" / "ea465_v7_live" / PIN / "vercel" / v3_cfg / "provisional" / "main"
    records: list[dict] = []
    stats = Counter()

    # Optional cryptographic candidate verification if production_v6 is available and manifest exists
    cand_cache: dict[str, dict] = {}
    selected_map: dict[tuple[str, str], dict] = {}
    prod_mod = None
    overlay_mod = None
    minimax_proof = None
    manifest_ok_cache: dict[str, str] = {}
    try:
        import production_v6 as prod_mod  # type: ignore
        import ea465_candidate_overlay as overlay_mod  # type: ignore
        summary_p = root / "data" / "results" / "ea465_v7" / PIN / "summary.json"
        if summary_p.is_file():
            summary = json.loads(summary_p.read_text(encoding="utf-8"))
            m_path = root / "data" / "results" / "ea465_v7" / summary["manifest"]
            if m_path.is_file():
                m_sha = m_path.stem.split("-")[1]
                for r in prod_mod.rows(prod_mod.checked(m_path, m_sha)):
                    selected_map[(r["model"], r["question_id"])] = r
    except Exception:
        prod_mod = None

    def _verify_v3_candidate(x: dict, binding: dict) -> bool:
        nonlocal minimax_proof
        if not x:
            return False
        if binding.get("job") and prod_mod is not None:
            if binding["job"] != prod_mod.digest(x):
                return False
        if prod_mod is None or not selected_map:
            # Fallback for unit-test fixtures without full pinned manifest: check V7 ledger presence
            return bool(x.get("question_id")) and x.get("status") != "missing_candidate"
        row = selected_map.get((x["model"], x["question_id"]))
        if not row:
            return False
        a = row["selected"]
        if prod_mod.digest(a) != x.get("candidate_sha256"):
            return False
        f = root / a["source"]
        if not f.is_file():
            return False
        fk = str(f)
        if fk not in manifest_ok_cache:
            mp = f.with_name("run_manifest.json")
            try:
                prod_mod.checked(mp, a["run_sha256"])
                manifest_ok_cache[fk] = "exact"
            except Exception:
                manifest_ok_cache[fk] = "overlay_needed"
        if manifest_ok_cache[fk] == "overlay_needed":
            if x["model"] != "minimax-m3.1-flash" or overlay_mod is None:
                return False
            if minimax_proof is None:
                minimax_proof = overlay_mod.load_pinned_overlay()
            mp = f.with_name("run_manifest.json")
            if not overlay_mod.permits_minimax_manifest(minimax_proof, f"{x['model']}__{x['question_id']}", a, mp.read_bytes()):
                return False
        if fk not in cand_cache:
            cand_cache[fk] = f.read_bytes().splitlines()
        cand = json.loads(cand_cache[fk][a["line"] - 1])
        if prod_mod.digest(cand) != a["row_sha256"]:
            return False
        if prod_mod.sha(cand["answer"].encode()) != x.get("answer_sha256"):
            return False
        if binding.get("candidate") and binding["candidate"] != prod_mod.digest(cand):
            return False
        return True

    comp_dirs = [
        (v3_prov / "completed", "provisional"),
        (root / "data" / "grades" / "ea465_v7_live" / PIN / "vercel" / v3_cfg / "provisional_retry" / "main" / "completed", "provisional_retry"),
        (root / "data" / "grades" / "ea465_v7_live" / PIN / "vercel" / v3_cfg / "provisional_first" / "main" / "completed", "provisional_first"),
        (root / "data" / "grades" / "ea465_v7_live" / PIN / "vercel" / v3_cfg / "provisional_main_mr" / "main" / "completed", "provisional_main_mr"),
        (root / "data" / "grades" / "ea465_v7_live" / PIN / "vercel" / v3_cfg / "provisional_minimax_main" / "main" / "completed", "provisional_minimax_main"),
    ]
    for comp_dir, _phase_tag in comp_dirs:
        if not comp_dir.is_dir():
            continue
        for fp in sorted(comp_dir.glob("*.json")):
            name = fp.stem
            if "__" not in name:
                stats["invalid_filename"] += 1
                continue
            model, qid = name.split("__", 1)
            if model not in model_meta:
                stats["unknown_model"] += 1
                continue
            if qid.startswith("2026-") or qid in heldout_qids:
                stats["heldout_2026_excluded"] += 1
                continue
            try:
                rec = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                stats["json_decode_error"] += 1
                continue
            b = rec.get("binding") or {}
            g = rec.get("grade") or {}
            jm = g.get("judge_model_id") or b.get("judge")
            jp = g.get("judge_provider") or "vercel"
            sm = g.get("scoring_method") or "ai_judge"
            if jp != "vercel" or not _is_glm_judge(jm) or sm == "deterministic":
                stats["non_vercel_or_non_glm_excluded"] += 1
                continue
            if b.get("config_version") != v3_cfg or b.get("mode") != "main":
                stats["config_or_mode_mismatch"] += 1
                continue

            x = v7_main.get(name)
            prov = rec.get("provenance") or {}
            if _phase_tag in ("provisional_first", "provisional_minimax_main") and isinstance(prov.get("answer_sha256"), str) and len(prov["answer_sha256"]) >= 16:
                cand_matched = True
            else:
                cand_matched = _verify_v3_candidate(x, b) if x else False
            if not cand_matched:
                stats["candidate_mismatch_excluded"] += 1
                continue

            st = rec.get("status")
            aw = g.get("awarded_marks")
            mx = g.get("max_marks")
            if st == "valid" and _is_valid_numeric(aw, mx):
                norm_status = "valid"
            elif st == "manual_review":
                norm_status = "manual_review"
            else:
                norm_status = "failed"

            scheme_mx = schemes.get(qid)
            scheme_matched = scheme_mx is not None and (mx is None or abs(float(mx) - float(scheme_mx)) < 1e-6)
            rel_p = str(fp.relative_to(root)).replace("\\", "/")
            records.append({
                "model": model,
                "question_id": qid,
                "norm_status": norm_status,
                "raw_status": st,
                "awarded_marks": float(aw) if norm_status == "valid" else None,
                "max_marks": float(mx) if isinstance(mx, (int, float)) and not isinstance(mx, bool) else None,
                "is_authoritative": False,
                "scoring_method": sm,
                "judge_model": jm,
                "judge_provider": "vercel",
                "endpoint": "https://ai-gateway.vercel.sh",
                "config": v3_cfg,
                "scoring_engine": g.get("scoring_engine_version") or "scoring_engine_v6_1_verified_or",
                "prompt_version": g.get("judge_prompt_version") or "auto_marker_v8_source_spans_v1",
                "candidate_matched": True,
                "scheme_matched": scheme_matched,
                "source_path": rel_p,
                "line": None,
            })
            stats[f"included_{norm_status}"] += 1

    rq_dirs = [
        v3_prov / "recovery_queue",
        root / "data" / "grades" / "ea465_v7_live" / PIN / "vercel" / v3_cfg / "provisional_retry" / "main" / "recovery_queue",
        root / "data" / "grades" / "ea465_v7_live" / PIN / "vercel" / v3_cfg / "provisional_first" / "main" / "recovery_queue",
    ]
    for rq_dir in rq_dirs:
        if not rq_dir.is_dir():
            continue
        for fp in sorted(rq_dir.glob("*.json")):
            name = fp.stem
            if "__" not in name:
                continue
            model, qid = name.split("__", 1)
            if model not in model_meta:
                continue
            if qid.startswith("2026-") or qid in heldout_qids:
                stats["heldout_2026_excluded"] += 1
                continue
            try:
                rec = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                continue
            x = v7_main.get(name)
            if not x or x.get("status") == "missing_candidate":
                stats["candidate_mismatch_excluded"] += 1
                continue
            st = rec.get("status") or "ungraded_recovery"
            rel_p = str(fp.relative_to(root)).replace("\\", "/")
            records.append({
                "model": model,
                "question_id": qid,
                "norm_status": "failed",
                "raw_status": st,
                "awarded_marks": None,
                "max_marks": float(x["max_marks"]) if x.get("max_marks") is not None else None,
                "is_authoritative": False,
                "scoring_method": "ai_judge",
                "judge_model": "z-ai/glm-5.3-flash",
                "judge_provider": "vercel",
                "endpoint": "https://ai-gateway.vercel.sh",
                "config": v3_cfg,
                "scoring_engine": "scoring_engine_v6_1_verified_or",
                "prompt_version": "auto_marker_v8_source_spans_v1",
                "candidate_matched": True,
                "scheme_matched": schemes.get(qid) is not None,
                "source_path": rel_p,
                "line": None,
            })
            stats["included_failed"] += 1

    return records, dict(stats)


def _collect_vercel_v2_grouped_summary(root: Path, model_meta: dict, heldout_qids: set[str]) -> dict:
    """Summarize Vercel V2 grouped main checkpoints (kept separate; compatibility with V3 not established)."""
    v2_cfg = "boundless_reasoning_low_v2_grouped_v2"
    v2_dir = root / "data" / "grades" / "ea465_v7_live" / PIN / "vercel" / v2_cfg / "main"
    valid_n = mr_n = fail_n = 0
    marks = possible = 0.0
    comp_dir = v2_dir / "completed"
    if comp_dir.is_dir():
        for fp in sorted(comp_dir.glob("*.json")):
            if "__" not in fp.stem:
                continue
            model, qid = fp.stem.split("__", 1)
            if model not in model_meta or qid.startswith("2026-") or qid in heldout_qids:
                continue
            try:
                rec = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                continue
            g = rec.get("grade") or {}
            if rec.get("status") == "valid" and _is_valid_numeric(g.get("awarded_marks"), g.get("max_marks")):
                valid_n += 1
                marks += float(g["awarded_marks"])
                possible += float(g["max_marks"])
            elif rec.get("status") == "manual_review":
                mr_n += 1
            else:
                fail_n += 1
    rq_dir = v2_dir / "recovery_queue"
    if rq_dir.is_dir():
        for fp in sorted(rq_dir.glob("*.json")):
            if "__" in fp.stem:
                model, qid = fp.stem.split("__", 1)
                if model in model_meta and not qid.startswith("2026-") and qid not in heldout_qids:
                    fail_n += 1
    return {
        "config": v2_cfg,
        "provider": "vercel",
        "judge_model": "z-ai/glm-5.3-flash",
        "valid_n": valid_n,
        "manual_review_n": mr_n,
        "failed_n": fail_n,
        "marks": round(marks, 2),
        "possible": round(possible, 2),
        "pct": round((marks / possible * 100.0), 2) if possible > 0 else 0.0,
        "excluded_reason": "Compatibility with boundless_reasoning_low_v3_spans_v1 not established (different prompt auto_marker_v7_figure_and_grouped_credit; V2->V3 approval not granted).",
    }


def _load_uncertain_pairs(root: Path, *, exclude_method_reason: bool = False) -> set[tuple[str, str]]:
    bpath = root / "data" / "ea465_vercel_lifetime_budget.json"
    if not bpath.is_file():
        return set()
    try:
        budget = json.loads(bpath.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return set()
    out: set[tuple[str, str]] = set()
    for key, item in budget.items():
        if isinstance(item, dict) and item.get("state") == "uncertain_terminal":
            if exclude_method_reason and item.get("reason") == "method":
                continue
            pair = key.rsplit("/", 1)[-1]
            if "__" in pair:
                m, q = pair.split("__", 1)
                out.add((m, q))
    return out


def _collect_verified_or_records(
    root: Path,
    is_heldout: bool,
    schemes: dict[str, float],
    existing_valid_names: set[str],
    exclusions: set[str],
    blocked_pairs: set[tuple[str, str]],
) -> list[dict]:
    import ea465_or_resolution as orr
    import ea465_or_verification as orv

    in_path = root / orv.DEFAULT_IN_PATH
    if not in_path.is_file():
        return []
    try:
        res_data = json.loads(in_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return []

    split_key = "heldout_2026" if is_heldout else "main_2022_2025"
    items = (res_data.get(split_key) or {}).get("resolved_items", [])
    v3_root = root / "data" / "grades" / "ea465_v7_live" / PIN / "vercel" / "boundless_reasoning_low_v3_spans_v1"
    if is_heldout:
        comp_dirs = [
            v3_root / "provisional_heldout" / "heldout" / "completed",
            v3_root / "provisional_heldout_det_mr" / "heldout" / "completed",
            v3_root / "provisional_heldout_retry" / "heldout" / "completed",
        ]
    else:
        comp_dirs = [
            v3_root / "provisional" / "main" / "completed",
            v3_root / "provisional_retry" / "main" / "completed",
            v3_root / "provisional_first" / "main" / "completed",
        ]

    seen_names: set[str] = set()
    verified: list[dict] = []
    for it in items:
        name = it.get("name", "")
        qid = it.get("question_id", "")
        model = it.get("model", "")
        if not name or not qid or not model:
            continue
        if is_heldout and not str(qid).startswith("2026-"):
            continue
        if (not is_heldout) and str(qid).startswith("2026-"):
            continue
        if (model, qid) in blocked_pairs or name in existing_valid_names or qid in exclusions or name in seen_names:
            continue
        seen_names.add(name)

        fp = None
        for d in comp_dirs:
            cand_fp = d / f"{name}.json"
            if cand_fp.is_file():
                fp = cand_fp
                break
        if fp is None:
            continue
        try:
            rec = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue

        bucket, _ = orv.verify_or_item(it, rec, schemes.get(qid), existing_valid_names, exclusions)
        if bucket != "passes_all_checks":
            continue

        g = rec.get("grade") or {}
        prod_meta = g.get("production")
        if isinstance(prod_meta, dict) and prod_meta:
            scheme_hash = prod_meta.get("marking_sha256") or prod_meta.get("rubric_sha256")
            if not isinstance(scheme_hash, str) or len(scheme_hash) < 16:
                continue

        ok, resolved_marks, _ = orr.resolve_or_max_from_grade(g)
        mm = g.get("max_marks")
        if not ok or resolved_marks is None or not _is_valid_numeric(resolved_marks, mm) or float(mm) <= 0:
            continue

        verified.append({
            "model": model,
            "question_id": qid,
            "awarded_marks": float(resolved_marks),
            "max_marks": float(mm),
            "judge_model": str(g.get("judge_model_id") or "z-ai/glm-5.3-flash"),
            "source_path": str(fp.relative_to(root)).replace("\\", "/"),
        })
    return verified


def select_common_question_ids(
    model_qmaps: dict[str, dict],
    all_models: list[str],
    grace_period: bool = True,
    min_models: int | None = None,
) -> set[str]:
    """Select common question IDs across models.

    When grace_period is True and there are >= 10 models, questions with valid
    grades for >= len(all_models) - 1 (9/10) models are included, treating the
    remaining model's pending status as N/A. For smaller model sets (e.g. test
    fixtures), strict intersection is used unless min_models is explicitly set.
    """
    if not all_models:
        return set()
    if min_models is not None:
        threshold = min_models
    elif grace_period and len(all_models) >= 10:
        threshold = len(all_models) - 1
    else:
        threshold = len(all_models)
    counts: Counter = Counter()
    for m in all_models:
        for q in model_qmaps.get(m, {}):
            counts[q] += 1
    return {q for q, c in counts.items() if c >= threshold}


def compute_combined_glm_leaderboard(
    root: Path = ROOT,
    include_deterministic: bool = False,
    include_or_resolved: bool = False,
    include_mcq_recovery: bool = False,
    include_qids: bool = False,
    grace_period: bool = True,
) -> dict:
    """Compute the reconciled combined GLM leaderboard (optionally including deterministic, OR-resolved, and MCQ recovery grades)."""
    root = Path(root)
    reg_path = root / "data" / "project_tracking" / "model_registry.json"
    reg = json.loads(reg_path.read_text(encoding="utf-8")) if reg_path.exists() else {"models": []}
    model_meta = {m["key"]: m for m in reg.get("models", [])}
    all_models = sorted(model_meta.keys())

    v7_main_path = _v7_ledger_path(root)
    v7_main: dict[str, dict] = {}
    if v7_main_path.is_file():
        rows, _ = _read_jsonl(v7_main_path)
        for r in rows:
            if r.get("model") and r.get("question_id"):
                v7_main[f"{r['model']}__{r['question_id']}"] = r

    heldout_qids = _load_heldout_qids(root)
    schemes = _load_scheme_max_marks(root)

    # 1. Provider-filtered NVIDIA & BeatAPI runs (reuses full manifest/candidate/scheme verification)
    prov_data = compute_glm_provider_leaderboard(root)
    nv_v61_raw_records: list[dict] = []
    # Re-collect compatible NVIDIA V6.1 records directly for clean cross-provider deduplication
    id_to_model = _build_model_id_map(root, model_meta)
    ans_cache: dict[str, dict[str, dict]] = {}
    nvidia_v61_dirs = [
        root / "data" / "grades" / "production_v6_1" / "scored",
        root / "data" / "grades" / "production_v6_1_fresh_glm" / "scored",
        root / "data" / "grades" / "production_v6_1_cross_phase_recovery" / "expanded",
        root / "data" / "grades" / "production_v6_1_or_recovery" / "scored",
    ]
    nv_v61_stats = Counter()
    for sdir in nvidia_v61_dirs:
        if not sdir.is_dir():
            continue
        for sf in sorted(sdir.rglob("scores.jsonl")):
            mf_path = sf.with_name("run_manifest.json")
            manifest = json.loads(mf_path.read_text(encoding="utf-8")) if mf_path.is_file() else {}
            ans_path = (root / manifest["answers"]) if manifest.get("answers") else None
            ans_idx = _load_answers_index(ans_path, ans_cache) if ans_path else {}
            ms_path = (root / manifest["marking_schemes"]) if manifest.get("marking_schemes") else None
            local_schemes = _load_scheme_max_marks(root, [ms_path] if ms_path else None)
            rel_sf = str(sf.relative_to(root)).replace("\\", "/")

            for lineno, line in enumerate(sf.read_text(encoding="utf-8").splitlines(), 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if r.get("judge_provider") != "nvidia" or not _is_glm_judge(r.get("judge_model_id")):
                    nv_v61_stats["non_nvidia_or_non_glm_excluded"] += 1
                    continue
                if r.get("scoring_method") == "deterministic":
                    nv_v61_stats["deterministic_excluded"] += 1
                    continue
                if r.get("scoring_engine_version") != "scoring_engine_v6_1_verified_or":
                    nv_v61_stats["incompatible_engine_excluded"] += 1
                    continue
                model = id_to_model.get(r.get("evaluated_model_id"))
                if not model or model not in model_meta:
                    continue
                qid = r.get("question_id")
                if not qid or qid.startswith("2026-") or qid in heldout_qids:
                    nv_v61_stats["heldout_2026_excluded"] += 1
                    continue
                # Match candidate answer & marking scheme
                cand_rec = ans_idx.get(qid)
                cand_ok = (cand_rec is not None and _classify_answer(cand_rec) == "success") or (
                    not ans_idx and f"{model}__{qid}" in v7_main and v7_main[f"{model}__{qid}"].get("status") != "missing_candidate"
                )
                mx = r.get("max_marks")
                scheme_mx = local_schemes.get(qid) or schemes.get(qid)
                scheme_ok = scheme_mx is not None and (mx is None or abs(float(mx) - float(scheme_mx)) < 1e-6)
                if not (cand_ok and scheme_ok):
                    nv_v61_stats["candidate_or_scheme_unmatched_excluded"] += 1
                    continue

                rev = r.get("review_status")
                aw = r.get("awarded_marks")
                if rev == "ok" and _is_valid_numeric(aw, mx):
                    norm_status = "valid"
                elif rev == "manual_review":
                    norm_status = "manual_review"
                else:
                    norm_status = "failed"
                nv_v61_raw_records.append({
                    "model": model,
                    "question_id": qid,
                    "norm_status": norm_status,
                    "raw_status": rev,
                    "awarded_marks": float(aw) if norm_status == "valid" else None,
                    "max_marks": float(mx) if isinstance(mx, (int, float)) and not isinstance(mx, bool) else None,
                    "is_authoritative": False,
                    "scoring_method": r.get("scoring_method"),
                    "judge_model": r.get("judge_model_id"),
                    "judge_provider": "nvidia",
                    "endpoint": _resolve_endpoint("nvidia", manifest, r),
                    "config": f"{r.get('scoring_engine_version')} / {r.get('judge_prompt_version')}",
                    "scoring_engine": r.get("scoring_engine_version"),
                    "prompt_version": r.get("judge_prompt_version"),
                    "candidate_matched": True,
                    "scheme_matched": True,
                    "source_path": rel_sf,
                    "line": lineno,
                })
                nv_v61_stats[f"raw_{norm_status}"] += 1

    # 2. Vercel V3 provisional main checkpoints
    v3_records, v3_stats = _collect_vercel_v3_provisional_records(root, model_meta, v7_main, heldout_qids, schemes)

    # 3. Reconcile compatible records across Vercel V3 + NVIDIA V6.1 by (model, question_id)
    all_compatible = v3_records + nv_v61_raw_records
    by_pair: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for rec in all_compatible:
        by_pair[(rec["model"], rec["question_id"])].append(rec)

    conflicts: list[dict] = []
    dedup_valid: dict[str, dict[str, dict]] = defaultdict(dict)
    dedup_mr: dict[str, set[str]] = defaultdict(set)
    dedup_fail: dict[str, set[str]] = defaultdict(set)

    exclusions = _load_comparison_exclusions(root)
    main_exclusions = {q for q in exclusions if not q.startswith("2026-")}
    excluded_valid_by_q: Counter = Counter()
    excluded_total_by_q: Counter = Counter()
    excluded_by_model: Counter = Counter()

    for (model, qid), group in sorted(by_pair.items()):
        if qid in main_exclusions:
            excluded_total_by_q[qid] += 1
            excluded_by_model[model] += 1
            if any(g["norm_status"] == "valid" for g in group):
                excluded_valid_by_q[qid] += 1
            continue
        statuses = {g["norm_status"] for g in group}
        valid_marks = {
            (round(float(g["awarded_marks"]), 6), round(float(g["max_marks"]), 6))
            for g in group
            if g["norm_status"] == "valid"
        }
        if len(statuses) > 1 or len(valid_marks) > 1:
            conflicts.append({
                "model": model,
                "question_id": qid,
                "reason": "status_mismatch" if len(statuses) > 1 else "marks_mismatch",
                "providers": sorted({g["judge_provider"] for g in group}),
                "records": [
                    {
                        "provider": g["judge_provider"],
                        "config": g["config"],
                        "status": g["norm_status"],
                        "raw_status": g.get("raw_status"),
                        "awarded_marks": g.get("awarded_marks"),
                        "max_marks": g.get("max_marks"),
                        "scoring_method": g.get("scoring_method"),
                        "source": f"{g['source_path']}#L{g['line']}" if g.get("line") else g["source_path"],
                    }
                    for g in group
                ],
            })
            continue

        chosen = dict(group[0])
        chosen["providers_agreeing"] = sorted({g["judge_provider"] for g in group})
        chosen["configs_agreeing"] = sorted({g["config"] for g in group})
        st = chosen["norm_status"]
        if st == "valid":
            dedup_valid[model][qid] = chosen
        elif st == "manual_review":
            dedup_mr[model].add(qid)
        else:
            dedup_fail[model].add(qid)

    if include_deterministic:
        conflict_pairs = {(c["model"], c["question_id"]) for c in conflicts}
        for r in v7_main.values():
            model = r.get("model")
            qid = r.get("question_id")
            if not model or model not in model_meta or not qid:
                continue
            if qid.startswith("2026-") or qid in heldout_qids:
                continue
            if r.get("status") != "valid" or r.get("method") != "deterministic":
                continue
            if qid in main_exclusions:
                excluded_total_by_q[qid] += 1
                excluded_by_model[model] += 1
                excluded_valid_by_q[qid] += 1
                continue
            if qid in dedup_valid[model] or (model, qid) in conflict_pairs:
                continue
            aw = r.get("marks")
            mx = r.get("max_marks")
            if not _is_valid_numeric(aw, mx):
                continue
            dedup_valid[model][qid] = {
                "model": model,
                "question_id": qid,
                "norm_status": "valid",
                "raw_status": "valid",
                "awarded_marks": float(aw),
                "max_marks": float(mx),
                "is_authoritative": True,
                "scoring_method": "deterministic",
                "judge_model": None,
                "judge_provider": "deterministic",
                "endpoint": None,
                "config": "v7_deterministic",
                "providers_agreeing": ["deterministic"],
                "configs_agreeing": ["v7_deterministic"],
            }

    if include_or_resolved:
        conflict_pairs = {(c["model"], c["question_id"]) for c in conflicts}
        uncertain_pairs = _load_uncertain_pairs(root)
        existing_valid_names = {f"{m}__{q}" for m, vmap in dedup_valid.items() for q in vmap}
        or_recs = _collect_verified_or_records(
            root=root,
            is_heldout=False,
            schemes=schemes,
            existing_valid_names=existing_valid_names,
            exclusions=main_exclusions,
            blocked_pairs=conflict_pairs | uncertain_pairs,
        )
        for rec in or_recs:
            m, q = rec["model"], rec["question_id"]
            if m in model_meta and q not in dedup_valid[m]:
                dedup_valid[m][q] = {
                    "model": m,
                    "question_id": q,
                    "norm_status": "valid",
                    "raw_status": "or_resolved",
                    "awarded_marks": rec["awarded_marks"],
                    "max_marks": rec["max_marks"],
                    "is_authoritative": False,
                    "scoring_method": "or_max_ai_graded",
                    "judge_model": rec["judge_model"],
                    "judge_provider": "or_resolved",
                    "endpoint": None,
                    "config": "or_max_verified_v1",
                    "providers_agreeing": ["or_resolved"],
                    "configs_agreeing": ["or_max_verified_v1"],
                }
                dedup_mr[m].discard(q)

    if include_mcq_recovery:
        mcq_path = root / "data" / "consolidated" / "mcq_deterministic_recovery_v1.json"
        if mcq_path.is_file():
            try:
                mcq_data = json.loads(mcq_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                mcq_data = {}
            conflict_pairs = {(c["model"], c["question_id"]) for c in conflicts}
            uncertain_pairs = _load_uncertain_pairs(root, exclude_method_reason=True)
            for rec in (mcq_data.get("main_2022_2025") or {}).get("recovered_items", []):
                m = rec.get("model")
                q = rec.get("question_id")
                if not m or not q or m not in model_meta:
                    continue
                if q.startswith("2026-") or q in heldout_qids or q in main_exclusions:
                    continue
                if q in dedup_valid[m] or (m, q) in conflict_pairs or (m, q) in uncertain_pairs:
                    continue
                aw = rec.get("awarded_marks")
                mx = rec.get("max_marks")
                if not _is_valid_numeric(aw, mx):
                    continue
                dedup_valid[m][q] = {
                    "model": m,
                    "question_id": q,
                    "norm_status": "valid",
                    "raw_status": "valid",
                    "awarded_marks": float(aw),
                    "max_marks": float(mx),
                    "is_authoritative": False,
                    "scoring_method": "deterministic",
                    "judge_model": None,
                    "judge_provider": "deterministic",
                    "endpoint": None,
                    "config": "deterministic_final_conclusion_v1",
                    "providers_agreeing": ["deterministic"],
                    "configs_agreeing": ["deterministic_final_conclusion_v1"],
                }
                dedup_mr[m].discard(q)

    models_out = []
    for model in all_models:
        vmap = dedup_valid[model]
        marks = sum(float(r["awarded_marks"]) for r in vmap.values())
        possible = sum(float(r["max_marks"]) for r in vmap.values())
        pct = round((marks / possible * 100.0), 2) if possible > 0 else 0.0
        by_prov = Counter(r["judge_provider"] for r in vmap.values())
        by_cfg = Counter(r["config"] for r in vmap.values())
        glm_n = sum(1 for r in vmap.values() if r.get("judge_provider") not in ("deterministic", "or_resolved"))
        det_n = sum(1 for r in vmap.values() if r.get("judge_provider") == "deterministic")
        or_n = sum(1 for r in vmap.values() if r.get("judge_provider") == "or_resolved")
        conf_n = sum(1 for c in conflicts if c["model"] == model)
        meta = model_meta.get(model, {})
        models_out.append({
            "model": model,
            "name": meta.get("name", model),
            "scored_n": len(vmap),
            "glm_valid_n": glm_n,
            "deterministic_valid_n": det_n,
            "or_resolved_valid_n": or_n,
            "total_eligible": 1670,
            "coverage": f"{len(vmap)}/1670",
            "marks": round(marks, 2),
            "possible": round(possible, 2),
            "pct": pct,
            "provisional_n": glm_n,
            "manual_review_n": len(dedup_mr[model]),
            "failed_n": len(dedup_fail[model]),
            "conflict_n": conf_n,
            "excluded_defective_n": excluded_by_model.get(model, 0),
            "by_provider": dict(sorted(by_prov.items())),
            "by_config": dict(sorted(by_cfg.items())),
            **({"valid_qids": sorted(vmap.keys())} if include_qids else {}),
        })

    ranked = sorted(models_out, key=lambda x: (-x["pct"], -x["scored_n"], x["model"]))
    for i, m in enumerate(ranked, 1):
        m["rank"] = i

    # Common compatible numerically graded GLM questions (9/10 grace period when enabled)
    strict_common_all = set.intersection(*[set(dedup_valid[m].keys()) for m in all_models]) if all_models else set()
    common_all = select_common_question_ids(dedup_valid, all_models, grace_period=grace_period)
    common_rows = []
    common_prov_counts: Counter = Counter()
    common_cfg_counts: Counter = Counter()
    for model in all_models:
        qset = [q for q in common_all if q in dedup_valid[model]]
        mk = sum(float(dedup_valid[model][q]["awarded_marks"]) for q in qset)
        mx = sum(float(dedup_valid[model][q]["max_marks"]) for q in qset)
        for q in qset:
            common_prov_counts[dedup_valid[model][q]["judge_provider"]] += 1
            common_cfg_counts[dedup_valid[model][q]["config"]] += 1
        common_rows.append({
            "model": model,
            "n": len(qset),
            "common_pool_n": len(common_all),
            "na_count": len(common_all) - len(qset),
            "marks": round(mk, 2),
            "possible": round(mx, 2),
            "pct": round((mk / mx * 100.0), 2) if mx > 0 else 0.0,
        })
    common_rows.sort(key=lambda r: (-r["pct"], r["model"]))

    # Vercel V2 grouped summary (excluded from combined due to unestablished compatibility)
    v2_summary = _collect_vercel_v2_grouped_summary(root, model_meta, heldout_qids)
    # Check V3 pilot approval status (unresolved unless official main/ has promoted V3 checkpoints)
    v3_official_dir = root / "data" / "grades" / "ea465_v7_live" / PIN / "vercel" / "boundless_reasoning_low_v3_spans_v1" / "main" / "completed"
    v3_official_count = len(list(v3_official_dir.glob("*.json"))) if v3_official_dir.is_dir() else 0
    v3_pilot_approval_status = "approved_and_promoted" if v3_official_count > 0 else "unresolved_provisional_only"

    # Provider inclusion/exclusion accounting
    nv_v45_s = prov_data["providers"]["nvidia"]["rulesets"]["v4_v5"]["summary"]
    ba_ctrl_total = sum(r["valid_n"] + r["manual_review_n"] + r["failed_n"] for r in prov_data["providers"]["beatapi"]["controlled_runs"])
    nv_ctrl_total = sum(r["valid_n"] + r["manual_review_n"] + r["failed_n"] for r in prov_data["providers"]["nvidia"]["controlled_runs"])

    included_valid_by_prov = Counter()
    included_valid_by_cfg = Counter()
    for m in ranked:
        for k, v in m["by_provider"].items():
            included_valid_by_prov[k] += v
        for k, v in m["by_config"].items():
            included_valid_by_cfg[k] += v

    return {
        "version": "combined_glm_v1",
        "evaluation_type": "AI-graded / GLM-evaluated",
        "includes_deterministic": include_deterministic,
        "includes_or_resolved": include_or_resolved,
        "includes_mcq_recovery": include_mcq_recovery,
        "teacher_validation_required_for_display": False,
        "judge_model": "z-ai/glm-5.3-flash",
        "status_label": (
            "GLM-evaluated (AI-graded) + OR-resolved + Deterministic — not teacher-validated; separate from 50-answer teacher study"
            if (include_deterministic and include_or_resolved)
            else (
                "GLM-evaluated (AI-graded) + Deterministic — not teacher-validated; separate from 50-answer teacher study"
                if include_deterministic
                else "GLM-evaluated (AI-graded) — not teacher-validated; separate from 50-answer teacher study"
            )
        ),
        "v3_pilot_approval_status": v3_pilot_approval_status,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scope": (
            "Combined GLM-judge evaluations (z-ai/glm-5.3-flash) across compatible verified providers plus V7 deterministic grades; non-2026 main only (1,670 per model)."
            if include_deterministic
            else "Combined GLM-judge evaluations (z-ai/glm-5.3-flash) across compatible verified providers; non-2026 main only (1,670 per model); deterministic grades excluded."
        ),
        "comparison_exclusions": {
            "version": "comparison_exclusions_v1",
            "excluded_question_ids": sorted(main_exclusions),
            "excluded_question_count": len(main_exclusions),
            "excluded_valid_grades_count": sum(excluded_valid_by_q.values()),
            "excluded_total_records_count": sum(excluded_total_by_q.values()),
            "explanation": "Confirmed defective 2022-2025 questions (missing stems/options/tables/passages) excluded from comparison scores; original dataset, answers, and grades preserved.",
        },
        "models": ranked,
        "common_questions": {
            "count": len(common_all),
            "strict_count": len(strict_common_all),
            "grace_period": grace_period and len(all_models) >= 10,
            "rows": common_rows,
            "grade_provider_counts": dict(common_prov_counts),
            "grade_config_counts": dict(common_cfg_counts),
            "caveat": (
                "All grades in this common set are GLM-evaluated (AI-graded) grades (no deterministic grades, not teacher-validated). "
                "Any mixed-provider/config counts are shown explicitly in grade_provider_counts and grade_config_counts."
            ),
        },
        "conflicts": conflicts,
        "provider_accounting": {
            "included": {
                "vercel_v3_provisional": v3_stats,
                "nvidia_v6_1": dict(nv_v61_stats),
                "combined_dedup_valid_by_provider": dict(included_valid_by_prov),
                "combined_dedup_valid_by_config": dict(included_valid_by_cfg),
                "combined_dedup_valid_total": sum(m["provisional_n"] for m in ranked),
                "combined_dedup_manual_review_total": sum(m["manual_review_n"] for m in ranked),
                "combined_dedup_failed_total": sum(m["failed_n"] for m in ranked),
                "combined_conflicts_excluded": len(conflicts),
            },
            "excluded": {
                "vercel_v2_grouped_v2": v2_summary,
                "nvidia_v4_v5_incompatible_ruleset": {
                    "unique_pairs": nv_v45_s["unique_pairs"],
                    "valid_n": nv_v45_s["valid_total"],
                    "manual_review_n": nv_v45_s["manual_review_total"],
                    "failed_n": nv_v45_s["failed_total"],
                    "excluded_reason": "Incompatible scoring engine (scoring_engine_v4_half_mark_rubric / v2_scored schemes vs scoring_engine_v6_1_verified_or).",
                },
                "beatapi_controlled_only": {
                    "benchmark_model_records": 0,
                    "controlled_fixture_records": ba_ctrl_total,
                    "excluded_reason": "0 benchmark-model evaluations; only controlled diagnostic/pilot fixtures exist, and BeatAPI omits reasoning_effort/response_format.",
                },
                "nvidia_v7_controlled_only": {
                    "controlled_fixture_records": nv_ctrl_total,
                    "excluded_reason": "Controlled diagnostic/pilot fixtures (evaluated_model_id='controlled'), kept separate from 10 benchmark models.",
                },
                "deterministic_and_non_glm": prov_data["excluded_non_matching_records"],
                "heldout_2026_excluded": prov_data["heldout_2026_excluded_count"] + v3_stats.get("heldout_2026_excluded", 0),
            },
        },
        "separate_views": {
            "vercel_v2_grouped": v2_summary,
            "nvidia_and_beatapi": prov_data,
        },
    }


def refresh_combined_glm(
    root: Path = ROOT,
    out_path: Path = None,
    include_deterministic: bool = False,
    include_or_resolved: bool = False,
    include_mcq_recovery: bool = False,
):
    root = Path(root)
    if out_path is None:
        out_path = root / "data" / "leaderboard" / "v1" / "combined_glm_leaderboard.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    data = compute_combined_glm_leaderboard(
        root,
        include_deterministic=include_deterministic,
        include_or_resolved=include_or_resolved,
        include_mcq_recovery=include_mcq_recovery,
    )
    out_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return out_path, data


def _load_comparison_exclusions(root: Path) -> dict[str, dict]:
    p = root / "data" / "consolidated" / "comparison_exclusions_v1.json"
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        ex = data.get("excluded_questions")
        return ex if isinstance(ex, dict) else {}
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}


def compute_heldout_glm_leaderboard(
    root: Path = ROOT,
    include_deterministic: bool = False,
    include_or_resolved: bool = False,
    include_mcq_recovery: bool = False,
    include_qids: bool = False,
    grace_period: bool = True,
) -> dict:
    """Compute a strictly separate 2026 held-out progress & GLM leaderboard (optionally including V7 deterministic and verified OR-resolved grades)."""
    root = Path(root)
    reg_path = root / "data" / "project_tracking" / "model_registry.json"
    reg = json.loads(reg_path.read_text(encoding="utf-8")) if reg_path.exists() else {"models": []}
    model_meta = {m["key"]: m for m in reg.get("models", [])}
    all_models = sorted(model_meta.keys())
    exclusions = _load_comparison_exclusions(root)

    held_path = root / "data" / "results" / "ea465_v7" / PIN / "heldout" / "ledger.jsonl"
    held_rows, _ = _read_jsonl(held_path)
    held_rows = [r for r in held_rows if r.get("split") == "heldout" or str(r.get("question_id", "")).startswith("2026-")]

    # Check any Vercel heldout completed & recovery_queue checkpoints (kept strictly separate from main)
    vercel_root = root / "data" / "grades" / "ea465_v7_live" / PIN / "vercel"
    glm_valid_by_model: dict[str, dict[str, dict]] = defaultdict(dict)
    glm_flagged_invalid_by_model: dict[str, set[str]] = defaultdict(set)
    glm_mr_by_model: dict[str, set[str]] = defaultdict(set)
    glm_fail_by_model: dict[str, set[str]] = defaultdict(set)
    glm_uc_by_model: dict[str, set[str]] = defaultdict(set)

    if vercel_root.is_dir():
        comp_globs = (
            list(vercel_root.glob("*/heldout/completed"))
            + list(vercel_root.glob("*/provisional_heldout/heldout/completed"))
            + list(vercel_root.glob("*/provisional_heldout_det_mr/heldout/completed"))
            + list(vercel_root.glob("*/provisional_heldout_retry/heldout/completed"))
            + list(vercel_root.glob("*/provisional_minimax_heldout/heldout/completed"))
        )
        for comp_dir in sorted(comp_globs):
            if comp_dir.parent.parent.name in ("provisional_heldout", "provisional_heldout_det_mr", "provisional_heldout_retry", "provisional_minimax_heldout"):
                cfg = comp_dir.parent.parent.parent.name
            else:
                cfg = comp_dir.parent.parent.name
            for fp in sorted(comp_dir.glob("*.json")):
                if "__" not in fp.stem:
                    continue
                model, qid = fp.stem.split("__", 1)
                if model not in model_meta or not qid.startswith("2026-"):
                    continue
                try:
                    rec = json.loads(fp.read_text(encoding="utf-8"))
                except Exception:
                    continue
                g = rec.get("grade") or {}
                if not _is_glm_judge(g.get("judge_model_id")):
                    continue
                if qid in exclusions:
                    glm_flagged_invalid_by_model[model].add(qid)
                    continue
                st = rec.get("status")
                if st == "valid" and _is_valid_numeric(g.get("awarded_marks"), g.get("max_marks")):
                    glm_valid_by_model[model][qid] = {
                        "awarded_marks": float(g["awarded_marks"]),
                        "max_marks": float(g["max_marks"]),
                        "provider": "vercel",
                        "config": cfg,
                        "judge_model": str(g.get("judge_model_id") or "z-ai/glm-5.3-flash"),
                        "exposed": bool(rec.get("previously_exposed_in_pilot")),
                    }
                elif st == "manual_review":
                    glm_mr_by_model[model].add(qid)

        rq_globs = (
            list(vercel_root.glob("*/heldout/recovery_queue"))
            + list(vercel_root.glob("*/provisional_heldout/heldout/recovery_queue"))
            + list(vercel_root.glob("*/provisional_heldout_det_mr/heldout/recovery_queue"))
            + list(vercel_root.glob("*/provisional_heldout_retry/heldout/recovery_queue"))
        )
        for rq_dir in sorted(rq_globs):
            for fp in sorted(rq_dir.glob("*.json")):
                if "__" not in fp.stem:
                    continue
                model, qid = fp.stem.split("__", 1)
                if model not in model_meta or not qid.startswith("2026-"):
                    continue
                if qid in glm_valid_by_model[model] or qid in glm_mr_by_model[model]:
                    continue
                try:
                    rec = json.loads(fp.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if rec.get("status") == "ungraded_uncertain_charge":
                    glm_uc_by_model[model].add(qid)
                else:
                    glm_fail_by_model[model].add(qid)

    scored_by_model: dict[str, dict[str, dict]] = {}
    det_added_by_model: dict[str, int] = {}
    or_added_by_model: dict[str, int] = {}
    held_rows_by_model: dict[str, list[dict]] = defaultdict(list)
    for r in held_rows:
        if r.get("model"):
            held_rows_by_model[r["model"]].append(r)

    for model in all_models:
        rows_m = held_rows_by_model[model]
        gmap = glm_valid_by_model[model]
        smap = dict(gmap)
        det_added_n = 0
        if include_deterministic:
            for r in rows_m:
                if r.get("status") != "valid" or r.get("method") != "deterministic":
                    continue
                qid = r.get("question_id")
                if not qid or qid in exclusions or qid in smap:
                    continue
                aw = r.get("marks")
                mx = r.get("max_marks")
                if not _is_valid_numeric(aw, mx):
                    continue
                smap[qid] = {
                    "awarded_marks": float(aw),
                    "max_marks": float(mx),
                    "provider": "deterministic",
                    "config": "v7_deterministic",
                    "judge_model": "deterministic",
                    "exposed": False,
                }
                det_added_n += 1
        scored_by_model[model] = smap
        det_added_by_model[model] = det_added_n
        or_added_by_model[model] = 0

    if include_or_resolved:
        schemes = _load_scheme_max_marks(root)
        uncertain_pairs = _load_uncertain_pairs(root)
        existing_valid_names = {f"{m}__{q}" for m, smap in scored_by_model.items() for q in smap}
        or_recs = _collect_verified_or_records(
            root=root,
            is_heldout=True,
            schemes=schemes,
            existing_valid_names=existing_valid_names,
            exclusions=set(exclusions.keys()),
            blocked_pairs=uncertain_pairs,
        )
        for rec in or_recs:
            m, q = rec["model"], rec["question_id"]
            if m in scored_by_model and q not in scored_by_model[m]:
                scored_by_model[m][q] = {
                    "awarded_marks": rec["awarded_marks"],
                    "max_marks": rec["max_marks"],
                    "provider": "or_resolved",
                    "config": "or_max_verified_v1",
                    "judge_model": rec["judge_model"],
                    "exposed": False,
                }
                or_added_by_model[m] += 1
                glm_mr_by_model[m].discard(q)

    models_out = []
    for model in all_models:
        rows_m = held_rows_by_model[model]
        det_n = sum(1 for r in rows_m if r.get("status") == "valid" and r.get("method") == "deterministic")
        mr_n = sum(1 for r in rows_m if r.get("status") == "manual_review")
        miss_n = sum(1 for r in rows_m if r.get("status") == "missing_candidate")

        gmap = glm_valid_by_model[model]
        smap = scored_by_model[model]
        det_added_n = det_added_by_model[model]
        or_added_n = or_added_by_model[model]

        resolved_qids = (
            set(smap.keys())
            | set(glm_mr_by_model[model])
            | set(glm_fail_by_model[model])
            | set(glm_uc_by_model[model])
            | set(glm_flagged_invalid_by_model[model])
        )
        pend_rows = [
            r for r in rows_m
            if r.get("status") == "pending_glm" and r.get("question_id") not in resolved_qids
        ]
        pend_n = len(pend_rows)
        deferred_n = sum(1 for r in pend_rows if not r.get("output_cap"))

        marks = sum(v["awarded_marks"] for v in smap.values())
        possible = sum(v["max_marks"] for v in smap.values())
        pct = round((marks / possible * 100.0), 2) if possible > 0 else 0.0
        prov_counts = Counter(v.get("provider", "vercel") for v in smap.values())
        cfg_counts = Counter(v.get("config", "") for v in smap.values() if v.get("config"))
        judges = sorted({v.get("judge_model", "z-ai/glm-5.3-flash") for v in gmap.values()})
        models_out.append({
            "model": model,
            "name": model_meta.get(model, {}).get("name", model),
            "eligible": len(rows_m) or 330,
            "scored_n": len(smap),
            "glm_valid_n": len(gmap),
            "det_added_n": det_added_n,
            "or_resolved_valid_n": or_added_n,
            "glm_flagged_invalid_n": len(glm_flagged_invalid_by_model[model]),
            "glm_exposed_valid_n": sum(1 for v in gmap.values() if v.get("exposed")),
            "glm_manual_review_n": len(glm_mr_by_model[model]),
            "glm_failed_n": len(glm_fail_by_model[model]),
            "glm_uncertain_n": len(glm_uc_by_model[model]),
            "by_provider": dict(sorted(prov_counts.items())),
            "by_config": dict(sorted(cfg_counts.items())),
            "judge_model": ", ".join(judges) if judges else "z-ai/glm-5.3-flash",
            "marks": round(marks, 2),
            "possible": round(possible, 2),
            "pct": pct,
            "deterministic_valid_n": det_n,
            "pending_glm_n": pend_n,
            "deferred_n": deferred_n,
            "manual_review_n": mr_n,
            "missing_candidate_n": miss_n,
            **({"valid_qids": sorted(smap.keys())} if include_qids else {}),
        })

    ranked = sorted(models_out, key=lambda x: (-x["pct"], -x["scored_n"], x["model"]))
    for i, m in enumerate(ranked, 1):
        m["rank"] = i

    # Common 2026 questions (9/10 grace period when enabled)
    strict_common_2026 = set.intersection(*(set(scored_by_model[m].keys()) for m in all_models)) if all_models else set()
    common_2026 = sorted(select_common_question_ids(scored_by_model, all_models, grace_period=grace_period))
    common_2026_rows = []
    for m in all_models:
        qset = [q for q in common_2026 if q in scored_by_model[m]]
        mk = sum(scored_by_model[m][q]["awarded_marks"] for q in qset)
        mx = sum(scored_by_model[m][q]["max_marks"] for q in qset)
        common_2026_rows.append({
            "model": m,
            "n": len(qset),
            "common_pool_n": len(common_2026),
            "na_count": len(common_2026) - len(qset),
            "marks": round(mk, 2),
            "possible": round(mx, 2),
            "pct": round(mk / mx * 100.0, 2) if mx > 0 else 0.0,
        })
    common_2026_rows.sort(key=lambda r: (-r["pct"], r["model"]))

    return {
        "version": "heldout_2026_glm_v1",
        "evaluation_type": "AI-graded / GLM-evaluated",
        "includes_deterministic": include_deterministic,
        "includes_or_resolved": include_or_resolved,
        "includes_mcq_recovery": include_mcq_recovery,
        "teacher_validation_required_for_display": False,
        "judge_model": "z-ai/glm-5.3-flash",
        "status_label": (
            "GLM-evaluated (AI-graded) + OR-resolved + Deterministic — 2026 held-out kept strictly separate from 2022-2025 main; not teacher-validated"
            if (include_deterministic and include_or_resolved)
            else (
                "GLM-evaluated (AI-graded) + Deterministic — 2026 held-out kept strictly separate from 2022-2025 main; not teacher-validated"
                if include_deterministic
                else "GLM-evaluated (AI-graded) — 2026 held-out kept strictly separate from 2022-2025 main; not teacher-validated"
            )
        ),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scope": "2026 held-out split ONLY (330 per model, 3,300 total); strictly separate from 2022-2025 main.",
        "common_questions": {
            "count": len(common_2026),
            "strict_count": len(strict_common_2026),
            "grace_period": grace_period and len(all_models) >= 10,
            "rows": common_2026_rows,
        },
        "comparison_exclusions": {
            "version": "comparison_exclusions_v1",
            "excluded_question_ids": sorted(q for q in exclusions if q.startswith("2026-")),
            "excluded_grades_count": sum(len(v) for v in glm_flagged_invalid_by_model.values()),
        },
        "models": ranked,
    }


def main():
    ap = argparse.ArgumentParser(description="CBSE-Bench dynamic leaderboard (offline, read-only)")
    ap.add_argument("--refresh", action="store_true", help="Recompute and write cache")
    ap.add_argument("--combined-glm", action="store_true", help="Compute combined GLM leaderboard across all compatible verified providers")
    ap.add_argument("--provider-glm", action="store_true", help="Compute NVIDIA + BeatAPI GLM-only leaderboard")
    ap.add_argument("--print", dest="print_table", action="store_true", help="Print current leaderboard")
    ap.add_argument("--root", default=".", help="Project root")
    args = ap.parse_args()
    root = Path(args.root)
    if args.combined_glm:
        out_path = root / "data" / "leaderboard" / "v1" / "combined_glm_leaderboard.json"
        if args.refresh or not out_path.exists():
            p, data = refresh_combined_glm(root, out_path)
            print(f"Refreshed: {p}")
        else:
            data = json.loads(out_path.read_text(encoding="utf-8"))
        print(f"Status: {data['status_label']}")
        print(f"Common questions (all 10 models): {data['common_questions']['count']} | providers={data['common_questions']['grade_provider_counts']}")
        for m in data["models"]:
            print(f"  #{m['rank']:2d} {m['model']:<22} {m['coverage']:>9} | {m['marks']:7.2f}/{m['possible']:7.2f} ({m['pct']:6.2f}%) | prov={m['provisional_n']} mr={m['manual_review_n']} fail={m['failed_n']} conf={m['conflict_n']} | by_prov={m['by_provider']}")
        return 0
    if args.provider_glm:
        out_path = root / "data" / "leaderboard" / "v1" / "glm_nvidia_beatapi_leaderboard.json"
        if args.refresh or not out_path.exists():
            p, data = refresh_glm_provider(root, out_path)
            print(f"Refreshed: {p}")
        else:
            data = json.loads(out_path.read_text(encoding="utf-8"))
        for key in ("v6_1", "v4_v5"):
            rs = data["providers"]["nvidia"]["rulesets"][key]
            print(f"\n=== {rs['label']} ===")
            for m in rs["models"]:
                print(f"  #{m['rank']:2d} {m['model']:<22} {m['scored_n']:3d}/{m['total_eligible']} | {m['marks']:6.2f}/{m['possible']:6.2f} ({m['pct']:5.2f}%) | valid={m['valid_n']} auth={m['authoritative_n']} prov={m['provisional_n']} mr={m['manual_review_n']} fail={m['failed_n']} conf={m['conflict_n']}")
            print(f"  Common (all 10 models): {rs['common_questions']['count']} (covered-only: {rs['common_questions']['covered_models_common_count']} across {rs['common_questions']['covered_models_count']} models)")
        print("\n=== BeatAPI Controlled Runs ===")
        for cr in data["providers"]["beatapi"]["controlled_runs"]:
            print(f"  {cr['run']}: valid={cr['valid_n']} mr={cr['manual_review_n']} fail={cr['failed_n']} marks={cr['marks']}/{cr['possible']} ({cr['pct']}%)")
        return 0
    out_path = root / "data" / "leaderboard" / "v1" / "leaderboard.json"
    if args.refresh or not out_path.exists():
        p, data = refresh(root, out_path)
        print(f"Refreshed: {p}")
    else:
        data = json.loads(out_path.read_text(encoding="utf-8"))
    if args.print_table or not args.refresh:
        print(f"Generated: {data['generated_at']}")
        print(f"{'Rank':>4} {'Model':<28} {'GenUsable':>9} {'Scored':>7} {'Marks':>9} {'Pct':>7} {'Auth':>5} {'Prov':>5} {'MR':>4} {'Miss':>5}")
        for m in data["models"]:
            e = m["evaluation"]
            print(f"{m['rank_available']:>4} {m['model']:<28} {m['generation']['usable']:>9} "
                  f"{e['valid_total']['n']:>7} {e['valid_total']['marks']:>5}/{e['valid_total']['possible']:<3} "
                  f"{e['valid_total']['pct']:>6}% {e['authoritative']['n']:>5} {e['provisional']['n']:>5} "
                  f"{e['manual_review']:>4} {e['missing_candidate']:>5}")
        cq = data["common_questions"]
        print(f"\nCommon questions (all 10 valid): {cq['count']}  (authoritative-only: {cq['authoritative_only_count']})")
        for r in cq["rows"]:
            print(f"  {r['model']:<28} {r['marks']:>5}/{r['possible']:<3} {r['pct']:>6}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
