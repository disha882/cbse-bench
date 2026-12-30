# CBSE-Bench EA-465 read-only audit handoff

Snapshot: 2026-12-23, 10:23–10:31 IST. Repository files were read only. No API calls, credentials, Git commands, deletions, source edits, or writes to evaluation artifacts were made. The Vercel V3 provisional tree was active and changed during the audit; its counts below are timestamped observations, not frozen totals.

## Executive status

The frozen V7 dataset is structurally sound: 2,000 unique questions, 1,670 pre-2026 and 330 held-out 2026. The authoritative candidate manifest has 20,000 unique model-question bindings and 19,709 usable selected answers. It records 223 missing and 68 unusable selections (291 total). Main and held-out identities are separate.

The V7 ledger currently contains 16,700 main and 3,300 held-out pairs:

| split | valid | manual review | pending GLM | missing candidate |
|---|---:|---:|---:|---:|
| main | 6,278 | 1,578 | 8,562 | 282 |
| held-out | 763 | 137 | 2,391 | 9 |

The main `glm_queue.jsonl` has 8,560 dispatchable rows plus two deferred rows. The held-out queue has 2,391 rows. Thus “8,560 main queue” is correct for dispatchable cases; 8,562 is the ledger pending total including the two deferred cases.

V3 was changing during inspection. The latest read showed 1,687 provisional main checkpoints (1,094 valid, 593 manual review); an earlier read showed 1,657. The 20-case V3 pilot showed 14 valid and 6 manual review. These values must be recomputed after the worker stops.

## Dataset and generation audit

Evidence: `data/benchmark/v7_full2000/{benchmark.jsonl,manifest.json,counts.json}` and `data/benchmark/v7_heldout2026/{benchmark.jsonl,manifest.json,counts.json}`. Both benchmark files have unique IDs and matching marking-scheme IDs. The full counts file reports 1,670 older and 330 newest questions; subject totals are English 184, Maths 603, Science 607, SST 606. The manifest notes marking-scheme corrections did not change membership or answer hashes.

`data/results/ea465_v7/candidates-36aeeada7b891b948ed91d0b68b8ec042a87a16d019e572a5ea1afc766aaad47.jsonl` has 20,000 rows, 20,000 unique model-question pairs, 16,700 main and 3,300 held-out. Resolutions are canonical 18,559, recovery 1,125, missing 223, unusable 68, canonical-wins-conflict 17, diagnostic 8. Usable selected rows are 19,709; unique `(model, question, answer_hash)` triples are also 19,709. Answer hashes are reused across different pairs (208 reused hashes; maximum reuse 78), so deduplication must include model and question.

| model | main usable / 1,670 | held-out usable / 330 |
|---|---:|---:|
| gemini-3.5-flash-lite | 1,646 | 330 |
| gemma-4-26b | 1,624 | 327 |
| glm-4.7-flash | 1,663 | 330 |
| gpt-oss-120b | 1,667 | 330 |
| gpt-oss-20b | 1,665 | 329 |
| llama-4-scout | 1,670 | 330 |
| meta-muse-ember | 1,670 | 330 |
| minimax-m3.1-flash | 1,480 | 328 |
| mistral-small-3.1 | 1,668 | 328 |
| nemotron-lightning | 1,665 | 329 |

The selected manifest pins source path, run digest, row digest, answer hash, provider, model identity and configuration. The MiniMax overlay is versioned and should remain the only accepted explanation for its permitted run-manifest drift. Old `data/runs/**/full2000` trees include backups, older benchmark paths, failed and truncated rows; they are not automatically authoritative V7 answers.

## Exact V7 evaluation coverage by model

Counts below are from the immutable V7 ledger at `data/results/ea465_v7/<V7 pin>/{main,heldout}/ledger.jsonl`.

| model | main valid/manual/pending/missing | held-out valid/manual/pending/missing |
|---|---|---|
| gemini-3.5-flash-lite | 670 / 120 / 856 / 24 | 73 / 17 / 240 / 0 |
| gemma-4-26b | 643 / 122 / 859 / 46 | 85 / 5 / 237 / 3 |
| glm-4.7-flash | 687 / 105 / 871 / 7 | 74 / 16 / 240 / 0 |
| gpt-oss-120b | 697 / 94 / 876 / 3 | 79 / 11 / 240 / 0 |
| gpt-oss-20b | 627 / 163 / 875 / 5 | 67 / 23 / 239 / 1 |
| llama-4-scout | 450 / 335 / 885 / 0 | 73 / 17 / 240 / 0 |
| meta-muse-ember | 768 / 115 / 787 / 0 | 89 / 1 / 240 / 0 |
| minimax-m3.1-flash | 619 / 89 / 772 / 190 | 74 / 16 / 238 / 2 |
| mistral-small-3.1 | 609 / 174 / 885 / 2 | 60 / 30 / 238 / 2 |
| nemotron-lightning | 508 / 261 / 896 / 5 | 89 / 1 / 239 / 1 |

## Historical grade audit

There are 74 historical `scores.jsonl` files containing 11,470 rows, 9,305 distinct `(evaluated_model_id, question_id)` keys, and 1,762 repeated pair keys (up to eight copies). Historical scoring methods are deterministic 8,356, AI judge 2,950, OR recovery 50, and none/other 114. Many older records do not carry candidate or rubric hashes at the top level. They cannot be counted as V7-valid without replay against the pinned candidate manifest, rubric, judge configuration and scoring engine.

`cbse_consolidated.py:21-111` scans these records; `:89-101` deduplicates on `(model, question_id, answer_hash, rubric_hash)`. Missing hashes become `None`, so unrelated records collapse. `:163-182` adds official, provisional, manual and failed counts instead of assigning a disjoint status. `remaining=-11` for Gemini is caused by this overlap: the observed official set had 167 names, provisional Gemini had 671, and eight names occurred in both. The additive formula counts those eight twice.

Required aggregation fix after V3 stops: require candidate and rubric hashes for authoritative rows; retain hashless rows as audit-only; deduplicate by `(model, question, answer hash, rubric hash, judge config hash)`; assign every pair exactly one status using precedence `approved V7 > teacher-approved > replay-valid V3 > exact-provenance historical > manual > terminal failure > missing > pending`; assert a complete, non-overlapping 20,000-pair partition and non-negative remaining values. Conflicts must be reported, not resolved by first filesystem order.

## Failure, recovery and teacher decisions

The budget ledger `data/ea465_vercel_lifetime_budget.json` has 2,039 entries: 1,933 settled, 104 billed_failed, one uncertain terminal, and one reserved. Approximate settled/billed cost is `$0.429797619`; reserved/uncertain is `$0.002668890`. The uncertain V2 case is `gemini-3.5-flash-lite__2022-sst-s3-q6`; the current V3 reservation is `glm-4.7-flash__2023-maths-s6-q33`. Unknown billing must remain fail-closed.

Billed-failure reasons are led by missing attempt evidence (24), unmatched evidence (22), contradictory award metadata (21), cross-branch/irrelevant source-span evidence (13), and incomplete/invalid/schema failures. Markdown or Unicode quotation differences are recoverable only when the saved response and immutable source span prove the same exact substring. Paraphrases, omissions, fabricated evidence, missing attempt evidence and cross-branch evidence are not recoverable offline. Incomplete JSON or `finish_reason=length` is never a valid blank answer.

`teacher_approved_v1.json` in the V3 directory approves two figure controls: `2022-maths-s3-q12__full_correct` at 3 marks and `2023-maths-s1-q32__full_correct` at 4 marks, explicitly deducting one mark for the missing figure/construction. Remaining manual controls require real teacher decisions. Preserve the original labels, raw responses and approval hashes.

## V3 transport and gate

`ea465_vercel.py:16-17` retains the `$4.50` hard cap and `$4.25` operational stop; reservation checks are at `:234-236`. `ea465_vercel_concurrent.py:45-100` requires an account-scoped verified rate-limit policy, atomic reservations, duplicate checks and crash recovery. No verified account entitlement file was found, so live concurrency must remain fail-closed until one is supplied. The existing mocked concurrent tests cover success/failure, resume deduplication, orphan reservations, 429 cooldown and saved-response recovery.

The V3 pilot gate is not proven open by current files: six pilot controls remain manual review. Provisional checkpoints must be replay-validated against candidate, rubric and configuration hashes before any promotion. Do not merge V3 with V2/V5/V6 records by question ID alone.

## Dashboard and leaderboard

`ea465_dashboard.py:46-221` is the current V7-oriented dashboard and separates main/held-out, pending, manual and missing counts. It should be checked against the immutable ledger; `:129` manually decrements pending counts. `dashboard.py:24-32` and `cbse_bench_site.py:126-150` still reference older `v2`, `v3_full2000`, `benchmark/heldout` and `v3_heldout2026` locations, so they may show obsolete coverage. The final dashboard must read the pinned V7 artifacts directly, display denominators and provider provenance, and suppress overall rankings when coverage is incomparable.

## Tests

The two known frozen extractor failures are reproducible without API calls:

```powershell
python -B -m pytest -q test_auto_marker.py::HistoricalGlmPilotTests::test_maths_s2_q1_now_scores_one test_auto_marker.py::HistoricalGlmPilotTests::test_science_s2_q1_now_scores_one
```

Both expect one mark while frozen `auto_marker.py` returns zero. The versioned `ea465_objective_v2.py` passes its adversarial tests and is explicitly comparison-only; it must not overwrite frozen grades without a separate approval overlay.

Safe post-stop commands:

```powershell
python -B -m pytest -q test_ea465_objective_v2.py test_ea465_recovered_queue.py test_ea465_vercel_concurrent.py test_ea465_generation_resume.py
python -B -m pytest --collect-only -q
python -B ea465_objective_v2.py
python -B cbse_consolidated.py aggregate
python -B cbse_consolidated.py progress
```

Do not use `--live` commands or run tests that write active V3 directories while evaluation runs. Run the broad suite in an isolated copy after the worker exits; keep the two frozen extractor failures visible.

## Freebuff execution plan

## Findings register

| severity | finding and exact location | recommended fix / dependency | acceptance and test | safe while V3 runs |
|---|---|---|---|---|
| **P0** | `cbse_consolidated.py:89-101,163-182`: hashless dedup and additive status arithmetic cause Gemini `remaining=-11`. | Replace with hash-required, disjoint set partition after the active worker stops. | 20,000 pairs partition once; no negative remaining; run `cbse_consolidated.py aggregate` and `progress` in an isolated copy. | **No**; read-only report preparation only. |
| **P0** | `data/ea465_vercel_lifetime_budget.json`: one reserved and one uncertain claim remain. | Reconcile from receipt, saved response and billing evidence; fail closed on unknown billing. | Zero unresolved claims or an explicit documented hold; no new request is issued during reconciliation. | **No**; do not touch the active ledger. |
| **P0** | V3 has six manual pilot controls and a moving provisional tree. | Obtain teacher decisions and replay every checkpoint against exact V7 identity/config hashes. | Pilot gate passes only with approved controls and zero unverified promotion. | **No**. |
| **P1** | `cbse_consolidated.py:21-111`: 11,470 historical rows contain 1,762 repeated pair keys and many missing hashes. | Build an audit-only conflict table and promote only exact-provenance rows. | Every promoted row has candidate/rubric/judge hashes; conflicts remain visible. | **Yes**, in a separate report or isolated copy. |
| **P1** | `dashboard.py:24-32`, `cbse_bench_site.py:126-150`: obsolete benchmark paths can display non-V7 coverage. | Point the publication dashboard at pinned V7 artifacts and strict replay output. | Dashboard totals equal ledger totals and held-out never enters main ranking. | **No** source edit while active evaluation runs. |
| **P1** | `ea465_vercel_concurrent.py:45-100`: live concurrency requires a verified account policy not present in the tree. | Obtain provider entitlement evidence; do not invent RPM/concurrency. | Mock tests pass and live configuration fails closed without the policy. | **Yes** as documentation/test work only. |
| **P1** | Billed failures are dominated by evidence and contradictory award fields. | Keep raw responses ungraded; recover only exact immutable source-span matches. | Recovery replay accepts no paraphrase, cross-branch evidence, missing attempt evidence or partial-field contradiction. | **Yes** as an offline report; no retries. |
| **P2** | `auto_marker.py` historical tests fail for two MCQs; `ea465_objective_v2.py` is comparison-only. | Review the versioned extractor proposal independently; do not alter frozen extractor. | New adversarial tests pass; any promotion has a new overlay and approval. | **Yes** in an isolated test run. |
| **P2** | Many redundant backups, pilots and provider roots coexist under `data/runs` and `data/grades`. | Inventory and document; do not delete until final reproducibility bundle is frozen. | Every retained root is classified canonical, recovery, pilot, backup or mock. | **Yes**, read-only inventory only. |

### Phase A — while V3 runs

1. Do not touch V3 output, ledger, claims or source code.
2. Record timestamped progress only; keep held-out separate.
3. Classify new raw failures without retrying or promoting grades.
4. Verify new checkpoints for config, candidate, rubric, provider and replay identity.

### Phase B — after V3 stops

1. Reconcile both pending claims from receipts, responses and billing evidence.
2. Freeze a V3 end snapshot and replay all checkpoints.
3. Replace consolidated status arithmetic with a disjoint hash-based partition.
4. Produce conflicts for the 1,762 repeated historical pair keys and hashless rows.
5. Reconcile the isolated 16-answer recovered queue: one deterministic and 15 GLM-pending.
6. Review the 44 objective-v2 proposed deterministic changes without automatic promotion.
7. Recompute main/held-out coverage and denominators.

### Phase C — teacher approval and publication

1. Obtain teacher decisions for all remaining manual and figure-dependent controls.
2. Require exact control, candidate, rubric, judge-config and evidence hashes in approvals.
3. Publish only common-subset provisional rankings until coverage is comparable; publish final rankings only after the V7 gate passes.
4. Report valid, pending, manual, missing, failed and deferred counts separately with generation coverage and provider provenance.
5. Publish manifests, queue hashes, replay report, approvals, conflicts and exclusions for reproducibility.

## Stop condition and uncertainty

The frozen manifest and ledger counts above are reproducible. V3 provisional counts are not frozen: the directory changed from 1,657 to 1,687 files during this audit. No statement is made about completion of the two in-flight claims. This audit stopped without implementing fixes, making API calls, or changing evaluation state.
