"""Offline regression tests for Windows-safe atomic writes and budget reservation integrity."""
import json
import os
from pathlib import Path

import pytest

import ea465_live as live
import ea465_vercel as gateway


def _lock_error():
    exc = PermissionError("Access is denied")
    exc.winerror = 5
    return exc


def test_atomic_transient_windows_lock_recovers(tmp_path, monkeypatch):
    path = tmp_path / "target.json"
    record = {"a": 1}
    calls = {"n": 0}
    real_replace = os.replace

    def fake_replace(src, dst):
        calls["n"] += 1
        if calls["n"] < 3:
            raise _lock_error()
        return real_replace(src, dst)

    monkeypatch.setattr("ea465_live.os.replace", fake_replace)
    monkeypatch.setattr("ea465_live.time.sleep", lambda seconds: None)

    live.atomic(path, record)

    assert json.loads(path.read_text(encoding="utf-8")) == record
    assert calls["n"] == 3
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_persistent_lock_fails_closed(tmp_path, monkeypatch):
    path = tmp_path / "target.json"
    record = {"a": 2}
    calls = {"n": 0}

    def fake_replace(src, dst):
        calls["n"] += 1
        raise _lock_error()

    monkeypatch.setattr("ea465_live.os.replace", fake_replace)
    monkeypatch.setattr("ea465_live.time.sleep", lambda seconds: None)

    with pytest.raises(PermissionError):
        live.atomic(path, record)

    assert calls["n"] == live.ATOMIC_REPLACE_RETRIES
    assert not path.exists()
    tmps = list(tmp_path.glob("*.tmp"))
    assert len(tmps) == 1
    assert json.loads(tmps[0].read_text(encoding="utf-8")) == record


def test_atomic_non_transient_error_is_not_retried(tmp_path, monkeypatch):
    path = tmp_path / "target.json"
    calls = {"n": 0}

    def fake_replace(src, dst):
        calls["n"] += 1
        raise ValueError("boom")

    monkeypatch.setattr("ea465_live.os.replace", fake_replace)
    monkeypatch.setattr("ea465_live.time.sleep", lambda seconds: None)

    with pytest.raises(ValueError, match="boom"):
        live.atomic(path, {"a": 3})

    assert calls["n"] == 1


def test_atomic_winerror_32_is_retried(tmp_path, monkeypatch):
    path = tmp_path / "target.json"
    record = {"a": 4}
    calls = {"n": 0}
    real_replace = os.replace

    def fake_replace(src, dst):
        calls["n"] += 1
        if calls["n"] == 1:
            exc = OSError("locked")
            exc.winerror = 32
            raise exc
        return real_replace(src, dst)

    monkeypatch.setattr("ea465_live.os.replace", fake_replace)
    monkeypatch.setattr("ea465_live.time.sleep", lambda seconds: None)

    live.atomic(path, record)

    assert json.loads(path.read_text(encoding="utf-8")) == record
    assert calls["n"] == 2


def test_reserve_persisted_recovers_after_transient_lock(tmp_path, monkeypatch):
    budget = tmp_path / "budget.json"
    budget.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(gateway, "BUDGET", budget)

    calls = {"n": 0}
    real_replace = os.replace

    def fake_replace(src, dst):
        calls["n"] += 1
        if calls["n"] == 1:
            raise _lock_error()
        return real_replace(src, dst)

    monkeypatch.setattr("ea465_live.os.replace", fake_replace)
    monkeypatch.setattr("ea465_live.time.sleep", lambda seconds: None)

    ledger = gateway.reserve_persisted("ticket", 1000, phase="pilot")

    assert ledger["ticket"]["state"] == "reserved"
    persisted = json.loads(budget.read_text(encoding="utf-8"))
    assert persisted["ticket"]["state"] == "reserved"


def test_budget_reservation_integrity_duplicate_ticket(tmp_path, monkeypatch):
    budget = tmp_path / "budget.json"
    budget.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(gateway, "BUDGET", budget)

    gateway.reserve_persisted("ticket", 1000, phase="pilot")

    with pytest.raises(ValueError, match="duplicate or unresolved"):
        gateway.reserve_persisted("ticket", 1000, phase="pilot")

    persisted = json.loads(budget.read_text(encoding="utf-8"))
    assert set(persisted) == {"ticket"}


def test_budget_reservation_cap_enforced(tmp_path, monkeypatch):
    budget = tmp_path / "budget.json"
    budget.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(gateway, "BUDGET", budget)

    with pytest.raises(ValueError, match="stop threshold reached"):
        gateway.reserve_persisted("big", gateway.STOP_AT + 1)

    persisted = json.loads(budget.read_text(encoding="utf-8"))
    assert persisted == {}


def test_failed_reservation_does_not_persist_or_dispatch(tmp_path, monkeypatch):
    budget = tmp_path / "budget.json"
    monkeypatch.setattr(gateway, "BUDGET", budget)

    def fail_replace(src, dst):
        raise _lock_error()

    monkeypatch.setattr("ea465_live.os.replace", fail_replace)
    monkeypatch.setattr("ea465_live.time.sleep", lambda seconds: None)

    with pytest.raises(PermissionError):
        gateway.reserve_persisted("ticket", 1000, phase="pilot")

    assert not budget.exists()


def test_update_ledger_preserves_existing_state(tmp_path, monkeypatch):
    budget = tmp_path / "budget.json"
    budget.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(gateway, "BUDGET", budget)

    gateway.reserve_persisted("ticket", 1000, phase="pilot")
    updated = gateway.update_ledger("ticket", state="settled", amount=500)

    assert updated["ticket"]["state"] == "settled"
    assert updated["ticket"]["amount"] == 500
    persisted = json.loads(budget.read_text(encoding="utf-8"))
    assert persisted["ticket"]["state"] == "settled"
    assert persisted["ticket"]["amount"] == 500


def test_atomic_successful_recovery_leaves_original_evidence(tmp_path, monkeypatch):
    path = tmp_path / "target.json"
    first_record = {"first": True}
    second_record = {"second": True}

    calls = {"n": 0}
    real_replace = os.replace

    def fail_replace(src, dst):
        calls["n"] += 1
        raise _lock_error()

    monkeypatch.setattr("ea465_live.os.replace", fail_replace)
    monkeypatch.setattr("ea465_live.time.sleep", lambda seconds: None)

    with pytest.raises(PermissionError):
        live.atomic(path, first_record)

    evidence = list(tmp_path.glob("*.tmp"))
    assert len(evidence) == 1

    monkeypatch.setattr("ea465_live.os.replace", real_replace)
    live.atomic(path, second_record)

    assert json.loads(path.read_text(encoding="utf-8")) == second_record
    # Original evidence file is preserved.
    assert evidence[0].exists()
    assert json.loads(evidence[0].read_text(encoding="utf-8")) == first_record
