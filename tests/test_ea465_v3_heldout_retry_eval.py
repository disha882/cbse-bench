import json
from pathlib import Path
import pytest

import ea465_live as live
import ea465_vercel as gateway
import ea465_v3_heldout_retry_eval as hre


def _make_isolated_env(tmp_path: Path, monkeypatch, budget_dict: dict):
    copied_live = tmp_path / live.PIN
    (copied_live / "vercel" / hre.V3 / "diagnostic" / "completed").mkdir(parents=True)
    budget_path = tmp_path / "budget.json"
    budget_path.write_text(json.dumps(budget_dict), encoding="utf-8")

    monkeypatch.setattr(live, "LIVE", copied_live)
    monkeypatch.setattr(gateway, "BUDGET", budget_path)
    monkeypatch.setattr(live, "completed", lambda *a, **kw: {"diag": {}})
    monkeypatch.setattr(gateway, "verify", lambda *a, **kw: None)
    monkeypatch.setattr(gateway, "usage_cost", lambda *a, **kw: 200000)
    return copied_live, budget_path


def test_build_retry_queue_dedup_excludes_uncertain_valid_and_incomplete(tmp_path, monkeypatch):
    copied_live, _ = _make_isolated_env(tmp_path, monkeypatch, {})
    v3_root = copied_live / "vercel" / hre.V3
    rq1 = v3_root / "provisional_heldout" / "heldout" / "recovery_queue"
    rq2 = v3_root / "provisional_heldout_det_mr" / "heldout" / "recovery_queue"
    c1 = v3_root / "provisional_heldout" / "heldout" / "completed"
    rq1.mkdir(parents=True)
    rq2.mkdir(parents=True)
    c1.mkdir(parents=True)

    # 1. Valid retryable failure in provisional_heldout_2026
    (rq1 / "gemini-3.5-flash-lite__2026-maths-s3-q21.json").write_text(
        json.dumps({"status": "ungraded_recovery", "reason": "missing_attempt_evidence"}), encoding="utf-8"
    )
    # 2. Duplicate of same case in det_mr -> deduplicated
    (rq2 / "gemini-3.5-flash-lite__2026-maths-s3-q21.json").write_text(
        json.dumps({"status": "ungraded_recovery", "reason": "irrelevant source-span evidence"}), encoding="utf-8"
    )
    # 3. Uncertain charge -> excluded
    (rq1 / "gemini-3.5-flash-lite__2026-maths-s1-q33.json").write_text(
        json.dumps({"status": "ungraded_uncertain_charge", "note": "interrupted"}), encoding="utf-8"
    )
    # 4. Already has valid GLM checkpoint -> excluded
    (rq2 / "gemini-3.5-flash-lite__2026-maths-s1-q11.json").write_text(
        json.dumps({"status": "ungraded_recovery", "reason": "irrelevant source-span evidence"}), encoding="utf-8"
    )
    (c1 / "gemini-3.5-flash-lite__2026-maths-s1-q11.json").write_text(
        json.dumps({"status": "valid"}), encoding="utf-8"
    )
    # 5. Confirmed incomplete 2026 question -> excluded
    (rq1 / "gemini-3.5-flash-lite__2026-english-s1-q2.json").write_text(
        json.dumps({"status": "ungraded_recovery", "reason": "missing_attempt_evidence"}), encoding="utf-8"
    )
    # 6. Non-2026 main question -> rejected
    (rq1 / "gemini-3.5-flash-lite__2022-maths-s1-q1.json").write_text(
        json.dumps({"status": "ungraded_recovery", "reason": "missing_attempt_evidence"}), encoding="utf-8"
    )

    payload = hre.build_retry_queue(Path("."), base=copied_live, ledger={})
    assert payload["eligible_count"] == 1
    assert payload["items"][0]["name"] == "gemini-3.5-flash-lite__2026-maths-s3-q21"
    assert payload["excluded_counts"]["uncertain_charge_excluded"] == 1
    assert payload["excluded_counts"]["already_has_valid_glm"] == 1
    assert payload["excluded_counts"]["incomplete_question_excluded"] == 1
    assert payload["excluded_counts"]["non_2026_rejected"] == 1
    assert payload["excluded_counts"]["duplicate_skipped"] == 1


def test_retry_budget_stop_and_safe_resume(tmp_path, monkeypatch):
    item = {
        "name": "gemini-3.5-flash-lite__2026-maths-s1-q12",
        "model": "gemini-3.5-flash-lite",
        "question_id": "2026-maths-s1-q12",
        "reserve_cost_nanodollars": 1300000,
    }
    q_file = tmp_path / "retry_q.json"
    q_file.write_text(json.dumps({"items": [item]}), encoding="utf-8")

    # Near $4.25 stop-at -> stops before sending
    copied_live, budget_path = _make_isolated_env(
        tmp_path, monkeypatch,
        {"other/ticket": {"state": "settled", "amount": 4249900000, "phase": "provisional_heldout_2026"}},
    )
    sent = []
    res_stop = hre.run_live(Path("."), base=copied_live, queue_path=q_file, sleep_seconds=0, send_fn=lambda b: sent.append(b) or {})
    assert res_stop["processed"] == 0 and len(sent) == 0

    # Safe resume with saved response -> settles without resending, then duplicate prevention skips
    ticket = hre._ticket(item["name"], hre.V3)
    budget_path.write_text(json.dumps({
        ticket: {"state": "reserved", "amount": 1300000, "phase": hre.RETRY_PHASE}
    }), encoding="utf-8")
    resp_dir = copied_live / "vercel" / hre.V3 / "provisional_heldout_retry" / "heldout" / "responses"
    resp_dir.mkdir(parents=True, exist_ok=True)
    (resp_dir / f"{item['name']}.json").write_text(json.dumps({
        "model": gateway.MODEL,
        "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
    }), encoding="utf-8")
    monkeypatch.setattr(live, "evaluate", lambda *a, **kw: (
        "valid",
        {"question_id": item["question_id"], "judge_model_id": "z-ai/glm-5.3-flash", "awarded_marks": 1.0, "max_marks": 1.0},
    ))
    res_ok = hre.run_live(Path("."), base=copied_live, queue_path=q_file, sleep_seconds=0, send_fn=lambda b: sent.append(b) or {})
    assert len(sent) == 0 and res_ok["settled"] == 1
    assert gateway.load_budget()[ticket]["state"] == "settled"

    res_dup = hre.run_live(Path("."), base=copied_live, queue_path=q_file, sleep_seconds=0, send_fn=lambda b: sent.append(b) or {})
    assert res_dup["skipped"] == 1


def test_non_span_split_separates_irrelevant_source_span(tmp_path, monkeypatch):
    copied_live, _ = _make_isolated_env(tmp_path, monkeypatch, {})
    v3_root = copied_live / "vercel" / hre.V3
    rq1 = v3_root / "provisional_heldout" / "heldout" / "recovery_queue"
    rq2 = v3_root / "provisional_heldout_det_mr" / "heldout" / "recovery_queue"
    rq1.mkdir(parents=True)
    rq2.mkdir(parents=True)

    (rq1 / "gemini-3.5-flash-lite__2026-maths-s3-q21.json").write_text(
        json.dumps({"status": "ungraded_recovery", "reason": "missing_attempt_evidence"}), encoding="utf-8"
    )
    (rq2 / "gemini-3.5-flash-lite__2026-maths-s1-q12.json").write_text(
        json.dumps({"status": "ungraded_recovery", "reason": "irrelevant source-span evidence"}), encoding="utf-8"
    )

    ns_p, ns_pl, sp_p, sp_pl = hre.write_non_span_retry_split(
        Path("."), non_span_path=tmp_path / "ns.json", span_path=tmp_path / "sp.json", base=copied_live, ledger={}
    )
    assert ns_p.is_file() and sp_p.is_file()
    assert ns_pl["eligible_count"] == 1
    assert ns_pl["items"][0]["name"] == "gemini-3.5-flash-lite__2026-maths-s3-q21"
    assert sp_pl["eligible_count"] == 1
    assert sp_pl["items"][0]["name"] == "gemini-3.5-flash-lite__2026-maths-s1-q12"
