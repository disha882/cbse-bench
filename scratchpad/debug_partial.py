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
items = am.build_items(sc)
print("items", len(items))
for it in items: print(it["item"], it["kind"], it.get("choice"), it.get("label"), it.get("marks"))
evals = [{"item": i, "awarded": True, "awarded_marks": (1.0 if items[i].get("label")=="Content" else None), "reason": "ok"} for i in range(len(items))]
# fix awarded_marks for non-content to full
for i,it in enumerate(items):
    if it["kind"]=="rubric" and it.get("label")!="Content":
        evals[i]["awarded_marks"]=it["marks"]
awarded, per_step, rubric_list, review = am.apply_rules(sc, items, evals)
print("awarded", awarded, "review", review)
print("rubric_list", rubric_list)