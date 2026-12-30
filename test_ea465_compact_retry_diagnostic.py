import json
from unittest.mock import Mock

import ea465_beatapi as beat
import ea465_compact_retry_diagnostic as diag
import ea465_live as live
import pytest
from quota_limiter import ProviderQuotaExhausted


def make_response(release, response_quote=None):
    if response_quote is None:
        response_quote = "angle ADE = angle ABC and angle AED = angle ACB, so triangle ADE ~ triangle ABC"
    prompt = {
        "results": [{"question_id": "CASE_1", "evaluations": [
            {"item": 0, "awarded": False, "awarded_marks": 0, "attempted": True,
             "evidence": "Given triangle ABC with DE parallel BC.", "reason": "No diagram supplied."},
            {"item": 1, "awarded": True, "awarded_marks": 3, "attempted": True,
             "evidence": response_quote, "reason": "Similarity proves the required ratio."}
        ]}]
    }
    return {"model": beat.MODEL,
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(prompt)}}],
            "usage": {"prompt_tokens": 375, "completion_tokens": 300, "total_tokens": 675}}


@pytest.fixture

def release():
    return live.Release().routed("beatapi")


def test_single_request_persists_provenance_raw_usage_and_strict_grade(release, tmp_path):
    v2_record = live.route_root(release, live.LIVE) / "pilot" / "completed" / f"{diag.NAME}.json"
    v2_before = v2_record.read_bytes() if v2_record.exists() else None
    adapter = Mock()
    response = make_response(release)
    send = Mock(return_value=response)
    record = diag.run_once(release, adapter, tmp_path / "isolated", send=send, confirmed=True)
    send.assert_called_once()
    adapter.acquire.assert_called_once_with(beat.MODEL, record["reserved_tokens"], beat.LIMITS)
    adapter.reconcile.assert_called_once()
    assert record["status"] in ("valid", "manual_review")
    assert record["binding"]["config_version"] == diag.CONFIG_VERSION
    assert record["binding"]["prompt_sha256"] == live.prod.sha(
        diag.prepared_request(release)[2]["messages"][0]["content"].encode())
    assert record["raw_response"] == response
    assert record["usage"] == response["usage"] and record["finish_reason"] == "stop"
    assert (tmp_path / "isolated/result.json").exists()
    assert not (tmp_path / "isolated/inflight.json").exists()
    assert (v2_record.read_bytes() if v2_record.exists() else None) == v2_before
    with pytest.raises(ValueError, match="already attempted"):
        diag.run_once(release, adapter, tmp_path / "isolated", send=send, confirmed=True)
    send.assert_called_once()


def test_invalid_candidate_evidence_is_rejected_and_preserved(release, tmp_path):
    adapter = Mock()
    send = Mock(return_value=make_response(release, "invented proof evidence"))
    record = diag.run_once(release, adapter, tmp_path / "isolated", send=send, confirmed=True)
    assert record["status"] == "rejected"
    assert record["rejection_reason"] == "strict_v7_validation_failed"
    assert record["raw_response"] == send.return_value
    assert "unmatched evidence" in record["error"]["message"]
    with pytest.raises(ValueError, match="already attempted"):
        diag.run_once(release, adapter, tmp_path / "isolated", send=send, confirmed=True)
    send.assert_called_once()


def test_quota_stop_sends_nothing_and_shared_ledger_path(release, tmp_path, monkeypatch):
    adapter = Mock()
    adapter.acquire.side_effect = ProviderQuotaExhausted("fixture")
    send = Mock()
    with pytest.raises(ProviderQuotaExhausted):
        diag.run_once(release, adapter, tmp_path / "isolated", send=send, confirmed=True)
    send.assert_not_called()
    assert not (tmp_path / "isolated/result.json").exists()
    shared = beat.FreeTransport("fixture", diag.SHARED_QUOTA_ROOT)
    assert shared.quota.state_path == diag.SHARED_QUOTA_ROOT / "quota.json"
    assert shared.cooldown == diag.SHARED_QUOTA_ROOT / "next_request.json"
    assert diag.SHARED_QUOTA_ROOT == live.route_root(release, live.LIVE)


def test_request_requires_explicit_confirmation(release, tmp_path):
    adapter, send = Mock(), Mock()
    with pytest.raises(PermissionError, match="confirmation required"):
        diag.run_once(release, adapter, tmp_path / "isolated", send=send)
    adapter.acquire.assert_not_called()
    send.assert_not_called()
