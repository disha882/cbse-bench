import json
from pathlib import Path
from collections import Counter
PIN="92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22"
base=Path("data/results/ea465_v7")/PIN
ledger={}
for line in (base/"main"/"ledger.jsonl").read_text(encoding="utf-8").splitlines():
    if line.strip():
        r=json.loads(line); ledger[r["model"]+"__"+r["question_id"]]=r
vroot=Path("data/grades/ea465_v7_live")/PIN/"vercel"
reasons=Counter()
examples=[]
for cfgdir in vroot.iterdir():
    if not cfgdir.is_dir(): continue
    cdir=cfgdir/"main"/"completed"
    if not cdir.is_dir(): continue
    for fp in cdir.glob("*.json"):
        name=fp.stem
        lr=ledger.get(name)
        if not (isinstance(lr,dict) and lr.get("status")=="pending_glm"): continue
        rec=json.loads(fp.read_text(encoding="utf-8"))
        g=rec.get("grade",{}) if isinstance(rec,dict) else {}
        prod=g.get("production",{}) if isinstance(g,dict) else {}
        ans_ok=prod.get("answer_sha256")==lr.get("answer_sha256")
        rub_ok=prod.get("rubric_sha256")==lr.get("rubric_sha256") or prod.get("marking_sha256")==lr.get("rubric_sha256")
        status_ok=rec.get("status")=="valid"
        review_ok=g.get("review_status") in ("ok","valid")
        if not (ans_ok and rub_ok and status_ok and review_ok):
            r=[]
            if not ans_ok: r.append("answer")
            if not rub_ok: r.append("rubric")
            if not status_ok: r.append(f"status={rec.get('status')}")
            if not review_ok: r.append(f"review={g.get('review_status')}")
            reasons[",".join(r)]+=1
            if len(examples)<10: examples.append((name, r))
print("conflict reason counts:", reasons)
for e in examples: print(e)
