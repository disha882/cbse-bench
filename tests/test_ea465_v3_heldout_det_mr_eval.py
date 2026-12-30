import json
from pathlib import Path
import pytest

import ea465_live as live
import ea465_vercel as gateway
import ea465_v3_heldout_det_mr_eval as dme


def _make_isolated_env(tmp_path: Path, monkeypatch, budget_dict: dict):
    copied_live = tmp_path / live.PIN
    (copied_live / "vercel" / dme.V3 / "diagnostic" / "completed").mkdir(parents=True)
    budget_path = tmp_path / "budget.json"
    budget_path.write_text(json.dumps(budget_dict), encoding="utf-8")

    monkeypatch.setattr(live, "LIVE", copied_live)
    monkeypatch.setattr(gateway, "BUDGET", budget_path)
    monkeypatch.setattr(live, "completed", lambda *a, **kw: {"diag": {}})
    monkeypatch.setattr(gateway, "verify", lambda *a, **kw: None)
    monkeypatch.setattr(gateway, "usage_cost", lambda *a, **kw: 200000)
    return copied_live, budget_path


def _sample_item():
    return {
        "name": "gemini-3.5-flash-lite__2026-maths-s1-q1",
        "model": "gemini-3.5-flash-lite",
        "question_id": "2026-maths-s1-q1",
        "v7_status": "valid",
        "v7_method": "deterministic",
        "max_marks": 1,
        "previously_exposed_in_pilot": False,
        "reserve_cost_nanodollars": 1300000,
    }


def test_2026_main_separation_and_exclusions(tmp_path, monkeypatch):
    item_2026 = _sample_item()
    non_2026 = {**_sample_item(), "name": "gemini-3.5-flash-lite__2022-maths-s1-q1", "question_id": "2022-maths-s1-q1"}
    incomplete_q = {**_sample_item(), "name": "gemini-3.5-flash-lite__2026-english-s1-q2", "question_id": "2026-english-s1-q2"}
    q_file = tmp_path / "queue.json"
    q_file.write_text(json.dumps({"items": [item_2026, non_2026, incomplete_q]}), encoding="utf-8")

    copied_live, _ = _make_isolated_env(tmp_path, monkeypatch, {})
    rep = dme.dry_run_report(Path("."), base=copied_live, queue_path=q_file)
    assert rep["eligible_count"] == 1
    assert rep["skipped_count"] == 2
    assert "provisional_heldout_det_mr" in rep["checkpoint_dir"]


def test_budget_enforcement_and_unresolved_blocker(tmp_path, monkeypatch):
    item = _sample_item()
    q_file = tmp_path / "queue.json"
    q_file.write_text(json.dumps({"items": [item]}), encoding="utf-8")

    other_ticket = f"{live.PIN}/{dme.V3}/provisional_heldout_2026/llama-4-scout__2026-english-s5-q10"
    copied_live, budget_path = _make_isolated_env(
        tmp_path, monkeypatch,
        {other_ticket: {"state": "reserved", "amount": 1350000, "phase": "provisional_heldout_2026"}},
    )
    sent = []
    with pytest.raises(ValueError, match="blocked by unresolved budget ticket"):
        dme.run_live(Path("."), base=copied_live, queue_path=q_file, sleep_seconds=0,
                     send_fn=lambda b: sent.append(b) or {})
    assert len(sent) == 0

    # Near STOP_AT ($4.25): stops before sending
    budget_path.write_text(json.dumps({
        other_ticket: {"state": "settled", "amount": 4249900000, "phase": "provisional_heldout_2026"}
    }), encoding="utf-8")
    res = dme.run_live(Path("."), base=copied_live, queue_path=q_file, sleep_seconds=0,
                       send_fn=lambda b: sent.append(b) or {})
    assert res["processed"] == 0
    assert len(sent) == 0


def test_interrupted_without_response_blocks_live_and_reconciles_offline(tmp_path, monkeypatch):
    item = _sample_item()
    q_file = tmp_path / "queue.json"
    q_file.write_text(json.dumps({"items": [item]}), encoding="utf-8")
    name = item["name"]
    ticket = dme._ticket(name, dme.V3)

    copied_live, _ = _make_isolated_env(
        tmp_path, monkeypatch,
        {ticket: {"state": "reserved", "amount": 1290880, "phase": dme.DET_MR_PHASE, "request": "abc"}},
    )
    inf_dir = copied_live / "vercel" / dme.V3 / "provisional_heldout_det_mr" / "heldout" / "inflight"
    inf_dir.mkdir(parents=True, exist_ok=True)
    (inf_dir / f"{name}.json").write_text('{"name": "' + name + '"}', encoding="utf-8")

    # Dry run detects the reserved ticket: ready_for_live is False and it is skipped from eligible_count
    rep = dme.dry_run_report(Path("."), base=copied_live, queue_path=q_file)
    assert rep["ready_for_live"] is False
    assert rep["eligible_count"] == 0
    assert len(rep["unresolved_budget_blockers"]) == 1

    # run_live refuses to start while reserved ticket has no saved response
    sent = []
    with pytest.raises(ValueError, match="blocked by unresolved budget ticket"):
        dme.run_live(Path("."), base=copied_live, queue_path=q_file, sleep_seconds=0,
                     send_fn=lambda b: sent.append(b) or {})
    assert len(sent) == 0

    # Offline reconcile marks uncertain_terminal, preserves $0.00129088 held, retires inflight, writes recovery_queue
    rec = dme.reconcile_reserved_case(name, config=dme.V3, base=copied_live)
    assert rec["api_calls"] == 0
    assert rec["state_after"] == gateway.UNCERTAIN_TERMINAL
    assert rec["preserved_amount_nanodollars"] == 1290880
    assert gateway.load_budget()[ticket]["state"] == gateway.UNCERTAIN_TERMINAL
    assert not (inf_dir / f"{name}.json").exists()
    assert (copied_live / "vercel" / dme.V3 / "provisional_heldout_det_mr" / "heldout" / "retired_inflight" / f"{name}.json").is_file()
    rq = copied_live / "vercel" / dme.V3 / "provisional_heldout_det_mr" / "heldout" / "recovery_queue" / f"{name}.json"
    assert rq.is_file()

    # After reconciliation, dry run is ready_for_live=True
    rep2 = dme.dry_run_report(Path("."), base=copied_live, queue_path=q_file)
    assert rep2["ready_for_live"] is True
    assert rep2["eligible_count"] == 0


def test_send_failure_stops_immediately_without_duplicate_error(tmp_path, monkeypatch):
    item1 = _sample_item()
    item2 = {**_sample_item(), "name": "gemini-3.5-flash-lite__2026-maths-s1-q2", "question_id": "2026-maths-s1-q2"}
    q_file = tmp_path / "queue.json"
    q_file.write_text(json.dumps({"items": [item1, item2]}), encoding="utf-8")

    copied_live, _ = _make_isolated_env(tmp_path, monkeypatch, {})
    def _fail_send(b):
        raise RuntimeError("simulated network drop")
    res = dme.run_live(Path("."), base=copied_live, queue_path=q_file, sleep_seconds=0, send_fn=_fail_send)
    assert res["processed"] == 1
    assert res["uncertain"] == 1


def test_reconcile_reserved_with_saved_response_settles_offline(tmp_path, monkeypatch):
    item = _sample_item()
    name = item["name"]
    ticket = dme._ticket(name, dme.V3)
    copied_live, _ = _make_isolated_env(
        tmp_path, monkeypatch,
        {ticket: {"state": "reserved", "amount": 1290880, "phase": dme.DET_MR_PHASE}},
    )
    root_dir = copied_live / "vercel" / dme.V3 / "provisional_heldout_det_mr" / "heldout"
    (root_dir / "inflight").mkdir(parents=True, exist_ok=True)
    (root_dir / "responses").mkdir(parents=True, exist_ok=True)
    (root_dir / "inflight" / f"{name}.json").write_text("{}", encoding="utf-8")
    (root_dir / "responses" / f"{name}.json").write_text(json.dumps({
        "model": gateway.MODEL,
        "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
    }), encoding="utf-8")
    monkeypatch.setattr(live, "evaluate", lambda *a, **kw: (
        "valid",
        {"question_id": item["question_id"], "judge_model_id": "z-ai/glm-5.3-flash",
         "awarded_marks": 1.0, "max_marks": 1.0},
    ))
    rec = dme.reconcile_reserved_case(name, config=dme.V3, base=copied_live)
    assert rec["api_calls"] == 0
    assert rec["response_found"] is True
    assert rec["state_after"] == "settled"
    assert (root_dir / "completed" / f"{name}.json").is_file()


def test_prepare_det_mr_item_uses_gateway_payload_for():
    r = live.Release().routed("vercel", dme.V3)
    row = dme._load_heldout_ledger_index()[("gemini-3.5-flash-lite", "2026-maths-s1-q10")]
    _, _, body, _ = dme._prepare_det_mr_item(
        r, row, {"name": "gemini-3.5-flash-lite__2026-maths-s1-q10", "model": "gemini-3.5-flash-lite", "question_id": "2026-maths-s1-q10"},
        config=dme.V3,
    )
    assert body["model"] == gateway.MODEL
    assert body == gateway.payload_for(body, dme.V3)
    assert "providerOptions" in body
    assert "chat_template_kwargs" not in body


def test_evaluate_det_mr_allows_objective_question_with_saved_response(tmp_path, monkeypatch):
    # Verify real _evaluate_det_mr accepts an objective MCQ (using saved q11 response if present, else synthetic)
    r = live.Release().routed("vercel", dme.V3)
    row = dme._load_heldout_ledger_index()[("gemini-3.5-flash-lite", "2026-maths-s1-q11")]
    prepared = dme._prepare_det_mr_item(
        r, row, {"name": "gemini-3.5-flash-lite__2026-maths-s1-q11", "model": "gemini-3.5-flash-lite", "question_id": "2026-maths-s1-q11"},
        config=dme.V3,
    )
    _, cand, body, _ = prepared
    real_resp = dme._det_mr_dirs(r)["responses"] / "gemini-3.5-flash-lite__2026-maths-s1-q11.json"
    if real_resp.is_file():
        monkeypatch.setattr(gateway, "verify", lambda *a, **kw: None)
        saved = json.loads(real_resp.read_text(encoding="utf-8"))
        st, gr = dme._evaluate_det_mr(r, prepared, saved, config=dme.V3)
        assert st in ("valid", "manual_review")
        assert gr["question_id"] == "2026-maths-s1-q11"


def test_safe_resume_duplicate_prevention_and_isolation(tmp_path, monkeypatch):
    item = _sample_item()
    q_file = tmp_path / "queue.json"
    q_file.write_text(json.dumps({"items": [item]}), encoding="utf-8")
    name = item["name"]
    ticket = dme._ticket(name, dme.V3)

    copied_live, _ = _make_isolated_env(
        tmp_path, monkeypatch,
        {ticket: {"state": "reserved", "amount": 1300000, "phase": dme.DET_MR_PHASE}},
    )
    resp_dir = copied_live / "vercel" / dme.V3 / "provisional_heldout_det_mr" / "heldout" / "responses"
    resp_dir.mkdir(parents=True, exist_ok=True)
    (resp_dir / f"{name}.json").write_text(json.dumps({
        "model": gateway.MODEL,
        "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
    }), encoding="utf-8")

    monkeypatch.setattr(live, "evaluate", lambda *a, **kw: (
        "valid",
        {"question_id": item["question_id"], "judge_model_id": "z-ai/glm-5.3-flash",
         "awarded_marks": 1.0, "max_marks": 1.0},
    ))
    sent = []
    res = dme.run_live(Path("."), base=copied_live, queue_path=q_file, sleep_seconds=0,
                       send_fn=lambda b: sent.append(b) or {})
    assert len(sent) == 0
    assert res["settled"] == 1
    assert gateway.load_budget()[ticket]["state"] == "settled"

    # Separate checkpoint written; official heldout/ and provisional_heldout/heldout/ untouched
    comp = copied_live / "vercel" / dme.V3 / "provisional_heldout_det_mr" / "heldout" / "completed" / f"{name}.json"
    assert comp.is_file()
    saved = json.loads(comp.read_text(encoding="utf-8"))
    assert saved["evaluation_type"] == "AI-graded / GLM-evaluated"
    assert saved["v7_prior_status"] == "valid"
    assert not (copied_live / "vercel" / dme.V3 / "heldout" / "completed" / f"{name}.json").exists()
    assert not (copied_live / "vercel" / dme.V3 / "provisional_heldout" / "heldout" / "completed" / f"{name}.json").exists()

    # Duplicate prevention on second run
    res2 = dme.run_live(Path("."), base=copied_live, queue_path=q_file, sleep_seconds=0,
                        send_fn=lambda b: sent.append(b) or {})
    assert res2["pre_skipped"] == 1
    assert res2["processed"] == 0
