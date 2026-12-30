import json, sys
sys.path.insert(0, ".")
import ea465_live as live
import ea465_vercel as gw

release = live.Release().routed("vercel", "boundless_reasoning_low_v1")
root = live.route_root(release, live.LIVE)
print("root", root)
done = live.completed(release, "pilot", root)
print("completed", len(done))
# inspect one checkpoint binding
name = "2022-maths-s3-q12__full_correct"
row = done[name]
print("binding:", json.dumps(row["binding"], indent=2))
# ledger
ledger = gw.load_budget()
for k,v in ledger.items():
    if "boundless_reasoning_low_v1" in k and "pilot" in k:
        print("LEDGER", k, v.get("state"), v.get("amount"), v.get("config"))
# check config in grade production maybe
print("grade production config_version:", row["grade"].get("production",{}).get("config_version"))
print("grade returned_model_id:", row["grade"].get("returned_model_id"))
print("grade judge_provider:", row["grade"].get("judge_provider"))
# verify adjudicated_report
forms = json.loads((root/"teacher_approved_v1.json").read_bytes())
print("forms set ok:", set(forms)==set(gw.DISPUTED))
report = gw.adjudicated_report(release, root, done)
print("report:", report)
# check no inflight
print("inflight claims:", gw.inflight_claims("pilot", root=root))
