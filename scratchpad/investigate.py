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
prov_mr = set()
prov_status = {}
for name, f in prov_files.items():
    r = json.loads(f.read_text(encoding='utf-8'))
    st = r.get("status")
    if r.get("manual_review"): st = "manual_review"
    prov_status[name] = st
    if st == "manual_review": prov_mr.add(name)
ledger = v.load_budget()
term = set(v.terminal_failed_names("provisional_main", ledger, c.V3_CONFIG))

print("official count", len(official))
print("prov count", len(prov))
print("failed count", len(term))
print("overlap official&prov", len(official & prov))
print("overlap official&failed", len(official & term))
print("overlap prov&failed", len(prov & term))
print("prov mr count", len(prov_mr))
print("prov mr subset of prov?", prov_mr <= prov)

# duplicate filenames? glob unique by stem
print("duplicate prov stems?", len(prov_files) != len(list(prov_dir.glob("*.json"))))

# all models
models = sorted({n.split("__",1)[0] for n in release.jobs["main"]})
print("\nPER MODEL")
for m in models:
    qids = [n for n in release.jobs["main"] if n.startswith(m+"__")]
    off = [n for n in qids if n in official]
    pr = [n for n in qids if n in prov]
    mr = [n for n in qids if n in prov_mr]
    fa = [n for n in qids if n in term]
    op = [n for n in qids if n in official and n in prov]
    of_ = [n for n in qids if n in official and n in term]
    pf = [n for n in qids if n in prov and n in term]
    print(f"{m}: queue={len(qids)} official={len(off)} prov={len(pr)} mr={len(mr)} failed={len(fa)} overlap_off_prov={len(op)} off_failed={len(of_)} prov_failed={len(pf)}")

print("\nOVERLAP IDS gemini:")
m="gemini-3.5-flash-lite"
qids=[n for n in release.jobs["main"] if n.startswith(m+"__")]
op=[n for n in qids if n in official and n in prov]
of_=[n for n in qids if n in official and n in term]
print("official&prov:", op)
print("official&failed:", of_)
for n in op:
    print("  prov status", n, prov_status.get(n))
# show ledger entries for official&failed
for n in of_:
    t = f"{c.PIN}/{c.V3_CONFIG}/provisional_main/{n}"  # approximate? actual prefix may differ
    # find ticket
    for ticket,row in ledger.items():
        if ticket.endswith("/"+n) and row.get("phase")=="provisional_main":
            print("  failed ticket", ticket, row.get("state"), row.get("reason"))
