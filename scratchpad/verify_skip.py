import sys
sys.path.insert(0, '.')
import ea465_live as live
import ea465_vercel as gw

release = live.Release().routed("vercel", "boundless_reasoning_low_v3_spans_v1")
root = live.LIVE
# V3 own completed
v3_root = root / "vercel" / "boundless_reasoning_low_v3_spans_v1"
v3_done = live.completed(release, "main", v3_root)
print("V3 own completed (main):", len(v3_done))
# merged across all configs
merged_done = live.merged(release, "main", root)
print("merged completed (main):", len(merged_done))
# which pairs are in merged but not V3 own?
v3_keys = set(v3_done)
extra = set(merged_done) - v3_keys
print("extra from other configs/providers:", len(extra))
# breakdown by config dir
from pathlib import Path
for cfgdir in sorted((root/"vercel").iterdir()):
    if not cfgdir.is_dir() or not (cfgdir/"main"/"completed").exists():
        continue
    try:
        cfg = gw.resolve_config(cfgdir.name)
    except Exception:
        continue
    rr = release.routed("vercel", cfg)
    try:
        recs = live.completed(rr, "main", cfgdir)
    except Exception as e:
        print(cfgdir.name, "ERROR", e)
        continue
    in_pending = [k for k in recs if k in release.jobs["main"]]
    print(cfgdir.name, "completed=", len(recs), "pending_pairs=", len(in_pending))
# heldout
v3h = live.completed(release, "heldout", v3_root)
mergedh = live.merged(release, "heldout", root)
print("heldout V3 own:", len(v3h), "merged:", len(mergedh), "extra:", len(set(mergedh)-set(v3h)))
