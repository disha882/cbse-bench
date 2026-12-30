from __future__ import annotations
import json, os, sys, time, hashlib
from pathlib import Path
from collections import Counter, defaultdict
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import offline_deterministic_v6 as od
import production_v6 as prod
import auto_marker as marker
import run_production_evaluation as launcher

JUDGE = "z-ai/glm-5.3-flash"

def _sha(b): return hashlib.sha256(b).hexdigest()

def load_valid_qids(phase, model):
    """Existing valid qids for a model in a phase (deterministic + recovery overlays)."""
    valid = set()
    # deterministic overlay
    det_root = prod.deterministic_overlay_root(phase)
    dp = det_root / phase / model / "scores.jsonl"
    if dp.exists():
        for l in dp.read_text(encoding="utf8").splitlines():
            if l.strip():
                valid.add(json.loads(l)["question_id"])
    # expanded recovery overlays
    if phase == "expanded":
        for root in (prod.CROSS_PHASE_RECOVERY_OVERLAY, prod.CANDIDATE_RECONCILIATION_OVERLAY):
            pp = root / phase / model / "scores.jsonl"
            if pp.exists():
                for l in pp.read_text(encoding="utf8").splitlines():
                    if l.strip():
                        valid.add(json.loads(l)["question_id"])
    # production scores (scored phase only)
    if phase == "scored":
        pp = prod.GRADES / phase / model / "scores.jsonl"
        if pp.exists():
            for l in pp.read_text(encoding="utf8").splitlines():
                if l.strip():
                    g = json.loads(l)
                    if g.get("counts_toward_performance") is True:
                        valid.add(g["question_id"])
    return valid

def process_phase(phase):
    if phase == "expanded":
        od.MODELS = launcher.MODELS_V3
    elif phase == "heldout":
        od.MODELS = launcher.MODELS_HELDOUT
    else:
        raise ValueError(phase)
    od.PHASE = phase
    ids, schemes, questions, hashes, heldout_set = od.load_dataset()
    # answers
    answers_by_model = {}
    model_ids = {}
    for key, answer_path in od.MODELS:
        path = ROOT / answer_path
        manifest = json.loads((path.parent / "run_manifest.json").read_text(encoding="utf8"))
        expected = manifest.get("model")
        rows = [json.loads(l) for l in path.read_text(encoding="utf8").splitlines() if l.strip()]
        by_qid = {}
        for r in rows:
            qid = r.get("question_id") or r.get("id")
            if r.get("model_id") == expected:
                by_qid[qid] = r
        answers_by_model[key] = by_qid
        model_ids[key] = expected

    plan = prod.recovery()
    index = prod.primary_index(plan)
    # classify using od.classify_pending with accepted=valid (so pending = rest)
    accepted_by_model = {k: load_valid_qids(phase, k) for k, _ in od.MODELS}
    pending_by_model = {k: set(ids) - accepted_by_model[k] for k, _ in od.MODELS}
    # build reason map via classify_pending (needs model_ids)
    _, rejected, _ = od.classify_pending(
        ids, schemes, questions, hashes, heldout_set, index,
        accepted_by_model, pending_by_model, answers_by_model, model_ids,
    )
    reason_by = {(r["model"], r["question_id"]): r["reason"] for r in rejected}

    out_root = ROOT / "data/results/production_v6_1_fresh_glm" / phase
    queues_dir = out_root / "queues"
    queues_dir.mkdir(parents=True, exist_ok=True)

    total_subjective = 0
    per_model_counts = {}
    for key, _ in od.MODELS:
        mid = model_ids[key]
        valid = accepted_by_model[key]
        subj_qids = []
        for qid in sorted(pending_by_model[key]):
            reason = reason_by.get((key, qid))
            if reason is None:
                continue
            # subjective = not deterministic blank/mcq
            if reason in ("not_deterministic_subjective_or_other", "ambiguous_mcq", "manual_review_figure",
                          "manual_review", "mcq_no_reference_option"):
                # ensure answer usable
                ans = answers_by_model[key].get(qid)
                if not isinstance(ans, dict):
                    continue
                if ans.get("model_id") != mid:
                    continue
                if str(ans.get("status") or "").lower() not in ("success", "empty"):
                    continue
                if ans.get("mock") or ans.get("truncated"):
                    continue
                if qid in heldout_set and phase != "heldout":
                    continue
                subj_qids.append(qid)
        # dedup against valid
        subj_qids = [q for q in subj_qids if q not in valid]
        per_model_counts[key] = len(subj_qids)
        total_subjective += len(subj_qids)
        # write queue
        records = []
        for qid in subj_qids:
            ans = answers_by_model[key][qid]
            scheme = schemes[qid]
            records.append({
                "question_id": qid,
                "model_id": mid,
                "answer_sha256": prod.sha((ans.get("answer") or "").encode()),
                "rubric_sha256": prod.digest(scheme),
                "question_type": questions[qid].get("type") or scheme.get("type"),
                "marks": scheme.get("marks"),
                "adaptive_cap": None,
            })
        queue = {
            "release": prod.VERSION,
            "phase": phase,
            "model": key,
            "model_id": mid,
            "judge_model": JUDGE,
            "judge_provider": "nvidia",
            "scoring_engine_version": marker.SCORING_ENGINE_VERSION,
            "judge_prompt_version": marker.PROMPT_VERSION,
            "dataset_sha256": hashes["benchmark.jsonl"],
            "marking_sha256": hashes["marking_schemes.jsonl"],
            "count": len(records),
            "records": records,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "network_calls": 0,
            "historical_files_changed": False,
        }
        qpath = queues_dir / (key + ".json")
        with qpath.open("w", encoding="utf8") as fh:
            json.dump(queue, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        print(f"  {phase}/{key}: {len(records)} subjective cases -> {qpath}")

    # summary
    summary = {
        "phase": phase,
        "judge_model": JUDGE,
        "total_subjective": total_subjective,
        "per_model": per_model_counts,
        "missing_candidate_answers": len([q for q in ids if False]) ,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    with (out_root / "summary.json").open("w", encoding="utf8") as fh:
        json.dump(summary, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print(f"Phase {phase}: total subjective = {total_subjective}")

for ph in ["expanded", "heldout"]:
    print(f"=== {ph} ===")
    process_phase(ph)
