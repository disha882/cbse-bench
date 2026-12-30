"""Offline plan and acceptance gate for a new Boundless V2 grouped pilot."""
import json
from pathlib import Path

import auto_marker as marker
import ea465_live as live
import ea465_vercel as gateway
import production_v6 as prod

VERSION = "boundless_grouped_batch_pilot_v2"
TEACHER = prod.ROOT / "data/teacher_validation/ea465_v7_nvidia_teacher_controls_20261221_v1"
ROOT = prod.ROOT / "data/grades/ea465_v7_batch_pilot_v2"
CHAT_RESERVE = 256
MIN_CASES_PER_REQUEST = 1.5
MAX_COST_PER_VALID_USD = 0.000411  # 1.25x measured V2 $0.00032878/valid.
MAX_MEDIAN_LATENCY_SECONDS = 180


def controls(release=None, teacher_root=TEACHER):
    release = live.Release() if release is None else release
    teacher_root = Path(teacher_root)
    manifest = json.loads((teacher_root / "selection_manifest.json").read_bytes())
    rows = [json.loads(line) for line in (teacher_root / "teacher_sheet.jsonl").read_bytes().splitlines()
            if line.strip()]
    identity = manifest["selection_identity_map"]
    if len(rows) != len(identity) or len(rows) != 20 or len({r["eval_id"] for r in rows}) != 20:
        raise ValueError("independent batch control set changed")
    if manifest["v7_snapshot"] != live.PIN or manifest["heldout_count"] != 0:
        raise ValueError("held-out or snapshot contamination")
    for row in rows:
        spec = identity[row["eval_id"]]
        qid, model = spec["question_id"], spec["model"]
        selected = release.selected[model, qid]["selected"]
        scheme = release.audit.schemes[qid]
        if (spec["split"] != "main" or selected is None
                or selected["answer_sha256"] != spec["candidate_sha256"]
                or prod.sha(row["candidate_answer"].encode()) != spec["candidate_sha256"]
                or prod.digest(scheme) != spec["rubric_sha256"]
                or row["official_scheme_sha256"] != spec["rubric_sha256"]
                or row["question"] != release.audit.questions[qid]["question"]):
            raise ValueError("independent batch control identity mismatch")
    return rows, identity


def _request(release, controls, identity):
    cases = []
    for control in controls:
        qid = identity[control["eval_id"]]["question_id"]
        scheme = release.audit.schemes[qid]
        cases.append(dict(question=release.audit.questions[qid], scheme=scheme,
                          candidate=dict(answer=control["candidate_answer"]),
                          items=marker.build_items(scheme)))
    prompt = marker.build_batch_judge_prompt(cases, revised=True)
    input_estimate = len(prompt) // 4 + CHAT_RESERVE
    cap = next((cap for cap in prod.FRESH_OUTPUT_CAPS
                if input_estimate + cap <= live.LIMITS["tpm"]), None)
    if cap is None:
        return None
    body = gateway.payload_for(dict(model=gateway.MODEL,
        messages=[dict(role="user", content=prompt)], temperature=0,
        max_tokens=cap, response_format={"type": "json_object"}),
        "boundless_reasoning_low_v2_grouped_v2")
    return dict(ids=[x["eval_id"] for x in controls], prompt_sha256=prod.sha(prompt.encode()),
                request_sha256=prod.digest(body), input_estimate=input_estimate,
                output_cap=cap, max_reserved_usd=gateway.reserve_cost(body)/1e9,
                cases=len(controls))


def plan(release=None, teacher_root=TEACHER):
    release = live.Release() if release is None else release
    rows, identity = controls(release, teacher_root)
    groups, current = [], []
    for row in rows:
        if len(current) == 5:
            groups.append(_request(release, current, identity))
            current = []
        proposed = current + [row]
        if _request(release, proposed, identity) is None:
            if not current:
                raise ValueError("single pilot control exceeds safe token budget")
            groups.append(_request(release, current, identity))
            current = [row]
            if _request(release, current, identity) is None:
                raise ValueError("single pilot control exceeds safe token budget")
        else:
            current = proposed
    if current:
        groups.append(_request(release, current, identity))
    if set(x for g in groups for x in g["ids"]) != set(identity):
        raise ValueError("batch plan lost a control")
    document = dict(version=VERSION, snapshot=live.PIN,
                    judge_config="boundless_reasoning_low_v2_grouped_v2",
                    judge_config_sha256=gateway.config_sha("boundless_reasoning_low_v2_grouped_v2"),
                    source_manifest_sha256=prod.sha((Path(teacher_root)/"selection_manifest.json").read_bytes()),
                    source_sheet_sha256=prod.sha((Path(teacher_root)/"teacher_sheet.jsonl").read_bytes()),
                    teacher_expected_marks_complete=all(type(r.get("teacher_awarded_marks")) in (int, float)
                                                        for r in rows),
                    batches=groups,
                    criteria=dict(all_20_teacher_marks_required=True, all_20_exact_marks=True,
                                  zero_invalid_evidence=True, zero_unresolved_manual_review=True,
                                  zero_truncation_or_wrong_provider=True,
                                  min_cases_per_request=MIN_CASES_PER_REQUEST,
                                  max_cost_per_valid_usd=MAX_COST_PER_VALID_USD,
                                  max_median_latency_seconds=MAX_MEDIAN_LATENCY_SECONDS))
    return document


def accept(document, results, teacher_rows):
    """Independent pilot gate; transport must already replay-validate each grade."""
    expected = {row["eval_id"]: row["teacher_awarded_marks"] for row in teacher_rows}
    if (not document["teacher_expected_marks_complete"] or set(results) != set(expected)
            or any(type(mark) not in (int, float) for mark in expected.values())):
        return False
    for name, row in results.items():
        if (row.get("status") != "valid" or row.get("marks") != expected[name]
                or row.get("provider") != "boundless" or row.get("finish_reason") != "stop"
                or row.get("strict_v7_validated") is not True
                or row.get("evidence_valid") is not True):
            return False
    latencies = sorted(row["latency_seconds"] for row in results.values())
    if not all(type(x) in (int, float) and x >= 0 for x in latencies):
        return False
    median = (latencies[9] + latencies[10]) / 2
    cost = sum(row["cost_usd"] for row in results.values())
    return (median <= MAX_MEDIAN_LATENCY_SECONDS
            and cost / 20 <= MAX_COST_PER_VALID_USD
            and 20 / len(document["batches"]) >= MIN_CASES_PER_REQUEST)


def prepare():
    document = plan()
    digest = prod.digest(document)
    path = ROOT / digest / "plan.json"
    live.freeze(path, json.dumps(document, indent=2, sort_keys=True).encode())
    return path, document


if __name__ == "__main__":
    path, doc = prepare()
    print(path, "batches", len(doc["batches"]), "teacher marks ready",
          doc["teacher_expected_marks_complete"])
