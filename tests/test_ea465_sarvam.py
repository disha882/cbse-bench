"""Offline unit tests for Sarvam AI GLM 5.3 Flash V3 integration."""
import io
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import auto_marker as marker
import ea465_live as live
import ea465_sarvam as sarvam
import ea465_source_spans as source_spans


def _sample_body(max_tokens=1024):
    return sarvam.payload({
        "messages": [{"role": "user", "content": "Grade this answer."}],
        "max_tokens": max_tokens,
    })


def test_payload_only_sends_verified_parameters():
    raw = {
        "model": "wrong-model",
        "messages": [{"role": "user", "content": "hello"}],
        "temperature": 0.7,
        "max_tokens": 2048,
        "response_format": {"type": "json_object"},
        "reasoning_effort": "high",
        "chat_template_kwargs": {"clear_thinking": True},
        "providerOptions": {"gateway": {"only": ["boundless"]}},
    }
    out = sarvam.payload(raw)
    assert set(out.keys()) == sarvam.ALLOWED_PAYLOAD_KEYS
    assert out["model"] == "glm5.3-flash"
    assert out["temperature"] == 0
    assert out["reasoning_effort"] == "low"
    assert "chat_template_kwargs" not in out
    assert "providerOptions" not in out


def test_config_sha_and_endpoint():
    assert sarvam.URL == "https://api.sarvam.ai/v2/chat/completions"
    assert sarvam.CONFIG_VERSION == "sarvam_reasoning_low_v3_spans_v1"
    assert len(sarvam.CONFIG_SHA) == 64


def test_reasoning_tokens_not_double_counted():
    resp = {
        "model": sarvam.MODEL,
        "usage": {
            "prompt_tokens": 1000,
            "completion_tokens": 500,
            "total_tokens": 1500,
            "completion_tokens_details": {"reasoning_tokens": 300},
        },
    }
    usage = sarvam.extract_token_usage(resp, max_tokens=2048)
    assert usage["completion_tokens"] == 500
    assert usage["reasoning_tokens"] == 300
    assert usage["total_tokens"] == 1500
    # 1000 * 13_500 + 500 * 45_000 = 13_500_000 + 22_500_000 = 36_000_000 nINR
    assert sarvam.usage_cost_ninr(resp, include_gst=False) == 36_000_000


def test_cached_input_tokens_billed_at_cached_rate():
    resp = {
        "model": sarvam.MODEL,
        "usage": {
            "prompt_tokens": 1000,
            "completion_tokens": 100,
            "total_tokens": 1100,
            "prompt_tokens_details": {"cached_tokens": 600},
        },
    }
    # uncached=400 * 13_500 = 5_400_000
    # cached=600 * 2_500 = 1_500_000
    # output=100 * 45_000 = 4_500_000
    assert sarvam.usage_cost_ninr(resp, include_gst=False) == 11_400_000


def test_ambiguous_reasoning_token_accounting_raises():
    resp = {
        "model": sarvam.MODEL,
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "total_tokens": 180,  # 100 + 50 + 30 double-counted
            "completion_tokens_details": {"reasoning_tokens": 30},
        },
    }
    with pytest.raises(ValueError, match="ambiguous reasoning token accounting"):
        sarvam.extract_token_usage(resp)


def test_reasoning_exceeding_completion_raises():
    resp = {
        "model": sarvam.MODEL,
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "total_tokens": 150,
            "completion_tokens_details": {"reasoning_tokens": 60},
        },
    }
    with pytest.raises(ValueError, match="exceeds completion_tokens"):
        sarvam.extract_token_usage(resp)


def test_budget_ledger_reservations_and_hard_cap(tmp_path):
    budget_file = tmp_path / "sarvam_budget.json"
    cap = 5_000_000_000  # ₹5.00
    sarvam.reserve_persisted("t1", 3_000_000_000, path=budget_file,
                             cap_ninr=cap, stop_at_ninr=cap)
    # Parallel unresolved reservation blocked.
    with pytest.raises(ValueError, match="unresolved in-flight"):
        sarvam.reserve_persisted("t2", 1_000_000_000, path=budget_file,
                                 cap_ninr=cap, stop_at_ninr=cap)
    # Settle t1.
    sarvam.update_ledger("t1", path=budget_file, state="settled", amount_ninr=2_500_000_000)
    # Next reservation exceeding ₹5.00 cap blocked.
    with pytest.raises(ValueError, match="hard budget cap"):
        sarvam.reserve_persisted("t2", 2_600_000_000, path=budget_file,
                                 cap_ninr=cap, stop_at_ninr=cap)
    # Within cap succeeds.
    sarvam.reserve_persisted("t2", 2_000_000_000, path=budget_file,
                             cap_ninr=cap, stop_at_ninr=cap)
    summary = sarvam.budget_summary(path=budget_file, cap_ninr=cap, stop_at_ninr=cap)
    assert summary["currency"] == "INR"
    assert summary["spent_inr"] == 2.5
    assert summary["held_inr"] == 2.0
    assert summary["remaining_inr"] == 0.5


def test_send_halts_immediately_on_401_402_403():
    for code in (401, 402, 403):
        calls = []

        class FakeResp:
            status = code

            def read(self):
                return b'{"error":"secret_echo_should_not_leak"}'

            def getheader(self, name):
                return None

        class FakeConn:
            def request(self, method, path, body, headers):
                calls.append((method, path))

            def getresponse(self):
                return FakeResp()

            def close(self):
                pass

        with pytest.raises(sarvam.SarvamPermanentError, match=f"HTTP {code}") as exc_info:
            sarvam.send(_sample_body(), "dummy-test-key", max_retries=3,
                        sleeper=lambda _: None, connection_factory=FakeConn)
        assert len(calls) == 1
        assert "dummy-test-key" not in str(exc_info.value)


def test_send_retries_429_and_succeeds():
    attempts = {"n": 0}
    sleeps = []

    class FakeResp:
        def __init__(self, status, data, retry_after=None):
            self.status = status
            self._data = data
            self._ra = retry_after

        def read(self):
            return self._data

        def getheader(self, name):
            return self._ra if name == "Retry-After" else None

    class FakeConn:
        def request(self, method, path, body, headers):
            attempts["n"] += 1

        def getresponse(self):
            if attempts["n"] == 1:
                return FakeResp(429, b"{}", retry_after="1")
            return FakeResp(200, json.dumps({"model": sarvam.MODEL, "choices": []}).encode())

        def close(self):
            pass

    out = sarvam.send(_sample_body(), "dummy-test-key", max_retries=2,
                      sleeper=sleeps.append, connection_factory=FakeConn)
    assert out["model"] == sarvam.MODEL
    assert attempts["n"] == 2
    assert sleeps == [1.0]


def test_rate_limiter_enforces_spacing():
    now = {"t": 0.0}
    slept = []

    def clock():
        return now["t"]

    def sleeper(dt):
        slept.append(dt)
        now["t"] += dt

    lim = sarvam.RateLimiter(rpm=60, clock=clock, sleeper=sleeper)
    lim.wait()
    now["t"] += 0.25
    lim.wait()
    assert len(slept) == 1
    assert abs(slept[0] - 0.75) < 1e-6


def test_compare_pilot_metrics():
    jobs = {
        "c1": {"expected": 2.0, "answer": "CH4 is methane."},
        "c2": {"expected": 3.0, "answer": "Force equals mass times acceleration."},
    }
    sarvam_done = {
        "c1": {
            "status": "valid",
            "latency_s": 1.2,
            "grade": {
                "awarded_marks": 2.0,
                "per_step_evaluation": [{"evidence": "CH4 is methane."}],
            },
            "response": {
                "usage": {"prompt_tokens": 1000, "completion_tokens": 200, "total_tokens": 1200}
            },
        },
        "c2": {
            "status": "valid",
            "latency_s": 2.4,
            "grade": {
                "awarded_marks": 2.0,
                "per_step_evaluation": [{"evidence": "not in answer"}],
            },
            "response": {
                "usage": {"prompt_tokens": 1000, "completion_tokens": 200, "total_tokens": 1200}
            },
        },
    }
    glm_done = {
        "c1": {"grade": {"awarded_marks": 2.0}},
        "c2": {"grade": {"awarded_marks": 3.0}},
    }
    report = sarvam.compare_pilot(sarvam_done, jobs, glm_done=glm_done)
    assert report["completed"] == 2
    assert report["exact_agreement"] == 0.5
    assert report["within_one_agreement"] == 1.0
    assert report["mae"] == 0.5
    assert report["evidence_validity"] == 0.5
    assert report["latency_mean_s"] == 1.8
    assert report["total_cost_inr_excl_gst"] == 0.045
    assert report["cases"][1]["glm_vercel_awarded"] == 3.0


def test_release_routes_sarvam_prepare_receipt_and_evaluate():
    release = live.Release().routed("sarvam", sarvam.CONFIG_VERSION)
    assert live.route_root(release, Path("/tmp/live")) == Path(
        f"/tmp/live/sarvam/{sarvam.CONFIG_VERSION}"
    )
    first_name = next(iter(release.jobs["pilot"]))
    prepared = release.prepare("pilot", first_name)
    x, a, body, _ = prepared
    assert body["model"] == sarvam.MODEL
    assert body["reasoning_effort"] == "low"
    assert "candidate_answer_spans" in body["messages"][0]["content"]
    assert "chat_template_kwargs" not in body
    assert "providerOptions" not in body

    rec = live.receipt("pilot", first_name, prepared, release=release)
    assert rec["config_version"] == sarvam.CONFIG_VERSION
    assert rec["judge"] == sarvam.MODEL

    # Build a valid synthetic source-span response using actual spans.
    items = marker.build_items(release.audit.schemes[x["question_id"]])
    spans = source_spans.spans(a["answer"])
    evals = [
        {
            "item": int(it["item"]),
            "awarded": True,
            "awarded_marks": it["marks"],
            "attempted": True,
            "evidence_id": spans[0]["id"],
            "reason": "matches marking scheme",
        }
        for it in items
    ]
    raw_content = json.dumps({"results": [{"question_id": "CASE_1", "evaluations": evals}]})
    fake_resp = {
        "model": sarvam.MODEL,
        "choices": [{"finish_reason": "stop", "message": {"content": raw_content}}],
        "usage": {
            "prompt_tokens": 500,
            "completion_tokens": 120,
            "total_tokens": 620,
            "completion_tokens_details": {"reasoning_tokens": 40},
        },
    }
    status, grade = live.evaluate(release, "pilot", prepared, fake_resp)
    assert status in ("valid", "manual_review")
    assert grade["judge_provider"] == "sarvam"
    assert grade["judge_prompt_version"] == sarvam.PROMPT_VERSION


def test_local_answers_loader_separates_splits(tmp_path):
    release = live.Release()
    main_qid = next(iter(release.audit.ids["expanded"]))
    held_qid = next(iter(release.audit.ids["heldout"]))
    ans_file = tmp_path / "answers.jsonl"
    ans_file.write_text(
        "\n".join([
            json.dumps({"question_id": main_qid, "status": "failed", "answer": ""}),
            json.dumps({"question_id": main_qid, "status": "success", "answer": "Valid answer text."}),
            json.dumps({"question_id": held_qid, "status": "success", "answer": "Heldout answer."}),
        ]),
        encoding="utf-8",
    )
    loaded = sarvam.load_local_answers(ans_file)
    assert loaded[main_qid]["status"] == "success"
    res_main = sarvam.eligible_local_rubric_cases(ans_file, release.audit, split="main")
    assert res_main["counts"]["skipped_other_split"] == 1
    assert all(r["question_id"] in release.audit.ids["expanded"] for r in res_main["eligible"])
    res_held = sarvam.eligible_local_rubric_cases(ans_file, release.audit, split="heldout")
    assert res_held["counts"]["skipped_other_split"] == 1
    assert all(r["question_id"] in release.audit.ids["heldout"] for r in res_held["eligible"])


def test_load_local_answers_ignores_incomplete_trailing_line(tmp_path):
    ans_file = tmp_path / "answers.jsonl"
    ans_file.write_text(
        '{"question_id":"q1","status":"success","answer":"Complete"}\n'
        '{"question_id":"q2","status":"success","answer":"Truncated mid-wr',
        encoding="utf-8",
    )
    loaded = sarvam.load_local_answers(ans_file)
    assert list(loaded.keys()) == ["q1"]


def test_inspect_local_answers_skips_compatible_completed_grade(tmp_path):
    release = live.Release()
    from ea465_objective import objective

    rub_qid = next(q for q in sorted(release.audit.ids["expanded"])
                   if not objective({}, release.audit.schemes[q]))
    det_qid = next(q for q in sorted(release.audit.ids["expanded"])
                   if objective({}, release.audit.schemes[q]))
    ans_file = tmp_path / "answers.jsonl"
    ans_file.write_text(
        "\n".join([
            json.dumps({"question_id": rub_qid, "status": "success", "answer": "My written answer."}),
            json.dumps({"question_id": det_qid, "status": "success", "answer": "(a)"}),
        ]),
        encoding="utf-8",
    )
    info1 = sarvam.inspect_local_answers(ans_file, release.audit, split="main", base=tmp_path / "grades")
    assert info1["pending"]["rubric"] == 1
    assert info1["pending"]["deterministic"] == 1

    # Write a compatible rubric grade and ensure it is skipped on resume.
    qid, row, binding = info1["_rub_pending"][0]
    done_dir = Path(info1["out_root"]) / "completed"
    done_dir.mkdir(parents=True, exist_ok=True)
    (done_dir / f"{qid}.json").write_text(
        json.dumps({"binding": binding, "status": "valid", "grade": {"awarded_marks": 1.0}}),
        encoding="utf-8",
    )
    info2 = sarvam.inspect_local_answers(ans_file, release.audit, split="main", base=tmp_path / "grades")
    assert info2["completed"]["rubric"] == 1
    assert info2["pending"]["rubric"] == 0

    # If the candidate answer changes, the hash mismatches and it is re-queued.
    ans_file.write_text(
        "\n".join([
            json.dumps({"question_id": rub_qid, "status": "success", "answer": "Updated answer."}),
            json.dumps({"question_id": det_qid, "status": "success", "answer": "(a)"}),
        ]),
        encoding="utf-8",
    )
    info3 = sarvam.inspect_local_answers(ans_file, release.audit, split="main", base=tmp_path / "grades")
    assert info3["completed"]["rubric"] == 0
    assert info3["pending"]["rubric"] == 1


def test_grade_local_deterministic_with_real_gemma_answers_and_resume(tmp_path):
    """Integration test using actual local gemma4:26b answers and frozen schemes."""
    real_ans = Path("data/runs/local-gemma4-26b/det126_default/answers.jsonl")
    if not real_ans.is_file():
        pytest.skip("real det126_default answers.jsonl not present")

    release = live.Release()
    # Copy the first 10 real success objective records into tmp_path.
    rows = []
    for line in real_ans.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("status") == "success" and r.get("question_id") in release.audit.ids["expanded"]:
            rows.append(r)
            if len(rows) == 10:
                break
    assert len(rows) == 10

    subset_path = tmp_path / "real_det10.jsonl"
    subset_path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    grades_base = tmp_path / "grades"

    # First run: grades all 10 offline at ₹0.00.
    summary1 = sarvam.grade_local_deterministic(
        subset_path, release.audit, split="main", base=grades_base
    )
    assert summary1["graded_this_run"] == 10
    assert summary1["already_done"] == 0
    assert summary1["valid"] + summary1["manual_review"] == 10

    det_dir = Path(summary1["out_dir"])
    saved_files = sorted(det_dir.glob("*.json"))
    assert len(saved_files) == 10
    sample_rec = json.loads(saved_files[0].read_bytes())
    assert sample_rec["origin"] == "provisional_local"
    assert sample_rec["scoring_method"] == "deterministic"
    assert sample_rec["status"] in ("valid", "manual_review")

    # Second run (resume): skips all 10 compatible checkpoints.
    summary2 = sarvam.grade_local_deterministic(
        subset_path, release.audit, split="main", base=grades_base
    )
    assert summary2["graded_this_run"] == 0
    assert summary2["already_done"] == 10

    # Mutate 1 answer: only that 1 incompatible record is re-graded.
    rows[0]["answer"] = "Final Answer: (D)"
    subset_path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    summary3 = sarvam.grade_local_deterministic(
        subset_path, release.audit, split="main", base=grades_base
    )
    assert summary3["graded_this_run"] == 1
    assert summary3["already_done"] == 9


def test_real_rubric_answer_v3_span_and_v7_validator_roundtrip():
    """Verify V3 span resolution + V7 grouped-credit replay on a real local rubric answer."""
    real_rub = Path("data/runs/local-gemma4-26b/rubric40_default/answers.jsonl")
    if not real_rub.is_file():
        pytest.skip("real rubric40_default answers.jsonl not present")

    release = live.Release()
    row = json.loads(real_rub.read_text(encoding="utf-8").splitlines()[0])
    qid = row["question_id"]
    ans = row["answer"]
    q = release.audit.questions[qid]
    scheme = release.audit.schemes[qid]
    items = marker.build_items(scheme)
    cand = dict(question_id=qid, model_id=row.get("model_id", "gemma4:26b"),
                answer=ans, status="success")

    base_prompt = marker.build_batch_judge_prompt(
        [dict(question=q, scheme=scheme, candidate=cand, items=items)], revised=True
    )
    prompt_text = source_spans.prompt(base_prompt, ans)
    assert "<candidate_answer_spans>" in prompt_text

    spans = source_spans.spans(ans)
    evals = [
        {
            "item": int(it["item"]),
            "awarded": True,
            "awarded_marks": it["marks"],
            "attempted": True,
            "evidence_id": spans[0]["id"],
            "reason": "matches scheme",
        }
        for it in items
    ]
    fake_resp = {
        "model": sarvam.MODEL,
        "choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps({"results": [{"question_id": "CASE_1", "evaluations": evals}]})
        }}],
        "usage": {"prompt_tokens": 1200, "completion_tokens": 200, "total_tokens": 1400},
    }
    resolved = source_spans.resolve(fake_resp, ans, items)
    raw_content = resolved["choices"][0]["message"]["content"]
    ev = marker.parse_batch_judge_response(
        raw_content, ["CASE_1"], {"CASE_1": items}, grouped_credit=True
    )["CASE_1"]
    g = marker._ai_base_result(q, scheme, cand, sarvam.MODEL, False, sarvam.PROVIDER)
    g["judge_prompt_version"] = sarvam.PROMPT_VERSION
    g = marker._apply_ai_evaluation(g, scheme, ev, resolved["usage"], grouped_credit=True)
    g.update(batch_case_id="CASE_1", batch_question_ids=[qid], raw_judge_response=raw_content)
    if g["review_status"] != "manual_review":
        live.verify_grouped_credit_response(g, scheme, ans)


def test_http_403_followed_by_attempt_retry_and_settled_lock(tmp_path):
    budget_file = tmp_path / "budget.json"
    cap = 5_000_000_000
    base_ticket = f"{live.PIN}/{sarvam.CONFIG_VERSION}/pilot/2022-science-s1-q1__full_correct"

    # Attempt 1: HTTP 403 rejected_unbilled -> spent remains 0, ticket preserved.
    t1, a1, _ = sarvam.reserve_next_attempt(
        base_ticket, 300_000_000, path=budget_file, cap_ninr=cap, stop_at_ninr=cap,
        phase="pilot", name="2022-science-s1-q1__full_correct", request="req1",
    )
    assert t1 == f"{base_ticket}#attempt-1"
    assert a1 == 1
    sarvam.update_ledger(t1, path=budget_file, state=sarvam.REJECTED_UNBILLED,
                         amount_ninr=0, reserved_amount_ninr=300_000_000,
                         error="Sarvam permanent HTTP 403")
    s1 = sarvam.budget_summary(path=budget_file, cap_ninr=cap, stop_at_ninr=cap)
    assert s1["spent_inr"] == 0.0
    assert s1["held_inr"] == 0.0

    # Attempt 2: unique attempt ticket succeeds and settles.
    t2, a2, _ = sarvam.reserve_next_attempt(
        base_ticket, 300_000_000, path=budget_file, cap_ninr=cap, stop_at_ninr=cap,
        phase="pilot", name="2022-science-s1-q1__full_correct", request="req1",
    )
    assert t2 == f"{base_ticket}#attempt-2"
    assert a2 == 2
    sarvam.update_ledger(t2, path=budget_file, state="settled", amount_ninr=45_000_000)

    # Attempt 3 blocked because base_ticket is already settled (never double-counted).
    with pytest.raises(ValueError, match="already settled"):
        sarvam.reserve_next_attempt(
            base_ticket, 300_000_000, path=budget_file, cap_ninr=cap, stop_at_ninr=cap,
        )
    ledger = sarvam.load_budget(budget_file)
    assert t1 in ledger and t2 in ledger
    assert sarvam.budget_summary(path=budget_file, cap_ninr=cap, stop_at_ninr=cap)["spent_inr"] == 0.045


def test_reconcile_ledger_safe_refund_vs_refusal(tmp_path):
    budget_file = tmp_path / "budget.json"
    v7_root = tmp_path / "v7"
    fdir = v7_root / sarvam.PROVIDER / sarvam.CONFIG_VERSION / "pilot" / "failures"
    fdir.mkdir(parents=True)

    t_403 = f"{live.PIN}/{sarvam.CONFIG_VERSION}/pilot/case_403"
    t_billed = f"{live.PIN}/{sarvam.CONFIG_VERSION}/pilot/case_billed"
    (fdir / "case_403.json").write_text(
        json.dumps({"binding": {"request": "sha_403"}, "reason": "Sarvam permanent HTTP 403"}),
        encoding="utf-8",
    )
    (fdir / "case_billed.json").write_text(
        json.dumps({"binding": {"request": "sha_billed"}, "reason": "invalid json", "response": {"usage": {}}}),
        encoding="utf-8",
    )
    budget_file.write_text(json.dumps({
        t_403: {"state": "billed_failed", "amount_ninr": 307_199_430, "phase": "pilot",
                "name": "case_403", "request": "sha_403", "error": "Sarvam permanent HTTP 403"},
        t_billed: {"state": "billed_failed", "amount_ninr": 200_000_000, "phase": "pilot",
                   "name": "case_billed", "request": "sha_billed", "error": "invalid json"},
    }), encoding="utf-8")

    res = sarvam.reconcile_ledger(path=budget_file, live_root=v7_root, local_root=tmp_path / "loc")
    assert res["reconciled_count"] == 1
    assert res["kept_billed_count"] == 1
    ledger = sarvam.load_budget(budget_file)
    assert ledger[t_403]["state"] == sarvam.REJECTED_UNBILLED
    assert ledger[t_403]["amount_ninr"] == 0
    assert ledger[t_403]["original_reserved_ninr"] == 307_199_430
    assert ledger[t_billed]["state"] == sarvam.BILLED_FAILED
    assert ledger[t_billed]["amount_ninr"] == 200_000_000


def test_uncertain_terminal_holds_reservation_against_cap(tmp_path):
    budget_file = tmp_path / "budget.json"
    cap = 5_000_000_000
    base = "local/gemma4-26b/sarvam_reasoning_low_v3_spans_v1/main/q1"
    t1, _, _ = sarvam.reserve_next_attempt(base, 3_000_000_000, path=budget_file,
                                           cap_ninr=cap, stop_at_ninr=cap)
    sarvam.update_ledger(t1, path=budget_file, state=sarvam.UNCERTAIN_TERMINAL, error="timeout")
    # Held ₹3.00 remains counted against ₹5.00 cap; ₹2.50 retry exceeds cap.
    with pytest.raises(ValueError, match="hard budget cap"):
        sarvam.reserve_next_attempt(base, 2_500_000_000, path=budget_file,
                                    cap_ninr=cap, stop_at_ninr=cap)
    # ₹1.50 retry fits within remaining ₹2.00.
    t2, a2, _ = sarvam.reserve_next_attempt(base, 1_500_000_000, path=budget_file,
                                            cap_ninr=cap, stop_at_ninr=cap)
    assert a2 == 2
    assert t2 == f"{base}#attempt-2"


def test_live_evaluate_with_real_saved_sarvam_pilot_response():
    """End-to-end validation of a real saved Sarvam /v2/chat/completions response."""
    import copy
    real_fail = Path(
        f"data/grades/ea465_v7_live/{live.PIN}/sarvam/{sarvam.CONFIG_VERSION}"
        "/pilot/failures/2022-science-s1-q1__full_correct.attempt2.json"
    )
    if not real_fail.is_file():
        pytest.skip("real saved Sarvam pilot response not present")
    fobj = json.loads(real_fail.read_bytes())
    release = live.Release().routed("sarvam", sarvam.CONFIG_VERSION)
    name = "2022-science-s1-q1__full_correct"
    prepared = release.prepare("pilot", name)
    status, grade = live.evaluate(
        release, "pilot", prepared, copy.deepcopy(fobj["response"]),
        config=sarvam.CONFIG_VERSION,
    )
    assert status == "valid"
    assert grade["awarded_marks"] == 2.0
    assert grade["judge_provider"] == "sarvam"
    assert grade["judge_prompt_version"] == sarvam.PROMPT_VERSION


def test_reconcile_interrupted_reserved_and_recover_pilot_offline(tmp_path):
    real_fail = Path(
        f"data/grades/ea465_v7_live/{live.PIN}/sarvam/{sarvam.CONFIG_VERSION}"
        "/pilot/failures/2022-science-s1-q1__full_correct.attempt2.json"
    )
    if not real_fail.is_file():
        pytest.skip("real saved Sarvam pilot response not present")

    v7_root = tmp_path / "v7"
    pilot_root = v7_root / sarvam.PROVIDER / sarvam.CONFIG_VERSION / "pilot"
    (pilot_root / "failures").mkdir(parents=True)
    fobj = json.loads(real_fail.read_bytes())
    (pilot_root / "failures" / "2022-science-s1-q1__full_correct.attempt2.json").write_text(
        json.dumps(fobj), encoding="utf-8"
    )
    budget_file = tmp_path / "budget.json"
    t_ok = f"{live.PIN}/{sarvam.CONFIG_VERSION}/pilot/2022-science-s1-q1__full_correct#attempt-2"
    t_int = f"{live.PIN}/{sarvam.CONFIG_VERSION}/pilot/2023-sst-s2-q34__full_correct#attempt-1"
    budget_file.write_text(json.dumps({
        t_ok: {"state": sarvam.BILLED_FAILED, "amount_ninr": 23_932_170,
               "phase": "pilot", "name": "2022-science-s1-q1__full_correct",
               "error": "unknown gateway retry configuration"},
        t_int: {"state": "reserved", "amount_ninr": 336_892_950,
                "phase": "pilot", "name": "2023-sst-s2-q34__full_correct"},
    }), encoding="utf-8")

    rec = sarvam.reconcile_ledger(path=budget_file, live_root=v7_root, local_root=tmp_path / "loc")
    assert rec["interrupted_held_count"] == 1
    assert rec["summary"]["cap_inr"] == 5.0
    assert rec["summary"]["held_inr"] == 0.336893

    rep = sarvam.recover_pilot_failures(budget_path=budget_file, live_root=v7_root)
    assert rep["recovered_count"] == 1
    assert rep["still_failed_count"] == 0
    assert rep["summary"]["settled_count"] == 1

    # Second run is idempotent.
    rep2 = sarvam.recover_pilot_failures(budget_path=budget_file, live_root=v7_root)
    assert rep2["recovered_count"] == 0
    assert sarvam.CONSECUTIVE_REJECTION_LIMIT == 3
    assert sarvam.IDENTICAL_FAILURE_LIMIT == 3




