import json, os, shutil
from pathlib import Path

SRC_DIRS = {
    "v2_scored": "data/benchmark/v2_scored",
    "v3_full2000": "data/benchmark/v3_full2000",
    "v3_heldout2026": "data/benchmark/v3_heldout2026",
}
DST_DIRS = {
    "v2_scored": "data/benchmark/v4_scored",
    "v3_full2000": "data/benchmark/v4_full2000",
    "v3_heldout2026": "data/benchmark/v4_heldout2026",
}

# Records to correct (artificial fractional marks)
HOLISTIC_ENGLISH = {
    "2024-english-s1-q4",
    "2024-english-s4-q5",
    "2025-english-s3-q4",
    "2025-english-s3-q5",
    "2026-english-s1-q5",
    "2023-english-s4-q8",
    "2023-english-s4-q9",
    "2023-english-s4-q10",
    "2023-english-s4-q11",
}
EXACT_FRACTION = {
    "2022-sst-s4-q6",       # part a holistic, part b any 3 (already 1.0)
    "2024-science-s2-q31",   # 0.75 -> verify; leave steps but fix 0.75? skip for now
    "2026-science-s3-q15",   # 0.33/0.34 -> 1/3
    "2026-science-s4-q16",   # 0.66/0.67 -> 2/3
}

def content_rubric_marks_for_choice(rec, choice):
    rubric_sum = 0.0
    for r in rec.get("rules", []):
        if r.get("kind") == "rubric" and (r.get("choice") or "") == choice:
            rubric_sum += float(r.get("marks", r.get("cap", 0)) or 0)
    return float(rec["marks"]) - rubric_sum  # per choice? marks is total question; need per-branch
    # For OR questions marks is total for one alternative, so ok.

def fix_holistic(rec):
    # For each choice present, convert content steps to 0 and add Content rubric.
    choices = sorted({s.get("choice", "") for s in rec["marking_scheme"]})
    if not choices or choices == [""]:
        choices = [""]
    # determine choice list
    if "" in choices and len(choices) == 1:
        choices = [""]
    # group rules by choice
    for ch in choices:
        # remove normal content rules (any_n null, cap == content total) for this choice
        # compute content total = marks - sum rubrics for this choice
        rubric_sum = sum(float(r.get("marks", 0) or 0) for r in rec["rules"]
                        if r.get("kind") == "rubric" and (r.get("choice") or "") == ch)
        content_total = float(rec["marks"]) - rubric_sum
        # remove normal rules for this choice that look like content (cap close to content_total)
        new_rules = []
        for r in rec["rules"]:
            if (r.get("choice") or "") == ch and r.get("kind") != "rubric" and r.get("select_n") is None:
                cap = float(r.get("cap", 0) or 0)
                if abs(cap - content_total) < 1e-9:
                    continue  # drop content normal rule
            new_rules.append(r)
        # add Content rubric if not present
        has_content_rubric = any(r.get("kind") == "rubric" and (r.get("choice") or "") == ch
                                and str(r.get("label", "")).lower() == "content" for r in new_rules)
        if not has_content_rubric and content_total > 0:
            new_rules.append({"part": "", "choice": ch, "kind": "rubric", "label": "Content", "marks": content_total})
        rec["rules"] = new_rules
        # set content steps marks to 0
        for s in rec["marking_scheme"]:
            if (s.get("choice") or "") == ch:
                s["marks"] = 0
    # fix unlabeled rubrics: infer labels from scheme_rule
    # parse scheme_rule like "Content: 3 marks, Expression: 2 marks, Accuracy: 1 mark"
    import re
    sr = rec.get("scheme_rule", "") or ""
    # map marks->label from scheme_rule
    label_map = {}
    for m in re.finditer(r"([A-Za-z ]+?):\s*([\d.]+)\s*marks?", sr):
        label_map[float(m.group(2))] = m.group(1).strip()
    for r in rec["rules"]:
        if r.get("kind") == "rubric" and not r.get("label"):
            mk = float(r.get("marks", 0) or 0)
            if mk in label_map:
                r["label"] = label_map[mk]
            else:
                r["label"] = "Expression and Accuracy"
    # ensure labels capitalized nicely
    for r in rec["rules"]:
        if r.get("kind") == "rubric":
            lab = str(r.get("label", "")).strip()
            # normalize common names
            low = lab.lower()
            if low.startswith("organisation of ideas") or low == "organisation":
                r["label"] = "Organisation"
            elif low.startswith("accuracy"):
                r["label"] = "Accuracy"
            elif low.startswith("format"):
                r["label"] = "Format"
            elif low.startswith("expression"):
                r["label"] = "Expression"
            elif low.startswith("content"):
                r["label"] = "Content"
    # update scheme_rule to include partial credit note if missing
    if "partial" not in sr.lower() and "content" in sr.lower():
        pass
    if rec["id"] in ("2025-english-s3-q5",):
        rec["scheme_rule"] = (sr + " | Partial credit: Content 1 mark if only two value points.").strip(" |")
    # mark source_verified_correction
    rec["source_verified"] = False
    return rec

def fix_exact(rec):
    # For each (choice, part) group, if step marks are artificial fractions summing to cap,
    # set each step mark to cap/n.
    from collections import defaultdict
    groups = defaultdict(list)
    for i, s in enumerate(rec["marking_scheme"]):
        groups[(s.get("choice", ""), s.get("part", ""))].append(i)
    for (ch, pt), idxs in groups.items():
        # find matching rule cap
        cap = None
        for r in rec["rules"]:
            if r.get("kind") == "rubric":
                continue
            if r.get("select_n"):
                continue
            if (r.get("choice") or "") == ch and (r.get("part") or "") == pt:
                cap = float(r.get("cap", 0) or 0)
                break
        if cap is None or cap <= 0:
            continue
        # check if marks are non-standard fractions (not 0.5 multiples)
        marks = [rec["marking_scheme"][i]["marks"] for i in idxs]
        nonstandard = any(abs(m*2 - round(m*2)) > 1e-9 for m in marks)
        if not nonstandard:
            continue
        n = len(idxs)
        per = cap / n
        for i in idxs:
            rec["marking_scheme"][i]["marks"] = per
    return rec

for vname, src in SRC_DIRS.items():
    dst = DST_DIRS[vname]
    os.makedirs(dst, exist_ok=True)
    # copy all files
    for f in os.listdir(src):
        shutil.copy2(os.path.join(src, f), os.path.join(dst, f))
    # correct marking_schemes.jsonl
    ms_path = os.path.join(dst, "marking_schemes.jsonl")
    lines = open(ms_path, encoding="utf-8").read().splitlines()
    out = []
    for line in lines:
        if not line.strip():
            continue
        rec = json.loads(line)
        rid = rec["id"]
        if rid in HOLISTIC_ENGLISH:
            rec = fix_holistic(rec)
        elif rid in EXACT_FRACTION:
            if rid == "2022-sst-s4-q6":
                # part a holistic
                # find choice a steps
                a_idxs = [i for i, s in enumerate(rec["marking_scheme"]) if s.get("choice") == "a"]
                # convert a steps to 0, add Content rubric 3 for choice a
                for i in a_idxs:
                    rec["marking_scheme"][i]["marks"] = 0
                # remove normal content rule for choice a
                new_rules = []
                for r in rec["rules"]:
                    if r.get("choice") == "a" and r.get("kind") != "rubric" and r.get("select_n") is None:
                        cap = float(r.get("cap", 0) or 0)
                        if abs(cap - 3.0) < 1e-9:
                            continue
                    new_rules.append(r)
                has = any(r.get("kind") == "rubric" and r.get("choice") == "a" and str(r.get("label","")).lower()=="content" for r in new_rules)
                if not has:
                    new_rules.append({"part": "", "choice": "a", "kind": "rubric", "label": "Content", "marks": 3})
                rec["rules"] = new_rules
            elif rid == "2026-science-s3-q15":
                # part (b)(i): all 3 points for 1 mark, no partial -> rubric Content 1
                for s in rec["marking_scheme"]:
                    if s.get("choice") == "b" and s.get("part") == "(b)(i)":
                        s["marks"] = 0
                new_rules = []
                for r in rec["rules"]:
                    if r.get("choice") == "b" and r.get("part") == "(b)(i)" and r.get("kind") != "rubric" and r.get("select_n") is None:
                        cap = float(r.get("cap", 0) or 0)
                        if abs(cap - 1.0) < 1e-9:
                            continue
                    new_rules.append(r)
                has = any(r.get("kind") == "rubric" and r.get("choice") == "b" and r.get("part") == "(b)(i)" and str(r.get("label", "")).lower() == "content" for r in new_rules)
                if not has:
                    new_rules.append({"part": "(b)(i)", "choice": "b", "kind": "rubric", "label": "Content", "marks": 1})
                rec["rules"] = new_rules
            elif rid == "2026-science-s4-q16":
                # part (a)(b): all 3 points for 2 marks, no partial -> rubric Content 2
                for s in rec["marking_scheme"]:
                    if s.get("choice") == "a" and s.get("part") == "(b)":
                        s["marks"] = 0
                new_rules = []
                for r in rec["rules"]:
                    if r.get("choice") == "a" and r.get("part") == "(b)" and r.get("kind") != "rubric" and r.get("select_n") is None:
                        cap = float(r.get("cap", 0) or 0)
                        if abs(cap - 2.0) < 1e-9:
                            continue
                    new_rules.append(r)
                has = any(r.get("kind") == "rubric" and r.get("choice") == "a" and r.get("part") == "(b)" and str(r.get("label", "")).lower() == "content" for r in new_rules)
                if not has:
                    new_rules.append({"part": "(b)", "choice": "a", "kind": "rubric", "label": "Content", "marks": 2})
                rec["rules"] = new_rules
            # 2024-science-s2-q31: fix 0.75 -> leave? apply exact fraction fix
            elif rid == "2024-science-s2-q31":
                rec = fix_exact(rec)
        out.append(json.dumps(rec, ensure_ascii=False))
    with open(ms_path, "w", encoding="utf-8") as fh:
        for o in out:
            fh.write(o + "\n")
    print("corrected", vname, "records:", len(out))

    print("done")