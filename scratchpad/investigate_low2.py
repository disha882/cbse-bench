import json, sys
sys.path.insert(0, ".")
import ea465_live as live
import ea465_vercel as gw

release = live.Release().routed("vercel", "boundless_reasoning_low_v1")
root = live.route_root(release, live.LIVE)
done = live.completed(release, "pilot", root)
for name in ["2023-maths-s2-q38__both_wrong","2023-science-s2-q38__both_wrong"]:
    row = done[name]
    print(name)
    print(" status:", row["status"])
    print(" grade keys:", list(row["grade"].keys()))
    print(" awarded:", row["grade"].get("awarded_marks"))
    print(" alt_status:", row["grade"].get("alternative_status"))
    print(" per_step:", row["grade"].get("per_step_evaluation"))
    print(" matched:", live.matched(release.jobs["pilot"][name], row))
print()
try:
    report = gw.adjudicated_report(release, root, done)
    print("adjudicated_report:", report)
except Exception as e:
    print("ERROR:", type(e).__name__, e)
# apply teacher forms manually like adjudicated_report does
forms = json.loads((root/"teacher_approved_v1.json").read_bytes())
mismatches=[]
for name in release.jobs["pilot"]:
    job = gw.expected_pilot_job(release, forms, name) if name in forms else release.jobs["pilot"][name]
    ok = name in done and live.matched(job, done[name])
    if not ok:
        mismatches.append(name)
    print(name, "matched=", ok)
print("mismatches:", mismatches)
print("len done", len(done))
