import json, ea465_live as live
rel = live.Release().routed("vercel", "boundless_reasoning_low_v1")
names = list(rel.jobs["pilot"])
out = ["# EA-465 Vercel low-reasoning calibration plan", "", "Configuration: boundless_reasoning_low_v1", "Provider: Vercel AI Gateway -> Boundless", "Model: zai/glm-5.3-flash", "Reasoning effort: low", "Max output tokens: 4096 (subject to safe per-case caps)", "Temperature: 0", "", "Existing boundless_single_v1 pilot results remain intact and are not reused for this calibration.", "", "New calibration requests (21 total):", "1. diagnostic control under boundless_reasoning_low_v1", "2. 20 frozen pilot controls under boundless_reasoning_low_v1", "", "Pilot controls:"]
for n in names:
    out.append("- " + n)
out += ["", "Steps:", "1. Run diagnostic: python -B ea465_vercel.py diagnostic --live --config boundless_reasoning_low_v1", "2. Run pilot: python -B ea465_vercel.py pilot --live --config boundless_reasoning_low_v1", "3. Have an independent teacher complete teacher_approved_v1.json under the new route.", "4. Run: python -B ea465_vercel.py revalidate --config boundless_reasoning_low_v1", "5. If pilot passes, run main: python -B ea465_vercel.py main --live --config boundless_reasoning_low_v1", "", "Estimated cost: diagnostic + 20 pilot at ~0.00036 USD each = ~0.0076 USD; main 8560 at ~0.00036 USD = ~3.08 USD. Total ~3.09 USD, within the 4.25 USD stop."]
open("EA465_VERCEL_LOW_REASONING_CALIBRATION.md","w",encoding="utf-8").write("\n".join(out))
print("done")