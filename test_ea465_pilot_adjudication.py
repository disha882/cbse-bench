import json
from types import SimpleNamespace

import pytest

import ea465_pilot_adjudication as adjudication


def approved_decision(total=3.0):
    return {
        "schema_version": adjudication.SCHEMA_VERSION,
        "status": "approved",
        "binding": {"test": "bound"},
        "teacher_decision": {
            "approved": True,
            "teacher_name": "Teacher Example",
            "teacher_role_or_qualification": "Mathematics teacher",
            "decision_date": "2026-12-21",
            "signature_or_approval_reference": "TEST-SIGNATURE",
            "visual_media_present_in_bound_candidate": False,
            "setup_figure_construction_marks_awarded": total - 3,
            "proof_marks_awarded": 3,
            "total_marks_awarded": total,
            "proof_evidence_quote_verbatim": "triangle ADE ~ triangle ABC",
            "rationale_tied_to_official_scheme": "Award the setup block according to the stated marking point.",
            "decision": "control_label_corrected" if total == 3 else "nvidia_under_award",
        },
    }


def fake_release():
    jobs = {}
    rows = {}
    for i in range(20):
        name = adjudication.CASE_NAME if i == 0 else f"control-{i}"
        expected = 5.0 if i == 0 else 2.0
        jobs[name] = {"expected": expected}
        rows[name] = {"status": "valid", "grade": {"awarded_marks": 3.0 if i == 0 else expected}}
    jobs[adjudication.CASE_NAME]["question_id"] = adjudication.CASE_QID
    jobs[adjudication.CASE_NAME]["answer"] = "Proof: triangle ADE ~ triangle ABC."
    return SimpleNamespace(provider="nvidia", jobs={"pilot": jobs}), rows


def test_teacher_decision_rejects_pending_or_unbound_approval(monkeypatch):
    release, _ = fake_release()
    monkeypatch.setattr(adjudication, "case_binding", lambda *_: {"test": "bound"})
    pending = approved_decision()
    pending["status"] = "awaiting_teacher"
    with pytest.raises(ValueError, match="not an approved"):
        adjudication.validate_teacher_decision(release, pending)
    stale = approved_decision()
    stale["binding"] = {"test": "other"}
    with pytest.raises(ValueError, match="stale"):
        adjudication.validate_teacher_decision(release, stale)


def test_teacher_decision_requires_verbatim_evidence_and_bounded_marks(monkeypatch):
    release, _ = fake_release()
    monkeypatch.setattr(adjudication, "case_binding", lambda *_: {"test": "bound"})
    bad = approved_decision()
    bad["teacher_decision"]["proof_evidence_quote_verbatim"] = "not in candidate"
    with pytest.raises(ValueError, match="verbatim"):
        adjudication.validate_teacher_decision(release, bad)
    bad = approved_decision(6.0)
    with pytest.raises(ValueError, match="bounds"):
        adjudication.validate_teacher_decision(release, bad)
    bad = approved_decision()
    bad["teacher_decision"]["visual_media_present_in_bound_candidate"] = True
    with pytest.raises(ValueError, match="text-only"):
        adjudication.validate_teacher_decision(release, bad)


@pytest.mark.parametrize("teacher_total,expected_pass", [(3.0, True), (4.0, False), (5.0, False)])
def test_offline_revalidation_never_relabels_to_force_a_pass(tmp_path, monkeypatch,
                                                             teacher_total, expected_pass):
    release, saved = fake_release()
    monkeypatch.setattr(adjudication, "case_binding", lambda *_: {"test": "bound"})
    monkeypatch.setattr(adjudication.live, "completed", lambda *_args: saved)
    monkeypatch.setattr(adjudication.live, "pilot_report",
                        lambda rel, mode, done: {
                            "passed": all(done[name]["grade"]["awarded_marks"] == job["expected"]
                                           for name, job in rel.jobs["pilot"].items()),
                            "mismatches": [name for name, job in rel.jobs["pilot"].items()
                                           if done[name]["grade"]["awarded_marks"] != job["expected"]],
                        })
    path = tmp_path / "teacher_decision.json"
    path.write_text(json.dumps(approved_decision(teacher_total)), encoding="utf-8")
    result = adjudication.revalidate(release, path, tmp_path)
    assert result["passed"] is expected_pass
    assert result["replayed_saved_controls"] == result["controls_expected"] == 20
    assert result["api_requests"] == 0
    assert result["historical_records_modified"] is False
    assert result["label_overlay_written"] is False
