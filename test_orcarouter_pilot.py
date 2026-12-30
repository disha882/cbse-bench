from __future__ import annotations

from pathlib import Path

import auto_marker as am

ROOT = Path(__file__).resolve().parent
PILOT_INPUT = ROOT / "data" / "results" / "attempt_detection_pilot" / "input"


def test_orcarouter_judge_routes_to_free_glm_model(monkeypatch):
    captured = {}

    def fake(prompt, **kwargs):
        captured.update(kwargs)
        return '{"evaluations": []}', {"prompt": 2, "completion": 1, "total": 3}

    monkeypatch.setattr(am, "call_groq_judge", fake)
    text, usage = am.call_judge(
        "prompt", model="z-ai/glm-5.3-flash-free", mock=False,
        judge_provider="orcarouter", api_key="sk-orca-test",
        base_url="https://api.orcarouter.ai/v1", structured_output=True,
    )
    assert text == '{"evaluations": []}'
    assert usage["total"] == 3
    assert captured["api_key_env"] == "ORCAROUTER_API_KEY"
    assert captured["provider_label"] == "OrcaRouter"
    assert captured["base_url"] == "https://api.orcarouter.ai/v1"
    assert captured["model"] == "z-ai/glm-5.3-flash-free"


def test_orcarouter_rejects_paid_model_id(tmp_path):
    rc = am.main([
        "--benchmark", str(PILOT_INPUT / "benchmark.jsonl"),
        "--marking-schemes", str(PILOT_INPUT / "marking_schemes.jsonl"),
        "--answers", str(PILOT_INPUT / "answers.jsonl"),
        "--out-dir", str(tmp_path / "out"),
        "--judge-model", "z-ai/glm-5.3-flash",
        "--judge-provider", "orcarouter",
        "--pilot", "1",
        "--zero-budget",
        "--confirm-free-tier",
        "--rpm", "10", "--tpm", "10000", "--rpd", "50",
        "--max-cumulative-tokens", "1000",
    ])
    assert rc == 2
    assert not (tmp_path / "out").exists()


def test_orcarouter_requires_zero_budget(tmp_path):
    rc = am.main([
        "--benchmark", str(PILOT_INPUT / "benchmark.jsonl"),
        "--marking-schemes", str(PILOT_INPUT / "marking_schemes.jsonl"),
        "--answers", str(PILOT_INPUT / "answers.jsonl"),
        "--out-dir", str(tmp_path / "out"),
        "--judge-model", "z-ai/glm-5.3-flash-free",
        "--judge-provider", "orcarouter",
        "--pilot", "1",
        "--max-cumulative-tokens", "1000",
    ])
    assert rc == 2
    assert not (tmp_path / "out").exists()


def test_orcarouter_dry_run_reuses_three_case_pilot_with_strict_caps(tmp_path, monkeypatch):
    out = tmp_path / "out"
    captured = {}
    original = am.score_batch

    def spy(*args, **kwargs):
        captured.update(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(am, "score_batch", spy)
    rc = am.main([
        "--benchmark", str(PILOT_INPUT / "benchmark.jsonl"),
        "--marking-schemes", str(PILOT_INPUT / "marking_schemes.jsonl"),
        "--answers", str(PILOT_INPUT / "answers.jsonl"),
        "--out-dir", str(out),
        "--judge-model", "z-ai/glm-5.3-flash-free",
        "--judge-provider", "orcarouter",
        "--dry-run",
        "--zero-budget",
        "--confirm-free-tier",
        "--quota-state", str(tmp_path / "quota_state.json"),
        "--pilot", "3",
        "--max-cumulative-tokens", "9000",
        "--rpm", "99", "--tpm", "99999", "--rpd", "999",
    ])
    assert rc == 0
    assert captured["judge_provider"] == "orcarouter"
    assert captured["judge_model"] == "z-ai/glm-5.3-flash-free"
    assert captured["base_url"] == "https://api.orcarouter.ai/v1"
    assert captured["structured_output"] is True
    assert captured["limits"] == {"rpm": 10, "tpm": 10000, "rpd": 50, "tpd": 9000}


def test_orcarouter_default_caps_fill_missing_quota_flags(tmp_path, monkeypatch):
    out = tmp_path / "out"
    captured = {}
    original = am.score_batch

    def spy(*args, **kwargs):
        captured.update(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(am, "score_batch", spy)
    rc = am.main([
        "--benchmark", str(PILOT_INPUT / "benchmark.jsonl"),
        "--marking-schemes", str(PILOT_INPUT / "marking_schemes.jsonl"),
        "--answers", str(PILOT_INPUT / "answers.jsonl"),
        "--out-dir", str(out),
        "--judge-model", "z-ai/glm-5.3-flash-free",
        "--judge-provider", "orcarouter",
        "--dry-run",
        "--zero-budget",
        "--confirm-free-tier",
        "--quota-state", str(tmp_path / "quota_state.json"),
        "--pilot", "1",
    ])
    assert rc == 0
    assert captured["limits"] == {"rpm": 10, "tpm": 10000, "rpd": 50, "tpd": 10000}
    assert captured["judge_provider"] == "orcarouter"
