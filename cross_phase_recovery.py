from __future__ import annotations
import argparse, hashlib, json, os, sys, time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import aggregate_production_v6 as agg
import auto_marker as marker
import production_v6 as prod

PHASE_SRC = "scored"
PHASE_DST = "expanded"
ISOLATED = ROOT / "data/grades/production_v6_1_cross_phase_recovery"

def _sha(b): return hashlib.sha256(b).hexdigest()

def _rows(p): 
    if not p.exists(): return []
    return [json.loads(l) for l in p.read_text(encoding="utf8").splitlines() if l.strip()]

def load_scored_valid_grades() -> Dict[str, Dict[str, Any]]:
    """Return {model: {qid: grade}} of validated scored-phase grades."""
    ids, schemes, hashes = prod.dataset(PHASE_SRC)
    plan = prod.recovery()
    index = prod.primary_index(plan)
    decisions = agg.mappings(plan, ids, schemes)
    prev_path = ROOT / "data/benchmark/v2_scored/marking_schemes.jsonl"
    previous = {s["id"]: s for s in prod.rows(prod.checked(prev_path, "c3585a8fd8aa2d9eb28d5569316b0768eaaae29ec0a6778ad3258d4f52268e96"))}
    # overlay
    overlay = prod.load_overlay_grades(PHASE_SRC, set(ids), schemes, hashes, index, list(agg.MODELS_BY_KEY))
    or_overlay = prod.load_or_recovery_overlay(PHASE_SRC, set(ids), schemes, hashes, index, list(agg.MODELS_BY_KEY))
    fresh_answers = {}
    if prod.FRESH_GRADES.exists():
        for key in agg.MODELS_BY_KEY:
            if (prod.FRESH_GRADES / PHASE_SRC / key / "scores.jsonl").is_file():
                answer_rel = agg.MODELS_BY_KEY.get(key)
                if isinstance(answer_rel, str) and (ROOT / answer_rel).is_file():
                    fresh_answers[key] = marker.load_answers(ROOT / answer_rel)
    fresh = prod.load_fresh_grades(PHASE_SRC, ids, schemes, hashes, index, list(agg.MODELS_BY_KEY), fresh_answers,
        {k: set(v) for k,v in overlay.items()})
    result = {}
    for key in agg.MODELS_BY_KEY:
        old = prod.scores(prod.LEGACY / (key + "_initial") / "scores.jsonl", set(ids))
        new = prod.scores(prod.GRADES / PHASE_SRC / key / "scores.jsonl", set(ids))
        existing = old | new
        overlay_g = overlay.get(key, {})
        or_overlay_g = or_overlay.get(key, {})
        fresh_g = fresh.get(key, {})
        accepted = {}
        accepted_ids = set()
        for qid, g in existing.items():
            if qid in overlay_g or qid in or_overlay_g or qid in fresh_g:
                continue
            rec = index.get((key, qid))
            if qid in new:
                ok = prod.current_allowed(g, schemes[qid], PHASE_SRC, key, hashes, rec)
            else:
                ok = agg.legacy_allowed(g, rec, decisions, schemes[qid], previous.get(qid))
            if ok:
                accepted[qid] = g
                accepted_ids.add(qid)
        for qid, g in overlay_g.items():
            accepted[qid] = g
        for qid, g in or_overlay_g.items():
            accepted[qid] = g
        for qid, g in fresh_g.items():
            if qid in or_overlay_g:
                continue
            accepted[qid] = g
        result[key] = accepted
    return result, ids, schemes, hashes

def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    execute = not args.dry_run

    scored_grades, scored_ids, scored_schemes, scored_hashes = load_scored_valid_grades()

    # expanded context
    exp_ids, exp_schemes, exp_hashes = prod.dataset(PHASE_DST)
    exp_id_set = set(exp_ids)
    # expanded answer maps
    import run_production_evaluation as r
    exp_ans = {}
    for k, p in r.MODELS_V3:
        rows = [json.loads(l) for l in (ROOT / p).read_text(encoding="utf8").splitlines() if l.strip()]
        exp_ans[k] = {(x.get("question_id") or x.get("id")): x for x in rows}
    # deterministic expanded overlay (to dedup)
    det_overlay = {}
    det_root = prod.deterministic_overlay_root(PHASE_DST)
    if det_root.exists():
        det_manifest = json.loads((det_root / "manifest.json").read_text(encoding="utf8"))
        for model in det_manifest.get("counts", {}):
            path = det_root / PHASE_DST / model / "scores.jsonl"
            if path.exists():
                det_overlay[model] = {g["question_id"]: g for g in (json.loads(l) for l in path.read_text(encoding="utf8").splitlines() if l.strip())}

    recovered_total = 0
    by_model = {}
    all_recovered = []
    for key in agg.MODELS_BY_KEY:
        scored = scored_grades.get(key, {})
        det = det_overlay.get(key, {})
        det_ids = set(det)
        exp_answer_map = exp_ans.get(key, {})
        recovered = []
        for qid, g in scored.items():
            if qid not in exp_id_set:
                continue
            if qid in det_ids:
                continue  # already deterministic
            ea = exp_answer_map.get(qid)
            if not isinstance(ea, dict):
                continue
            # answer hash match
            scored_answer_sha = g.get("production", {}).get("answer_sha256")
            exp_answer_sha = prod.sha((ea.get("answer") or "").encode())
            if scored_answer_sha != exp_answer_sha:
                continue
            # rubric hash match
            exp_scheme = exp_schemes[qid]
            if prod.digest(exp_scheme) != g.get("production", {}).get("rubric_sha256"):
                continue
            # candidate model identity
            if g.get("evaluated_model_id") != ea.get("model_id"):
                continue
            # preserve original stamp; copy grade
            newg = json.loads(json.dumps(g))
            # keep original production stamp (phase=scored)
            recovered.append(newg)
        by_model[key] = len(recovered)
        recovered_total += len(recovered)
        all_recovered.extend((key, g) for g in recovered)

    print("Recovered by model:", by_model)
    print("Total recovered:", recovered_total)

    if execute:
        # write isolated overlay
        for key in agg.MODELS_BY_KEY:
            recovered_qs = [g for (m, g) in all_recovered if m == key]
            if not recovered_qs:
                continue
            target = ISOLATED / PHASE_DST / key / "scores.jsonl"
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                raise FileExistsError(f"Refusing to overwrite: {target}")
            with target.open("w", encoding="utf8", newline="\n") as fh:
                for g in recovered_qs:
                    fh.write(json.dumps(g, ensure_ascii=False) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
        manifest = {
            "release": prod.VERSION,
            "phase": PHASE_DST,
            "overlay": "cross_phase_recovery",
            "source_phase": PHASE_SRC,
            "judge_model": prod.JUDGE,
            "judge_provider": "nvidia",
            "total": recovered_total,
            "counts": by_model,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "network_calls": 0,
            "historical_files_changed": False,
        }
        (ISOLATED / "manifest.json").parent.mkdir(parents=True, exist_ok=True)
        tmp = (ISOLATED / "manifest.json").with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf8", newline="\n") as fh:
            json.dump(manifest, fh, indent=2, ensure_ascii=False, sort_keys=True)
            fh.write("\n"); fh.flush(); os.fsync(fh.fileno())
        os.replace(tmp, ISOLATED / "manifest.json")
        print("Written to", ISOLATED)

if __name__ == "__main__":
    raise SystemExit("Frozen v6 overlays are read-only. Run python -B ea465_replay.py")