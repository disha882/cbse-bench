import json, sys
sys.path.insert(0, ".")
import ea465_live as live
import ea465_vercel as gw
import production_v6 as prod

release = live.Release().routed("vercel", "boundless_reasoning_low_v1")
root = live.route_root(release, live.LIVE)
print("config", release.vercel_config)
print("route_root", root)
done = live.completed(release, "pilot", root)
print("completed", len(done))
forms = json.loads((root/"teacher_approved_v1.json").read_bytes())
print("forms keys", list(forms))

# original expected marks and awarded
for name in release.jobs["pilot"]:
    job = release.jobs["pilot"][name]
    row = done.get(name)
    awarded = row["grade"]["awarded_marks"] if row else None
    print(name, "orig_expected=", job["expected"], "vercel_awarded=", awarded, "max=", job.get("max_marks"))
print()
print("DISPUTED:", gw.DISPUTED)
for name in gw.DISPUTED:
    job = release.jobs["pilot"][name]
    row = done[name]
    print(name)
    print("  original expected:", job["expected"])
    print("  vercel awarded:  ", row["grade"]["awarded_marks"])
    print("  teacher approved:", forms[name]["approved_marks"])
    print("  control_sha match:", forms[name]["control_sha256"] == prod.digest(job))
    # max marks from scheme
    print("  scheme marks:", release.audit.schemes[job["question_id"]]["marks"])
    print("  per_step:", row["grade"].get("per_step_evaluation"))
