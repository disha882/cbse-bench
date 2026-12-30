import json
import pytest
import ea465_live as live
import ea465_vercel as gateway
import ea465_vercel_batch as adapter

PAIR = ["2024-maths-s2-q35__full_correct", "2022-maths-s3-q12__full_correct"]
TICKET = f"{live.PIN}/{adapter.VERSION}/pilot/{adapter.PENDING_BATCH_ID}"


def _setup(tmp_path, monkeypatch, *, response_cost="0.000805854", ledger_amount=805854,
           tamper=None, ledger_extra=None):
    release = live.Release().routed("vercel")
    batch = adapter.build(release, "pilot", PAIR)
    assert batch["batch_id"] == adapter.PENDING_BATCH_ID
    binding = dict(batch["binding"])
    if tamper:
        tamper(binding)
    root = tmp_path / "vercel" / adapter.VERSION / "pilot"
    inflight = root / "inflight" / (adapter.PENDING_BATCH_ID + ".json")
    response_path = root / "responses" / (adapter.PENDING_BATCH_ID + ".json")
    for path in (inflight, response_path):
        path.parent.mkdir(parents=True, exist_ok=True)
    receipt_bytes = json.dumps(binding, sort_keys=True).encode()
    inflight.write_bytes(receipt_bytes)
    max_tokens = batch["body"]["max_tokens"]
    response = dict(
        id="offline-test", object="chat.completion", created=0, model=gateway.MODEL,
        choices=[dict(index=0, finish_reason="length",
                      message=dict(role="assistant", content=""))],
        usage=dict(prompt_tokens=2142, completion_tokens=max_tokens,
                   total_tokens=2142 + max_tokens,
                   completion_tokens_details=dict(reasoning_tokens=max_tokens)),
        provider_metadata={"gateway": {"routing": {
            "finalProvider": "boundless", "fallbacksAvailable": []}, "cost": response_cost}},
    )
    response_bytes = json.dumps(response, sort_keys=True).encode()
    response_path.write_bytes(response_bytes)
    ledger = {
        TICKET: dict(state="billed_pending_validation", amount=ledger_amount,
                     phase="pilot", cases=len(PAIR),
                     request=batch["binding"]["request_sha256"], usage=response["usage"]),
        "unrelated/settled": dict(state="settled", amount=1234, phase="main", status="valid"),
        "unrelated/held": dict(state="uncertain_terminal", amount=5678, phase="main"),
        "unrelated/running": dict(state="reserved", amount=901, phase="main"),
    }
    if ledger_extra:
        ledger.update(ledger_extra)
    budget = tmp_path / "budget.json"
    budget.write_text(json.dumps(ledger, sort_keys=True), encoding="utf-8")
    monkeypatch.setattr(live, "LIVE", tmp_path)
    monkeypatch.setattr(gateway, "BUDGET", budget)
    return dict(root=root, inflight=inflight, response_path=response_path,
                receipt_bytes=receipt_bytes, response_bytes=response_bytes,
                budget=budget, ledger=ledger, batch=batch)


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_reconcile_pending_adaptive_batch_success(tmp_path, monkeypatch):
    state = _setup(tmp_path, monkeypatch)
    result = adapter.reconcile_pending_pilot_batch()
    assert result["status"] == "reconciled"
    assert result["reported_cost_nanodollars"] == 805854
    assert result["state"] == "billed_failed"
    retired = state["root"] / "retired_inflight" / (adapter.PENDING_BATCH_ID + ".json")
    assert not state["inflight"].exists()
    assert retired.exists()
    assert retired.read_bytes() == state["receipt_bytes"]
    assert state["response_path"].read_bytes() == state["response_bytes"]
    assert not list((state["root"] / "completed").glob("*.json")) if (state["root"] / "completed").exists() else True
    entry = _read(state["budget"])[TICKET]
    assert entry["state"] == "billed_failed"
    assert entry["amount"] == 805854
    assert entry["outcome"] == "failed_terminal_no_grade"
    marker = entry["reconciliation"]
    assert marker["outcome"] == "failed_terminal_no_grade"
    assert marker["response_sha256"] == adapter.prod.digest(json.loads(state["response_bytes"]))
    assert marker["receipt_sha256"] == adapter.prod.digest(json.loads(state["receipt_bytes"]))
    assert marker["request"] == state["batch"]["binding"]["request_sha256"]
    assert marker["reported_cost_nanodollars"] == 805854
    assert marker["completion_checkpoint_created"] is False
    assert marker["retired_inflight"] == str(retired)


def test_reconcile_pending_adaptive_batch_is_idempotent(tmp_path, monkeypatch):
    state = _setup(tmp_path, monkeypatch)
    first = adapter.reconcile_pending_pilot_batch()
    after_first = state["budget"].read_bytes()
    second = adapter.reconcile_pending_pilot_batch()
    assert first["status"] == "reconciled"
    assert second["status"] == "already_reconciled"
    assert second["reported_cost_nanodollars"] == 805854
    assert state["budget"].read_bytes() == after_first
    retired = state["root"] / "retired_inflight" / (adapter.PENDING_BATCH_ID + ".json")
    assert retired.read_bytes() == state["receipt_bytes"]
    assert state["response_path"].read_bytes() == state["response_bytes"]
    assert not state["inflight"].exists()


@pytest.mark.parametrize("field", ["candidates", "rubrics", "jobs", "request_sha256"])
def test_reconcile_rejects_mismatched_hashes(tmp_path, monkeypatch, field):
    def tamper(binding):
        if field == "request_sha256":
            binding[field] = "0" * 64
        else:
            binding[field][0] = "0" * 64
    state = _setup(tmp_path, monkeypatch, tamper=tamper)
    before = state["budget"].read_bytes()
    with pytest.raises(ValueError, match="identity or hash mismatch"):
        adapter.reconcile_pending_pilot_batch()
    assert state["budget"].read_bytes() == before
    assert state["inflight"].exists()
    retired = state["root"] / "retired_inflight" / (adapter.PENDING_BATCH_ID + ".json")
    assert not retired.exists()


def test_reconcile_rejects_incorrect_cost(tmp_path, monkeypatch):
    state = _setup(tmp_path, monkeypatch, response_cost="0.000800000")
    before = state["budget"].read_bytes()
    with pytest.raises(ValueError, match="billed amount"):
        adapter.reconcile_pending_pilot_batch()
    assert state["budget"].read_bytes() == before
    assert state["inflight"].exists()
    assert not (state["root"] / "retired_inflight" / (adapter.PENDING_BATCH_ID + ".json")).exists()


def test_reconcile_rejects_mismatched_ledger_amount(tmp_path, monkeypatch):
    state = _setup(tmp_path, monkeypatch, ledger_amount=800000)
    before = state["budget"].read_bytes()
    with pytest.raises(ValueError, match="billed-pending state"):
        adapter.reconcile_pending_pilot_batch()
    assert state["budget"].read_bytes() == before
    assert state["inflight"].exists()


def test_reconcile_preserves_unrelated_ledger_entries(tmp_path, monkeypatch):
    state = _setup(tmp_path, monkeypatch, ledger_extra={
        "unrelated/new-reservation": dict(state="billed_failed", amount=42, phase="main")})
    before = _read(state["budget"])
    adapter.reconcile_pending_pilot_batch()
    after = _read(state["budget"])
    assert set(after) == set(before)
    for key, value in before.items():
        if key != TICKET:
            assert after[key] == value
