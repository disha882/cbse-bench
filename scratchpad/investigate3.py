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
prov_status = {}
for name, f in prov_files.items():
    r = json.loads(f.read_text(encoding="utf-8"))
    st = r.get("status")
    if r.get("manual_review"): st = "manual_review"
    prov_status[name] = st
prov = set(prov_files)
prov_mr = {n for n,s in prov_status.items() if s=="manual_review"}
ledger = v.load_budget()
term = set(v.terminal_failed_names("provisional_main", ledger, c.V3_CONFIG))

models = sorted({n.split("__",1)[0] for n in release.jobs["main"]})
print(f"{'model':22} {'queue':>6} {'validated':>9} {'prov_total':>10} {'prov_valid':>10} {'mr':>5} {'failed':>6} {'unresolved_failed':>17} {'hist_failed':>11} {'remaining':>9}")
for m in models:
    qids = [n for n in release.jobs["main"] if n.startswith(m+"__")]
    validated = [n for n in qids if n in official]
    # provisional excluding validated
    prov_names = [n for n in qids if n in prov and n not in official]
    prov_mr_names = [n for n in prov_names if n in prov_mr]
    prov_valid_names = [n for n in prov_names if n not in prov_mr]
    # failed unresolved: terminal failures not validated/provisional
    failed_unres = [n for n in qids if n in term and n not in official and n not in prov]
    hist_failed = [n for n in qids if n in term and (n in official or n in prov)]
    remaining = len(qids) - len(validated) - len(prov_names) - len(failed_unres)
    print(f"{m:22} {len(qids):6} {len(validated):9} {len(prov_names):10} {len(prov_valid_names):10} {len(prov_mr_names):5} {len(failed_unres)+len(hist_failed):6} {len(failed_unres):17} {len(hist_failed):11} {remaining:9}")

# totals
print("\nTotals:")
allq = [n for n in release.jobs["main"]]
v_all = [n for n in allq if n in official]
p_all = [n for n in allq if n in prov and n not in official]
f_unres = [n for n in allq if n in term and n not in official and n not in prov]
f_hist = [n for n in allq if n in term and (n in official or n in prov)]
rem = len(allq) - len(v_all) - len(p_all) - len(f_unres)
print("queue", len(allq), "validated", len(v_all), "provisional", len(p_all), "failed_unresolved", len(f_unres), "historical_failed", len(f_hist), "remaining", rem)

# heldout
heldout_names = list(release.jobs["heldout"])
print("\nHeldout queue", len(heldout_names))
# any official heldout?
heldout_official = set(live.merged(release, "heldout", live.LIVE))
print("heldout official completed", len(heldout_official))
# failed heldout?
heldout_failed = [t for t in ledger if t.split('/')[2]=='heldout'] if False else None
heldout_ledger = {t:e for t,e in ledger.items() if '/heldout/' in t}
print("heldout ledger entries", len(heldout_ledger), Counter(e.get('state') for e in heldout_ledger.values()))
