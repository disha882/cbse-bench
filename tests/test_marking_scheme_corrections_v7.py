import json
from pathlib import Path

import pytest

import auto_marker


ROOT = Path(__file__).resolve().parents[1]


def load_ms(version, qid):
    p = ROOT / "data" / "benchmark" / version / "marking_schemes.jsonl"
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        o = json.loads(line)
        if o["id"] == qid:
            return o
    raise KeyError(qid)


def score(version, qid, answer, *, mock=True):
    scheme = load_ms(version, qid)
    q = {"id": qid, "question": "q", "marks": scheme["marks"], "type": scheme.get("type", "short")}
    cand = {"answer": answer, "status": "success", "model_id": "test"}
    res = auto_marker.score_question(q, scheme, cand, judge_model="mock", mock=mock)
    return res, scheme


def rubric_items(scheme):
    return [it for it in auto_marker.build_items(scheme) if it["kind"] == "rubric"]


def test_q8_q9_have_no_point_marks_and_have_content_expression_rubrics():
    for qid in ["2023-english-s4-q8", "2023-english-s4-q9"]:
        s = load_ms("v7_full2000", qid)
        assert sum(float(st.get("marks", 0)) for st in s["marking_scheme"]) == 0
        labels = [(r.get("part"), r.get("label"), r.get("marks")) for r in s["rules"] if r.get("kind") == "rubric"]
        # each part has Content 2 and Expression 1
        parts = sorted({p for p, _, _ in labels})
        for p in parts:
            assert (p, "Content", 2) in labels
            assert (p, "Expression", 1) in labels
        assert "complete answer" in s["scheme_rule"].lower()
        assert "partial answer" in s["scheme_rule"].lower()
        assert "more than 3 grammatical/spelling mistakes" in s["scheme_rule"].lower()
        assert "answer any" in s["scheme_rule"].lower()


def test_q10_q11_have_content_expression_accuracy_rubrics_only():
    for qid in ["2023-english-s4-q10", "2023-english-s4-q11"]:
        s = load_ms("v7_full2000", qid)
        assert sum(float(st.get("marks", 0)) for st in s["marking_scheme"]) == 0
        labels = [(r.get("choice"), r.get("label"), r.get("marks")) for r in s["rules"] if r.get("kind") == "rubric"]
        for choice in ["a", "b"]:
            assert (choice, "Content", 3) in labels
            assert (choice, "Expression", 2) in labels
            assert (choice, "Accuracy", 1) in labels
        assert len([r for r in s["rules"] if r.get("kind") == "rubric"]) == 6
        assert "answer any one" in s["scheme_rule"].lower()


def test_q5_has_official_partial_credit_and_organisation_accuracy():
    s = load_ms("v7_full2000", "2025-english-s3-q5")
    labels = [(r.get("choice"), r.get("label"), r.get("marks")) for r in s["rules"] if r.get("kind") == "rubric"]
    for choice in ["a", "b"]:
        assert (choice, "Content", 2) in labels
        assert (choice, "Organisation of ideas", 2) in labels
        assert (choice, "Accuracy", 1) in labels
    assert "partial credit 1 mark if only two value points are included" in s["scheme_rule"].lower()
    assert "analytical paragraph" in s["scheme_rule"].lower()


def test_science_q31_option_b_has_diagram_labels_and_conditions():
    s = load_ms("v7_full2000", "2024-science-s2-q31")
    b_steps = [st for st in s["marking_scheme"] if st.get("choice") == "b"]
    assert len(b_steps) == 6
    assert abs(sum(float(st["marks"]) for st in b_steps) - 3.0) < 1e-9
    assert b_steps[0]["marks"] == 0.5
    assert [st["marks"] for st in b_steps[1:4]] == [0.5, 0.5, 0.5]
    assert [st["marks"] for st in b_steps[4:6]] == [0.5, 0.5]
    texts = " ".join(st["step"].lower() for st in b_steps)
    assert "diagram" in texts
    assert "labelling a" in texts and "labelling b" in texts and "labelling c" in texts
    assert "tiny water droplets" in texts
    assert "sun at the back" in texts
    # no invented per-phenomenon split
    assert "dispersion" not in texts and "internal reflection" not in texts and "refraction" not in texts


def test_q31_diagram_only_gets_half_mark_when_steps_awarded():
    s = load_ms("v7_full2000", "2024-science-s2-q31")
    items = auto_marker.build_items(s)
    # simulate judge awarding only the diagram step for option b
    evals = []
    for it in items:
        awarded = (it["kind"] == "step" and it.get("choice") == "b" and "Diagram of rainbow" in it.get("text", ""))
        evals.append({"item": it["item"], "awarded": awarded, "awarded_marks": it["marks"] if awarded else 0.0, "attempted": True if it.get("choice") == "b" else False, "reason": "t"})
    awarded, details, rubrics, review = auto_marker.apply_rules(s, items, evals)
    assert awarded == pytest.approx(0.5)
    assert review in ("ok", "manual_review")


def test_q31_option_a_full_marks_when_all_steps_awarded():
    s = load_ms("v7_full2000", "2024-science-s2-q31")
    items = auto_marker.build_items(s)
    evals = []
    for it in items:
        awarded = (it["kind"] == "step" and it.get("choice") == "a")
        evals.append({"item": it["item"], "awarded": awarded, "awarded_marks": it["marks"] if awarded else 0.0, "attempted": True if it.get("choice") == "a" else False, "reason": "t"})
    awarded, details, rubrics, review = auto_marker.apply_rules(s, items, evals)
    assert awarded == pytest.approx(3.0)


def test_rubric_partial_credit_respected_for_english_descriptive():
    # Q10: content 3 but allow partial 1; candidate attempted option (a) only.
    s = load_ms("v7_full2000", "2023-english-s4-q10")
    items = auto_marker.build_items(s)
    evals = []
    for it in items:
        choice = it.get("choice")
        if it["kind"] == "step":
            evals.append({"item": it["item"], "awarded": False, "awarded_marks": 0.0, "attempted": choice == "a", "reason": "guidance only"})
        elif choice == "a" and it.get("label") == "Content":
            evals.append({"item": it["item"], "awarded": True, "awarded_marks": 1.0, "attempted": True, "reason": "partial"})
        elif choice == "a" and it.get("label") == "Expression":
            evals.append({"item": it["item"], "awarded": True, "awarded_marks": 1.0, "attempted": True, "reason": "partial"})
        elif choice == "a" and it.get("label") == "Accuracy":
            evals.append({"item": it["item"], "awarded": True, "awarded_marks": 1.0, "attempted": True, "reason": "ok"})
        else:
            evals.append({"item": it["item"], "awarded": False, "awarded_marks": 0.0, "attempted": False, "reason": "other alternative not attempted"})
    awarded, details, rubrics, review = auto_marker.apply_rules(s, items, evals)
    assert awarded == pytest.approx(3.0)


def test_rubric_partial_credit_respected_for_q5_content():
    s = load_ms("v7_full2000", "2025-english-s3-q5")
    items = auto_marker.build_items(s)
    evals = []
    for it in items:
        choice = it.get("choice")
        if it["kind"] == "step":
            evals.append({"item": it["item"], "awarded": False, "awarded_marks": 0.0, "attempted": choice == "a", "reason": "guidance only"})
        elif choice == "a" and it.get("label") == "Content":
            evals.append({"item": it["item"], "awarded": True, "awarded_marks": 1.0, "attempted": True, "reason": "only two value points"})
        elif choice == "a" and it.get("label") == "Organisation of ideas":
            evals.append({"item": it["item"], "awarded": True, "awarded_marks": 2.0, "attempted": True, "reason": "ok"})
        elif choice == "a" and it.get("label") == "Accuracy":
            evals.append({"item": it["item"], "awarded": True, "awarded_marks": 1.0, "attempted": True, "reason": "ok"})
        else:
            evals.append({"item": it["item"], "awarded": False, "awarded_marks": 0.0, "attempted": False, "reason": "other alternative not attempted"})
    awarded, details, rubrics, review = auto_marker.apply_rules(s, items, evals)
    assert awarded == pytest.approx(4.0)


def test_2022_english_s4_q4_controlled_split_preserved():
    s = load_ms("v7_full2000", "2022-english-s4-q4")
    # controlled_v5 correction should be present (identification/correction split)
    assert len(s["marking_scheme"]) == 6
    assert sum(float(st["marks"]) for st in s["marking_scheme"]) == pytest.approx(3.0)
    assert "identification" in s["marking_scheme"][0]["step"].lower()
