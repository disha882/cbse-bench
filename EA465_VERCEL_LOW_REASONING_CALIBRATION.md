# EA-465 Vercel low-reasoning calibration plan

Configuration: boundless_reasoning_low_v1
Provider: Vercel AI Gateway -> Boundless
Model: zai/glm-5.3-flash
Reasoning effort: low
Max output tokens: 4096 (subject to safe per-case caps)
Temperature: 0

Existing boundless_single_v1 pilot results remain intact and are not reused for this calibration.

New calibration requests (21 total):
1. diagnostic control under boundless_reasoning_low_v1
2. 20 frozen pilot controls under boundless_reasoning_low_v1

Pilot controls:
- 2022-science-s1-q1__full_correct
- 2024-maths-s2-q35__full_correct
- 2024-maths-s2-q35__incorrect
- 2022-maths-s3-q12__full_correct
- 2023-maths-s1-q32__full_correct
- 2023-maths-s2-q38__full_correct
- 2024-science-s4-q27__full_correct
- 2024-science-s4-q27__incorrect
- 2023-science-s1-q36__full_correct
- 2022-science-s1-q1__incorrect
- 2023-science-s2-q38__full_correct
- 2022-sst-s1-q7__full_correct
- 2022-sst-s1-q7__incorrect
- 2023-sst-s2-q34__full_correct
- 2022-english-s4-q4__full_correct
- 2022-science-s1-q1__one_formula
- 2022-english-s4-q4__two_edits
- 2023-maths-s2-q38__branch_b
- 2023-maths-s2-q38__both_wrong
- 2023-science-s2-q38__both_wrong

Steps:
1. Run diagnostic: python -B ea465_vercel.py diagnostic --live --config boundless_reasoning_low_v1
2. Run pilot: python -B ea465_vercel.py pilot --live --config boundless_reasoning_low_v1
3. Have an independent teacher complete teacher_approved_v1.json under the new route.
4. Run: python -B ea465_vercel.py revalidate --config boundless_reasoning_low_v1
5. If pilot passes, run main: python -B ea465_vercel.py main --live --config boundless_reasoning_low_v1

Estimated cost: diagnostic + 20 pilot at ~0.00036 USD each = ~0.0076 USD; main 8560 at ~0.00036 USD = ~3.08 USD. Total ~3.09 USD, within the 4.25 USD stop.