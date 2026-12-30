"""EA-465 authoritative offline aggregation. No generation or provider calls."""
import json
from collections import Counter, defaultdict
from pathlib import Path

import aggregate_production_v6 as legacy
import auto_marker as marker
import production_v6 as p
from ea465_candidates import ROOT, IDENTITIES, encode, failure, freeze, snapshot
from ea465_objective import decision, objective

EXPOSED = ["2026-science-s2-q15", "2026-english-s2-q3", "2026-maths-s1-q27"]


def sources():
    for m in IDENTITIES:
        yield m, "scored", p.LEGACY / (m + "_initial") / "scores.jsonl"
        for phase in p.SPLITS:
            roots = [p.GRADES, p.FRESH_GRADES, p.deterministic_overlay_root(phase)]
            if phase == "expanded":
                roots += [p.CROSS_PHASE_RECOVERY_OVERLAY, p.CANDIDATE_RECONCILIATION_OVERLAY]
            if phase == "scored":
                roots.append(p.OR_RECOVERY_OVERLAY)
            for root in roots:
                yield m, phase, root / phase / m / "scores.jsonl"


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def checked_summary(path):
    summary = json.loads(path.read_bytes())
    check(p.digest(summary) == path.parent.name, "snapshot_digest")
    check(summary.get("policy") == "ea465_v7" and summary["judge"] == p.JUDGE and
          summary["overall_ranking"] is None and summary["previously_exposed_heldout"] == EXPOSED,
          "incompatible_summary")
    for name, expected in summary["files"].items():
        p.checked(path.parent / name, expected)
    return summary


def recompute(candidate, scheme):
    if failure(candidate):
        return None
    text = candidate["answer"]
    if not text.strip():
        return 0, "confirmed blank"
    if objective({}, scheme):
        return decision(text, scheme)
    return None


def verify_response(g, scheme, answer, label=None):
    raw = json.loads(g["raw_judge_response"])
    if "results" in raw:
        cases = raw["results"]
        if not label:
            ids = g["batch_question_ids"]
            check(len(ids) == len(set(ids)) and len(ids) == len(cases), "batch_size")
            label = "CASE_" + str(ids.index(scheme["id"]) + 1)
            check(g["batch_case_id"] == label, "batch_order")
        check(sorted(x["question_id"] for x in cases) ==
              sorted(f"CASE_{n+1}" for n in range(len(cases))), "batch_identity")
        raw = next(x for x in cases if x["question_id"] == label)
    else:
        check(not label and not g.get("batch_case_id"), "missing_batch")
    items = marker.build_items(scheme)
    ev = marker.validate_judge_evaluations(raw["evaluations"], items)
    check(bool(ev) and all(str(x.get("reason") or "").strip() for x in ev), "missing_reason")
    for x in ev:
        quote = x.get("evidence")
        if quote:
            check(isinstance(quote, str) and quote.strip() and quote in answer, "unmatched_evidence")
        if x.get("attempted") is True:
            check(bool(quote), "missing_attempt_evidence")
    report = {}
    marks, steps, rubrics, status = marker.apply_rules(scheme, items, ev, answer, attempt_report=report)
    check(status == "ok" and marks == g["awarded_marks"], "replay_score")
    check(not report.get("ambiguous_alternatives") and not report.get("ambiguous_selection"), "ambiguous")
    for rows, field, index in [(steps, "per_step_evaluation", "step_index"),
                                (rubrics, "rubric_evaluation", "rubric_index")]:
        def signature(values):
            return [(v[index], v["awarded_marks"], v.get("reason")) for v in values]
        check(signature(rows) == signature(g.get(field) or []), "step_evidence")


class Audit:
    def __init__(self):
        self.datasets = {phase: p.dataset(phase) for phase in p.SPLITS}
        self.ids = {phase: set(d[0]) for phase, d in self.datasets.items()}
        self.schemes = self.datasets["expanded"][1]
        self.questions = {q["id"]: q for q in p.rows(p.checked(
            p.RELEASE / "v6_full2000/benchmark.jsonl", self.datasets["expanded"][2]["benchmark.jsonl"]))}
        for phase, (ids, schemes, hashes) in self.datasets.items():
            check(all(self.schemes[i] == schemes[i] and self.questions[i]["marks"] == schemes[i]["marks"]
                      for i in ids), "release_disagreement")
        plan = p.recovery()
        self.plan = p.primary_index(plan)
        self.mapping = legacy.mappings(plan, *self.datasets["scored"][:2])

    def validate(self, key, candidate, grade, phase, source):
        model, qid = key
        g = grade
        check(qid in self.ids[phase] and g["question_id"] == qid, "split_or_id")
        check(not failure(candidate) and candidate["question_id"] == qid, "candidate_unusable")
        check(candidate["model_id"] == g["evaluated_model_id"], "candidate_model")
        s = self.schemes[qid]
        check(p.valid(g, s) and not g.get("error") and not g.get("truncated")
              and g.get("finish_reason") in (None, "stop", "completed"), "status_or_marks")
        check(g["judge_model_id"] == p.JUDGE and g["judge_provider"] == "nvidia", "judge")
        label = None
        if source.is_relative_to(p.LEGACY):
            row = self.plan.get(key)
            check(row and row["category"] == p.BATCH and
                  self.mapping[row["audit_row"]]["result"] == "verified", "no_verified_mapping")
            proof = row["provenance"]
            check(proof["grade_sha256"] == p.digest(g) and proof["verified_scheme_sha256"] == p.digest(s)
                  and proof["answer_sha256"] == p.sha(candidate["answer"].encode()), "legacy_hash")
            label = row["evidence"]["response_id"]
        else:
            origin = "scored" if source.is_relative_to(p.CROSS_PHASE_RECOVERY_OVERLAY) else phase
            check(qid in self.ids[origin] and self.datasets[origin][1][qid] == s, "rubric_split")
            check(p.resume_stamp_compatible(g, s, origin, model, self.datasets[origin][2], None,
                                           candidate, allowed_max_output_tokens=p.FRESH_MAX_OUTPUT_TOKENS),
                  "stamp_mismatch")
        if g["scoring_method"] == "deterministic":
            result = recompute(candidate, s)
            check(result and result[0] == g["awarded_marks"] and
                  (g["review_status"] == "blank_answer") == (not candidate["answer"].strip()), "objective_replay")
            return
        check(g["scoring_method"] == "ai_judge" and not g.get("or_recovery")
              and not source.is_relative_to(p.OR_RECOVERY_OVERLAY)
              and len(g.get("attempted_alternatives") or []) < 2, "unverified_or")
        check(g["review_status"] == "ok" and not g.get("error_status") and
              not objective({}, s) and not marker.is_blank_answer(candidate["answer"]), "wrong_method")
        verify_response(g, s, candidate["answer"], label)


def replay():
    manifest, answers = snapshot()
    digest = manifest.stem.split("-")[1]
    rows = p.rows(p.checked(manifest, digest))
    audit = Audit()
    candidates = {(r["model"], r["question_id"]): r for r in rows}
    check(len(rows) == len(candidates) == 20000, "pair_count")
    good = defaultdict(list)
    excluded = []
    inputs = {}
    review = set()
    for m, phase, path in sources():
        if not path.is_file():
            continue
        data = path.read_bytes()
        source = path.relative_to(p.ROOT).as_posix()
        inputs[source] = p.sha(data)
        for line, g in enumerate(p.rows(data), 1):
            key = m, g.get("question_id")
            record = dict(model=m, question_id=key[1], source=source, line=line, grade_sha256=p.digest(g))
            try:
                audit.validate(key, answers.get(key), g, phase, path)
                good[key].append((g, record))
            except (KeyError, TypeError, ValueError, IndexError, StopIteration, AttributeError) as error:
                excluded.append(dict(record, reason=str(error)[:140] or "invalid_evidence"))
                if (g.get("review_status") == "manual_review" or g.get("or_recovery")) and key in answers:
                    if (g.get("production") or {}).get("answer_sha256") == p.sha(answers[key]["answer"].encode()):
                        review.add(key)
    results = []
    duplicates = []
    for key, row in candidates.items():
        m, i = key
        s = audit.schemes[i]
        a = answers.get(key)
        entry = dict(model=m, question_id=i, split=row["split"], max_marks=s["marks"],
                     rubric_sha256=p.digest(s), manifest_sha256=digest)
        if a is None:
            entry["status"] = "missing_candidate"
        else:
            selected = row["selected"]
            entry.update(answer_sha256=selected["answer_sha256"], candidate_sha256=p.digest(selected),
                         provider=selected["provider"], model_id=a["model_id"])
            result = recompute(a, s)
            records = good[key]
            if result:
                entry.update(status="valid", method="deterministic", marks=result[0], evidence=result[1])
            elif objective({}, s) or marker.is_blank_answer(a["answer"]) or s.get("has_figure") or s["type"] == "map_or_diagram":
                entry["status"] = "manual_review"
            elif records and len({g["awarded_marks"] for g, _ in records}) == 1:
                g, proof = records[0]
                entry.update(status="valid", method="ai_judge", judge=p.JUDGE, marks=g["awarded_marks"],
                             evidence=proof, raw_sha256=p.sha(g["raw_judge_response"].encode()))
            elif records or key in review:
                entry["status"] = "manual_review"
                excluded.extend(dict(r, reason="conflict_or_review") for _, r in records)
            else:
                entry["status"] = "pending_glm"
                entry["judge"] = p.JUDGE
                entry["output_cap"] = p.fresh_output_cap(audit.questions[i], s, a)
            if entry["status"] == "valid":
                duplicates.extend(r for _, r in records[0 if result else 1:])
            elif records and entry["status"] == "manual_review" and (s["type"] == "map_or_diagram" or s.get("has_figure")):
                excluded.extend(dict(r, reason="visual_review") for _, r in records)
        results.append(entry)
    files = {"quarantine.jsonl": encode(excluded), "superseded.jsonl": encode(duplicates)}
    summary = dict(manifest=manifest.name, inputs=inputs, quarantine=len(excluded), superseded=len(duplicates),
                   implementation={name: p.sha((p.ROOT / name).read_bytes()) for name in (
                       "ea465_replay.py", "ea465_candidates.py", "ea465_objective.py",
                       "auto_marker.py", "production_v6.py", "aggregate_production_v6.py")},
                   release=p.VERSION, policy="ea465_v7", judge=p.JUDGE,
                   release_hashes={k: v[2] for k, v in audit.datasets.items()},
                   previously_exposed_heldout=EXPOSED, overall_ranking=None, splits={})
    for split in ("main", "heldout"):
        part = [x for x in results if x["split"] == split]
        files[split + "/ledger.jsonl"] = encode(part)
        pending = [x for x in part if x["status"] == "pending_glm"]
        files[split + "/glm_queue.jsonl"] = encode(x for x in pending if x["output_cap"])
        files[split + "/deferred.jsonl"] = encode(x for x in pending if not x["output_cap"])
        report = {}
        for m in sorted(IDENTITIES):
            group = [x for x in part if x["model"] == m]
            valid = [x for x in group if x["status"] == "valid"]
            report[m] = dict(counts=Counter(x["status"] for x in group), eligible=len(group),
                             methods=Counter(x["method"] for x in valid),
                             earned=sum(x["marks"] for x in valid), covered_marks=sum(x["max_marks"] for x in valid),
                             available_marks=sum(x["max_marks"] for x in group))
        summary["splits"][split] = report
    summary["files"] = {name: p.sha(data) for name, data in files.items()}
    target = ROOT / p.digest(summary)
    for name, data in files.items():
        freeze(target / name, data)
    freeze(target / "summary.json", json.dumps(summary, indent=2, sort_keys=True).encode())
    print(target, Counter(r["status"] for r in results), Counter(x["reason"] for x in excluded).most_common(12))
    return summary


if __name__ == "__main__":
    replay()
