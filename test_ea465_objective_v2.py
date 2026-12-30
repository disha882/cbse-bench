import json
from pathlib import Path

import pytest

import ea465_objective_v2 as v2
from ea465_objective import decision as frozen


def _pilot(qid):
    root = Path(__file__).resolve().parent
    schemes = {x["id"]: x for x in map(json.loads,
        (root / "data/benchmark/pilot20/marking_schemes.jsonl").read_text(encoding="utf-8").splitlines())}
    answers = {x["question_id"]: x for x in map(json.loads,
        (root / "data/pilot_answers_20.jsonl").read_text(encoding="utf-8").splitlines())}
    return answers[qid]["answer"], schemes[qid]


@pytest.mark.parametrize("qid", ["2023-maths-s2-q1", "2023-science-s2-q1"])
def test_real_explicit_final_after_option_explanations(qid):
    answer, scheme = _pilot(qid)
    assert frozen(answer, scheme) is None
    assert v2.decision(answer, scheme)[0] == 1


@pytest.mark.parametrize("answer", [
    "Answer: A, B", "Answer: A or B", "Answer: B\nAnswer: C",
    "Answer: B, but actually C", "Answer: B corrected to C",
    "Answer: B but wrong", "Answer: B\nActually C", "Answer: Both A and R are true",
    "The answer is B", "Option B is wrong. Answer: C, D",
    "Answer: B; however C is correct",
])
def test_ambiguous_or_contradictory_answer_abstains(answer):
    assert v2.explicit_final_option(answer) is None


def test_wrong_explicit_final_scores_zero_not_missing():
    _, scheme = _pilot("2023-maths-s2-q1")
    result = v2.decision("(a) is attractive\nAnswer: (c)", scheme)
    assert result[0] == 0 and "selected" not in result[1]


def test_assertion_reason_is_not_inferred_from_explicit_label():
    from ea465_replay import Audit
    scheme = Audit().schemes["2026-science-s4-q32"]
    text = "Answer: Both A and R are true, but they are not logically related."
    assert v2.decision(text, scheme) is None
