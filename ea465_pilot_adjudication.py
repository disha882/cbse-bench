"""Offline, versioned approval and replay for the single V7 pilot mismatch.

No model calls are made. The original pilot control and grade files remain
immutable; an approved teacher score is an explicit in-memory expectation
overlay used only after all saved V7 records replay successfully.
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any

import ea465_live as live
import production_v6 as prod

SCHEMA_VERSION = "ea465_nvidia_v7_pilot_adjudication_v1"
CASE_NAME = "2023-maths-s1-q32__full_correct"
CASE_QID = "2023-maths-s1-q32"
OUTPUT_ROOT = live.LIVE / "pilot" / "adjudication" / SCHEMA_VERSION
DECISION_PATH = OUTPUT_ROOT / "teacher_decision_v1_1.json"


def _strict_case(release: live.Release, root: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    control_root = live.route_root(release, root)
    pilot_rows = list(release.jobs["pilot"].values())
    pilot_manifest = control_root / ("pilot20-" + prod.digest(pilot_rows) + ".json")
    if (not pilot_manifest.exists()
            or json.loads(pilot_manifest.read_bytes()) != pilot_rows):
        raise ValueError("immutable original V7 pilot manifest is missing or changed")
    job = release.jobs["pilot"].get(CASE_NAME)
    if not job or job.get("question_id") != CASE_QID:
        raise ValueError("pinned V7 control identity changed")
    saved = live.completed(release, "pilot", control_root)
    if len(saved) != 20:
        raise ValueError(f"strict V7 checkpoint replay found {len(saved)}/20 completed controls")
    row = saved[CASE_NAME]
    grade = row["grade"]
    if row.get("status") != "valid" or grade.get("awarded_marks") != 3.0 or grade.get("max_marks") != 5.0:
        raise ValueError("saved NVIDIA control is not the verified 3/5 record")
    answer = job["answer"]
    rubric = release.audit.schemes[CASE_QID]
    expected_steps = [("Correct Given, to prove, figure, construction", 2.0), ("Correct proof", 3.0)]
    actual_steps = [(x.get("step"), float(x.get("marks", -1))) for x in grade.get("per_step_evaluation", [])]
    if actual_steps != expected_steps:
        raise ValueError("saved grade steps differ from the official 2+3 mark rubric")
    return job, row, rubric


def case_binding(release: live.Release, root: Path = live.LIVE) -> dict[str, Any]:
    job, row, rubric = _strict_case(release, root)
    grade = row["grade"]
    raw = grade.get("raw_judge_response")
    return {
        "snapshot": live.PIN,
        "pilot_control_sha256": live.PILOT_SHA,
        "case_name": CASE_NAME,
        "question_id": CASE_QID,
        "control_job_sha256": prod.digest(job),
        "candidate_answer_sha256": prod.sha(job["answer"].encode("utf-8")),
        "official_rubric_sha256": prod.digest(rubric),
        "completed_record_sha256": prod.digest(row),
        "raw_judge_response_sha256": prod.sha(raw.encode("utf-8")),
        "original_control_expected_marks": float(job["expected"]),
        "saved_nvidia_awarded_marks": float(grade["awarded_marks"]),
        "max_marks": float(grade["max_marks"]),
    }


def make_template(release: live.Release) -> dict[str, Any]:
    job, row, rubric = _strict_case(release, live.LIVE)
    parsed = json.loads(row["grade"]["raw_judge_response"])
    evaluations = parsed["results"][0]["evaluations"]
    if len(evaluations) != len(row["grade"]["per_step_evaluation"]):
        raise ValueError("saved raw response and normalized marks disagree")
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "awaiting_teacher",
        "binding": case_binding(release),
        "official_source": {
            "paper": "CBSE Class X Mathematics Standard 2022–23, paper 041/30/1/1",
            "marking_scheme_pdf": "data/raw/marking_schema/2023/Maths_Standard/MS 041_30-1-1 Mathematics 2022-23.pdf",
            "marking_scheme_page": 14,
        },
        "candidate_answer": job["answer"],
        "official_marking_scheme": [
            {"marking_point": x["step"], "marks": x["marks"]}
            for x in rubric["marking_scheme"]
        ],
        "nvidia_awarded_marks_by_point": [
            {"marking_point": x["step"], "marks_available": x["marks"],
             "marks_awarded": x["awarded_marks"], "evidence": raw["evidence"], "reason": x["reason"]}
            for x, raw in zip(row["grade"]["per_step_evaluation"], evaluations)
        ],
        "teacher_decision": {
            "approved": False,
            "teacher_name": "",
            "teacher_role_or_qualification": "",
            "decision_date": "",
            "signature_or_approval_reference": "",
            "visual_media_present_in_bound_candidate": None,
            "setup_figure_construction_marks_awarded": None,
            "proof_marks_awarded": None,
            "total_marks_awarded": None,
            "proof_evidence_quote_verbatim": "",
            "rationale_tied_to_official_scheme": "",
            "decision": "pending",
        },
        "workflow": {
            "teacher_must_review_exact_candidate_and_page_14_scheme": True,
            "media_must_match_bound_candidate_hash": True,
            "no_api_replay": True,
            "original_expected_label_is_immutable": True,
            "teacher_score_is_a_new_versioned_expectation_overlay": True,
        },
    }


def validate_teacher_decision(release: live.Release, decision: dict[str, Any], root: Path = live.LIVE) -> float:
    expected_binding = case_binding(release, root)
    if decision.get("schema_version") != SCHEMA_VERSION or decision.get("status") != "approved":
        raise ValueError("teacher decision is not an approved V1 adjudication")
    if decision.get("binding") != expected_binding:
        raise ValueError("teacher decision is stale or bound to different pilot evidence")
    teacher = decision.get("teacher_decision")
    if not isinstance(teacher, dict) or teacher.get("approved") is not True:
        raise ValueError("explicit teacher approval is required")
    for field in ("teacher_name", "teacher_role_or_qualification", "decision_date",
                  "signature_or_approval_reference", "rationale_tied_to_official_scheme"):
        if not isinstance(teacher.get(field), str) or not teacher[field].strip():
            raise ValueError(f"teacher approval is missing {field}")
    if teacher.get("visual_media_present_in_bound_candidate") is not False:
        raise ValueError("the bound candidate is text-only; any claimed visual media requires a new candidate artifact")
    setup = teacher.get("setup_figure_construction_marks_awarded")
    proof = teacher.get("proof_marks_awarded")
    total = teacher.get("total_marks_awarded")
    for name, value, maximum in (("setup", setup, 2.0), ("proof", proof, 3.0), ("total", total, 5.0)):
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0 or value > maximum:
            raise ValueError(f"teacher {name} score is outside official rubric bounds")
    if proof != 3 or total != setup + proof:
        raise ValueError("teacher point scores do not sum to a complete, rubric-bounded total")
    quote = teacher.get("proof_evidence_quote_verbatim")
    answer = release.jobs["pilot"][CASE_NAME]["answer"]
    if not isinstance(quote, str) or not quote.strip() or quote not in answer:
        raise ValueError("proof evidence must be a verbatim excerpt from the bound candidate")
    if teacher.get("decision") not in {"control_label_corrected", "nvidia_under_award", "source_candidate_invalid"}:
        raise ValueError("teacher must classify the adjudication outcome")
    if teacher["decision"] == "source_candidate_invalid":
        raise ValueError("invalid source candidate cannot pass the pilot gate")
    required_class = "control_label_corrected" if total == 3 else "nvidia_under_award"
    if teacher["decision"] != required_class:
        raise ValueError("teacher decision classification does not match the approved score")
    return float(total)


def revalidate(release: live.Release, approval_path: Path, root: Path = live.LIVE) -> dict[str, Any]:
    """Replay the 20 saved V7 responses and apply teacher score in memory only."""
    approval = json.loads(Path(approval_path).read_text(encoding="utf-8"))
    teacher_total = validate_teacher_decision(release, approval, root)
    original_done = live.completed(release, "pilot", live.route_root(release, root))
    revised = copy.copy(release)
    revised.jobs = dict(release.jobs)
    revised.jobs["pilot"] = dict(release.jobs["pilot"])
    revised.jobs["pilot"][CASE_NAME] = dict(release.jobs["pilot"][CASE_NAME], expected=teacher_total)
    report = live.pilot_report(revised, "pilot", original_done)
    return {
        "schema_version": SCHEMA_VERSION,
        "approval_sha256": prod.sha(Path(approval_path).read_bytes()),
        "snapshot": live.PIN,
        "replayed_saved_controls": len(original_done),
        "controls_expected": 20,
        "original_expected_marks": float(release.jobs["pilot"][CASE_NAME]["expected"]),
        "teacher_approved_marks": teacher_total,
        "nvidia_saved_marks": float(original_done[CASE_NAME]["grade"]["awarded_marks"]),
        "mismatches": report["mismatches"],
        "passed": bool(report["passed"]),
        "api_requests": 0,
        "historical_records_modified": False,
        "label_overlay_written": False,
    }


def write_template(path: Path = DECISION_PATH) -> Path:
    """Create a new, pending template without replacing prior approval records."""
    release = live.Release()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(make_template(release), f, ensure_ascii=False, indent=2)
        f.write("\n")
    return path
