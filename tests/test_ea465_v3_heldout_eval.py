import json
from pathlib import Path
import pytest

import ea465_dashboard as dash
import ea465_live as live
import ea465_vercel as gateway
import ea465_v3_heldout_eval as he


def _make_isolated_env(tmp_path: Path, monkeypatch, budget_dict: dict):
    copied_live = tmp_path / live.PIN
    v3_src = live.LIVE / "vercel" / he.V3
    (copied_live / "vercel" / he.V3 / "diagnostic" / "completed").mkdir(parents=True)
    (copied_live / "vercel" / he.V3 / "teacher_approved_v1.json").write_bytes(
        (v3_src / "teacher_approved_v1.json").read_bytes()
    )
    budget_path = tmp_path / "budget.json"
    budget_path.write_text(json.dumps(budget_dict), encoding="utf-8")

    monkeypatch.setattr(live, "LIVE", copied_live)
    monkeypatch.setattr(gateway, "BUDGET", budget_path)
    monkeypatch.setattr(live, "completed", lambda *a, **kw: {"diag": {}})
    monkeypatch.setattr(gateway, "verify", lambda *a, **kw: None)
    monkeypatch.setattr(gateway, "usage_cost", lambda *a, **kw: 200000)
    return copied_live, budget_path


def test_discover_and_batch10_isolation():
    eligible, oversized = he.discover_heldout_glm_candidates(Path("."))
    held_dir = live.LIVE / "vercel" / he.V3 / "provisional_heldout" / "heldout"
    attempted_stems = set()
    for sub in ("completed", "recovery_queue", "inflight"):
        d = held_dir / sub
        if d.is_dir():
            attempted_stems.update(p.stem for p in d.glob("*.json"))
    # 2390 - attempted (completed + recovery_queue + inflight) - excluded (q2:10, q3:10, q6:10, q7:9 = 39)
    assert len(eligible) == 2390 - len(attempted_stems) - 39
    assert len(oversized) == 1
    assert oversized[0]["name"] == "mistral-small-3.1__2026-maths-s4-q35"
    assert all(it["question_id"].startswith("2026-") for it in eligible)
    excluded_qids = {"2026-english-s1-q1", "2026-english-s1-q2", "2026-english-s1-q3", "2026-english-s1-q6", "2026-english-s1-q7"}
    assert all(it["question_id"] not in excluded_qids for it in eligible)

    batch = he.select_first_batch10(eligible)
    assert len(batch) == 10
    assert len({it["model"] for it in batch}) == 10
    assert all(not it["previously_exposed_in_pilot"] for it in batch)

    b100 = json.loads(Path("data/consolidated/heldout_2026_batch100_v1.json").read_text(encoding="utf-8"))
    assert b100["count"] == 100
    assert len(b100["items"]) == 100
    assert len({it["name"] for it in b100["items"]}) == 100
    assert all(it["question_id"].startswith("2026-") and it["question_id"] not in excluded_qids for it in b100["items"])


def test_blocked_by_reserved_gemma_and_budget_stop(tmp_path, monkeypatch):
    reserved_ticket = f"{live.PIN}/{he.V3}/provisional_retry_main/gemma-4-26b__2022-english-s3-q7"
    copied_live, budget_path = _make_isolated_env(
        tmp_path, monkeypatch,
        {reserved_ticket: {"state": "reserved", "amount": 1367510, "phase": "provisional_retry_main"}},
    )
    sent = []
    with pytest.raises(ValueError, match="blocked by unresolved budget ticket"):
        he.run_live(Path("."), base=copied_live, limit=1, sleep_seconds=0, send_fn=lambda b: sent.append(b) or {})
    assert len(sent) == 0

    # Near STOP_AT ($4.25): held + spent leaves < $0.001 -> stops before sending
    budget_path.write_text(json.dumps({
        reserved_ticket: {"state": "uncertain_terminal", "amount": 4249900000, "phase": "provisional_retry_main"}
    }), encoding="utf-8")
    res = he.run_live(Path("."), base=copied_live, limit=1, sleep_seconds=0, send_fn=lambda b: sent.append(b) or {})
    assert res["processed"] == 0
    assert len(sent) == 0


def test_interrupted_without_response_marks_uncertain_and_never_resends(tmp_path, monkeypatch):
    first_item = {"name": "gemini-3.5-flash-lite__2026-english-s1-q4", "model": "gemini-3.5-flash-lite",
                  "question_id": "2026-english-s1-q4", "max_marks": 5}
    batch_file = tmp_path / "batch.json"
    batch_file.write_text(json.dumps({"items": [first_item]}), encoding="utf-8")
    name = first_item["name"]
    ticket = he._ticket(name, he.V3)

    copied_live, budget_path = _make_isolated_env(
        tmp_path, monkeypatch,
        {ticket: {"state": "reserved", "amount": 1350000, "phase": he.HELDOUT_PHASE}},
    )
    sent = []
    res = he.run_live(Path("."), base=copied_live, batch_path=batch_file, limit=1, sleep_seconds=0,
                      send_fn=lambda b: sent.append(b) or {})
    assert len(sent) == 0
    assert res["uncertain"] == 1
    assert gateway.load_budget()[ticket]["state"] == gateway.UNCERTAIN_TERMINAL
    rq = copied_live / "vercel" / he.V3 / "provisional_heldout" / "heldout" / "recovery_queue" / f"{name}.json"
    assert rq.is_file()
    assert json.loads(rq.read_text(encoding="utf-8"))["status"] == "ungraded_uncertain_charge"


def test_safe_resume_with_saved_response_and_dashboard_refresh(tmp_path, monkeypatch):
    first_item = {"name": "gemini-3.5-flash-lite__2026-english-s1-q4", "model": "gemini-3.5-flash-lite",
                  "question_id": "2026-english-s1-q4", "max_marks": 5}
    batch_file = tmp_path / "batch.json"
    batch_file.write_text(json.dumps({"items": [first_item]}), encoding="utf-8")
    name = first_item["name"]
    ticket = he._ticket(name, he.V3)

    copied_live, budget_path = _make_isolated_env(
        tmp_path, monkeypatch,
        {ticket: {"state": "reserved", "amount": 1350000, "phase": he.HELDOUT_PHASE}},
    )
    resp_dir = copied_live / "vercel" / he.V3 / "provisional_heldout" / "heldout" / "responses"
    resp_dir.mkdir(parents=True, exist_ok=True)
    (resp_dir / f"{name}.json").write_text(json.dumps({
        "model": gateway.MODEL,
        "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
    }), encoding="utf-8")

    monkeypatch.setattr(live, "evaluate", lambda *a, **kw: (
        "valid",
        {"question_id": first_item["question_id"], "judge_model_id": "z-ai/glm-5.3-flash",
         "awarded_marks": 2.0, "max_marks": float(first_item["max_marks"])},
    ))
    sent = []
    res = he.run_live(Path("."), base=copied_live, batch_path=batch_file, limit=1, sleep_seconds=0,
                      send_fn=lambda b: sent.append(b) or {})
    assert len(sent) == 0  # resumed from saved response without resending
    assert res["settled"] == 1
    assert gateway.load_budget()[ticket]["state"] == "settled"

    # Official heldout/ remains empty; provisional_heldout/heldout/completed/ has the PROVISIONAL grade
    assert not (copied_live / "vercel" / he.V3 / "heldout" / "completed" / f"{name}.json").exists()
    comp_file = copied_live / "vercel" / he.V3 / "provisional_heldout" / "heldout" / "completed" / f"{name}.json"
    assert comp_file.is_file()
    saved = json.loads(comp_file.read_text(encoding="utf-8"))
    assert saved["provisional"] is True and saved["label"] == "PROVISIONAL"

    # Duplicate prevention on second run
    res2 = he.run_live(Path("."), base=copied_live, batch_path=batch_file, limit=1, sleep_seconds=0,
                       send_fn=lambda b: sent.append(b) or {})
    assert res2["skipped"] == 1

    # Dashboard 2026 section picks up the new provisional grade when pointed at a temp root
    dash_root = tmp_path / "dash"
    (dash_root / "data" / "project_tracking").mkdir(parents=True)
    (dash_root / "data" / "project_tracking" / "model_registry.json").write_text(
        json.dumps({"models": [{"key": first_item["model"], "name": first_item["model"]}]}), encoding="utf-8"
    )
    (dash_root / "data" / "results" / "ea465_v7" / live.PIN / "heldout").mkdir(parents=True)
    (dash_root / "data" / "results" / "ea465_v7" / live.PIN / "heldout" / "ledger.jsonl").write_text(
        json.dumps({"model": first_item["model"], "question_id": first_item["question_id"],
                    "split": "heldout", "status": "pending_glm"}) + "\n",
        encoding="utf-8",
    )
    dest_comp = dash_root / "data" / "grades" / "ea465_v7_live" / live.PIN / "vercel" / he.V3 / "provisional_heldout" / "heldout" / "completed"
    dest_comp.mkdir(parents=True)
    (dest_comp / f"{name}.json").write_bytes(comp_file.read_bytes())

    class MiniStub:
        def __init__(self):
            self.dfs, self.warnings = [], []
        def subheader(self, *a, **kw): pass
        def button(self, *a, **kw): return False
        def warning(self, t, *a, **kw): self.warnings.append(t)
        def caption(self, *a, **kw): pass
        def dataframe(self, rows, *a, **kw): self.dfs.append(rows)

    stub = MiniStub()
    dash.render_heldout_glm_section(stub, root=dash_root)
    row = stub.dfs[0][0]
    assert row["Status"] == "GLM-evaluated"
    assert row["GLM Valid"] == "1/1"
    assert row["Marks"] == f"2.0/{float(first_item['max_marks'])}"


def test_reconcile_reserved_case_offline_success_and_audit_trail(tmp_path, monkeypatch):
    name = "gemini-3.5-flash-lite__2026-maths-s1-q33"
    other_name = "gemini-3.5-flash-lite__2026-english-s1-q4"
    ticket = he._ticket(name, he.V3)
    other_ticket = he._ticket(other_name, he.V3)
    amount = 1439350
    other_amount = 1350000

    copied_live, budget_path = _make_isolated_env(
        tmp_path,
        monkeypatch,
        {
            ticket: {
                "state": "reserved",
                "amount": amount,
                "phase": he.HELDOUT_PHASE,
                "config": he.V3,
                "request": "df5bb87106e13aa350c8bea51e90a349f58947f7343820343f22b47477764ec8",
                "name": name,
                "version": he.HELDOUT_VERSION,
            },
            other_ticket: {
                "state": "reserved",
                "amount": other_amount,
                "phase": he.HELDOUT_PHASE,
                "config": he.V3,
                "name": other_name,
            },
        },
    )
    inflight_dir = copied_live / "vercel" / he.V3 / "provisional_heldout" / "heldout" / "inflight"
    inflight_dir.mkdir(parents=True, exist_ok=True)
    receipt = {"name": name, "request": "df5bb87106e13aa350c8bea51e90a349f58947f7343820343f22b47477764ec8"}
    (inflight_dir / f"{name}.json").write_text(json.dumps(receipt), encoding="utf-8")
    (inflight_dir / f"{other_name}.json").write_text(json.dumps({"name": other_name}), encoding="utf-8")

    def _forbid_send(*a, **kw):
        raise AssertionError("reconcile_reserved_case must never call gateway.send")
    monkeypatch.setattr(gateway, "send", _forbid_send)

    res = he.reconcile_reserved_case(name, config=he.V3, base=copied_live)
    assert res["api_calls"] == 0
    assert res["state_before"] == "reserved"
    assert res["state_after"] == gateway.UNCERTAIN_TERMINAL
    assert res["preserved_amount_nanodollars"] == amount

    # Only the named case was reconciled; the other reserved ticket and inflight remain untouched
    after = gateway.load_budget()
    assert after[ticket]["state"] == gateway.UNCERTAIN_TERMINAL
    assert after[ticket]["amount"] == amount
    assert after[ticket]["reconciliation"]["method"] == "offline_interrupted_no_response"
    assert after[other_ticket]["state"] == "reserved"
    assert (inflight_dir / f"{other_name}.json").is_file()

    # Audit trail created: retired_inflight + recovery_queue, and original inflight removed
    assert not (inflight_dir / f"{name}.json").exists()
    retired = copied_live / "vercel" / he.V3 / "provisional_heldout" / "heldout" / "retired_inflight" / f"{name}.json"
    rq = copied_live / "vercel" / he.V3 / "provisional_heldout" / "heldout" / "recovery_queue" / f"{name}.json"
    assert retired.is_file() and json.loads(retired.read_text(encoding="utf-8")) == receipt
    assert rq.is_file()
    rq_data = json.loads(rq.read_text(encoding="utf-8"))
    assert rq_data["status"] == "ungraded_uncertain_charge"
    assert rq_data["held_nanodollars"] == amount

    # Held amount preserved in budget totals
    spent, held = gateway.budget_totals(after)
    assert spent == 0
    assert held == amount + other_amount


def test_reconcile_reserved_case_refuses_active_worker_and_saved_response(tmp_path, monkeypatch):
    name = "gemini-3.5-flash-lite__2026-maths-s1-q33"
    ticket = he._ticket(name, he.V3)
    copied_live, _ = _make_isolated_env(
        tmp_path,
        monkeypatch,
        {ticket: {"state": "reserved", "amount": 1439350, "phase": he.HELDOUT_PHASE}},
    )
    held_root = copied_live / "vercel" / he.V3 / "provisional_heldout" / "heldout"
    (held_root / "inflight").mkdir(parents=True, exist_ok=True)
    (held_root / "inflight" / f"{name}.json").write_text("{}", encoding="utf-8")

    # 1. Refuses if a worker is running (writer.lock held)
    class BusyLock:
        def __init__(self, *a, **kw): pass
        def __enter__(self): raise TimeoutError("locked")
        def __exit__(self, *a): pass
    monkeypatch.setattr(live, "_FileLock", BusyLock)
    with pytest.raises(ValueError, match="active evaluation worker detected"):
        he.reconcile_reserved_case(name, config=he.V3, base=copied_live)

    # Restore non-blocking lock, create saved response -> refuses
    class FreeLock:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
    monkeypatch.setattr(live, "_FileLock", FreeLock)
    (held_root / "responses").mkdir(parents=True, exist_ok=True)
    (held_root / "responses" / f"{name}.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="saved response exists"):
        he.reconcile_reserved_case(name, config=he.V3, base=copied_live)
    assert gateway.load_budget()[ticket]["state"] == "reserved"


def test_reconcile_reserved_cli_requires_case_and_routes_offline(tmp_path, monkeypatch, capsys):
    name = "gemini-3.5-flash-lite__2026-maths-s1-q33"
    ticket = he._ticket(name, he.V3)
    copied_live, _ = _make_isolated_env(
        tmp_path,
        monkeypatch,
        {ticket: {"state": "reserved", "amount": 1439350, "phase": he.HELDOUT_PHASE}},
    )
    held_root = copied_live / "vercel" / he.V3 / "provisional_heldout" / "heldout"
    (held_root / "inflight").mkdir(parents=True, exist_ok=True)
    (held_root / "inflight" / f"{name}.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr("sys.argv", ["ea465_v3_heldout_eval.py", "--reconcile-reserved"])
    with pytest.raises(SystemExit):
        he.main()

    monkeypatch.setattr("sys.argv", ["ea465_v3_heldout_eval.py", "--reconcile-reserved", "--case", name])
    rc = he.main()
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["name"] == name
    assert out["state_after"] == gateway.UNCERTAIN_TERMINAL
    assert out["api_calls"] == 0
