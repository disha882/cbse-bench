import json
import pytest
import auto_marker as marker
import production_v6 as p
from ea465_candidates import failure, freeze, resolve
from ea465_objective import decision, option, reference
from ea465_replay import Audit, recompute, verify_response


@pytest.fixture(scope="module")
def audit():
    return Audit()


def test_grace_is_paper_specific(audit):
    s = audit.schemes["2024-sst-s1-q3"]
    assert reference(s) is None
    for choice in "ABCD":
        assert decision(f"({choice})", s)[0] == 1
    assert decision("(C)", dict(s, id="2024-sst-s2-q3")) is None
    assert decision("", s) is None
    assert decision("No answer", s) is None


def test_assertion_labels_are_not_choices(audit):
    s = audit.schemes["2026-science-s4-q32"]
    text = "**Answer:** Both A and R are true, but they are not logically related."
    assert option(text) is None
    assert decision(text, s) is None
    assert decision("(A) " + text, s) is None
    assert decision("(B)", s)[0] == 0
    assert decision("(A)", s)[0] == 1


@pytest.mark.parametrize("text", ["A bright day", "Canada", "Answer: Both", "B or C",
                                   "Answer: (A) or (B)", "Assertion (A) is true", "A and R are true"])
def test_abstain(text):
    assert option(text) is None


@pytest.mark.parametrize("extra", [dict(status="empty"), dict(status="error"), dict(error="timeout"),
                                   dict(finish_reason="FinishReason.MAX_TOKENS"), dict(finish_reason="length"),
                                   dict(truncated=True), dict(http_status=429), dict(mock=True),
                                   dict(answer=None), dict(finish_reason=None)])
def test_failure_before_blank(extra, audit):
    row = dict(answer="", status="success", finish_reason="stop")
    row.update(extra)
    assert failure(row)
    s = audit.schemes["2024-sst-s1-q3"]
    assert recompute(row, s) is None
    grade = marker.score_question(audit.questions[s["id"]], s, row, judge_model=p.JUDGE, mock=False)
    assert not grade["counts_toward_performance"]


def test_true_blank():
    assert recompute(dict(answer="", status="success", finish_reason="stop"), {})[0] == 0
    assert recompute(None, {}) is None


def test_conflict_priority_and_no_mutation():
    a = dict(kind="canonical", model_id="original", failure=None, answer_sha256="one")
    b = dict(kind="recovery", model_id="actual", failure=None, answer_sha256="two")
    assert resolve([a, b]) == (a, "canonical_wins_conflict")
    assert resolve([dict(a, failure="truncated"), b])[0]["model_id"] == "actual"


def test_no_snapshot_overwrite(tmp_path):
    f = tmp_path / "test"
    freeze(f, b"a")
    freeze(f, b"a")
    with pytest.raises(ValueError):
        freeze(f, b"b")
    assert f.read_bytes() == b"a"


def test_tamper_rejected_across_sources(audit):
    from run_production_evaluation import MODELS_V3
    model = "gpt-oss-20b"
    source = p.DETERMINISTIC_OVERLAY_EXPANDED / "expanded" / model / "scores.jsonl"
    answers = {a["question_id"]: a for a in p.rows((p.ROOT / dict(MODELS_V3)[model]).read_bytes())}
    for g in p.rows(source.read_bytes()):
        i = g["question_id"]
        a = answers[i]
        if recompute(a, audit.schemes[i]):
            break
    key = model, i
    audit.validate(key, a, g, "expanded", source)
    for bad in [dict(g, awarded_marks=-1), dict(g, awarded_marks=2),
                dict(g, awarded_marks=float("nan")), dict(g, evaluated_model_id="other"),
                dict(g, judge_model_id="other"), dict(g, awarded_marks=1-g["awarded_marks"]),
                dict(g, production=dict(g["production"], rubric_sha256="0"*64)),
                dict(g, production=dict(g["production"], answer_sha256="0"*64))]:
        with pytest.raises(ValueError):
            audit.validate(key, a, bad, "expanded", p.CANDIDATE_RECONCILIATION_OVERLAY / "bad")
    for src, phase in [(p.CROSS_PHASE_RECOVERY_OVERLAY, "expanded"),
                       (p.LEGACY, "scored"), (p.GRADES, "heldout")]:
        with pytest.raises(ValueError):
            audit.validate(key, a, g, phase, src / "bad")
    with pytest.raises(ValueError):
        audit.validate(key, dict(a, answer="changed"), g, "expanded", source)


def test_false_evidence_and_batch_rejected(audit):
    path = p.GRADES / "scored/meta-muse-ember/scores.jsonl"
    g = next(x for x in p.rows(path.read_bytes()) if x["review_status"] == "ok" and x.get("batch_case_id"))
    s = audit.schemes[g["question_id"]]
    with pytest.raises(ValueError, match="batch_order"):
        verify_response(dict(g, batch_case_id="CASE_99"), s, "bogus")
    raw = json.loads(g["raw_judge_response"])
    case = next(x for x in raw["results"] if x["question_id"] == g["batch_case_id"])
    case["evaluations"][0]["evidence"] = "fabricated quote"
    with pytest.raises(ValueError):
        verify_response(dict(g, raw_judge_response=json.dumps(raw)), s, "actual answer")
