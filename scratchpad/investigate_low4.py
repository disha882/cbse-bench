import json, sys
sys.path.insert(0, ".")
import ea465_live as live

release = live.Release().routed("vercel", "boundless_reasoning_low_v1")
root = live.route_root(release, live.LIVE)
done = live.completed(release, "pilot", root)
row = done["2022-maths-s3-q12__full_correct"]
print("production type:", type(row["grade"]["production"]))
print("production:", row["grade"]["production"])
print("cfg keys in grade?", [k for k in row["grade"] if "config" in k.lower() or "version" in k.lower()])
import production_v6 as prod
print("provenance function:", prod.provenance.__doc__)
