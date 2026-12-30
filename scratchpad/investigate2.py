import json
from pathlib import Path
from collections import Counter, defaultdict
import cbse_consolidated as c
import ea465_live as live
import ea465_vercel as v

release = live.Release().routed("vercel", c.V3_CONFIG)
# merged official main: inspect types/sources by checking filenames? merged returns dict name->record.
official = live.merged(release, "main", live.LIVE)
print("official main count", len(official))
# group official by provider? record has no provider maybe; check keys
sample = next(iter(official.items()))
print("sample official key", sample[0])
print("sample record keys", list(sample[1].keys()))
# Check if record has config/path? 
print("sample record", {k: (v if not isinstance(v, (dict,list)) else type(v).__name__) for k,v in sample[1].items()})

# heldout merged
heldout = live.merged(release, "heldout", live.LIVE)
print("official heldout count", len(heldout))

# ledger phases
ledger = v.load_budget()
phases = Counter(e.get("phase") for e in ledger.values())
print("ledger phases", phases)
states = Counter(e.get("state") for e in ledger.values())
print("ledger states", states)
# provisional ledger entries count
prefix = f"{live.PIN}/{c.V3_CONFIG}/provisional_main/"
prov_entries = {t: e for t,e in ledger.items() if t.startswith(prefix)}
print("prov ledger entries", len(prov_entries))
print("prov ledger states", Counter(e.get("state") for e in prov_entries.values()))
# official main ledger entries for V3 config?
prefix2 = f"{live.PIN}/{c.V3_CONFIG}/main/"
main_entries = {t: e for t,e in ledger.items() if t.startswith(prefix2)}
print("v3 official ledger entries", len(main_entries))
print("v3 main states", Counter(e.get("state") for e in main_entries.values()))

# recovery_queue.json
rq = json.loads(Path("data/consolidated/recovery_queue.json").read_text(encoding="utf-8"))
print("recovery_queue count", rq.get("count"))
# sources
src = Counter(i.get("source") for i in rq.get("items", []))
print("recovery sources", src)

# heldout provisional? 
prov_held_dir = Path("data/grades/ea465_v7_live")/c.PIN/"vercel"/c.V3_CONFIG/"provisional"/"heldout"/"completed"
print("prov heldout dir exists?", prov_held_dir.is_dir(), "count", len(list(prov_held_dir.glob("*.json"))) if prov_held_dir.is_dir() else 0)
