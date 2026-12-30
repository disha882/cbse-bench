import json

import pytest

import ea465_groq_qwen as qwen
from ea465_candidates import IDENTITIES
from ea465_objective import objective
from ea465_live import Release


def test_candidate_model_is_not_a_benchmark_candidate():
    assert qwen.MODEL not in {model_id for routes in IDENTITIES.values() for model_id in routes.values()}


def test_request_uses_only_documented_qwen_controls_and_strict_schema():
    body = qwen.request_body("grade this", 1536)
    assert body["model"] == qwen.MODEL
    assert body["temperature"] == 0
    assert body["max_completion_tokens"] == 1536
    assert body["reasoning_effort"] == "none"
    assert body["reasoning_format"] == "hidden"
    assert body["response_format"]["json_schema"]["strict"] is True
    required = body["response_format"]["json_schema"]["schema"]["properties"]["results"]
    item = required["items"]["properties"]["evaluations"]["items"]
    assert {"attempted", "evidence", "reason"}.issubset(item["properties"])
    assert "max_tokens" not in body


def test_adaptive_cap_uses_transmitted_prompt_and_rubric_size():
    cap_small, estimate_small = qwen.adaptive_cap("x" * 1000, item_count=5)
    cap_large_rubric, _ = qwen.adaptive_cap("x" * 1000, item_count=30)
    assert cap_small == 1536
    assert cap_large_rubric == 2048
    assert estimate_small == 250 + 1536
    assert qwen.adaptive_cap("x" * 28000, item_count=30) == (None, None)
    assert qwen.adaptive_cap("x", ceiling=1536, item_count=30) == (1536, 1537)


def response(content, *, model=qwen.MODEL, finish="stop"):
    return {"model": model, "choices": [{"finish_reason": finish,
            "message": {"content": content}}]}


def content(*, evidence="valid working", attempted=True, qid="CASE_1"):
    return json.dumps({"results": [{"question_id": qid, "evaluations": [
        {"item": 0, "awarded": True, "awarded_marks": 1, "attempted": attempted,
         "evidence": evidence, "reason": "The required step is shown."}
    ]}]})


def test_strict_response_acceptance_and_evidence_validation():
    items = [{"item": 0, "marks": 1, "kind": "step"}]
    result = qwen.validate_response(response(content()), "CASE_1", items, "valid working")
    assert result[0]["awarded"] is True
    with pytest.raises(ValueError, match="unmatched_verbatim_evidence"):
        qwen.validate_response(response(content(evidence="invented")), "CASE_1", items, "valid working")
    with pytest.raises(ValueError, match="missing_attempt_evidence"):
        qwen.validate_response(response(content(evidence=None)), "CASE_1", items, "valid working")


@pytest.mark.parametrize("bad", [
    response("not json"),
    response(content(qid="wrong")),
    response(content(), finish="length"),
    response(content(), model="wrong/model"),
    {"model": qwen.MODEL, "choices": [], "error": "upstream failure"},
])
def test_rejects_malformed_truncated_wrong_identity_and_failed_responses(bad):
    with pytest.raises(ValueError):
        qwen.validate_response(bad, "CASE_1", [{"item": 0, "marks": 1, "kind": "step"}], "valid working")


def test_pilot_uses_twenty_verified_non_disputed_controls():
    release = Release()
    routed = release.routed("groq")
    pilot = list(routed.jobs["pilot"].values())
    assert len(pilot) == 20
    assert all(x["teacher_verified"] and x["label_status"] == "verified" for x in pilot)
    assert not {x["question_id"] for x in pilot} & {"2022-maths-s3-q12", "2023-maths-s1-q32"}
    assert len({x["case"] for x in pilot}) == 20
    assert all(not objective(routed.audit.questions[x["question_id"]],
                             routed.audit.schemes[x["question_id"]]) for x in pilot)
    assert all(routed.prepare("pilot", x["case"])[2]["model"] == qwen.MODEL for x in pilot)


def test_existing_v7_counts_and_heldout_queue_remain_pinned():
    release = Release().routed("groq")
    assert len(release.jobs["main"]) == 8560
    assert len(release.jobs["heldout"]) == 2391
    assert len(release.deferred["main"]) + len(release.deferred["heldout"]) == 2
