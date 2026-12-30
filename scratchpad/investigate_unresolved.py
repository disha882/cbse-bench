"""Read-only investigation of V3 unresolved failures. No checkpoint writes."""
import json, hashlib, os, sys
from pathlib import Path
from collections import Counter, defaultdict

ROOT = Path(".")
PIN = "92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22"
V3 = "boundless_reasoning_low_v3_spans_v1"
BASE = ROOT / "data/grades/ea465_v7_live" / PIN
V3BASE = BASE / "vercel" / V3
PROV_MAIN = V3BASE / "provisional" / "main"

sys.path.insert(0, str(ROOT))
import ea465_live as live
import ea465_vercel as gw
import production_v6 as prod

release = live.Release().routed("vercel", V3)
queue_main = set(release.jobs["main"])
ledger = gw.load_budget()

# terminal failures
term_v3 = gw.terminal_failed_names("provisional_main", ledger, V3)
term_main_phase = gw.terminal_failed_names("main", ledger, None)
term_main_set = ((term_main_phase | term_v3) & queue_main)

# V2 checkpoints across configs
vroot = BASE / "vercel"
def read_v2(split, qset):
    recs = {}
    if not vroot.is_dir():
        return recs
    for cfgdir in vroot.iterdir():
        if not cfgdir.is_dir():
            continue
        cdir = cfgdir / split / "completed"
        if not cdir.is_dir():
            continue
        for fp in cdir.glob("*.json"):
            name = fp.stem
            if name not in qset:
                continue
            if name in recs:
                continue
            try:
                recs[name] = json.loads(fp.read_bytes())
            except Exception:
                pass
    return recs

# V7 ledger
v7_main = {}
p = ROOT / "data/results/ea465_v7" / PIN / "main" / "ledger.jsonl"
if p.is_file():
    for line in p.read_text(encoding="utf-8").splitlines():
        line=line.strip()
        if not line: continue
        try:
            rec=json.loads(line)
            name=str(rec.get("model"))+"__"+str(rec.get("question_id"))
            v7_main[name]=rec
        except Exception:
            pass

main_v2 = read_v2("main", queue_main)

# classify V2 checkpoints (cbse_consolidated.classify_v2_checkpoints)
def classify(queue_set, v7_ledger, checkpoint_records):
    compatible=set(); hist_mr=set(); conflict=set(); ambiguous=set()
    for name, rec in (checkpoint_records or {}).items():
        if name not in queue_set: continue
        lr = (v7_ledger or {}).get(name)
        if not isinstance(lr, dict) or lr.get("status") != "pending_glm": continue
        lr_ans = lr.get("answer_sha256"); lr_rub = lr.get("rubric_sha256")
        if not lr_ans or not lr_rub:
            ambiguous.add(name); continue
        if not isinstance(rec, dict):
            conflict.add(name); continue
        grade = rec.get("grade") if isinstance(rec.get("grade"), dict) else {}
        prod = grade.get("production") if isinstance(grade.get("production"), dict) else {}
        ans_hash = prod.get("answer_sha256")
        rub_hash = prod.get("rubric_sha256") or prod.get("marking_sha256")
        if not ans_hash or not rub_hash:
            ambiguous.add(name); continue
        ans_ok = ans_hash == lr_ans
        rub_ok = rub_hash == lr_rub
        manual = (rec.get("status")=="manual_review" or grade.get("review_status")=="manual_review")
        valid = (rec.get("status")=="valid" and grade.get("review_status") in ("ok","valid"))
        if not (ans_ok and rub_ok):
            conflict.add(name)
        elif valid:
            compatible.add(name)
        elif manual:
            hist_mr.add(name)
        else:
            conflict.add(name)
    return compatible, hist_mr, conflict, ambiguous

main_compat, main_hist_mr, main_conflict, main_ambiguous = classify(queue_main, v7_main, main_v2)

# provisional checkpoints
prov_dir = PROV_MAIN / "completed"
prov_files = {f.stem: f for f in prov_dir.glob("*.json")} if prov_dir.is_dir() else {}
prov_set = set(prov_files)
prov_mr = set()
for name, f in prov_files.items():
    try:
        r=json.loads(f.read_bytes())
        st = r.get("status") if isinstance(r, dict) else None
        if isinstance(r, dict) and r.get("manual_review"):
            st="manual_review"
        if st=="manual_review":
            prov_mr.add(name)
    except Exception:
        pass

# covered names
def covered(compat, hist_mr, conflict, ambiguous, prov):
    return set(compat)|set(hist_mr)|set(conflict)|set(ambiguous)|set(prov)
main_covered = covered(main_compat, main_hist_mr, main_conflict, main_ambiguous, prov_set)

# failed_unresolved: terminal failures not covered
failed_unresolved = set()
for name in term_main_set:
    if name in main_covered:
        continue
    if name in prov_set:
        continue
    failed_unresolved.add(name)

print("term_main_set:", len(term_main_set))
print("main_covered:", len(main_covered))
print("failed_unresolved:", len(failed_unresolved))
print("prov_set:", len(prov_set), "prov_mr:", len(prov_mr))

# Save
out_dir = ROOT / "scratchpad" / "v3_unresolved_investigation"
out_dir.mkdir(parents=True, exist_ok=True)
(out_dir / "failed_unresolved_names.json").write_text(json.dumps(sorted(failed_unresolved), indent=2))
print("saved names to", out_dir / "failed_unresolved_names.json")

# Also save term_main_set and recovery stats
print("recovery_queue files:", len(list((PROV_MAIN/"recovery_queue").glob("*.json"))))
print("responses files:", len(list((PROV_MAIN/"responses").glob("*.json"))))
print("completed files:", len(list((PROV_MAIN/"completed").glob("*.json"))))
print("retired_inflight files:", len(list((PROV_MAIN/"retired_inflight").glob("*.json"))))
print("inflight files:", len(list((PROV_MAIN/"inflight").glob("*.json"))))
