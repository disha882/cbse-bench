# EA-465 V3 source-span evidence transport

Configuration: `boundless_reasoning_low_v3_spans_v1`. Model and upstream remain
`zai/glm-5.3-flash` through Boundless on Vercel AI Gateway. The configuration
uses the existing `reasoning_effort=low` route, 4096 maximum output tokens,
the shared lifetime budget ledger, the $4.25 operational stop, and the $4.50
hard cap. It does not reuse V2 diagnostic or pilot checkpoints.

`ea465_source_spans.py` partitions the immutable answer into nonempty spans of
at most 400 original characters. IDs are unique within a case; each has exact
source offsets. The prompt retains the full official scheme and scoring policy
and asks the judge for an evidence ID. Before V7 scoring, the evaluator resolves
that ID to the exact answer slice. The normal grouped-credit parser, rubric
checks, OR-attempt checks, marks, candidate hash, and review rules then run.
Unknown IDs, direct quotations in place of IDs, heading-only evidence, and
evidence from the wrong explicitly labeled OR branch are rejected. Semantic
relevance still requires independent control calibration and human review;
an ID alone cannot prove that a substantive answer span supports a rubric item.

V3 raw responses are stored in its own response/checkpoint directories. Replay
resolves IDs again and checks the grade digest. Grade provenance includes the
V3 prompt version, configuration hash, source-span version, and hash of the
original judge JSON. V2 grades stay under their V2 configuration and remain
eligible in the merged main leaderboard only after their own pilot validation.
The V3 runner deduplicates against all validated provider checkpoints; V2
terminal failures stay ungraded and may enter the V3 queue. The shared Vercel
budget still accounts for every provider configuration and uncertain charge.

The existing `awarded` and `awarded_marks` output fields encode overlapping
credit information. Their contradictions are a separate reliability issue.
V3 deliberately keeps both fields and the strict consistency checks. Removing
one would require a separately versioned schema, scoring replay, and pilot.

Offline preparation completed: 20 frozen controls and verified carryover of
the two existing teacher approvals (control hashes unchanged). V3 has zero
pilot completions; its production gate remains closed. The four uniquely
formatted V2 evidence failures were recovered with exact source offsets and
new provenance; original raw outputs and costs remain.

Offline regression: `python -B -m pytest -q test_ea465_source_spans.py
test_ea465_vercel_parser.py test_ea465_live.py test_ea465_replay.py`
(72 passed). The broader run had 153 passes and 7 failures: four V2 runner
tests assume the current `sustained_evidence` breaker is clear, and three
historical `auto_marker` tests are unrelated to V3. No threshold or expected
mark was changed.

Production readiness caveat: an offline V3 preparation sweep found 772
pending MiniMax cases whose pinned generation `run_manifest.json` hash no
longer matches, plus one oversized prompt. These must remain blocked until
the manifest provenance is reconciled without rewriting historical answers.

## Commands (PowerShell; live commands require separate execution approval)

```powershell
$env:AI_GATEWAY_API_KEY = Read-Host 'Vercel AI Gateway key' -MaskInput
python -B ea465_vercel.py diagnostic --live --config boundless_reasoning_low_v3_spans_v1
python -B ea465_vercel.py pilot --live --config boundless_reasoning_low_v3_spans_v1
python -B ea465_vercel.py revalidate --config boundless_reasoning_low_v3_spans_v1
python -B ea465_vercel.py progress
```

The diagnostic is one request. The pilot is independently resumable and
requests only missing V3 controls. Do not start V3 main or 2026 held-out work
until the 20-case gate and the candidate manifest integrity issue are resolved.
