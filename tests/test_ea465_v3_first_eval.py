import json
from pathlib import Path

import ea465_live as live
import ea465_vercel as gateway
import ea465_v3_first_eval as fe


def test_discover_first_time_main_excludes_2026_and_prior_evals():
    items = fe.discover_first_time_main_candidates(Path("."))
    names = {it["name"] for it in items}
    assert len(items) == 33
    assert "gpt-oss-120b__2023-science-s6-q31" in names
    assert "gpt-oss-20b__2022-science-s1-q15" in names
    # No 2026 held-out questions
    assert all(not it["question_id"].startswith("2026-") for it in items)
    # Never includes previously failed/reserved retry tickets or NVIDIA GLM-attempted pairs
    assert "gemma-4-26b__2022-english-s3-q7" not in names
    assert "gemini-3.5-flash-lite__2022-english-s2-q6" not in names
    assert "gpt-oss-120b__2022-english-s3-q4" not in names
    assert "gpt-oss-20b__2024-maths-s3-q32" not in names


def test_prepare_deferred_pairs_succeeds():
    items = fe.discover_first_time_main_candidates(Path("."))
    release = live.Release().routed("vercel", fe.V3)
    deferred = [it for it in items if it["source_kind"] == "deferred_pending_glm"]
    assert len(deferred) == 2
    for it in deferred:
        _, _, body, est = fe.prepare_first_time_job(release, it)
        assert body["max_tokens"] == 4096
        assert est > 0
        assert gateway.reserve_cost(body) > 0


def test_run_live_isolated_settles_once_and_respects_budget_stop(tmp_path, monkeypatch):
    # Isolated LIVE & budget in tmp_path
    copied_live = tmp_path / live.PIN
    v3_src = live.LIVE / "vercel" / fe.V3
    (copied_live / "vercel" / fe.V3 / "diagnostic" / "completed").mkdir(parents=True)
    for f in (v3_src / "diagnostic" / "completed").glob("*.json"):
        (copied_live / "vercel" / fe.V3 / "diagnostic" / "completed" / f.name).write_bytes(f.read_bytes())
    (copied_live / "vercel" / fe.V3 / "teacher_approved_v1.json").write_bytes(
        (v3_src / "teacher_approved_v1.json").read_bytes()
    )

    budget_path = tmp_path / "budget.json"
    # 1. Reserved retry ticket in ledger must block new reservations cleanly
    reserved_ticket = f"{live.PIN}/{fe.V3}/provisional_retry_main/gemma-4-26b__2022-english-s3-q7"
    budget_path.write_text(json.dumps({
        reserved_ticket: {"state": "reserved", "amount": 1367510, "phase": "provisional_retry_main"}
    }), encoding="utf-8")

    monkeypatch.setattr(live, "LIVE", copied_live)
    monkeypatch.setattr(gateway, "BUDGET", budget_path)
    monkeypatch.setattr(live, "completed", lambda *a, **kw: {"diag": {}})
    monkeypatch.setattr(live, "evaluate", lambda *a, **kw: ("valid", {"awarded_marks": 3.0, "max_marks": 3.0}))

    sent = []

    def mock_send(body):
        sent.append(body)
        return {
            "model": gateway.MODEL,
            "choices": [{"finish_reason": "stop", "message": {"content": "{}",
                         "provider_metadata": {"gateway": {"cost": "0.0002"}}}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120,
                      "completion_tokens_details": {"reasoning_tokens": 0}},
        }

    monkeypatch.setattr(gateway, "verify", lambda *a, **kw: None)
    monkeypatch.setattr(gateway, "usage_cost", lambda *a, **kw: 200000)

    import pytest
    with pytest.raises(ValueError, match="blocked by unresolved budget ticket"):
        fe.run_live(Path("."), base=copied_live, limit=1, sleep_seconds=0, send_fn=mock_send)
    assert len(sent) == 0

    # 2. Once settled/terminal, run_live settles a first-time evaluation cleanly
    budget_path.write_text(json.dumps({
        reserved_ticket: {"state": "uncertain_terminal", "amount": 1367510, "phase": "provisional_retry_main"}
    }), encoding="utf-8")

    res = fe.run_live(Path("."), base=copied_live, limit=1, sleep_seconds=0, send_fn=mock_send)
    assert res["settled"] == 1
    assert len(sent) == 1
    ledger = gateway.load_budget()
    assert ledger[reserved_ticket]["state"] == "uncertain_terminal"
    comp_files = list((copied_live / "vercel" / fe.V3 / "provisional_first" / "main" / "completed").glob("*.json"))
    assert len(comp_files) == 1
    saved = json.loads(comp_files[0].read_text(encoding="utf-8"))
    prov = saved["provenance"]
    assert prov["snapshot"] == live.PIN
    assert prov["config_version"] == fe.V3
    assert prov["answer_sha256"] and prov["rubric_sha256"] and prov["answer_source"]


def test_heldout_2026_queue_and_gates():
    qpath = Path("data/consolidated/heldout_2026_glm_queue_v1.json")
    data = json.loads(qpath.read_text(encoding="utf-8"))
    s = data["summary"]
    assert s["total_heldout_pairs"] == 3300
    assert s["usable_answers"] == 3291
    assert s["missing_answers"] == 9
    assert s["prior_glm_attempts"] == 0
    assert s["pending_glm_queue_count"] == 2391
    assert s["deterministic_or_mr_usable_count"] == 900
    assert s["previously_exposed_questions"] == ["2026-english-s2-q3", "2026-maths-s1-q27", "2026-science-s2-q15"]
    assert s["previously_exposed_pairs_in_pending_glm"] == 30
    assert sum(1 for it in data["pending_glm_items"] if it.get("previously_exposed_in_pilot")) == 30
    # Strict 2026-only isolation
    assert all(it["question_id"].startswith("2026-") for it in data["pending_glm_items"])
    assert all(it["question_id"].startswith("2026-") for it in data["deterministic_or_mr_usable_items"])

    # Verify official heldout pilot gate is currently blocked (teacher_review_approved_v1.json missing)
    import pytest
    release = live.Release().routed("vercel", fe.V3)
    with pytest.raises(ValueError, match="teacher_review_approved_v1.json is missing"):
        live.require_pilot(release, live.LIVE)
