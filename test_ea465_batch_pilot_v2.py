"""Offline checks for the independent, unapproved batch control plan."""
import copy

import ea465_batch_pilot_v2 as batch


def test_batch_plan_keeps_all_independent_main_controls():
    plan = batch.plan()
    ids = [name for group in plan["batches"] for name in group["ids"]]
    assert len(ids) == len(set(ids)) == 20
    assert all(1 <= group["cases"] <= 5 and group["output_cap"] <= 4096
               and group["input_estimate"] + group["output_cap"] <= 6000
               for group in plan["batches"])
    assert not plan["teacher_expected_marks_complete"]
    assert plan["snapshot"] and plan["judge_config_sha256"]


def test_batch_gate_rejects_missing_teacher_marks_and_invalid_evidence():
    plan = batch.plan()
    rows, _ = batch.controls()
    assert not batch.accept(plan, {}, rows)
    prepared = copy.deepcopy(plan)
    prepared["teacher_expected_marks_complete"] = True
    teacher = [dict(row, teacher_awarded_marks=2) for row in rows]
    result = {row["eval_id"]: dict(status="valid", marks=2, provider="boundless",
              finish_reason="stop", strict_v7_validated=True, evidence_valid=True,
              latency_seconds=100, cost_usd=0.0001) for row in teacher}
    assert batch.accept(prepared, result, teacher)
    result[teacher[0]["eval_id"]]["evidence_valid"] = False
    assert not batch.accept(prepared, result, teacher)
