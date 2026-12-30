"""Offline V3 production-readiness tests: review gate, prompt fit, spans, queue."""
import copy
import json
import shutil

import pytest

import ea465_live as live
import ea465_source_spans as source_spans
import ea465_vercel as gateway

V2 = "boundless_reasoning_low_v2_grouped_v2"
V3 = "boundless_reasoning_low_v3_spans_v1"


@pytest.fixture(scope="module")
def v3_release():
    return live.Release().routed("vercel", V3)


@pytest.fixture(scope="module")
def v3_done(v3_release):
    return live.completed(v3_release, "pilot", live.route_root(v3_release, live.LIVE))


def _fake_root(tmp_path, source_root):
    shutil.copyfile(source_root / "teacher_approved_v1.json",
                    tmp_path / "teacher_approved_v1.json")
    return tmp_path


def _complete_template(release, root, done):
    pack = gateway.v3_review_pack(release, root, done)
    forms = gateway.v3_review_template(pack)
    for name, record in forms.items():
        record["approved_marks"] = record["awarded_marks"]
        record["approved_review_status"] = "manual_review"
        record["teacher"] = "Independent Teacher"
        record["rationale"] = "Reviewed the candidate work, scheme, evidence and review flag."
        record["approval_reference"] = "OFFLINE-TEST-" + name
    return forms


def test_v3_review_pack_contains_all_required_teacher_material(v3_release, v3_done, tmp_path):
    source_root = live.route_root(v3_release, live.LIVE)
    root = _fake_root(tmp_path, source_root)
    pack = gateway.v3_review_pack(v3_release, root, v3_done)
    assert set(pack) == gateway.V3_REVIEW_CONTROLS
    for name, record in pack.items():
        job = v3_release.jobs["pilot"][name]
        row = v3_done[name]
        assert record["question"] == v3_release.audit.questions[job["question_id"]]
        assert record["official_marking_scheme"] == v3_release.audit.schemes[job["question_id"]]
        assert record["candidate_answer"] == v3_release.prepare("pilot", name)[1]["answer"]
        assert record["control_sha256"] == gateway.prod.digest(job)
        assert record["response_sha256"] == gateway.prod.digest(row["response"])
        assert record["awarded_marks"] == row["grade"]["awarded_marks"]
        assert record["expected_marks"] == (3 if name == "2022-maths-s3-q12__full_correct"
                                            else 4 if name == "2023-maths-s1-q32__full_correct"
                                            else 0.0)
        assert record["grade_status"] == "manual_review"
        assert record["review_status"] == "manual_review"
        assert record["resolved_evidence"]
        assert any(item["requires_review"] for item in record["resolved_evidence"])
        assert record["review_rationale"]["flagged_items"]
        for item in record["resolved_evidence"]:
            if item["evidence_id"]:
                assert item["resolved_evidence"] in record["candidate_answer"]
                assert record["candidate_answer"][item["evidence_start"]:item["evidence_end"]] == (
                    item["resolved_evidence"])


def test_v3_review_template_is_blank_and_never_auto_approves(v3_release, v3_done, tmp_path):
    source_root = live.route_root(v3_release, live.LIVE)
    root = _fake_root(tmp_path, source_root)
    pack = gateway.v3_review_pack(v3_release, root, v3_done)
    template = gateway.v3_review_template(pack)
    assert set(template) == gateway.V3_REVIEW_CONTROLS
    for record in template.values():
        assert record["approved_marks"] is None
        assert record["approved_review_status"] == ""
        assert record["teacher"] == ""
        assert record["rationale"] == ""
        assert record["approval_reference"] == ""
    # Copying the blank template as the approved file must not pass the gate.
    (root / gateway.V3_REVIEW_APPROVED).write_bytes(
        json.dumps(template, indent=2, sort_keys=True).encode())
    report = gateway.adjudicated_report(v3_release, root, v3_done)
    assert report["passed"] is False
    assert set(report["mismatches"]) == gateway.V3_REVIEW_CONTROLS


def test_v3_gate_requires_manual_review_approval_file(v3_release, v3_done, tmp_path):
    source_root = live.route_root(v3_release, live.LIVE)
    root = _fake_root(tmp_path, source_root)
    with pytest.raises(ValueError, match="teacher_review_approved_v1.json is missing"):
        gateway.adjudicated_report(v3_release, root, v3_done)


def test_v3_gate_accepts_complete_teacher_adjudication_without_mutating_grades(
        v3_release, v3_done, tmp_path):
    source_root = live.route_root(v3_release, live.LIVE)
    root = _fake_root(tmp_path, source_root)
    before = copy.deepcopy(v3_done)
    forms = _complete_template(v3_release, root, v3_done)
    (root / gateway.V3_REVIEW_APPROVED).write_bytes(
        json.dumps(forms, indent=2, sort_keys=True).encode())
    report = gateway.adjudicated_report(v3_release, root, v3_done)
    assert report == {"passed": True, "mismatches": []}
    assert v3_done == before
    for name in gateway.V3_REVIEW_CONTROLS:
        assert v3_done[name]["status"] == "manual_review"
        assert v3_done[name]["grade"]["review_status"] == "manual_review"


@pytest.mark.parametrize("field,value", [
    ("approved_marks", 2.5),
    ("approved_review_status", "valid"),
    ("control_sha256", "0" * 64),
    ("response_sha256", "0" * 64),
    ("teacher", "   "),
    ("rationale", ""),
    ("approval_reference", ""),
])
def test_v3_gate_rejects_incomplete_or_conflicting_teacher_decisions(
        v3_release, v3_done, tmp_path, field, value):
    source_root = live.route_root(v3_release, live.LIVE)
    root = _fake_root(tmp_path, source_root)
    forms = _complete_template(v3_release, root, v3_done)
    name = "2022-maths-s3-q12__full_correct"
    forms[name][field] = value
    (root / gateway.V3_REVIEW_APPROVED).write_bytes(
        json.dumps(forms, indent=2, sort_keys=True).encode())
    report = gateway.adjudicated_report(v3_release, root, v3_done)
    assert report["passed"] is False
    assert name in report["mismatches"]
    assert report["mismatches"] == [name]


def test_v2_pilot_gate_is_not_changed_by_v3_review_gate():
    release = live.Release().routed("vercel", V2)
    root = live.route_root(release, live.LIVE)
    done = live.completed(release, "pilot", root)
    report = gateway.adjudicated_report(release, root, done)
    assert report["passed"] is True


def test_v3_prompt_fits_budget_without_dropping_oversized_answer_content(v3_release):
    name = "gpt-oss-120b__2023-sst-s4-q30"
    prepared = v3_release.prepare("main", name)
    job = v3_release.jobs["main"][name]
    answer = prepared[1]["answer"]
    scheme = v3_release.audit.schemes[job["question_id"]]
    body = prepared[2]
    prompt = body["messages"][0]["content"]
    assert len(prompt) // 4 + body["max_tokens"] <= live.LIMITS["tpm"]
    assert body["max_tokens"] in gateway.prod.FRESH_OUTPUT_CAPS
    assert body["max_tokens"] <= job["output_cap"]
    for block in source_spans.spans(answer):
        assert f'[{block["id"]}] {block["text"]}' in prompt
    assert v3_release.audit.questions[job["question_id"]]["question"] in prompt
    assert scheme["marking_scheme"][0]["step"][:40] in prompt
    assert "evidence_id" in prompt


def test_adversarial_math_and_or_branch_span_selection():
    answer = ("Given $x = 1$\n"
              "$$\\frac{a^2 + b^2}{2} = 7$$\n"
              "### **(ii) (a) First branch\n"
              "tan30 = h/(x+y) = 1/sqrt3\n"
              "---\n**OR**\n---\n"
              "### **(ii) (b) Second branch\n"
              "value = 9\n")
    blocks = source_spans.spans(answer)
    by_text = {b["text"]: b for b in blocks}
    math = by_text["$$\\frac{a^2 + b^2}{2} = 7$$"]
    assert answer[math["start"]:math["end"]] == math["text"]
    first = by_text["tan30 = h/(x+y) = 1/sqrt3"]
    second = by_text["value = 9"]
    or_span = next(b for b in blocks if b["text"] == "**OR**")
    no_branch = [{"item": 0, "choice": ""}]
    branch_a = [{"item": 0, "choice": "a"}]
    for raw, item, message in (
            (_raw_span("E9999"), branch_a, "unknown"),
            (_raw_span(or_span["id"]), branch_a, "irrelevant"),
            (_raw_span(second["id"]), branch_a, "cross-branch"),
            (_raw_span(math["id"], extra={"evidence": "x = 2"}), branch_a,
             "invalid source-span evidence field")):
        with pytest.raises(ValueError, match=message):
            source_spans.resolve(raw, answer, item)
    resolved = source_spans.resolve(_raw_span(math["id"]), answer, no_branch)
    evidence = json.loads(resolved["choices"][0]["message"]["content"])[
        "results"][0]["evaluations"][0]["evidence"]
    assert evidence == "$$\\frac{a^2 + b^2}{2} = 7$$"
    resolved = source_spans.resolve(_raw_span(first["id"]), answer, branch_a)
    evidence = json.loads(resolved["choices"][0]["message"]["content"])[
        "results"][0]["evaluations"][0]["evidence"]
    assert evidence == "tan30 = h/(x+y) = 1/sqrt3"


def _raw_span(evidence_id, extra=None):
    evaluation = {"item": 0, "evidence_id": evidence_id, "awarded": True}
    if extra:
        evaluation.update(extra)
    return {"choices": [{"message": {"content": json.dumps({"results": [
        {"question_id": "CASE_1", "evaluations": [evaluation]}]})}}]}


def test_v3_queue_deduplicates_v2_and_excludes_2026_from_main():
    v3 = live.Release().routed("vercel", V3)
    v2 = live.Release().routed("vercel", V2)
    done_v3 = live.merged(v3, "main", live.LIVE)
    done_v2 = live.merged(v2, "main", live.LIVE)
    assert set(done_v3) == set(done_v2)
    assert len(done_v3) >= 150
    assert not (live.route_root(v3, live.LIVE) / "main" / "completed").exists()
    assert all(year != "2026" for year in
               (name.split("__")[1].split("-")[0] for name in v3.jobs["main"]))
    assert all(name.split("__")[1].startswith("2026-") for name in v3.jobs["heldout"])
    assert len(v3.jobs["heldout"]) == 2391
    assert set(v3.jobs["main"]).isdisjoint(v3.jobs["heldout"])
