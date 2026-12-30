"""Offline regression tests for versioned V7 source-span evidence transport."""
import copy
import json

import pytest

import auto_marker as marker
import ea465_live as live
import ea465_source_spans as source_spans
import ea465_vercel as gateway


V2 = "boundless_reasoning_low_v2_grouped_v2"
V3 = "boundless_reasoning_low_v3_spans_v1"


def _raw(evaluations):
    return {"choices": [{"message": {"content": json.dumps({
        "results": [{"question_id": "CASE_1", "evaluations": evaluations}]
    })}}]}


def test_source_spans_cover_immutable_answer_with_bounded_offsets():
    answer = "  **Given:** $x=1$\n\n" + "Long calculation " * 50 + "\nOption B: wrong attempt"
    blocks = source_spans.spans(answer)
    assert len({b["id"] for b in blocks}) == len(blocks)
    assert all(0 <= b["start"] < b["end"] <= len(answer) and
               b["text"] == answer[b["start"]:b["end"]] and
               len(b["text"]) <= source_spans.MAX_SPAN for b in blocks)
    assert "".join(b["text"] for b in blocks).replace(" ", "") in answer.replace(" ", "").replace("\n", "")


def test_v3_prompt_is_isolated_and_keeps_official_rubric():
    release = live.Release().routed("vercel", V3)
    old = live.Release().routed("vercel", V2)
    name = next(iter(release.jobs["pilot"]))
    v3 = release.prepare("pilot", name)[2]
    v2 = old.prepare("pilot", name)[2]
    prompt = v3["messages"][0]["content"]
    assert "evidence_id" in prompt and "[E0001]" in prompt
    assert "OFFICIAL MARKING SCHEME STEPS" in prompt
    assert "evidence_id" not in v2["messages"][0]["content"]
    assert live.receipt("pilot", name, release.prepare("pilot", name), release)["request"] != (
        live.receipt("pilot", name, old.prepare("pilot", name), old)["request"])
    assert live.route_root(release, live.LIVE) != live.route_root(old, live.LIVE)
    assert gateway.CAP == 4_500_000_000 and gateway.STOP_AT == 4_250_000_000


def test_reject_unknown_heading_direct_quote_and_cross_branch():
    answer = "Answer:\n### **(ii) (a) First work\nvalue = 7\n---\n**OR**\n---\n### **(ii) (b) Second work\nvalue = 9\n### **(iii) Third work"
    blocks = source_spans.spans(answer)
    item = [{"item": 0, "choice": "a"}]
    heading = next(x["id"] for x in blocks if x["text"] == "Answer:")
    wrong = next(x["id"] for x in blocks if x["text"] == "value = 9")
    good = next(x["id"] for x in blocks if x["text"] == "value = 7")
    for selected, message in (("E9999", "unknown"), (heading, "irrelevant"),
                              (wrong, "cross-branch")):
        with pytest.raises(ValueError, match=message):
            source_spans.resolve(_raw([{"item": 0, "evidence_id": selected}]), answer, item)
    with pytest.raises(ValueError, match="invalid source-span evidence field"):
        source_spans.resolve(_raw([{"item": 0, "evidence_id": good,
                                   "evidence": "value = 9"}]), answer, item)
    result = source_spans.resolve(_raw([{"item": 0, "evidence_id": good}]), answer, item)
    assert json.loads(result["choices"][0]["message"]["content"])["results"][0]["evaluations"][0]["evidence"] == "value = 7"


def test_v3_replays_saved_control_with_same_marks():
    name = "2022-science-s1-q1__full_correct"
    old = live.Release().routed("vercel", V2)
    new = live.Release().routed("vercel", V3)
    path = live.route_root(old, live.LIVE) / "pilot" / "completed" / (name + ".json")
    saved = json.loads(path.read_bytes())
    response = copy.deepcopy(saved["response"])
    parsed = json.loads(response["choices"][0]["message"]["content"])
    answer = new.prepare("pilot", name)[1]["answer"]
    for evaluation in parsed["results"][0]["evaluations"]:
        quote = evaluation.pop("evidence", None)
        evaluation["evidence_id"] = next((s["id"] for s in source_spans.spans(answer)
                                           if quote and quote in s["text"]), None)
    response["choices"][0]["message"]["content"] = json.dumps(parsed)
    status, grade = live.evaluate(new, "pilot", new.prepare("pilot", name), response,
                                  config=V3)
    assert status == "valid" and grade["awarded_marks"] == saved["grade"]["awarded_marks"]
    assert grade["source_span_version"] == source_spans.VERSION


def test_v2_pilot_and_approvals_do_not_complete_v3_gate(tmp_path):
    import shutil
    release = live.Release().routed("vercel", V3)
    source = live.route_root(release, live.LIVE)
    root = live.route_root(release, tmp_path)
    root.mkdir(parents=True)
    (root / ("pilot20-" + live.PILOT_SHA + ".json")).write_text(
        json.dumps(list(release.jobs["pilot"].values()), indent=2))
    shutil.copyfile(source / "teacher_approved_v1.json", root / "teacher_approved_v1.json")
    old = live.Release().routed("vercel", V2)
    old_root = live.route_root(old, tmp_path)
    shutil.copytree(live.route_root(old, live.LIVE) / "pilot" / "completed",
                    old_root / "pilot" / "completed")
    assert len(list((old_root / "pilot" / "completed").glob("*.json"))) == 20
    assert not list((root / "pilot" / "completed").glob("*.json"))
    with pytest.raises((ValueError, FileNotFoundError), match="pilot|diagnostic|completed"):
        live.require_pilot(release, tmp_path)


def test_all_current_checkpoints_and_evidence_failure_snapshots_offline():
    release = live.Release().routed("vercel", V2)
    root = live.route_root(release, live.LIVE)
    done = live.completed(release, "main", root)
    assert len(done) >= 150
    evidence = 0
    for name, record in done.items():
        answer = release.prepare("main", name)[1]["answer"]
        for evaluation in json.loads(record["response"]["choices"][0]["message"]["content"])["results"][0]["evaluations"]:
            quote = evaluation.get("evidence")
            if quote:
                evidence += 1
                assert quote in answer
    assert evidence >= 846
    failed = [(key.split("/")[-1], row) for key, row in gateway.load_budget().items()
              if row.get("phase") == "main" and row.get("reason") == "unmatched evidence"
              and key.split("/")[1] == V2
              and row.get("recovery", {}).get("method") != "unique_markdown_bold_span_v1"]
    assert len(failed) == 26
    formatted = []
    for name, row in failed:
        response_path = root / "main" / "responses" / (name + ".json")
        assert response_path.is_file()
        response = json.loads(response_path.read_bytes())
        answer = release.prepare("main", name)[1]["answer"]
        invalid = [e["evidence"] for e in json.loads(
            response["choices"][0]["message"]["content"])["results"][0]["evaluations"]
            if e.get("evidence") and e["evidence"] not in answer]
        if invalid and all(gateway.unique_format_span(answer, q) for q in invalid):
            formatted.append(name)
    assert gateway.FORMAT_RECOVERY_CASES <= set(formatted)
    assert len(formatted) == 5  # The fifth remains manual review, not a grade.
