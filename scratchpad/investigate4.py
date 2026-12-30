import json
from pathlib import Path
from collections import Counter
import cbse_consolidated as c
import ea465_live as live
import ea465_vercel as v

release = live.Release().routed("vercel", c.V3_CONFIG)
official = set(live.merged(release, "main", live.LIVE))
prov_dir = Path("data/grades/ea465_v7_live") / c.PIN / "vercel" / c.V3_CONFIG / "provisional" / "main" / "completed"
prov_files = {f.stem: f for f in prov_dir.glob("*.json")} if prov_dir.is_dir() else {}
prov = set(prov_files)
queue = set(release.jobs["main"])
print("prov files not in queue (foreign):", len(prov - queue))
print("sample foreign:", list(prov - queue)[:10])
print("queue pairs not accounted? base")
# jsonl duplicate pairs
import glob
pairs = []
for path in glob.glob("data/grades/**/*.jsonl", recursive=True):
    if "ea465_v7_live" in path: continue
    try:
        for line in open(path, encoding="utf-8"):
            line=line.strip()
            if not line: continue
            rec=json.loads(line)
            model=rec.get("evaluated_model_id") or (rec.get("production") or {}).get("model")
            qid=rec.get("question_id")
            if model and qid: pairs.append((model,qid))
    except Exception: pass
print("jsonl grade rows (model,qid):", len(pairs), "unique:", len(set(pairs)))
dup = [p for p,cnt in Counter(pairs).items() if cnt>1]
print("duplicate jsonl pairs:", len(dup), dup[:10])
# Vercel checkpoint stems duplicate across configs?
allcp = []
for d in Path("data/grades/ea465_v7_live").rglob("main/completed/*.json"):
    allcp.append(d.stem)
print("all main completed checkpoint files:", len(allcp), "unique:", len(set(allcp)))
dupcp = [p for p,cnt in Counter(allcp).items() if cnt>1]
print("duplicate checkpoint stems across configs:", len(dupcp), dupcp[:10])
