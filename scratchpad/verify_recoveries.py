import json, os, sys
from pathlib import Path

ROOT = Path(".")
PIN = "92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22"
V3_CONFIG = "boundless_reasoning_low_v3_spans_v1"
V3_BASE = ROOT / "data" / "grades" / "ea465_v7_live" / PIN / "vercel" / V3_CONFIG

sys.path.insert(0, str(ROOT))
import cbse_consolidated as c
import or_rule_recovery as orr
import auto_marker as marker

# Load schemes
schemes = {}
sp = ROOT / "data" / "benchmark" / "v7_full2000" / "marking_schemes.jsonl"
for line in sp.read_text(encoding="utf-8").splitlines():
    line=line.strip()
    if not line: continue
    try:
        s=json.loads(line)
    except Exception:
        continue
    if s.get("id"):
        schemes[s["id"]]=s

# Load V7 ledgers
v7 = {}
for split in ("main","heldout"):
    p = ROOT / "data" / "results" / "ea465_v7" / PIN / split / "ledger.jsonl"
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            line=line.strip()
            if not line: continue
            try:
                rec=json.loads(line)
            except Exception:
                continue
            v7[str(rec.get("model"))+"__"+str(rec.get("question_id"))]=rec

# Original offline recovery
orig = json.loads((ROOT/"data/consolidated/verified_phase2/manual_review_offline_recovery.json").read_text(encoding="utf-8"))
orig_recovered = [r for r in orig["records"] if r.get("validation_outcome")=="valid_or_recovery"]
print("original recovered to verify:", len(orig_recovered))

def load_v3(name):
    fp = V3_BASE / "provisional" / "main" / "completed" / (name+".json")
    if not fp.is_file():
        return None
    try:
        return json.loads(fp.read_text(encoding="utf-8"))
    except Exception:
        return None

verified_pass = []
verified_fail = []

for r in orig_recovered:
    pair = r["pair_name"]
    qid = r["question_id"]
    model = r["model"]
    checks = {}
    # 1 checkpoint exists
    ckpt = load_v3(pair)
    checks["checkpoint_loadable"] = ckpt is not None
    # 2 scheme exists
    scheme = schemes.get(qid)
    checks["scheme_present"] = scheme is not None
    # 3 grade + raw
    grade = ckpt.get("grade") if isinstance(ckpt, dict) and isinstance(ckpt.get("grade"), dict) else None
    raw = grade.get("raw_judge_response") if isinstance(grade, dict) else None
    checks["grade_present"] = grade is not None
    checks["raw_judge_response_present"] = raw is not None
    # 4 verified rule
    rule = orr.verified_rule_for(qid) if orr is not None else None
    checks["verified_rule_present"] = rule is not None
    # 5 replay reproduces proposed grade
    replay_ok = False
    replayed_grade = None
    replay_error = None
    if scheme is not None and grade is not None and raw is not None and rule is not None:
        try:
            new_grade = orr.replay_or_grade(grade, scheme, None, rule)
            if new_grade is not None:
                replayed_grade = new_grade.get("awarded_marks")
                # compare with proposed
                prop = r.get("proposed_grade")
                if replayed_grade is not None and prop is not None:
                    if abs(float(replayed_grade) - float(prop)) < 1e-9:
                        replay_ok = True
                elif replayed_grade is not None and prop is None:
                    replay_ok = True
        except Exception as e:
            replay_error = str(e)[:200]
    checks["replay_reproduces_proposed"] = replay_ok
    # 6 answer hash consistency with V7 ledger
    v7rec = v7.get(pair)
    answer_hash_ok = None
    if isinstance(v7rec, dict) and isinstance(grade, dict):
        prod = grade.get("production") if isinstance(grade.get("production"), dict) else {}
        lr_ans = v7rec.get("answer_sha256")
        g_ans = prod.get("answer_sha256")
        if lr_ans and g_ans:
            answer_hash_ok = (lr_ans == g_ans)
    checks["answer_hash_matches_v7"] = answer_hash_ok
    # 7 v7 status pending_glm (not already valid)
    v7_status = v7rec.get("status") if isinstance(v7rec, dict) else None
    checks["v7_status_pending_glm"] = (v7_status == "pending_glm")
    # 8 no 2026
    checks["non_2026"] = ("2026" not in str(qid))

    all_pass = all(v is True for v in checks.values() if v is not None) and checks["checkpoint_loadable"] and checks["scheme_present"] and checks["grade_present"] and checks["raw_judge_response_present"] and checks["verified_rule_present"] and checks["replay_reproduces_proposed"]
    # answer_hash_matches_v7 and v7_status may be None/False; treat None as not fail? require True if not None
    if checks["answer_hash_matches_v7"] is not None and checks["answer_hash_matches_v7"] is False:
        all_pass = False
    if checks["v7_status_pending_glm"] is False:
        all_pass = False

    record = {
        "pair_name": pair,
        "model": model,
        "question_id": qid,
        "split": r.get("split"),
        "subject": r.get("subject"),
        "stage": r.get("stage"),
        "original_review_reason": r.get("original_review_reason"),
        "proposed_grade": r.get("proposed_grade"),
        "replayed_grade": replayed_grade,
        "verified_rule_id": (rule.get("rule_id") if isinstance(rule, dict) else None),
        "source_pdf": (rule.get("source_pdf") if isinstance(rule, dict) else None),
        "page": (rule.get("page") if isinstance(rule, dict) else None),
        "exact_source_evidence": r.get("exact_source_evidence"),
        "checks": checks,
        "all_checks_passed": all_pass,
        "replay_error": replay_error,
        "v7_status": v7_status,
    }
    if all_pass:
        verified_pass.append(record)
    else:
        verified_fail.append(record)

out_dir = ROOT / "data" / "consolidated" / "verified_phase2"
# Write versioned list of passing recoveries
pass_doc = {
    "version": "manual_review_recoveries_verified_v1",
    "generated": __import__("datetime").datetime.now().isoformat(),
    "source": "manual_review_offline_recovery.json (original 109 valid_or_recovery)",
    "verification": "re-validated against V3 checkpoint, marking scheme, raw judge response, verified OR rule, replay_or_grade, V7 ledger answer hash",
    "total_verified": len(orig_recovered),
    "passed": len(verified_pass),
    "failed": len(verified_fail),
    "records": verified_pass,
}
out_path = out_dir / "manual_review_recoveries_verified_v1.json"
out_path.write_text(json.dumps(pass_doc, indent=2, ensure_ascii=False), encoding="utf-8")

# Also write a failures report
fail_doc = {
    "version": "manual_review_recoveries_verified_failures_v1",
    "generated": pass_doc["generated"],
    "count": len(verified_fail),
    "records": verified_fail,
}
(out_dir / "manual_review_recoveries_verified_failures_v1.json").write_text(json.dumps(fail_doc, indent=2, ensure_ascii=False), encoding="utf-8")

print(json.dumps({"total_verified": len(orig_recovered), "passed": len(verified_pass), "failed": len(verified_fail)}, indent=2))
if verified_fail:
    print("FAILED pairs:")
    for f in verified_fail:
        print(" ", f["pair_name"], f["checks"])
