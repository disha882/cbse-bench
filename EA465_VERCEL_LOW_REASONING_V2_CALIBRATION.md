# EA-465 Vercel low-reasoning v2 calibration plan

Configuration: boundless_reasoning_low_v2
Provider: Vercel AI Gateway -> Boundless
Model: zai/glm-5.3-flash
Reasoning effort: low
Max output tokens: 4096 (subject to safe per-case caps)
Temperature: 0
Judge prompt version: auto_marker_v7_figure_and_grouped_credit

The revised judge prompt adds two general rules:
1. Do not award figure, diagram, construction, or drawing marks merely because a candidate claims a correct figure was drawn.
2. Award each grouped marking-scheme component independently, including given statements, to-prove statements, figures, and constructions.

Existing boundless_reasoning_low_v1 pilot results remain intact and are not reused.

Steps:
1. Run diagnostic: `python -B ea465_vercel.py diagnostic --live --config boundless_reasoning_low_v2`
2. Run pilot: `python -B ea465_vercel.py pilot --live --config boundless_reasoning_low_v2`
3. Have an independent teacher complete `teacher_approved_v1.json` under the new route.
4. Run: `python -B ea465_vercel.py revalidate --config boundless_reasoning_low_v2`
5. If pilot passes, run main: `python -B ea465_vercel.py main --live --config boundless_reasoning_low_v2`
6. Run heldout only after main is complete.

Budget: cumulative Vercel lifetime cap remains $4.50; operational stop remains $4.25. Low reasoning effort is retained. No live calls were made by this implementation.
