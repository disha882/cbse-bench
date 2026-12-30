import json
import os
import tempfile
from pathlib import Path

import ea465_v3_retry_failed as retry


def test_allowlist_dedup_and_uncertain_exclusion(tmp_path):
    data = ["a__q1", "a__q1", "b__q2",
            "llama-4-scout__2024-science-s5-q24",
            "minimax-m3.1-flash__2024-sst-s5-q23"]
    p = tmp_path / "allow.json"
    p.write_text(json.dumps({"records": [{"pair_name": n} for n in data]}))
    names = retry._names_from_allowlist(p)
    assert names.count("a__q1") == 1
    assert "llama-4-scout__2024-science-s5-q24" not in names
    assert "minimax-m3.1-flash__2024-sst-s5-q23" not in names
    assert len(names) == 2


def test_allowlist_plain_list(tmp_path):
    p = tmp_path / "allow.json"
    p.write_text(json.dumps(["x__q", "y__q"]))
    assert retry._names_from_allowlist(p) == ["x__q", "y__q"]


def test_already_resolved_completed_checkpoint(tmp_path):
    d = tmp_path
    dirs = {"completed": d / "completed", "responses": d / "responses",
            "inflight": d / "inflight", "retired": d / "retired",
            "recovery": d / "recovery", "root": d, "base": d}
    dirs["completed"].mkdir()
    (dirs["completed"] / "foo__q.json").write_text("{}")
    assert retry._already_resolved("foo__q", dirs, {})[0] is True


def test_already_resolved_ledger_state():
    dirs = {"completed": Path("/nonexistent_completed_xyz")}
    ledger = {retry._ticket("foo__q"): {"state": "settled"}}
    assert retry._already_resolved("foo__q", dirs, ledger)[0] is True


def test_dry_run_makes_no_api_calls(monkeypatch, tmp_path):
    import ea465_vercel as g
    def boom(*a, **k):
        raise RuntimeError("API CALL MADE IN DRY RUN")
    monkeypatch.setattr(g, "send", boom)
    report = retry.dry_run_report(
        "scratchpad/v3_unresolved_investigation/needs_new_judge_request.json",
        "boundless_reasoning_low_v3_spans_v1", limit=3)
    assert report["eligible_to_retry"] >= 1
    assert report["version"] == "v3_retry_failed_v1"


def test_uncertain_cases_constant():
    assert "llama-4-scout__2024-science-s5-q24" in retry.UNCERTAIN_CASES
    assert "minimax-m3.1-flash__2024-sst-s5-q23" in retry.UNCERTAIN_CASES


def test_ticket_distinct_phase():
    t = retry._ticket("m__q")
    assert "provisional_retry_main" in t
    orig = "92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22/boundless_reasoning_low_v3_spans_v1/provisional_main/m__q"
    assert t != orig


REAL = "gemini-3.5-flash-lite__2022-english-s2-q6"


def _dirs(tmp_path):
    d = tmp_path
    dirs = {
        "completed": d / "completed",
        "responses": d / "responses",
        "inflight": d / "inflight",
        "retired": d / "retired",
        "recovery": d / "recovery",
        "root": d,
        "base": d,
    }
    for v in dirs.values():
        if isinstance(v, Path):
            v.mkdir(parents=True, exist_ok=True)
    return dirs


def test_cross_source_resolved_each_source():
    import ea465_live as live
    import ea465_v3_retry_failed as retry
    release = live.Release().routed("vercel", "boundless_reasoning_low_v3_spans_v1")
    # v3 provisional completed
    prov = live.route_root(release, live.LIVE) / "provisional" / "main" / "completed"
    prov.mkdir(parents=True, exist_ok=True)
    (prov / "X__q.json").write_text("{}")
    ok, src = retry.cross_source_resolved("X__q", release)
    assert ok and src == "v3_provisional_completed"
    (prov / "X__q.json").unlink()
    # v2 completed
    v2dir = retry._v2_completed_dir(release)
    v2dir.mkdir(parents=True, exist_ok=True)
    (v2dir / "Y__q.json").write_text("{}")
    ok, src = retry.cross_source_resolved("Y__q", release)
    assert ok and src == "v2_completed"
    (v2dir / "Y__q.json").unlink()
    # overlay
    import json as _j
    from pathlib import Path as _P
    ov = _P("data/consolidated/recovery_overlay_v1.json")
    backup = ov.read_text() if ov.is_file() else None
    ov.write_text(_j.dumps({"compatible_pairs": ["Z__q"]}))
    ok, src = retry.cross_source_resolved("Z__q", release)
    assert ok and src == "approved_overlay"
    if backup is None:
        ov.unlink()
    else:
        ov.write_text(backup)


def test_interruption_before_save_marks_uncertain(monkeypatch, tmp_path):
    import ea465_live as live
    import ea465_vercel as g
    import ea465_v3_retry_failed as retry
    release = live.Release().routed("vercel", "boundless_reasoning_low_v3_spans_v1")
    dirs = _dirs(tmp_path)
    ledger = {retry._ticket(REAL): {"state": "reserved"}}
    monkeypatch.setattr(g, "load_budget", lambda: ledger)
    monkeypatch.setattr(g, "update_ledger", lambda *a, **k: None)
    def boom(*a, **k):
        raise RuntimeError("SEND CALLED")
    monkeypatch.setattr(g, "send", boom)
    monkeypatch.setattr(live, "freeze", lambda *a, **k: None)
    monkeypatch.setattr(live, "atomic", lambda *a, **k: None)
    res = retry.process_one(REAL, release, dirs, ledger, boom)
    assert res["status"] == "uncertain"
    assert "interrupted" in res["reason"] or "no_saved" in res["reason"]


def test_interruption_after_save_resumes(monkeypatch, tmp_path):
    import ea465_live as live
    import ea465_vercel as g
    import ea465_v3_retry_failed as retry
    release = live.Release().routed("vercel", "boundless_reasoning_low_v3_spans_v1")
    dirs = _dirs(tmp_path)
    name = REAL
    ticket = retry._ticket(name)
    ledger = {ticket: {"state": "reserved"}}
    (dirs["responses"] / (name + ".json")).write_text("{}")
    monkeypatch.setattr(g, "load_budget", lambda: ledger)
    monkeypatch.setattr(g, "update_ledger", lambda *a, **k: None)
    monkeypatch.setattr(g, "verify", lambda *a, **k: (_ for _ in ()).throw(ValueError("bad")))
    def boom(*a, **k):
        raise RuntimeError("SEND CALLED")
    monkeypatch.setattr(g, "send", boom)
    monkeypatch.setattr(live, "freeze", lambda *a, **k: None)
    monkeypatch.setattr(live, "atomic", lambda *a, **k: None)
    res = retry.process_one(name, release, dirs, ledger, boom)
    assert res["status"] == "uncertain"


def test_budget_enforcement_includes_held(monkeypatch):
    import ea465_vercel as g
    monkeypatch.setattr(g, "budget_totals", lambda ledger: (4_200_000_000, 100_000_000))
    assert g.STOP_AT == 4_250_000_000
    spent, held = g.budget_totals({})
    assert spent + held == 4_300_000_000
    # over stop-at when adding any positive cost
    assert spent + held + 1 > g.STOP_AT


def test_uncertain_charge_excluded_from_allowlist(tmp_path):
    import json as _j
    import ea465_v3_retry_failed as retry
    data = ["llama-4-scout__2024-science-s5-q24", "minimax-m3.1-flash__2024-sst-s5-q23", "ok__q1"]
    p = tmp_path / "allow.json"
    p.write_text(_j.dumps(data))
    names = retry._names_from_allowlist(p)
    assert "llama-4-scout__2024-science-s5-q24" not in names
    assert "minimax-m3.1-flash__2024-sst-s5-q23" not in names
    assert "ok__q1" in names


def test_safe_resume_no_duplicate(monkeypatch, tmp_path):
    import ea465_live as live
    import ea465_vercel as g
    import ea465_v3_retry_failed as retry
    release = live.Release().routed("vercel", "boundless_reasoning_low_v3_spans_v1")
    dirs = _dirs(tmp_path)
    name = REAL
    (dirs["completed"] / (name + ".json")).write_text("{}")
    ledger = {}
    monkeypatch.setattr(g, "load_budget", lambda: ledger)
    send_calls = {"n": 0}
    def boom(*a, **k):
        send_calls["n"] += 1
        raise RuntimeError("SEND CALLED")
    monkeypatch.setattr(g, "send", boom)
    res = retry.process_one(name, release, dirs, ledger, boom)
    assert send_calls["n"] == 0
    assert res["status"] == "skipped"


def test_offline_reconcile_reserved_case(tmp_path, monkeypatch):
    import ea465_live as live
    import ea465_vercel as gateway
    copied_live = tmp_path / live.PIN
    v3_src = live.LIVE / "vercel" / retry.V3
    (copied_live / "vercel" / retry.V3 / "diagnostic" / "completed").mkdir(parents=True)
    (copied_live / "vercel" / retry.V3 / "teacher_approved_v1.json").write_bytes(
        (v3_src / "teacher_approved_v1.json").read_bytes()
    )
    name = "gemma-4-26b__2022-english-s3-q7"
    retry_dir = copied_live / "vercel" / retry.V3 / "provisional_retry" / "main"
    (retry_dir / "inflight").mkdir(parents=True)
    (retry_dir / "inflight" / f"{name}.json").write_text('{"request":"abc"}', encoding="utf-8")

    ticket = retry._ticket(name)
    budget_path = tmp_path / "budget.json"
    budget_path.write_text(json.dumps({
        ticket: {"state": "reserved", "amount": 1367510, "phase": retry.RETRY_PHASE, "request": "abc"}
    }), encoding="utf-8")

    monkeypatch.setattr(live, "LIVE", copied_live)
    monkeypatch.setattr(gateway, "BUDGET", budget_path)
    monkeypatch.setattr(live, "completed", lambda *a, **kw: {"diag": {}})
    # Fail if any network call is attempted
    monkeypatch.setattr(gateway, "send", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("API call forbidden")))

    out = retry.reconcile_reserved_case(name)
    assert out["state_before"] == "reserved"
    assert out["state_after"] == "uncertain_terminal"
    assert out["preserved_amount_nanodollars"] == 1367510
    assert out["api_calls"] == 0
    assert (retry_dir / "retired_inflight" / f"{name}.json").is_file()
    assert not (retry_dir / "inflight" / f"{name}.json").exists()
    assert (retry_dir / "recovery_queue" / f"{name}.json").is_file()
    assert gateway.load_budget()[ticket]["amount"] == 1367510
