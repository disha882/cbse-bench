"""Offline unit & integration tests for ea465_local_vercel.py."""
import json
from pathlib import Path

import pytest

import auto_marker as marker
import ea465_live as live
import ea465_local_vercel as lv
from ea465_objective import objective
import ea465_sarvam as sarvam
import ea465_source_spans as source_spans
import ea465_vercel as gateway


def _fake_vercel_response(raw_content, prompt_tokens=1200, completion_tokens=200,
                           reasoning_tokens=40, cost_usd="0.00025"):
    return {
        "model": gateway.MODEL,
        "choices": [{"finish_reason": "stop", "message": {"content": raw_content}}],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
            "completion_tokens_details": {"reasoning_tokens": reasoning_tokens},
        },
        "provider_metadata": {
            "gateway": {
                "routing": {"finalProvider": "boundless", "fallbacksAvailable": []},
                "cost": cost_usd,
            }
        },
    }


def test_config_matches_official_v3_vercel():
    assert lv.V3_CONFIG == "boundless_reasoning_low_v3_spans_v1"
    assert lv.V3_CONFIG_SHA == gateway.CONFIG_SHA["boundless_reasoning_low_v3_spans_v1"]
    assert lv.PROMPT_VERSION == "auto_marker_v8_source_spans_v1"
    assert gateway.MODEL == "zai/glm-5.3-flash"


def test_reuses_existing_deterministic_grades_and_grades_new_ones(tmp_path):
    release = live.Release()
    obj_qids = [q for q in sorted(release.audit.ids["expanded"])
                if objective(release.audit.questions[q], release.audit.schemes[q])][:2]
    ans_file = tmp_path / "answers.jsonl"
    ans_file.write_text("\n".join([
        json.dumps({"question_id": obj_qids[0], "status": "success", "answer": "(a)"}),
        json.dumps({"question_id": obj_qids[1], "status": "success", "answer": "(b)"}),
        '{"question_id":"partial","status":"success","answer":"trun',  # incomplete trailing line
    ]), encoding="utf-8")

    # Pre-populate obj_qids[0] in Sarvam deterministic dir.
    sarvam_base = tmp_path / "sarvam"
    s_det = sarvam_base / "gemma4-26b" / "main" / "deterministic"
    s_det.mkdir(parents=True)
    b0 = sarvam._local_binding(obj_qids[0], "(a)", release.audit.schemes[obj_qids[0]], "main")
    (s_det / f"{obj_qids[0]}.json").write_text(
        json.dumps({"binding": b0, "status": "valid", "awarded_marks": 1}), encoding="utf-8"
    )

    vercel_base = tmp_path / "vercel"
    res = lv.grade_deterministic(ans_file, release.audit, split="main",
                                 base=vercel_base, sarvam_base=sarvam_base)
    assert res["reused_existing"] == 1
    assert res["graded_this_run"] == 1
    assert res["total_done"] == 2
    assert not (vercel_base / "gemma4-26b/main/deterministic" / f"{obj_qids[0]}.json").exists()
    assert (vercel_base / "gemma4-26b/main/deterministic" / f"{obj_qids[1]}.json").is_file()


def test_prepare_source_span_evaluate_and_manual_review_preservation(tmp_path):
    real_rub = Path("data/runs/local-gemma4-26b/rubric40_default/answers.jsonl")
    if not real_rub.is_file():
        pytest.skip("real rubric40_default answers.jsonl not present")

    release = live.Release()
    row = json.loads(real_rub.read_text(encoding="utf-8").splitlines()[0])
    qid = row["question_id"]
    ans = row["answer"]
    scheme = release.audit.schemes[qid]

    cand, items, body = lv.prepare_request(qid, ans, release.audit)
    assert body["model"] == "zai/glm-5.3-flash"
    assert body["reasoning_effort"] == "low"
    assert body["providerOptions"] == {"gateway": {"only": ["boundless"]}}
    assert "<candidate_answer_spans>" in body["messages"][0]["content"]

    spans = source_spans.spans(ans)
    evals = [{
        "item": int(it["item"]),
        "awarded": True,
        "awarded_marks": it["marks"],
        "attempted": True,
        "evidence_id": spans[0]["id"],
        "reason": "REVIEW: verify partial step",
    } for it in items]
    raw = json.dumps({"results": [{"question_id": "CASE_1", "evaluations": evals}]})
    resp = _fake_vercel_response(raw)
    binding = lv._vercel_binding(qid, ans, scheme, "main")

    status, g, cost_nd, _ = lv.evaluate_response(qid, cand, items, body, resp, release.audit, binding)
    assert status == "manual_review"
    assert g["origin"] == "provisional_local"
    assert g["judge_provider"] == "vercel"
    assert g["config_version"] == lv.V3_CONFIG
    assert cost_nd == 250_000

    # Save to manual_review/ and verify inspect_local skips it on resume.
    ans_file = tmp_path / "ans.jsonl"
    ans_file.write_text(json.dumps(row), encoding="utf-8")
    v_base = tmp_path / "vercel"
    mr_dir = v_base / "gemma4-26b/main/manual_review"
    mr_dir.mkdir(parents=True)
    (mr_dir / f"{qid}.json").write_text(
        json.dumps({"binding": binding, "status": "manual_review", "grade": g}), encoding="utf-8"
    )
    info = lv.inspect_local(ans_file, release.audit, split="main",
                            base=v_base, sarvam_base=tmp_path / "sarvam")
    assert info["vercel_rubric"]["manual_review"] == 1
    assert info["vercel_rubric"]["pending"] == 0


def test_recover_failures_offline_and_budget_settlement(tmp_path):
    release = live.Release()
    rub_qid = next(q for q in sorted(release.audit.ids["expanded"])
                   if not objective(release.audit.questions[q], release.audit.schemes[q]))
    ans = "Force equals mass times acceleration."
    ans_file = tmp_path / "ans.jsonl"
    ans_file.write_text(json.dumps({"question_id": rub_qid, "status": "success", "answer": ans}),
                        encoding="utf-8")

    cand, items, body = lv.prepare_request(rub_qid, ans, release.audit)
    spans = source_spans.spans(ans)
    evals = [{
        "item": int(it["item"]),
        "awarded": True,
        "awarded_marks": it["marks"],
        "attempted": True,
        "evidence_id": spans[0]["id"],
        "reason": "matches marking scheme",
    } for it in items]
    raw = json.dumps({"results": [{"question_id": "CASE_1", "evaluations": evals}]})
    resp = _fake_vercel_response(raw)
    binding = lv._vercel_binding(rub_qid, ans, release.audit.schemes[rub_qid], "main")

    v_base = tmp_path / "vercel"
    fdir = v_base / "gemma4-26b/main/failures"
    fdir.mkdir(parents=True)
    (fdir / f"{rub_qid}.attempt1.json").write_text(
        json.dumps({"binding": binding, "attempt": 1, "reason": "transient", "response": resp}),
        encoding="utf-8",
    )

    budget_file = tmp_path / "vercel_budget.json"
    t = f"local/gemma4-26b/{lv.V3_CONFIG}/main/{rub_qid}#attempt-1"
    budget_file.write_text(json.dumps({
        t: {"state": gateway.BILLED_FAILED, "amount": 500_000}
    }), encoding="utf-8")

    rep = lv.recover_failures(release.audit, split="main", base=v_base,
                              answers_path=ans_file, budget_path=budget_file)
    assert rep["recovered_count"] == 1
    assert rep["still_failed_count"] == 0
    ledger = json.loads(budget_file.read_bytes())
    assert ledger[t]["state"] == "settled"
    assert ledger[t]["amount"] == 250_000


def test_circuit_breaker_tolerates_isolated_failures_and_halts_on_systemic():
    # 3 isolated failures in 20 successes must NOT trip Vercel breaker.
    events = [{"failed": False}] * 17 + [{"failed": True, "cause": "x"}] * 3
    assert lv._circuit_breaker_tripped(events) is None
    # 12 identical failures in 40 attempts trips cause breaker.
    events_bad = [{"failed": False}] * 28 + [{"failed": True, "cause": "schema"}] * 12
    assert lv._circuit_breaker_tripped(events_bad).startswith("cause_breaker:schema:12/40")


def test_main_and_heldout_isolation(tmp_path):
    release = live.Release()
    main_q = next(iter(release.audit.ids["expanded"]))
    held_q = next(iter(release.audit.ids["heldout"]))
    ans_file = tmp_path / "ans.jsonl"
    ans_file.write_text("\n".join([
        json.dumps({"question_id": main_q, "status": "success", "answer": "Main answer."}),
        json.dumps({"question_id": held_q, "status": "success", "answer": "Heldout answer."}),
    ]), encoding="utf-8")
    info_m = lv.inspect_local(ans_file, release.audit, split="main",
                              base=tmp_path / "v", sarvam_base=tmp_path / "s")
    info_h = lv.inspect_local(ans_file, release.audit, split="heldout",
                              base=tmp_path / "v", sarvam_base=tmp_path / "s")
    assert len(info_m["_det_pending"]) + len(info_m["_rub_pending"]) == 1
    assert len(info_h["_det_pending"]) + len(info_h["_rub_pending"]) == 1


def test_compare_sarvam_vs_vercel_metrics(tmp_path):
    release = live.Release()
    rub_qid = next(q for q in sorted(release.audit.ids["expanded"])
                   if not objective(release.audit.questions[q], release.audit.schemes[q]))
    ans = "Sample candidate answer."
    ans_file = tmp_path / "ans.jsonl"
    ans_file.write_text(json.dumps({"question_id": rub_qid, "status": "success", "answer": ans}),
                        encoding="utf-8")
    scheme = release.audit.schemes[rub_qid]
    v_base, s_base = tmp_path / "v", tmp_path / "s"
    (v_base / "gemma4-26b/main/completed").mkdir(parents=True)
    (s_base / "gemma4-26b/main/completed").mkdir(parents=True)

    raw_json = json.dumps({"results": [{"question_id": "CASE_1", "evaluations": [{"evidence": "Sample"}]}]})
    vb = lv._vercel_binding(rub_qid, ans, scheme, "main")
    sb = sarvam._local_binding(rub_qid, ans, scheme, "main")
    (v_base / "gemma4-26b/main/completed" / f"{rub_qid}.json").write_text(json.dumps({
        "binding": vb, "status": "valid", "latency_s": 2.0, "cost_usd": 0.0002,
        "grade": {"awarded_marks": 2.0, "raw_judge_response": raw_json},
    }), encoding="utf-8")
    (s_base / "gemma4-26b/main/completed" / f"{rub_qid}.json").write_text(json.dumps({
        "binding": sb, "status": "valid", "latency_s": 3.0, "cost_ninr_excl_gst": 30_000_000,
        "grade": {"awarded_marks": 2.0, "raw_judge_response": raw_json},
    }), encoding="utf-8")

    comp = lv.compare_sarvam_vs_vercel(ans_file, release.audit, split="main",
                                       vercel_base=v_base, sarvam_base=s_base)
    assert comp["common_count"] == 1
    assert comp["exact_mark_agreement"] == 1.0
    assert comp["within_one_mark_agreement"] == 1.0
    assert comp["mae"] == 0.0
    assert comp["sarvam_evidence_validity"] == 1.0
    assert comp["vercel_evidence_validity"] == 1.0


def test_dedicated_local_budget_init_idempotent_and_no_double_count(tmp_path):
    loc_b = tmp_path / "local_budget.json"
    lt_b = tmp_path / "lifetime_budget.json"
    # Pre-populate historical official Vercel spend ($2.72).
    lt_b.write_text(json.dumps({
        "official/1": {"state": "settled", "amount": 2_720_000_000, "phase": "main"}
    }), encoding="utf-8")

    alloc1, created1 = lv.init_local_budget(loc_b)
    assert created1 is True
    assert alloc1["hard_cap_usd"] == 1.0
    assert alloc1["stop_at_usd"] == 0.95

    # Local starts at $0.00 without resetting $2.72 historical spend.
    s0 = lv.local_budget_summary(loc_b, lt_b)
    assert s0["local_spent_usd"] == 0.0
    assert s0["local_remaining_to_cap_usd"] == 1.0

    # Reserve and settle one local ticket ($0.30).
    t1, a1, ledger = lv.reserve_local_and_lifetime(
        f"local/gemma4-26b/{lv.V3_CONFIG}/main/q1", 300_000_000,
        local_budget_path=loc_b, lifetime_budget_path=lt_b, phase="local_main", name="q1",
    )
    assert a1 == 1
    # Concurrent reservation while t1 is still reserved is blocked.
    with pytest.raises(ValueError, match="duplicate or unresolved"):
        lv.reserve_local_and_lifetime(
            f"local/gemma4-26b/{lv.V3_CONFIG}/main/q2", 100_000_000,
            local_budget_path=loc_b, lifetime_budget_path=lt_b, phase="local_main", name="q2",
        )

    ledger[t1]["state"] = "settled"
    lt_b.write_text(json.dumps(ledger), encoding="utf-8")

    # Re-running init_local_budget does NOT grant another $1.00 or reset spend.
    _, created2 = lv.init_local_budget(loc_b)
    assert created2 is False
    s1 = lv.local_budget_summary(loc_b, lt_b)
    assert s1["local_spent_usd"] == 0.3
    assert s1["local_remaining_to_cap_usd"] == 0.7
    # Lifetime ledger has $2.72 + $0.30 = $3.02 (zero double-counting).
    spent_lt, _ = gateway.budget_totals(json.loads(lt_b.read_bytes()))
    assert spent_lt == 3_020_000_000


def test_local_stop_threshold_interrupted_held_and_global_cap(tmp_path):
    loc_b = tmp_path / "local_budget.json"
    lt_b = tmp_path / "lifetime_budget.json"
    lv.init_local_budget(loc_b)

    # Interrupted local request held as uncertain_terminal ($0.60) + settled ($0.20) = $0.80.
    lt_b.write_text(json.dumps({
        "local/gemma4-26b/c/main/q1#attempt-1": {
            "state": gateway.UNCERTAIN_TERMINAL, "amount": 600_000_000, "phase": "local_main"
        },
        "local/gemma4-26b/c/main/q2#attempt-1": {
            "state": "settled", "amount": 200_000_000, "phase": "local_main"
        },
    }), encoding="utf-8")
    # Retry exceeding $0.95 local safety stop threshold is blocked.
    with pytest.raises(ValueError, match="local Gemma safety stop threshold"):
        lv.reserve_local_and_lifetime(
            "local/gemma4-26b/c/main/q1", 200_000_000,
            local_budget_path=loc_b, lifetime_budget_path=lt_b, phase="local_main", name="q1",
        )
    # Retry within $0.95 ($0.80 + $0.10 = $0.90) succeeds with #attempt-2.
    t2, a2, _ = lv.reserve_local_and_lifetime(
        "local/gemma4-26b/c/main/q1", 100_000_000,
        local_budget_path=loc_b, lifetime_budget_path=lt_b, phase="local_main", name="q1",
    )
    assert a2 == 2 and t2.endswith("#attempt-2")

    # Global $4.25 stop threshold still blocks even if local $1.00 has room.
    lt_b.write_text(json.dumps({
        "official/1": {"state": "settled", "amount": 4_200_000_000, "phase": "main"}
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="gateway budget stop threshold"):
        lv.reserve_local_and_lifetime(
            "local/gemma4-26b/c/main/q3", 100_000_000,
            local_budget_path=loc_b, lifetime_budget_path=lt_b, phase="local_main", name="q3",
        )


def test_resolve_local_or_offline_and_preserves_manual_review(tmp_path):
    v_base = tmp_path / "vercel"
    mr_dir = v_base / "gemma4-26b/main/manual_review"
    mr_dir.mkdir(parents=True)
    (mr_dir / "q_both.json").write_text(json.dumps({
        "binding": {"question_id": "q_both", "answer_sha256": "abc"},
        "status": "manual_review",
        "grade": {
            "alternative_status": "both_attempted",
            "alternative_scores": {"a": 2.0, "b": 3.0},
            "provisional_marks": 0.0,
            "max_marks": 3.0,
        },
    }), encoding="utf-8")
    (mr_dir / "q_ambig.json").write_text(json.dumps({
        "binding": {"question_id": "q_ambig", "answer_sha256": "def"},
        "status": "manual_review",
        "grade": {"alternative_status": "ambiguous", "max_marks": 2.0},
    }), encoding="utf-8")

    res = lv.resolve_local_or(split="main", base=v_base)
    assert res["resolved_this_run"] == 1
    assert res["remaining_manual_review"] == 1
    assert (mr_dir / "q_both.json").is_file()  # original preserved
    or_rec = json.loads((v_base / "gemma4-26b/main/or_resolved/q_both.json").read_bytes())
    assert or_rec["status"] == "valid"
    assert or_rec["awarded_marks"] == 3.0
    assert or_rec["scoring_method"] == "ai_judge_or_max_ab"


