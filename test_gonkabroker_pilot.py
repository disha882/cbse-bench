from __future__ import annotations

import json
import socket
import urllib.error
from pathlib import Path

import auto_marker as am
import prepare_gonkabroker_attempt_pilot as prep
import reconcile_gonkabroker_dns_quota as repair
from quota_limiter import DailyQuotaExhausted, QuotaLimiter


def test_gonkabroker_routes_through_openai_compatible_judge(monkeypatch):
    captured = {}

    def fake(prompt, **kwargs):
        captured.update(kwargs)
        return '{"evaluations": []}', {"prompt": 2, "completion": 1, "total": 3}

    monkeypatch.setattr(am, "call_groq_judge", fake)
    text, usage = am.call_judge("prompt", model="zai-org/GLM-5.3-Flash", mock=False,
                                judge_provider="gonkabroker", base_url="https://proxy.gonkabroker.com/v1",
                                structured_output=True)
    assert text == '{"evaluations": []}'
    assert usage["total"] == 3
    assert captured["api_key_env"] == "GONKABROKER_API_KEY"
    assert captured["base_url"] == "https://proxy.gonkabroker.com/v1"


def test_prepare_pilot_reuses_three_cases_and_verified_v6_schemes(tmp_path):
    out = tmp_path / "isolated" / "input"
    assert prep.main(["--out-dir", str(out)]) == 0
    manifest = json.loads((out / "pilot_manifest.json").read_text(encoding="utf-8"))
    benchmark = prep.load_jsonl(out / "benchmark.jsonl")
    schemes = prep.load_jsonl(out / "marking_schemes.jsonl")
    answers = prep.load_jsonl(out / "answers.jsonl")
    assert manifest["case_count"] == 3
    assert manifest["scheme_source"].replace("\\", "/").endswith("v6_full2000/marking_schemes.jsonl")
    assert [row["id"] for row in benchmark] == manifest["question_ids"]
    assert [row["id"] for row in schemes] == manifest["question_ids"]
    assert {row["question_id"] for row in answers} == set(manifest["question_ids"])


def test_gonkabroker_token_quota_blocks_cumulative_overrun(tmp_path):
    limiter = QuotaLimiter(tmp_path / "quota.json", provider="gonkabroker",
                           project="attempt-detection-pilot", api_key="test-key")
    limits = {"rpm": 10, "tpm": 10000, "rpd": 100, "tpd": 10000}
    limiter.acquire("zai-org/GLM-5.3-Flash", 7000, limits)
    try:
        limiter.acquire("zai-org/GLM-5.3-Flash", 3001, limits)
    except DailyQuotaExhausted:
        pass
    else:
        raise AssertionError("quota limiter must block requests that exceed the cumulative 10k token cap")


def _run_gonkabroker_transport_failure(tmp_path, monkeypatch, failure):
    limiter = QuotaLimiter(tmp_path / "quota.json", provider="gonkabroker",
                           project="attempt-detection-pilot", api_key="test-key")
    limits = {"rpm": 10, "tpm": 10000, "rpd": 100, "tpd": 10000}

    def fail_before_response(*args, **kwargs):
        raise failure

    monkeypatch.setattr("urllib.request.urlopen", fail_before_response)
    try:
        am.call_judge("short test prompt", model="zai-org/GLM-5.3-Flash", mock=False,
                      judge_provider="gonkabroker", api_key="test-key",
                      base_url="https://proxy.gonkabroker.com/v1", max_retries=1,
                      max_output_tokens=100, quota_limiter=limiter, limits=limits)
    except RuntimeError:
        pass
    else:
        raise AssertionError("transport failure should be returned as an error")
    return limiter.snapshot("zai-org/GLM-5.3-Flash")


def test_gonkabroker_confirmed_dns_failure_releases_reservation(tmp_path, monkeypatch):
    snap = _run_gonkabroker_transport_failure(
        tmp_path, monkeypatch, urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")))
    assert snap["tokens_today"] == 0
    assert snap["requests_today"] == 0
    assert snap["tokens_this_minute"] == 0
    assert snap["requests_this_minute"] == 0
    assert not snap["local_daily_exhausted"]
    assert not snap["provider_daily_exhausted"]


def test_gonkabroker_timeout_keeps_conservative_reservation(tmp_path, monkeypatch):
    snap = _run_gonkabroker_transport_failure(tmp_path, monkeypatch, socket.timeout("timed out"))
    assert snap["tokens_today"] > 0
    assert snap["requests_today"] == 1
    assert snap["tokens_this_minute"] > 0
    assert snap["requests_this_minute"] == 1


def test_gonkabroker_connection_reset_keeps_conservative_reservation(tmp_path, monkeypatch):
    snap = _run_gonkabroker_transport_failure(
        tmp_path, monkeypatch, urllib.error.URLError(ConnectionResetError("connection reset")))
    assert snap["tokens_today"] > 0
    assert snap["requests_today"] == 1


def _write_reconciliation_fixture(out):
    out.mkdir()
    model = "zai-org/GLM-5.3-Flash"
    scope = f"gonkabroker::attempt-detection-pilot::{model}"
    (out / "run_manifest.json").write_text(json.dumps({
        "judge_provider": "gonkabroker", "judge_model": model, "zero_budget": True,
        "max_cumulative_tokens": 10000, "processed_this_run": 3, "cumulative_tokens": 0,
    }), encoding="utf-8")
    rows = [{"question_id": f"q{i}", "judge_provider": "gonkabroker", "judge_model_id": model,
             "review_status": "judge_error", "error_status": "network: getaddrinfo failed",
             "token_usage": {"total": 0}} for i in range(3)]
    (out / "scores.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    record = {"requests_today": 3, "tokens_today": 9535, "requests_this_minute": 3,
              "tokens_this_minute": 9535, "minute_start": 0,
              "daily_exhausted": True, "provider_daily_exhausted": False}
    (out / "quota_state.json").write_text(json.dumps({"scopes": {scope: record}}), encoding="utf-8")
    aggregate = {"requests": 3, "tokens": 9535,
                 "by_scope": {scope: {"requests": 3, "tokens": 9535}}}
    (out / "session_usage.json").write_text(json.dumps({"requests": 0, "tokens": 0,
                                                          "by_scope": {}, "aggregate": aggregate}), encoding="utf-8")
    return scope


def test_confirmed_dns_reservations_can_be_reconciled_without_reset(tmp_path):
    out = tmp_path / "run"
    scope = _write_reconciliation_fixture(out)
    result = repair.reconcile(out, apply=True)
    quota = json.loads((out / "quota_state.json").read_text(encoding="utf-8"))
    session = json.loads((out / "session_usage.json").read_text(encoding="utf-8"))
    record = quota["scopes"][scope]
    assert result["released_tokens"] == 9535
    assert record["tokens_today"] == record["requests_today"] == 0
    assert record["daily_exhausted"] is False
    assert record["provider_daily_exhausted"] is False
    assert session["aggregate"]["tokens"] == session["aggregate"]["requests"] == 0
    assert (out / "quota_reconciliation.json").exists()


def test_reconciliation_refuses_ambiguous_or_mixed_results(tmp_path):
    out = tmp_path / "run"
    _write_reconciliation_fixture(out)
    scores_path = out / "scores.jsonl"
    rows = [json.loads(line) for line in scores_path.read_text(encoding="utf-8").splitlines()]
    rows[0]["error_status"] = "network: timed out"
    scores_path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    try:
        repair.reconcile(out, apply=True)
    except ValueError:
        pass
    else:
        raise AssertionError("ambiguous failures must keep their quota reservation")


def test_empty_final_content_preserves_diagnostics_and_reconciles_usage(tmp_path, monkeypatch):
    payload = {
        "id": "gonka-response-1", "model": "zai-org/GLM-5.3-Flash", "provider": "gonka",
        "choices": [{"message": {"content": "", "reasoning_content": "private reasoning"},
                     "finish_reason": "length"}],
        "usage": {"prompt_tokens": 40, "completion_tokens": 60, "total_tokens": 100,
                  "completion_tokens_details": {"reasoning_tokens": 45}},
    }

    class FakeResponse:
        status = 200
        headers = {"x-request-id": "req-empty-content"}

        def read(self):
            return json.dumps(payload).encode()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **kw: FakeResponse())
    limiter = QuotaLimiter(tmp_path / "quota.json", provider="gonkabroker",
                           project="attempt-detection-pilot", api_key="test-key")
    limits = {"rpm": 10, "tpm": 1000, "rpd": 10, "tpd": 1000}
    try:
        am.call_judge("prompt", model="zai-org/GLM-5.3-Flash", mock=False,
                      judge_provider="gonkabroker", api_key="test-key",
                      base_url="https://proxy.gonkabroker.com/v1", max_retries=1,
                      max_output_tokens=64, quota_limiter=limiter, limits=limits)
    except am.EmptyJudgeResponseError as exc:
        assert exc.usage == {"prompt": 40, "completion": 60, "total": 100}
        assert exc.diagnostics["finish_reason"] == "length"
        assert exc.diagnostics["reasoning_content_present"] is True
        assert exc.diagnostics["usage"]["reasoning_tokens"] == 45
        assert exc.diagnostics["request_id"] == "req-empty-content"
    else:
        raise AssertionError("reasoning-only content must never be returned as a grade")
    assert limiter.snapshot("zai-org/GLM-5.3-Flash")["tokens_today"] == 100


def test_empty_response_diagnostics_are_saved_without_grading_reasoning(monkeypatch):
    usage = {"prompt": 12, "completion": 28, "total": 40}
    diagnostics = {"finish_reason": "length", "content_empty": True,
                   "reasoning_content_present": True, "usage": {**usage, "reasoning_tokens": 20}}

    def empty_response(*args, **kwargs):
        raise am.EmptyJudgeResponseError(usage, diagnostics)

    monkeypatch.setattr(am, "call_judge", empty_response)
    q = {"id": "q1", "question": "Q?", "marks": 2, "type": "short"}
    scheme = {"id": "q1", "marks": 2,
              "marking_scheme": [{"part": "", "choice": "", "step": "step", "marks": 2}],
              "rules": [], "has_figure": False, "type": "short"}
    candidate = {"question_id": "q1", "model_id": "answer-model", "answer": "answer", "status": "success"}
    result = am.score_question(q, scheme, candidate, judge_model="zai-org/GLM-5.3-Flash",
                               mock=False, judge_provider="gonkabroker", max_retries=3)
    assert result["review_status"] == "judge_error"
    assert result["token_usage"] == usage
    assert result["response_diagnostics"] == diagnostics
    assert result["raw_judge_response"] is None
    assert result["counts_toward_performance"] is False
