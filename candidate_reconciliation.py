from __future__ import annotations
import argparse, json, os, sys, time, hashlib
from pathlib import Path
from collections import Counter, defaultdict
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import offline_deterministic_v6 as od
import production_v6 as prod
import auto_marker as marker

PHASE = "expanded"
od.PHASE = PHASE
od.MODELS = [("gemma-4-26b", None), ("glm-4.7-flash", None)]
MODELS = od.MODELS

RECONCILED_ROOT = ROOT / "data/grades/production_v6_1_candidate_reconciliation"

# Each source: (path, override_model_id or None)
GEMMA_SOURCES = [
    (ROOT / "scratchpad/recovery_gemma_minimal/answers.jsonl", None),
    (ROOT / "data/runs/gemini-gemma-4-26b-a4b-it/full2000_recovery_minimal/answers.jsonl", None),
    (ROOT / "scratchpad/recovery_gemma_cloudflare/answers.jsonl", "gemma-4-26b-a4b-it"),
]
GLM_SOURCES = [
    (ROOT / "scratchpad/recovery_glm_4096_no_thinking/answers.jsonl", None),
]
SOURCES = {
    "gemma-4-26b": GEMMA_SOURCES,
    "glm-4.7-flash": GLM_SOURCES,
}
CANONICAL_PATHS = {
    "gemma-4-26b": ROOT / "data/runs/gemini-gemma-4-26b-a4b-it/full2000/answers.jsonl",
    "glm-4.7-flash": ROOT / "data/runs/cloudflare/glm-4.7-flash/full2000/answers.jsonl",
}
CANONICAL_MODEL_IDS = {
    "gemma-4-26b": "gemma-4-26b-a4b-it",
    "glm-4.7-flash": "@cf/zai-org/glm-4.7-flash",
}

def _sha(b): return hashlib.sha256(b).hexdigest()

def load_merged_answers(key):
    canon_path = CANONICAL_PATHS[key]
    canon_manifest = json.loads((canon_path.parent / "run_manifest.json").read_text(encoding="utf8"))
    canonical_model_id = CANONICAL_MODEL_IDS[key]
    expected_model_id = canon_manifest.get("model")
    if expected_model_id != canonical_model_id:
        raise ValueError(f"Canonical model mismatch for {key}: {expected_model_id} != {canonical_model_id}")
    if not expected_model_id or canon_manifest.get("mock"):
        raise ValueError(f"Invalid canonical manifest for {key}")
    by_qid = {}
    for row in (json.loads(l) for l in canon_path.read_text(encoding="utf8").splitlines() if l.strip()):
        qid = row.get("question_id") or row.get("id")
        if row.get("model_id") != expected_model_id:
            raise ValueError(f"Candidate model mismatch in {canon_path} at {qid}")
        by_qid[qid] = row
    recovered_count = 0
    for src_path, override in SOURCES[key]:
        if not src_path.exists():
            print(f"WARN: missing source {src_path}")
            continue
        manifest = json.loads((src_path.parent / "run_manifest.json").read_text(encoding="utf8"))
        src_model_id = manifest.get("model")
        if not src_model_id or manifest.get("mock"):
            raise ValueError(f"Invalid manifest for {src_path}")
        for row in (json.loads(l) for l in src_path.read_text(encoding="utf8").splitlines() if l.strip()):
            qid = row.get("question_id") or row.get("id")
            if qid in by_qid:
                continue
            if row.get("model_id") != src_model_id:
                raise ValueError(f"Candidate model mismatch in {src_path} at {qid}")
            # only success rows
            if str(row.get("status") or "").lower() != "success":
                continue
            new_row = json.loads(json.dumps(row))
            if override is not None and src_model_id != canonical_model_id:
                continue  # mixed-provider resolution belongs to the v7 manifest
            by_qid[qid] = new_row
            recovered_count += 1
    return by_qid, canonical_model_id, recovered_count

def main():
    ids, schemes, questions, hashes, heldout_set = od.load_dataset()
    plan = prod.recovery()
    index = prod.primary_index(plan)
    decisions = {}
    previous = {}
    index2, accepted_by_model, pending_by_model, existing_grades = od.existing_accepted_and_pending(
        ids, schemes, hashes, plan, decisions, previous
    )
    index = index2
    answers_by_model = {}
    model_ids = {}
    recovered_counts = {}
    recovered_qids_by_model = {}
    canonical_qids_by_model = {}
    for key, _ in MODELS:
        by_qid, mid, rc = load_merged_answers(key)
        answers_by_model[key] = by_qid
        model_ids[key] = mid
        recovered_counts[key] = rc
        canon_path = CANONICAL_PATHS[key]
        canon_qs = set(json.loads(l).get("question_id") or json.loads(l).get("id") for l in canon_path.read_text(encoding="utf8").splitlines() if l.strip())
        canonical_qids_by_model[key] = canon_qs
        recovered_qids_by_model[key] = set(by_qid) - canon_qs
    print("Recovered answers merged:", recovered_counts)
    print("Recovered qids:", {k: len(v) for k, v in recovered_qids_by_model.items()})

    candidates, rejected, reason_counts = od.classify_pending(
        ids, schemes, questions, hashes, heldout_set, index,
        accepted_by_model, pending_by_model, answers_by_model, model_ids,
    )
    for key, _ in MODELS:
        rq = recovered_qids_by_model[key]
        candidates[key] = [c for c in candidates[key] if c[0] in rq]
    print("Candidate counts (recovery-only):", {k: len(v) for k, v in candidates.items()})

    new_grades_by_model = {}
    validated = []
    seen_global = set()
    seen_qid_by_model = {}
    benchmark_ids = set(ids)
    for key, _ in MODELS:
        rows = []
        qids_seen = set()
        for qid, kind in candidates[key]:
            if (key, qid) in seen_global or qid in qids_seen:
                raise ValueError(f"Duplicate: {key} {qid}")
            if qid in accepted_by_model[key]:
                raise ValueError(f"Already valid: {key} {qid}")
            seen_global.add((key, qid)); qids_seen.add(qid)
            answer_row = answers_by_model[key][qid]
            recovery_row = index.get((key, qid))
            grade = od.build_grade(key, questions[qid], schemes[qid], answer_row, hashes, kind, recovery_row)
            od.validate_grade(grade, schemes[qid], key, hashes, recovery_row, kind, answer_row,
                              heldout_set, benchmark_ids)
            rows.append(grade)
            validated.append({"model": key, "question_id": qid, "kind": kind, "awarded_marks": grade["awarded_marks"]})
        new_grades_by_model[key] = rows
        seen_qid_by_model[key] = qids_seen

    actual_total = sum(len(v) for v in new_grades_by_model.values())
    print("New grades:", actual_total)

    # write
    target_root = RECONCILED_ROOT
    # remove existing
    if target_root.exists():
        import shutil
        shutil.rmtree(target_root)
    for key, rows in new_grades_by_model.items():
        if not rows:
            continue
        target = target_root / PHASE / key / "scores.jsonl"
        target.parent.mkdir(parents=True, exist_ok=True)
        od._write_jsonl_new(target, rows)
    manifest_path = target_root / "manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = manifest_path.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf8", newline="\n") as fh:
        json.dump({
            "release": prod.VERSION,
            "phase": PHASE,
            "overlay": "candidate_reconciliation",
            "judge_model": prod.JUDGE,
            "judge_provider": "nvidia",
            "scoring_engine_version": marker.SCORING_ENGINE_VERSION,
            "judge_prompt_version": marker.PROMPT_VERSION,
            "dataset_sha256": hashes["benchmark.jsonl"],
            "marking_sha256": hashes["marking_schemes.jsonl"],
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "counts": {k: len(v) for k, v in new_grades_by_model.items() if v},
            "total": actual_total,
            "blank": sum(1 for s in validated if s["kind"] == "blank"),
            "mcq": sum(1 for s in validated if s["kind"] == "mcq"),
            "sources": {k: [str(p) for p, _ in SOURCES[k]] for k in SOURCES},
            "historical_files_changed": False,
            "network_calls": 0,
        }, fh, indent=2, ensure_ascii=False, sort_keys=True)
        fh.write("\n"); fh.flush(); os.fsync(fh.fileno())
    os.replace(tmp, manifest_path)
    print("Written to", target_root)

if __name__ == "__main__":
    raise SystemExit("Frozen v6 overlays are read-only. Run python -B ea465_replay.py")
