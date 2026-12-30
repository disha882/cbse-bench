"""Offline, read-only inputs. Publish a new snapshot, never edit historical scores."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import auto_marker as marker
import production_v6 as prod
from production_v6 import current_allowed, scores, valid
from run_production_evaluation import MODELS

MODELS_BY_KEY = dict(MODELS)


def local(name):
    return prod.ROOT / name.replace("\\", "/")


def selected_answers(path, wanted):
    # Decode only the targeted answer lines.
    needles = [json.dumps(q).encode() for q in wanted]
    answers = defaultdict(list)
    with path.open("rb") as stream:
        for line in stream:
            if any(n in line for n in needles):
                row = json.loads(line)
                if row.get("question_id") in wanted:
                    answers[row["question_id"]].append(row)
    return answers


def verify_mapping(row, grade, peers, answer, ids, schemes):
    qid = row["question_id"]
    src = row["provenance"]
    if (len(answer) != 1 or answer[0].get("model_id") != row["model"]
            or answer[0].get("status") != "success" or answer[0].get("mock")
            or prod.sha(answer[0]["answer"].encode()) != src["answer_sha256"]):
        return "candidate_mismatch"
    if (prod.digest(grade) != src["grade_sha256"] or grade["question_id"] != qid
            or prod.digest(schemes[qid]) != src["verified_scheme_sha256"]
            or grade.get("judge_model_id") != row["judge"]
            or grade.get("evaluated_model_id") != row["model"]):
        return "grade_mismatch"
    raw = grade["raw_judge_response"]
    if prod.sha(raw.encode()) != src["raw_response_sha256"]:
        return "response_mismatch"
    results = json.loads(raw)["results"]
    labels = [f"CASE_{i+1}" for i in range(len(peers))]
    if len(results) != len(peers) or {x["question_id"] for x in results} != set(labels):
        return "incomplete_batch"
    positions = [ids.index(g["question_id"]) for g in peers]
    if (positions != sorted(set(positions)) or max(positions) - min(positions) >= 5
            or any(g["evaluated_model_id"] != row["model"] or g["judge_model_id"] != row["judge"]
                   or g.get("mock") or g.get("answer_mock") for g in peers)):
        return "batch_order_or_identity_conflict"
    label = labels[peers.index(grade)]
    if label != row["evidence"]["response_id"]:
        return "label_conflict"
    # Independently corroborate CASE order with the full stored reason signature.
    reasons = {s["step_index"]: s.get("reason", "").split("; not counted by enforced rule")[0].strip()
               for s in grade["per_step_evaluation"] if s["step_index"] >= 0}
    reasons = {i: v for i, v in reasons.items() if v and v != "not counted by enforced rule"}
    items = marker.build_items(schemes[qid])
    matches = []
    for case in results:
        es = case["evaluations"]
        signature = {int(e["item"]): str(e.get("reason", "")).strip() for e in es}
        if len(es) == len(items) and reasons and all(signature.get(i) == v for i, v in reasons.items()):
            matches.append(case)
    if len(matches) != 1 or matches[0]["question_id"] != label:
        return "ambiguous_signature"
    ev = matches[0]["evaluations"]
    if prod.digest(ev) != row["evidence"]["evaluation_sha256"]:
        return "evaluation_mismatch"
    total, _, _, status = marker.apply_rules(schemes[qid], items, ev, answer[0]["answer"])
    if status != "ok" or total != row["evidence"]["replay_score"] or total != grade["awarded_marks"]:
        return "replay_mismatch"
    return "verified"


def mappings(plan, ids, schemes):
    targets = defaultdict(list)
    for row in plan:
        if row["category"] == prod.BATCH and not row["heldout"]:
            targets[row["grade_file"]].append(row)
    decisions = {}
    for name, group in targets.items():
        path = local(name)
        grades = prod.rows(path.read_bytes())
        run = json.loads(path.with_name("run_manifest.json").read_bytes())
        candidates = local(run["answers"])
        answers = selected_answers(candidates, {r["question_id"] for r in group})
        for row in group:
            src = row["provenance"]
            try:
                g = grades[row["grade_line"]-1]
                peers = [x for x in grades if x.get("raw_judge_response") == g["raw_judge_response"]]
                if (local(src["candidate_file"]) != candidates or
                        run["benchmark_hash"] != "a29aeb051ae07f8af1e170cd45ec01eadd4bf68a90732299bbb0268436ef1730"):
                    outcome = "source_conflict"
                else:
                    outcome = verify_mapping(row, g, peers, answers[row["question_id"]], ids, schemes)
            except (IndexError, KeyError, TypeError, ValueError):
                outcome = "invalid_evidence"
            decisions[row["audit_row"]] = dict(result=outcome, scope=row["scope"],
                question_id=row["question_id"], model=row["model"], case=row["evidence"]["response_id"],
                answer_sha256=src["answer_sha256"], response_sha256=src["raw_response_sha256"])
    return decisions


def legacy_allowed(g, row, decisions, scheme, old):
    if not valid(g, scheme) or g.get("judge_model_id") != prod.JUDGE:
        return False
    if row:
        if row["heldout"] or row["provenance"]["grade_sha256"] != prod.digest(g):
            return False
        if row["category"] == prod.BATCH:
            return decisions.get(row["audit_row"], {}).get("result") == "verified"
        return False
    return False  # no verifiable provenance


def coverage(eligible, processed, accepted):
    marks = sum(g["awarded_marks"] for g in accepted)
    maximum = sum(g["max_marks"] for g in accepted)
    return dict(eligible=eligible, processed=processed, valid=len(accepted),
                excluded=processed-len(accepted), unprocessed=eligible-processed,
                processed_pct=round(processed*100/eligible, 2),
                valid_pct=round(len(accepted)*100/eligible, 2),
                marks=marks, maximum=maximum,
                score_on_valid_pct=round(marks*100/maximum, 2) if maximum else None)


def aggregate(phase):
    # The frozen v6 publication directory must never be updated in place.
    if prod.OUTPUT.resolve() == (prod.ROOT / "data/results/production_v6_1").resolve():
        from ea465_replay import replay
        return replay()["splits"]["heldout" if phase == "heldout" else "main"]
    return reproduce_snapshot(phase)


def reproduce_snapshot(phase):
    """Archived v6 format for isolated compatibility checks only."""
    if prod.OUTPUT.resolve().is_relative_to(prod.ROOT / "data"):
        raise ValueError("Historical snapshots are read-only")

    ids, schemes, hashes = prod.dataset(phase)
    plan = prod.recovery()
    scored = phase == "scored"
    index = prod.primary_index(plan) if scored else {}
    decisions = mappings(plan, ids, schemes) if scored else {}
    previous = {}
    if scored:
        path = prod.ROOT / "data/benchmark/v2_scored/marking_schemes.jsonl"
        previous = {s["id"]: s for s in prod.rows(prod.checked(path,
            "c3585a8fd8aa2d9eb28d5569316b0768eaaae29ec0a6778ad3258d4f52268e96"))}
    report = {}
    pending = prod.queue(index)
    excluded = []
    overlay = prod.load_overlay_grades(
        phase, set(ids), schemes, hashes, index, list(MODELS_BY_KEY)
    )
    or_overlay = prod.load_or_recovery_overlay(
        phase, set(ids), schemes, hashes, index, list(MODELS_BY_KEY)
    ) if scored else {}
    cross_phase = prod.load_cross_phase_recovery_overlay(
        phase, set(ids), schemes, hashes, index, list(MODELS_BY_KEY)
    ) if phase == "expanded" else {}
    candidate_recon = prod.load_candidate_reconciliation_overlay(
        phase, set(ids), schemes, hashes, index, list(MODELS_BY_KEY)
    ) if phase == "expanded" else {}
    fresh_answers = {}
    if scored and prod.FRESH_GRADES.exists():
        for key in MODELS_BY_KEY:
            if (prod.FRESH_GRADES / phase / key / "scores.jsonl").is_file():
                answer_rel = MODELS_BY_KEY.get(key)
                if isinstance(answer_rel, str):
                    answer_path = prod.ROOT / answer_rel
                    if answer_path.is_file():
                        fresh_answers[key] = marker.load_answers(answer_path)
    fresh_rejected = []
    fresh = prod.load_fresh_grades(
        phase, ids, schemes, hashes, index, list(MODELS_BY_KEY), fresh_answers,
        {key: set(grades) for key, grades in overlay.items()}, fresh_rejected,
    ) if scored else {}
    fresh_rejected_by_model = defaultdict(list)
    for item in fresh_rejected:
        fresh_rejected_by_model[item.get("model")].append(item)
    overlay_total = 0
    or_recovery_total = 0
    fresh_total = 0
    cross_phase_total = 0
    candidate_recon_total = 0
    for key in MODELS_BY_KEY:
        old = scores(prod.LEGACY / (key + "_initial") / "scores.jsonl", set(ids)) if scored else {}
        new = scores(prod.GRADES / phase / key / "scores.jsonl", set(ids))
        existing = old | new
        overlay_grades = overlay.get(key, {})
        or_overlay_grades = or_overlay.get(key, {})
        fresh_grades = fresh.get(key, {})
        cross_phase_grades = cross_phase.get(key, {})
        candidate_recon_grades = candidate_recon.get(key, {})
        overlay_total += len(overlay_grades)
        or_recovery_total += len(or_overlay_grades)
        fresh_total += len(fresh_grades)
        accepted = []
        accepted_ids = set()
        excluded_ids = set()
        for qid, g in existing.items():
            if qid in overlay_grades or qid in or_overlay_grades or qid in fresh_grades:
                # A validated overlay or fresh grade supersedes an old invalid row.
                continue
            rec = index.get((key, qid))
            if qid in new:
                ok = current_allowed(g, schemes[qid], phase, key, hashes, rec)
            else:
                ok = legacy_allowed(g, rec, decisions, schemes[qid], previous.get(qid))
            if ok:
                accepted.append(g)
                accepted_ids.add(qid)
                pending.pop((key, qid), None)
            else:
                excluded.append(dict(model=key, question_id=qid, source_status=g.get("review_status"),
                    counts_toward_performance=False, audit_row=rec["audit_row"] if rec else None,
                    reason=rec["correction_reason"] if rec and qid not in new else "Not a validated grade",
                    source="new" if qid in new else "legacy"))
                excluded_ids.add(qid)
        for qid, g in overlay_grades.items():
            if qid in accepted_ids:
                raise ValueError(f"Overlay duplicates an accepted grade: {key} {qid}")
            accepted.append(g)
            accepted_ids.add(qid)
            pending.pop((key, qid), None)
        for qid, g in or_overlay_grades.items():
            if qid in accepted_ids:
                raise ValueError(f"OR recovery overlay duplicates an accepted grade: {key} {qid}")
            accepted.append(g)
            accepted_ids.add(qid)
            pending.pop((key, qid), None)
        for qid, g in fresh_grades.items():
            if qid in or_overlay_grades:
                # A validated OR recovery grade supersedes any stale fresh grade.
                continue
            if qid in accepted_ids:
                raise ValueError(f"Fresh grade duplicates an accepted grade: {key} {qid}")
            accepted.append(g)
            accepted_ids.add(qid)
            pending.pop((key, qid), None)
        cross_phase_total_model = 0
        for qid, g in cross_phase_grades.items():
            if qid in accepted_ids:
                # Already covered (e.g., deterministic); skip.
                continue
            accepted.append(g)
            accepted_ids.add(qid)
            cross_phase_total_model += 1
        cross_phase_total += cross_phase_total_model
        candidate_recon_total_model = 0
        for qid, g in candidate_recon_grades.items():
            if qid in accepted_ids:
                continue
            accepted.append(g)
            accepted_ids.add(qid)
            candidate_recon_total_model += 1
        candidate_recon_total += candidate_recon_total_model
        for item in fresh_rejected_by_model.get(key, []):
            qid = item.get("question_id")
            if qid in excluded_ids or qid in accepted_ids:
                continue
            rec = index.get((key, qid))
            excluded.append(dict(model=key, question_id=qid, source_status=None,
                counts_toward_performance=False,
                audit_row=rec["audit_row"] if rec else None,
                reason=item.get("reason", "invalid_fresh_grade"), source="fresh"))
            if qid is not None:
                excluded_ids.add(qid)
        fresh_processed = set(fresh_grades) | {
            item.get("question_id") for item in fresh_rejected_by_model.get(key, [])
            if isinstance(item.get("question_id"), str) and item.get("question_id") in set(ids)
        }
        report[key] = coverage(
            len(ids), len(existing.keys() | overlay_grades.keys() | or_overlay_grades.keys() | fresh_processed | set(cross_phase_grades) | set(candidate_recon_grades)), accepted
        )
    output = prod.OUTPUT / phase
    output.mkdir(parents=True, exist_ok=True)
    snapshot = {}
    def publish(name, obj):
        target = output / (name + ".json")
        data = json.dumps(obj, indent=2, allow_nan=False, ensure_ascii=False) + "\n"
        snapshot[name] = target.name
        if target.exists() and target.read_text(encoding="utf8") == data:
            return
        # Keep every previous snapshot under a distinct name.
        if target.exists():
            target = output / (name + "_" + prod.sha(data.encode())[:16] + ".json")
            snapshot[name] = target.name
            if target.exists():
                if target.read_text(encoding="utf8") != data:
                    raise ValueError("Snapshot collision")
                return
        with target.open("x", encoding="utf8") as f:
            f.write(data)
        print(target)
    if scored:
        if len(decisions) != 115 or any(key not in MODELS_BY_KEY for key, _ in pending):
            raise ValueError("Incomplete recovery scope")
        publish("batch_decisions", decisions)
        queue = {key: [dict(question_id=q, audit_row=r["audit_row"], **r["provenance"])
                       for (m, q), r in sorted(pending.items()) if m == key] for key in MODELS_BY_KEY}
        publish("queue", queue)
        print("Batch", Counter(x["result"] for x in decisions.values()))
        print("Queue", {k: len(v) for k, v in queue.items()})
    publish("excluded", excluded)
    overlay_manifest = prod.deterministic_overlay_root(phase) / "manifest.json"
    publish("leaderboard", dict(phase=phase, dataset=prod.VERSION, hashes=hashes, artifacts=snapshot,
            recovery_manifest_sha256=prod.sha((prod.PLAN / "recovery_manifest.jsonl").read_bytes()),
            historical_heldout_quarantined=sum(x["heldout"] for x in plan),
            deterministic_overlay={"total": overlay_total,
                "manifest_sha256": prod.sha(overlay_manifest.read_bytes())
                if scored and overlay_manifest.is_file() else None},
            or_recovery_overlay={"total": or_recovery_total,
                "manifest_sha256": prod.sha((prod.OR_RECOVERY_OVERLAY / "manifest.json").read_bytes())
                if scored and (prod.OR_RECOVERY_OVERLAY / "manifest.json").is_file() else None},
            cross_phase_recovery={"total": cross_phase_total,
                "manifest_sha256": prod.sha((prod.CROSS_PHASE_RECOVERY_OVERLAY / "manifest.json").read_bytes())
                if (prod.CROSS_PHASE_RECOVERY_OVERLAY / "manifest.json").is_file() else None},
            candidate_reconciliation={"total": candidate_recon_total,
                "manifest_sha256": prod.sha((prod.CANDIDATE_RECONCILIATION_OVERLAY / "manifest.json").read_bytes())
                if (prod.CANDIDATE_RECONCILIATION_OVERLAY / "manifest.json").is_file() else None},
            models=report))
    print("Snapshot", output / snapshot["leaderboard"])
    print("Processed", sum(x["processed"] for x in report.values()), "valid", sum(x["valid"] for x in report.values()))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", choices=prod.SPLITS, default="scored")
    aggregate(parser.parse_args().phase)
