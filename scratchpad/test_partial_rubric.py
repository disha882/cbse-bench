import json, auto_marker as am
sc = {
    "id": "q1", "marks": 5, "marking_scheme": [],
    "rules": [
        {"part": "", "choice": "a", "kind": "rubric", "label": "Content", "marks": 2},
        {"part": "", "choice": "a", "kind": "rubric", "label": "Organisation", "marks": 2},
        {"part": "", "choice": "a", "kind": "rubric", "label": "Accuracy", "marks": 1},
    ],
    "reference_answer": "", "scheme_rule": "", "accepts_other_relevant": False,
    "has_figure": False, "type": "long",
}
q = {"id": "q1", "marks": 5, "type": "long", "question": "Q"}
cand = {"question_id": "q1", "model_id": "m", "answer": "a", "status": "success"}
items = am.build_items(sc)
evals = []
for i, it in enumerate(items):
    if it["kind"] == "rubric" and it.get("label") == "Content":
        evals.append({"item": i, "awarded": True, "awarded_marks": 1.0, "reason": "partial"})
    else:
        evals.append({"item": i, "awarded": True, "reason": "ok"})
import auto_marker as amm
orig = amm.call_judge
amm.call_judge = lambda prompt, **kw: (json.dumps({"evaluations": evals}), {"prompt": 1, "completion": 1, "total": 2})
try:
    r = am.score_question(q, sc, cand, judge_model="judge", mock=False)
finally:
    amm.call_judge = orig
print("awarded", r["awarded_marks"], "max", r["max_marks"])
for ru in r["rubric_evaluation"]:
    print(ru["label"], ru["awarded_marks"])