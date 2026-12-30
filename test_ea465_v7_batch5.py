import copy
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import auto_marker as marker
import ea465_v7_batch5 as batch5
import production_v6 as prod


def sample_scheme(qid):
    return {
        "id": qid, "marks": 1, "type": "short",
        "marking_scheme": [{"part": "", "choice": "", "step": "A relevant fact", "marks": 1}],
        "rules": [{"part": "", "choice": "", "any_n": None, "cap": 1}],
        "reference_answer": "A relevant fact", "scheme_rule": "", "accepts_other_relevant": False,
        "has_figure": False,
    }


class FakeRelease:
    def __init__(self, count=5, question_size=16):
        self.audit = SimpleNamespace(questions={}, schemes={}, datasets={
            "expanded": ([], {}, {"benchmark.jsonl": "a" * 64, "marking_schemes.jsonl": "b" * 64}),
            "heldout": ([], {}, {"benchmark.jsonl": "c" * 64, "marking_schemes.jsonl": "d" * 64}),
        })
        self.jobs = {"main": {}}
        for n in range(count):
            qid = f"q{n}"
            scheme = sample_scheme(qid)
            question = {"id": qid, "question": "Q" * question_size, "marks": 1, "type": "short"}
            candidate = {"question_id": qid, "model_id": "model-a", "answer": f"Evidence {qid}",
                         "status": "success"}
            job = {"question_id": qid, "model": "model-a", "model_id": "model-a", "split": "main",
                   "rubric_sha256": prod.digest(scheme), "candidate_sha256": prod.digest(candidate),
                   "output_cap": 4096}
            self.audit.questions[qid] = question
            self.audit.schemes[qid] = scheme
            self.jobs["main"][f"model-a__{qid}"] = job

        def prepare(phase, name):
            job = self.jobs[phase][name]
            qid = job["question_id"]
            candidate = {"question_id": qid, "model_id": "model-a", "answer": f"Evidence {qid}",
                         "status": "success"}
            return job, candidate, {}, 1024

        self.prepare = prepare


def response_for(batch):
    results = []
    for label, items in batch["items_by_label"].items():
        results.append({"question_id": label, "evaluations": [
            {"item": item["item"], "awarded": False, "attempted": True,
             "evidence": f"Evidence {batch['entries'][int(label.split('_')[1]) - 1]['job']['question_id']}",
             "reason": "candidate evidence does not satisfy this point"}
            for item in items]})
    return {"model": prod.JUDGE, "choices": [{"finish_reason": "stop",
            "message": {"content": json.dumps({"results": results})}}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500}}


def test_batch_prompt_reservation_uses_exact_transmitted_prompt_and_respects_tpm():
    release = FakeRelease()
    names = list(release.jobs["main"])
    batch = batch5.build_batch(release, "main", names)
    transmitted = batch["body"]["messages"][0]["content"]
    assert "case_id=CASE_5" in transmitted
    assert batch["binding"]["input_reservation"] == len(transmitted) // 4 + batch5.CHAT_OVERHEAD_RESERVE
    assert batch["reserved_tokens"] == batch["binding"]["input_reservation"] + batch["body"]["max_tokens"]
    assert batch["reserved_tokens"] <= batch5.live.LIMITS["tpm"]
    assert batch["body"]["max_tokens"] in prod.FRESH_OUTPUT_CAPS


def test_batch_builder_defers_prompt_that_cannot_fit_quota_envelope():
    release = FakeRelease(count=1, question_size=18000)
    name = next(iter(release.jobs["main"]))
    with pytest.raises(batch5.TokenBudgetError):
        batch5.build_batch(release, "main", [name])


def test_batch_size_cap_and_duplicate_case_rejected():
    release = FakeRelease(count=6)
    names = list(release.jobs["main"])
    with pytest.raises(ValueError, match="unique"):
        batch5.build_batch(release, "main", [names[0], names[0]])
    with pytest.raises(ValueError, match="1-5"):
        batch5.build_batch(release, "main", names)
    batches, deferred = batch5.plan_batches(release, "main")
    assert not deferred
    planned = [name for b in batches for name in b["binding"]["names"]]
    assert all(1 <= len(b["binding"]["names"]) <= 5 for b in batches)
    assert len(planned) == len(set(planned)) == 6
    assert sum(b["reserved_tokens"] for b in batches) <= len(batches) * batch5.live.LIMITS["tpm"]
    assert [len(b["binding"]["names"]) for b in batches] == [5, 1]


def test_strict_response_validation_rejects_missing_duplicate_wrong_model_and_truncation():
    release = FakeRelease(count=2)
    names = list(release.jobs["main"])
    batch = batch5.build_batch(release, "main", names)
    valid = response_for(batch)
    parsed = batch5.validate_batch_response(batch, valid)
    assert list(parsed) == ["CASE_1", "CASE_2"]
    assert parsed["CASE_1"][0]["evidence"] == "Evidence q0"

    malformed = copy.deepcopy(valid)
    malformed["choices"][0]["message"]["content"] = json.dumps({"results": []})
    with pytest.raises(ValueError, match="missing question ids"):
        batch5.validate_batch_response(batch, malformed)

    malformed = copy.deepcopy(valid)
    malformed["choices"][0]["finish_reason"] = "length"
    with pytest.raises(ValueError, match="incomplete"):
        batch5.validate_batch_response(batch, malformed)

    malformed = copy.deepcopy(valid)
    malformed["model"] = "different-model"
    with pytest.raises(ValueError, match="judge model"):
        batch5.validate_batch_response(batch, malformed)

    malformed = copy.deepcopy(valid)
    malformed["choices"][0]["message"]["content"] = json.dumps({"results": [
        {"question_id": "CASE_1", "evaluations": [{"item": 0, "awarded": False}]},
        {"question_id": "CASE_1", "evaluations": [{"item": 0, "awarded": False}]},
    ]})
    with pytest.raises(ValueError, match="duplicate"):
        batch5.validate_batch_response(batch, malformed)


def test_candidate_evidence_must_be_verbatim():
    release = FakeRelease(count=1)
    batch = batch5.build_batch(release, "main", list(release.jobs["main"]))
    invalid = response_for(batch)
    result = json.loads(invalid["choices"][0]["message"]["content"])
    result["results"][0]["evaluations"][0]["evidence"] = "invented evidence"
    invalid["choices"][0]["message"]["content"] = json.dumps(result)
    with pytest.raises(ValueError, match="unmatched candidate evidence"):
        batch5.validate_batch_response(batch, invalid)


def test_quota_reservation_uses_shared_v7_model_scope_and_estimate():
    release = FakeRelease(count=1)
    batch = batch5.build_batch(release, "main", list(release.jobs["main"]))
    limiter = Mock()
    batch5.reserve_shared_quota(limiter, batch)
    limiter.acquire.assert_called_once_with(prod.JUDGE, batch["reserved_tokens"], batch5.live.LIMITS)


def test_resume_rejects_duplicate_pair_across_distinct_batch_receipts(tmp_path, monkeypatch):
    release = FakeRelease(count=1)
    name = next(iter(release.jobs["main"]))
    batch = batch5.build_batch(release, "main", [name])
    second = copy.deepcopy(batch)
    second["batch_id"] = "second-receipt"
    fake_grade = {"timestamp": "2026-12-01T00:00:00Z", "question_id": "q0"}
    monkeypatch.setattr(batch5, "grade_batch", lambda *args: ([dict(fake_grade)], ["valid"]))
    folder = tmp_path / "main" / "completed"
    folder.mkdir(parents=True)
    for item in (batch, second):
        (folder / f"{item['batch_id']}.json").write_text(json.dumps({
            "binding": item["binding"], "response": {}, "grades": [fake_grade], "statuses": ["valid"]
        }), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate model-question"):
        batch5.completed_batches(release, "main", [batch, second], tmp_path)


def test_resume_skips_completed_batch_without_second_dispatch(tmp_path, monkeypatch):
    release = FakeRelease(count=1)
    monkeypatch.setattr(batch5, "pilot_report", lambda *args: {"passed": True})
    grade = {"timestamp": "2026-12-01T00:00:00Z", "question_id": "q0"}
    monkeypatch.setattr(batch5, "grade_batch", lambda *args: ([dict(grade)], ["valid"]))
    limiter = Mock()
    send = Mock(return_value={})
    lock = tmp_path / "shared-writer.lock"
    output = tmp_path / "isolated-batch-output"

    assert batch5.execute_batches(release, "main", limiter, send,
                                  output_root=output, writer_lock=lock) == 0
    assert batch5.execute_batches(release, "main", limiter, send,
                                  output_root=output, writer_lock=lock) == 0
    send.assert_called_once()
    limiter.acquire.assert_called_once()


def test_batch_pilot_refuses_to_compete_with_single_case_inflight(tmp_path, monkeypatch):
    release = FakeRelease(count=1)
    release.jobs["pilot"] = release.jobs["main"]
    v7_root = tmp_path / "original-v7"
    inflight = v7_root / "pilot" / "inflight" / "case.json"
    inflight.parent.mkdir(parents=True)
    inflight.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(batch5.live, "LIVE", v7_root)
    limiter = Mock()
    send = Mock()
    with pytest.raises(TimeoutError, match="original V7 pilot"):
        batch5.execute_batches(release, "pilot", limiter, send,
                               output_root=tmp_path / "batch5", writer_lock=tmp_path / "lock")
    limiter.acquire.assert_not_called()
    send.assert_not_called()


def test_batch_pilot_refuses_to_repeat_completed_v7_control(tmp_path, monkeypatch):
    release = FakeRelease(count=1)
    release.jobs["pilot"] = release.jobs["main"]
    v7_root = tmp_path / "original-v7"
    completed = v7_root / "pilot" / "completed" / "model-a__q0.json"
    completed.parent.mkdir(parents=True)
    completed.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(batch5.live, "LIVE", v7_root)
    limiter = Mock()
    send = Mock()
    with pytest.raises(ValueError, match="repeat completed V7 controls"):
        batch5.execute_batches(release, "pilot", limiter, send,
                               output_root=tmp_path / "batch5", writer_lock=tmp_path / "lock")
    limiter.acquire.assert_not_called()
    send.assert_not_called()

