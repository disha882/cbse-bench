"""Offline tests for V3 provisional evaluation, monitoring and promotion."""
import json
import os
import shutil
import sys

import pytest

import ea465_live as live
import ea465_vercel as gateway
import production_v6 as prod

V2 = "boundless_reasoning_low_v2_grouped_v2"
V3 = "boundless_reasoning_low_v3_spans_v1"


class FakeRelease:
    provider = "vercel"
    vercel_config = V3

    def __init__(self, main_names, heldout_names=(), statuses=None, fail_names=()):
        self.jobs = {
            "main": {name: {} for name in main_names},
            "heldout": {name: {} for name in heldout_names},
            "pilot": {"pilot-case": {}},
            "diagnostic": {"diag-case": {}},
        }
        self.statuses = dict(statuses or {})
        self.fail_names = set(fail_names)

    def routed(self, provider, config):
        assert provider == "vercel" and config == V3
        return self

    def prepare(self, phase, name):
        assert phase in ("main", "pilot", "diagnostic")
        body = {"messages": [{"role": "user", "content": name}], "max_tokens": 16}
        return ({"job": name}, {"name": name, "answer": name}, body, 1000)


def _install_fake_runner(tmp_path, monkeypatch, main_names, heldout_names=(),
                         statuses=None, fail_names=(), official_names=()):
    release = FakeRelease(main_names, heldout_names, statuses, fail_names)
    monkeypatch.setattr(live, "Release", lambda: release)
    monkeypatch.setattr(live, "LIVE", tmp_path)
    monkeypatch.setattr(gateway, "BUDGET", tmp_path / "budget.json")
    route = live.route_root(release, tmp_path)
    for name in official_names:
        path = route / "main" / "completed" / (name + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(json.dumps({"official": name}).encode())

    def fake_completed(rel, mode, root, names=None):
        if mode == "diagnostic":
            return {"diag-case": {}}
        folder = root / mode / "completed"
        if not folder.is_dir():
            return {}
        return {p.stem: json.loads(p.read_bytes()) for p in sorted(folder.glob("*.json"))}

    def fake_merged(rel, mode, live_root):
        folder = live_root / "vercel" / V3 / mode / "completed"
        if not folder.is_dir():
            return {}
        return {p.stem: json.loads(p.read_bytes()) for p in sorted(folder.glob("*.json"))}

    def fake_receipt(mode, name, prepared, release=None, config=None):
        return {"mode": mode, "name": name, "request": prod.digest(prepared[2])}

    def fake_verify(response, body, config=None):
        return True

    def fake_usage_cost(response, body):
        return 1000

    calls = []

    def fake_send(body, key):
        name = body["messages"][0]["content"]
        calls.append(name)
        return {"for": name, "usage": {"total_tokens": 1}}

    def fake_evaluate(rel, mode, prepared, response, config=None):
        name = prepared[1]["name"]
        if name in rel.fail_names:
            raise ValueError("invalid evidence test fixture")
        status = rel.statuses.get(name, "valid")
        return status, {"review_status": status, "awarded_marks": 0}

    monkeypatch.setattr(live, "completed", fake_completed)
    monkeypatch.setattr(live, "merged", fake_merged)
    monkeypatch.setattr(live, "receipt", fake_receipt)
    monkeypatch.setattr(live, "evaluate", fake_evaluate)
    monkeypatch.setattr(live, "require_pilot", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("provisional main must not require teacher approval")))
    monkeypatch.setattr(gateway, "verify", fake_verify)
    monkeypatch.setattr(gateway, "usage_cost", fake_usage_cost)
    monkeypatch.setattr(gateway, "send", fake_send)
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "offline")
    return release, route, calls


def _run(argv):
    old = sys.argv
    try:
        sys.argv = ["ea465_vercel.py"] + argv
        return gateway._main()
    finally:
        sys.argv = old


def test_provisional_main_isolated_from_official_and_resumes_without_duplicates(
        tmp_path, monkeypatch):
    names = ["2022-main-q1", "2023-main-q2", "2024-official-q3", "2025-terminal-q4"]
    release, route, calls = _install_fake_runner(
        tmp_path, monkeypatch, names, statuses={"2023-main-q2": "manual_review"},
        official_names=["2024-official-q3"])
    ledger_path = tmp_path / "budget.json"
    ledger_path.write_text(json.dumps({
        f"{live.PIN}/{V3}/provisional_main/2025-terminal-q4": {
            "state": gateway.BILLED_FAILED, "amount": 1000,
            "phase": "provisional_main", "reason": "invalid evidence prior run"},
    }))
    assert _run(["main", "--live", "--provisional", "--config", V3]) in (None, 0)
    assert calls == ["2022-main-q1", "2023-main-q2"]
    assert not (route / "main" / "completed" / "2022-main-q1.json").exists()
    assert not (route / "main" / "completed" / "2023-main-q2.json").exists()
    assert (route / "main" / "completed" / "2024-official-q3.json").exists()
    valid = json.loads((route / "provisional/main/completed/2022-main-q1.json").read_bytes())
    review = json.loads((route / "provisional/main/completed/2023-main-q2.json").read_bytes())
    assert valid["status"] == "valid"
    assert review["status"] == "manual_review"
    assert review["grade"]["review_status"] == "manual_review"
    ledger = json.loads(ledger_path.read_bytes())
    assert set(ledger) == {
        f"{live.PIN}/{V3}/provisional_main/2022-main-q1",
        f"{live.PIN}/{V3}/provisional_main/2023-main-q2",
        f"{live.PIN}/{V3}/provisional_main/2025-terminal-q4",
    }
    assert all(row["phase"] == "provisional_main" for row in ledger.values())
    assert not any(t.startswith(f"{live.PIN}/{V3}/main/") for t in ledger)
    # A second run finds completed and terminal checkpoints; no duplicate billing.
    assert _run(["main", "--live", "--provisional", "--config", V3]) in (None, 0)
    assert calls == ["2022-main-q1", "2023-main-q2"]
    assert json.loads(ledger_path.read_bytes()) == ledger


def test_provisional_failure_is_reserved_under_provisional_ledger(tmp_path, monkeypatch):
    release, route, calls = _install_fake_runner(
        tmp_path, monkeypatch, ["2022-fail-q1"], fail_names={"2022-fail-q1"})
    assert _run(["main", "--live", "--provisional", "--config", V3]) in (None, 0)
    assert calls == ["2022-fail-q1"]
    ledger = json.loads((tmp_path / "budget.json").read_bytes())
    ticket = f"{live.PIN}/{V3}/provisional_main/2022-fail-q1"
    assert ledger[ticket]["state"] == gateway.BILLED_FAILED
    assert ledger[ticket]["phase"] == "provisional_main"
    assert not any(t.startswith(f"{live.PIN}/{V3}/main/") for t in ledger)
    assert (route / "provisional/main/recovery_queue/2022-fail-q1.json").exists()
    assert (route / "provisional/main/responses/2022-fail-q1.json").exists()
    assert not (route / "provisional/main/inflight/2022-fail-q1.json").exists()
    assert not (route / "main/completed/2022-fail-q1.json").exists()


@pytest.mark.parametrize("bad_name,heldout", [
    ("2026-main-q1", ()), ("2022-main-q1", ("2022-main-q1",))])
def test_provisional_rejects_2026_and_heldout_cases(tmp_path, monkeypatch, bad_name, heldout):
    release, route, calls = _install_fake_runner(
        tmp_path, monkeypatch, [bad_name], heldout_names=heldout)
    with pytest.raises(ValueError, match="held-out 2026 cases"):
        _run(["main", "--live", "--provisional", "--config", V3])
    assert calls == []
    assert not (route / "provisional").exists()


@pytest.mark.parametrize("phase,seed_amount,error", [
    ("provisional_main", gateway.STOP_AT, "stop threshold"),
    ("provisional_main", gateway.CAP, "hard cap"),
    ("main", gateway.STOP_AT, "stop threshold"),
])
def test_shared_budget_cutoff_and_hard_cap_apply_to_provisional(
        tmp_path, monkeypatch, phase, seed_amount, error):
    release, route, calls = _install_fake_runner(
        tmp_path, monkeypatch, ["2022-main-q1"])
    ticket = f"{live.PIN}/{V3}/{phase}/2022-seed"
    (tmp_path / "budget.json").write_text(json.dumps({
        ticket: {"state": "settled", "amount": seed_amount, "phase": phase},
    }))
    with pytest.raises(ValueError, match=error):
        _run(["main", "--live", "--provisional", "--config", V3])
    assert calls == []
    assert not (route / "provisional").exists()


def test_failure_breakers_are_phase_isolated(tmp_path, monkeypatch):
    # 40 official failures do not stop provisional evaluation.
    release, route, calls = _install_fake_runner(
        tmp_path, monkeypatch, ["2022-main-ok"])
    official_rows = {
        f"{live.PIN}/{V3}/main/fail-{i}": {
            "state": gateway.BILLED_FAILED, "amount": 1000,
            "phase": "main", "reason": "invalid evidence"}
        for i in range(40)}
    (tmp_path / "budget.json").write_text(json.dumps(official_rows))
    assert gateway.failure_policy(gateway.load_budget(), V3, "main")["stop"] == "sustained_evidence"
    assert _run(["main", "--live", "--provisional", "--config", V3]) in (None, 0)
    assert calls == ["2022-main-ok"]
    assert gateway.failure_policy(gateway.load_budget(), V3, "main")["stop"] == "sustained_evidence"
    # 40 provisional failures stop before any new reservation.
    prov_rows = {
        f"{live.PIN}/{V3}/provisional_main/fail-{i}": {
            "state": gateway.BILLED_FAILED, "amount": 1000,
            "phase": "provisional_main", "reason": "invalid evidence"}
        for i in range(40)}
    (tmp_path / "budget.json").write_text(json.dumps(prov_rows))
    calls.clear()
    assert _run(["main", "--live", "--provisional", "--config", V3]) == 2
    assert calls == []
    report = gateway.provisional_progress(V3)
    assert report["failed"] == 40


def test_provisional_progress_monitor_counts_and_eta(tmp_path, monkeypatch):
    main_names = ["2022-main-%02d" % i for i in range(10)]
    release, route, calls = _install_fake_runner(
        tmp_path, monkeypatch, main_names, official_names=["2022-official-1", "2022-official-2"])
    base = route / "provisional" / "main" / "completed"
    base.mkdir(parents=True)
    rows = [("2022-main-01", "valid"), ("2022-main-02", "valid"),
            ("2022-main-03", "manual_review")]
    for index, (name, status) in enumerate(rows):
        path = base / (name + ".json")
        path.write_bytes(json.dumps({"status": status}).encode())
        stamp = 1_700_000_000 + index * 1800
        os.utime(path, (stamp, stamp))
    ledger = {}
    for name, _status in rows:
        ledger[f"{live.PIN}/{V3}/provisional_main/{name}"] = {
            "state": "settled", "amount": 1000, "phase": "provisional_main"}
    ledger[f"{live.PIN}/{V3}/provisional_main/2022-main-09"] = {
        "state": gateway.BILLED_FAILED, "amount": 1000,
        "phase": "provisional_main", "reason": "invalid evidence"}
    ledger[f"{live.PIN}/{V3}/provisional_main/2022-main-08"] = {
        "state": "reserved", "amount": 500, "phase": "provisional_main"}
    ledger[f"{live.PIN}/other/main/official"] = {
        "state": "settled", "amount": 2000, "phase": "main", "status": "valid"}
    (tmp_path / "budget.json").write_text(json.dumps(ledger))
    # Official progress ignores provisional grade statuses, while spend includes them.
    assert gateway.progress()["valid_production"] == 1
    report = gateway.provisional_progress(V3)
    assert report["completed"] == 3
    assert report["valid"] == 2
    assert report["manual_review"] == 1
    assert report["failed"] == 1
    assert report["pending"] == 1
    assert report["remaining"] == 4
    assert report["expenditure_usd"] == pytest.approx(0.000004)
    assert report["provisional_spent_usd"] == pytest.approx(0.000004)
    assert report["provisional_reserved_usd"] == pytest.approx(0.0000005)
    assert report["total_spent_usd"] == pytest.approx((4000 + 2000) / 1e9)
    assert report["remaining_budget_usd"] == pytest.approx(
        (gateway.CAP - 6000 - 500) / 1e9)
    assert report["stop_remaining_usd"] == pytest.approx(
        (gateway.STOP_AT - 6000 - 500) / 1e9)
    assert report["cases_per_hour"] == pytest.approx(2.0)
    assert report["eta_hours"] == pytest.approx(2.0)
    with pytest.raises(ValueError, match="V3 span"):
        gateway.provisional_progress(V2)


def test_real_v3_manual_review_checkpoints_replay_strictly(tmp_path):
    release = live.Release().routed("vercel", V3)
    source = live.route_root(release, live.LIVE)
    done = live.completed(release, "pilot", source)
    for name in gateway.V3_REVIEW_CONTROLS:
        assert done[name]["status"] == "manual_review"
        assert done[name]["grade"]["review_status"] == "manual_review"
    # Strict replay detects a tampered checkpoint.
    route = tmp_path / "vercel" / V3
    shutil.copytree(source / "pilot" / "completed", route / "pilot" / "completed")
    tampered = route / "pilot" / "completed" / (next(iter(done)) + ".json")
    row = json.loads(tampered.read_bytes())
    row["grade"]["review_status"] = "valid" if row["grade"]["review_status"] != "valid" else "manual_review"
    tampered.write_bytes(json.dumps(row).encode())
    with pytest.raises(ValueError):
        live.completed(release, "pilot", route)


def _approval_root(tmp_path, monkeypatch):
    release = live.Release().routed("vercel", V3)
    source = live.route_root(release, live.LIVE)
    root = tmp_path / "live"
    route = root / "vercel" / V3
    route.mkdir(parents=True)
    shutil.copytree(source / "pilot", route / "pilot")
    shutil.copytree(source / "diagnostic", route / "diagnostic")
    for path in source.glob("*.json"):
        shutil.copyfile(path, route / path.name)
    monkeypatch.setattr(live, "LIVE", root)
    monkeypatch.setattr(gateway, "BUDGET", root / "budget.json")
    return release, root, route


def _write_approval(release, route):
    done = live.completed(release, "pilot", route)
    forms = gateway.v3_review_template(gateway.v3_review_pack(release, route, done))
    for name, record in forms.items():
        record.update(approved_marks=record["awarded_marks"],
                      approved_review_status="manual_review",
                      teacher="Independent Teacher",
                      rationale="Reviewed the candidate work, scheme, evidence and review flag.",
                      approval_reference="OFFLINE-PROV-" + name)
    (route / gateway.V3_REVIEW_APPROVED).write_bytes(
        json.dumps(forms, indent=2, sort_keys=True).encode())


def _provisional_fixture(tmp_path, monkeypatch):
    release, root, route = _approval_root(tmp_path, monkeypatch)
    name = sorted(release.jobs["main"])[0]
    prepared = release.prepare("main", name)
    binding = live.receipt("main", name, prepared, release)
    prov_dir = route / "provisional" / "main" / "completed"
    prov_dir.mkdir(parents=True)
    record = dict(binding=binding, status="manual_review",
                  grade={"review_status": "manual_review", "awarded_marks": 1},
                  response={"fixture": True})
    (prov_dir / (name + ".json")).write_bytes(json.dumps(record).encode())
    ticket = f"{live.PIN}/{V3}/provisional_main/{name}"
    ledger = {ticket: {"state": "settled", "amount": 1000,
                       "phase": "provisional_main", "status": "manual_review",
                       "request": binding["request"]}}
    (root / "budget.json").write_text(json.dumps(ledger))
    real_completed = live.completed

    def completed_stub(rel, mode, base, names=None):
        if mode == "main" and base == route / "provisional":
            folder = base / "main" / "completed"
            return {p.stem: json.loads(p.read_bytes()) for p in sorted(folder.glob("*.json"))}
        return real_completed(rel, mode, base, names)

    monkeypatch.setattr(live, "completed", completed_stub)
    monkeypatch.setattr(gateway, "verify", lambda response, body, config=None: True)
    monkeypatch.setattr(gateway, "usage_cost", lambda response, body: 1000)
    return release, root, route, name, binding, ticket


def test_promotion_requires_genuine_teacher_approval_and_leaves_official_unchanged(
        tmp_path, monkeypatch):
    release, root, route, name, binding, ticket = _provisional_fixture(tmp_path, monkeypatch)
    ledger_before = (root / "budget.json").read_bytes()
    with pytest.raises(ValueError, match="teacher_review_approved_v1.json is missing"):
        gateway.promote_provisional(V3)
    assert not (route / "main" / "completed" / (name + ".json")).exists()
    assert (root / "budget.json").read_bytes() == ledger_before
    (route / "provisional" / "main" / "inflight").mkdir(parents=True)
    (route / "provisional" / "main" / "inflight" / "claim.json").write_text("{}")
    _write_approval(release, route)
    with pytest.raises(ValueError, match="unresolved provisional inflight"):
        gateway.promote_provisional(V3)
    assert (root / "budget.json").read_bytes() == ledger_before


def test_promotion_is_crash_safe_idempotent_and_preserves_records(tmp_path, monkeypatch):
    release, root, route, name, binding, ticket = _provisional_fixture(tmp_path, monkeypatch)
    _write_approval(release, route)
    prov_path = route / "provisional" / "main" / "completed" / (name + ".json")
    official_path = route / "main" / "completed" / (name + ".json")
    # Simulate a crash after the official copy but before ledger re-keying.
    official_path.parent.mkdir(parents=True)
    official_path.write_bytes(prov_path.read_bytes())
    first = gateway.promote_provisional(V3)
    assert first["promoted"] == []
    assert first["already_promoted"] == [name]
    assert official_path.read_bytes() == prov_path.read_bytes()
    ledger = json.loads((root / "budget.json").read_bytes())
    assert ticket not in ledger
    official_ticket = f"{live.PIN}/{V3}/main/{name}"
    assert ledger[official_ticket]["state"] == "settled"
    assert ledger[official_ticket]["amount"] == 1000
    assert ledger[official_ticket]["phase"] == "main"
    assert ledger[official_ticket]["promoted_from"] == "provisional_main"
    assert ledger[official_ticket]["request"] == binding["request"]
    before = (root / "budget.json").read_bytes()
    second = gateway.promote_provisional(V3)
    assert second["promoted"] == []
    assert second["already_promoted"] == [name]
    assert second["official_main_completed"] == 1
    assert (root / "budget.json").read_bytes() == before
    assert prov_path.exists()  # Provisional evidence is retained.


def test_promotion_rejects_conflicting_official_checkpoint(tmp_path, monkeypatch):
    release, root, route, name, binding, ticket = _provisional_fixture(tmp_path, monkeypatch)
    _write_approval(release, route)
    official_path = route / "main" / "completed" / (name + ".json")
    official_path.parent.mkdir(parents=True)
    official_path.write_text('{"different": true}')
    ledger_before = (root / "budget.json").read_bytes()
    with pytest.raises(ValueError, match="official checkpoint conflict"):
        gateway.promote_provisional(V3)
    assert (root / "budget.json").read_bytes() == ledger_before


def test_promotion_rejects_pending_provisional_request(tmp_path, monkeypatch):
    release, root, route, name, binding, ticket = _provisional_fixture(tmp_path, monkeypatch)
    _write_approval(release, route)
    ledger = json.loads((root / "budget.json").read_bytes())
    ledger[ticket]["state"] = "reserved"
    (root / "budget.json").write_text(json.dumps(ledger))
    with pytest.raises(ValueError, match="unresolved provisional ledger request"):
        gateway.promote_provisional(V3)
    assert not (route / "main" / "completed" / (name + ".json")).exists()
