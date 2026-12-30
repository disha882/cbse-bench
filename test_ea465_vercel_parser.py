"""Offline regressions for strict Vercel AI Gateway metadata parsing and budget."""
import json

import pytest

import ea465_live as live
import ea465_vercel as gateway
import production_v6 as prod


META = {
    "gateway": {
        "routing": {"finalProvider": "boundless", "fallbacksAvailable": []},
        "cost": "0.00003",
    }
}


def body(max_tokens=4096):
    return gateway.payload({"messages": [{"role": "user", "content": "x"}],
                            "max_tokens": max_tokens})


def response(top=None, nested=None, model=None):
    message = {"role": "assistant", "content": "{}"}
    if nested is not None:
        message["provider_metadata"] = nested
    row = {
        "model": model or gateway.MODEL,
        "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 100,
            "total_tokens": 200,
            "completion_tokens_details": {"reasoning_tokens": 10},
        },
    }
    if top is not None:
        row["provider_metadata"] = top
    return row


def test_top_level_metadata_accepted():
    row = response(top=META)
    assert gateway.gateway_metadata(row) == META
    assert gateway.usage_cost(row, body()) == 30000


def test_nested_metadata_accepted():
    row = response(nested=META)
    assert gateway.gateway_metadata(row) == META
    assert gateway.usage_cost(row, body()) == 30000


def test_identical_metadata_in_both_locations_accepted():
    row = response(top=META, nested=META)
    assert gateway.gateway_metadata(row) == META
    assert gateway.usage_cost(row, body()) == 30000


def test_conflicting_metadata_rejected():
    other = json.loads(json.dumps(META))
    other["gateway"]["routing"]["finalProvider"] = "other"
    with pytest.raises(ValueError, match="conflicting gateway provider_metadata"):
        gateway.gateway_metadata(response(top=META, nested=other))


def test_missing_metadata_rejected():
    with pytest.raises(ValueError, match="missing gateway provider_metadata"):
        gateway.gateway_metadata(response())


@pytest.mark.parametrize("meta,message", [
    ({"gateway": "bad"}, "malformed gateway provider_metadata"),
    ({"gateway": {"routing": "bad", "cost": "0.00003"}}, "malformed gateway routing metadata"),
    ({"gateway": {"routing": {"finalProvider": "boundless"}, "cost": "x"}}, "invalid reported cost"),
])
def test_malformed_metadata_rejected(meta, message):
    with pytest.raises(ValueError, match=message):
        gateway.usage_cost(response(top=meta), body())


@pytest.mark.parametrize("changes", [
    {"finalProvider": "other", "fallbacksAvailable": []},
    {"finalProvider": "boundless", "fallbacksAvailable": ["paid"]},
])
def test_incorrect_provider_rejected(changes):
    meta = json.loads(json.dumps(META))
    meta["gateway"]["routing"].update(changes)
    with pytest.raises(ValueError, match="unverified gateway route"):
        gateway.usage_cost(response(top=meta), body())


def test_wrong_model_rejected():
    with pytest.raises(ValueError, match="unverified gateway route"):
        gateway.usage_cost(response(top=META, model="other/model"), body())


def test_cost_exceeding_reservation_rejected():
    meta = json.loads(json.dumps(META))
    meta["gateway"]["cost"] = "1"
    with pytest.raises(ValueError, match="cost exceeded reservation"):
        gateway.verify(response(top=meta), body(max_tokens=100))


def test_operational_stop_threshold_enforced(tmp_path, monkeypatch):
    monkeypatch.setattr(gateway, "BUDGET", tmp_path / "budget.json")
    ledger = {}
    with pytest.raises(ValueError, match="budget stop threshold reached"):
        gateway.reserve(ledger, "one", gateway.STOP_AT + 1)
    assert ledger == {}


def test_hard_cap_enforced(tmp_path, monkeypatch):
    monkeypatch.setattr(gateway, "BUDGET", tmp_path / "budget.json")
    ledger = {}
    with pytest.raises(ValueError, match="hard cap reached"):
        gateway.reserve(ledger, "one", gateway.CAP + 1)
    assert ledger == {}


def test_persisted_reservations_do_not_overwrite_parallel_state(tmp_path, monkeypatch):
    budget = tmp_path / "budget.json"
    budget.write_text(json.dumps({"other": {"state": "settled", "amount": 1}}), encoding="utf-8")
    monkeypatch.setattr(gateway, "BUDGET", budget)
    first = gateway.reserve_persisted("one", 1000, phase="pilot")
    assert first["one"]["state"] == "reserved"
    gateway.update_ledger("one", state="settled", amount=500)
    with pytest.raises(ValueError, match="stop threshold reached"):
        gateway.reserve_persisted("two", gateway.STOP_AT + 1)
    second = gateway.reserve_persisted("two", 1000)
    assert set(second) == {"other", "one", "two"}
    assert second["one"]["amount"] == 500
    assert second["two"]["state"] == "reserved"


def test_malformed_usage_details_rejected():
    row = response(top=META)
    row["usage"]["completion_tokens_details"] = "bad"
    with pytest.raises(ValueError, match="unverified usage"):
        gateway.usage_cost(row, body())


def test_unexpected_exception_reason_is_sanitized():
    assert gateway.safe_reason(ValueError("bad metadata")) == "bad metadata"
    assert gateway.safe_reason(KeyError("provider_metadata")) == "missing gateway response field"
    assert gateway.safe_reason(TypeError("x")) == "malformed gateway response structure"


def test_saved_diagnostic_response_replays_offline():
    path = next((live.LIVE / "vercel" / gateway.VERSION /
                 "diagnostic/responses").glob("*.json"))
    saved = json.loads(path.read_bytes())
    release = live.Release().routed("vercel")
    prepared = release.prepare("diagnostic", path.stem)
    gateway.verify(saved, prepared[2])
    assert gateway.usage_cost(saved, prepared[2]) == 218969
    status, grade = live.evaluate(release, "diagnostic", prepared, saved)
    assert status == "valid"
    assert grade["awarded_marks"] == 2.0
    assert grade["review_status"] == "ok"


def test_offline_reconciliation_is_idempotent(tmp_path, monkeypatch):
    real_root = live.route_root(live.Release().routed("vercel"), live.LIVE)
    source = next((real_root / "diagnostic/responses").glob("*.json"))
    response = json.loads(source.read_bytes())
    release = live.Release().routed("vercel")
    prepared = release.prepare("diagnostic", source.stem)
    receipt = live.receipt("diagnostic", source.stem, prepared)
    ticket = f"{live.PIN}/{gateway.VERSION}/diagnostic/{source.stem}"
    ledger = {ticket: dict(state="reserved", amount=1321820, phase="diagnostic",
                           request=receipt["request"], failure="KeyError",
                           reason="transport or protocol error")}

    fake_live = tmp_path / "grades"
    fake_budget = tmp_path / "budget.json"
    fake_budget.write_text(json.dumps(ledger), encoding="utf-8")
    monkeypatch.setattr(live, "LIVE", fake_live)
    monkeypatch.setattr(gateway, "BUDGET", fake_budget)
    fake_root = live.route_root(release, fake_live)
    (fake_root / "diagnostic/responses").mkdir(parents=True)
    live.atomic(fake_root / "diagnostic/responses" / source.name, response)
    live.atomic(fake_root / "diagnostic/inflight" / source.name, receipt)

    first = gateway.reconcile_diagnostic()
    second = gateway.reconcile_diagnostic()
    assert first["status"] == "reconciled"
    assert second["status"] == "already_reconciled"
    assert first["reported_cost_nanodollars"] == 218969
    assert second["reported_cost_nanodollars"] == 218969
    saved = json.loads(fake_budget.read_text(encoding="utf-8"))[ticket]
    assert saved["state"] == "settled"
    assert saved["amount"] == 218969
    assert saved["failure"] == "KeyError"
    assert saved["reason"] == "transport or protocol error"
    assert (fake_root / "diagnostic/inflight" / source.name).is_file()
    assert (fake_root / "diagnostic/completed" / source.name).is_file()


def test_inflight_claims_detect_cross_provider_single_and_batch(tmp_path, monkeypatch):
    fake_live = tmp_path / "grades"
    providers = ("vercel/boundless_single_v1", "beatapi/beatapi_free_v2_no_unsupported_reasoning_controls",
                 "groq/config/sha")
    for provider in providers:
        (fake_live / provider / "main/inflight").mkdir(parents=True)
    live.atomic(fake_live / providers[0] / "main/inflight/case.json", {})
    live.atomic(fake_live / providers[1] / "main/inflight/batch.json", {"names": ["batched"]})
    (fake_live / providers[2] / "main/inflight/broken.json").write_bytes(b"{")
    monkeypatch.setattr(live, "LIVE", fake_live)

    claims = gateway.inflight_claims("main")
    assert len(claims) == 3
    assert any(path.stem == "case" for path in gateway.inflight_claims("main", "case"))
    assert any(path.stem == "batch" for path in gateway.inflight_claims("main", "batched"))
    assert any(path.stem == "broken" for path in gateway.inflight_claims("main", "other"))
    with pytest.raises(ValueError, match="unresolved inflight claim"):
        gateway.require_no_inflight("main", "case")


def test_reconciled_diagnostic_checkpoint_replays():
    release = live.Release().routed("vercel")
    root = live.route_root(release, live.LIVE)
    name = next(iter(release.jobs["diagnostic"]))
    assert name in live.completed(release, "diagnostic", root)


def test_frozen_release_and_pinned_snapshot_verify():
    release = live.Release().routed("vercel")
    assert release.summary["policy"] == "ea465_v7"
    assert release.jobs["main"] and release.jobs["heldout"]
    for phase in ("scored", "expanded", "heldout"):
        assert prod.dataset(phase)
