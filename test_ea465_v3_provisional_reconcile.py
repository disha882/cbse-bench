import json
import os
import sys
from pathlib import Path

import pytest

import ea465_live as live
import ea465_vercel as gateway
import production_v6 as prod
import ea465_v3_provisional_reconcile as recon


V3 = "boundless_reasoning_low_v3_spans_v1"


class FakeRelease:
    provider = "vercel"
    vercel_config = V3

    def __init__(self, name):
        self.name = name
        self.jobs = {"main": {name: {"rubric_sha256": None}}, "heldout": {},
                     "pilot": {}, "diagnostic": {}}
        self.audit = type("Audit", (), {})()
        self.audit.schemes = {"q1": {"marks": 5}}
        # fill rubric hash after creation
        self.jobs["main"][name]["rubric_sha256"] = prod.digest(self.audit.schemes["q1"])

    def routed(self, provider, config):
        assert provider == "vercel" and config == V3
        return self

    def prepare(self, phase, name):
        assert phase == "main"
        body = {"messages": [{"role": "user", "content": name}], "max_tokens": 16}
        return ({"question_id": "q1"}, {"name": name, "answer": name}, body, 1000)


def _setup(tmp_path, monkeypatch, name="case-1", saved_response=None, completed=False, state="reserved"):
    release = FakeRelease(name)
    monkeypatch.setattr(live, "Release", lambda: release)
    monkeypatch.setattr(live, "LIVE", tmp_path)
    monkeypatch.setattr(gateway, "BUDGET", tmp_path / "budget.json")
    route = live.route_root(release, tmp_path)
    prov = route / "provisional" / "main"
    (prov / "inflight").mkdir(parents=True, exist_ok=True)
    (prov / "responses").mkdir(parents=True, exist_ok=True)
    (prov / "completed").mkdir(parents=True, exist_ok=True)
    (prov / "retired_inflight").mkdir(parents=True, exist_ok=True)
    (prov / "recovery_queue").mkdir(parents=True, exist_ok=True)

    prepared = release.prepare("main", name)
    binding = {"config_version": V3, "request": prod.digest(prepared[2]),
               "candidate": prod.digest(prepared[1])}
    # Make receipt match helper's live.receipt by monkeypatching
    def fake_receipt(mode, n, prepared, release=None, config=None):
        return {"config_version": V3, "request": prod.digest(prepared[2]),
                "candidate": prod.digest(prepared[1])}
    monkeypatch.setattr(live, "receipt", fake_receipt)

    (prov / "inflight" / (name + ".json")).write_text(json.dumps(binding))
    if saved_response is not None:
        (prov / "responses" / (name + ".json")).write_text(json.dumps(saved_response))
    if completed:
        (prov / "completed" / (name + ".json")).write_text(json.dumps({"binding": binding, "status": "valid"}))

    ticket = f"{live.PIN}/{V3}/provisional_main/{name}"
    amount = gateway.reserve_cost(prepared[2])
    ledger = {ticket: {"state": state, "amount": amount, "phase": "provisional_main",
                       "request": prod.digest(prepared[2])}}
    (tmp_path / "budget.json").write_text(json.dumps(ledger))

    monkeypatch.setattr(gateway, "verify", lambda response, body, config=None: True)
    monkeypatch.setattr(gateway, "usage_cost", lambda response, body: 1000)
    monkeypatch.setattr(live, "evaluate", lambda *a, **k: ("valid", {"review_status": "ok", "awarded_marks": 1}))
    return release, route, name, binding, amount, prepared


def test_missing_response_preserves_reservation(tmp_path, monkeypatch):
    release, route, name, binding, amount, prepared = _setup(tmp_path, monkeypatch)
    result = recon.reconcile(config=V3, dry_run=False)
    assert result["status"] == "reconciled_uncertain"
    ledger = json.loads((tmp_path / "budget.json").read_text())
    ticket = f"{live.PIN}/{V3}/provisional_main/{name}"
    assert ledger[ticket]["state"] == gateway.UNCERTAIN_TERMINAL
    assert not (route / "provisional" / "main" / "inflight" / (name + ".json")).exists()
    assert (route / "provisional" / "main" / "retired_inflight" / (name + ".json")).exists()
    assert (route / "provisional" / "main" / "recovery_queue" / (name + ".json")).exists()


def test_saved_response_reconciles(tmp_path, monkeypatch):
    release, route, name, binding, amount, prepared = _setup(
        tmp_path, monkeypatch, saved_response={"ok": True})
    result = recon.reconcile(config=V3, dry_run=False)
    assert result["status"] == "reconciled"
    ledger = json.loads((tmp_path / "budget.json").read_text())
    ticket = f"{live.PIN}/{V3}/provisional_main/{name}"
    assert ledger[ticket]["state"] == "settled"
    assert (route / "provisional" / "main" / "completed" / (name + ".json")).exists()


def test_hash_mismatch_raises(tmp_path, monkeypatch):
    release, route, name, binding, amount, prepared = _setup(tmp_path, monkeypatch)
    # corrupt inflight request hash
    p = route / "provisional" / "main" / "inflight" / (name + ".json")
    data = json.loads(p.read_text())
    data["request"] = "bad"
    p.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        recon.reconcile(config=V3, dry_run=False)


def test_repeated_reconciliation_idempotent(tmp_path, monkeypatch):
    release, route, name, binding, amount, prepared = _setup(tmp_path, monkeypatch)
    first = recon.reconcile(config=V3, dry_run=False)
    assert first["status"] == "reconciled_uncertain"
    second = recon.reconcile(config=V3, dry_run=False)
    assert second["status"] == "already_reconciled"


def test_dry_run_does_not_modify(tmp_path, monkeypatch):
    release, route, name, binding, amount, prepared = _setup(tmp_path, monkeypatch)
    before = (tmp_path / "budget.json").read_bytes()
    result = recon.reconcile(config=V3, dry_run=True)
    assert result["dry_run"] is True
    assert (tmp_path / "budget.json").read_bytes() == before
    assert (route / "provisional" / "main" / "inflight" / (name + ".json")).exists()


def test_interruption_during_reconciliation_can_resume(tmp_path, monkeypatch):
    release, route, name, binding, amount, prepared = _setup(tmp_path, monkeypatch)
    # Simulate crash after retired receipt is created but before ledger update.
    claim = route / "provisional" / "main" / "inflight" / (name + ".json")
    retired = route / "provisional" / "main" / "retired_inflight" / (name + ".json")
    retired.write_bytes(claim.read_bytes())
    claim.unlink()
    # ledger still reserved
    result = recon.reconcile(config=V3, dry_run=False)
    assert result["status"] == "reconciled_uncertain"
    ledger = json.loads((tmp_path / "budget.json").read_text())
    ticket = f"{live.PIN}/{V3}/provisional_main/{name}"
    assert ledger[ticket]["state"] == gateway.UNCERTAIN_TERMINAL
