"""Conservative single-choice scoring. None means abstain."""
import re


def objective(question, scheme):
    return ((question.get("type") or scheme.get("type")) in {"mcq", "assertion_reason"}
            and len(scheme.get("marking_scheme", [])) == 1)


def reference(scheme):
    text = str(scheme.get("reference_answer") or "").strip()
    if re.search(r"(?i)\b[A-D]\)?\s*(?:,|and|or|/)\s*\(?[A-D]\b", text):
        return None
    step = str((scheme.get("marking_scheme") or [{}])[0].get("step", "")).strip()
    def label(value):
        hit = re.match(r"^(?:\(([A-D])\)|([A-D])(?=$|[.):]))", value, re.I)
        return (hit[1] or hit[2]).upper() if hit else None
    left, right = label(text), label(step)
    if left and right and left != right:
        return None
    return left if text else right


def option(answer):
    text = (answer or "").replace("*", "").strip()
    if not text or re.search(r"(?i)\b(?:corrected to|actually|neither|also option|not option|not the answer)\b", text):
        return None
    # Statement names and articles are not choices.
    cleaned = re.sub(r"(?i)\b(?:assertion|reason)\s*\([ar]\)", "statement", text)
    cleaned = re.sub(r"(?i)\b(?:both\s+)?\(?A\)?\s+and\s+\(?R\)?", "statements", cleaned)
    if re.search(r"(?i)^\(A\)\s+(?:but|is)\b|\b[A-D]\)?\s*(?:,|and|or|/)\s*\(?[A-D]\b", cleaned):
        return None
    pattern = (r"(?:^|(?:\b(?:final answer|correct option|answer|option|choice)"
               r"(?:\s+is)?\s*[:\-]?\s*))"
               r"(?:\(\s*([A-D])\s*\)|([A-D])(?=$|[.):]|[ \t]+because\b))")
    letters = {(m[1] or m[2]).upper() for m in re.finditer(pattern, cleaned, re.I | re.M)}
    mentioned = {x.upper() for x in re.findall(r"\(([A-D])\)", cleaned, re.I)}
    if len(letters | mentioned) != 1 or not letters:
        return None
    if re.search(r"(?i)\b(?:option\s+)?\(?[a-d]\)?\s+is\s+(?:incorrect|wrong|not correct)", cleaned):
        return None
    if re.search(r"(?i)\b(?:but|instead|however)\s+(?:option\s+)?\(?[a-d]\b", cleaned):
        return None
    return letters.pop()


def decision(answer, scheme):
    if not (answer or "").strip():
        return None
    # 32/1/1, 2024 Social Science marking scheme, p.3, Q3.
    if (scheme.get("id") == "2024-sst-s1-q3" and scheme.get("marks") == 1
            and scheme.get("reference_answer") == "Grace mark: 1 mark awarded if attempted"
            and scheme["marking_scheme"][0]["step"] ==
            "Marks to be given if the question has been attempted by the candidate."):
        if option(answer) or re.search(r"\b(?:I|II|III|IV)\s*,\s*(?:I|II|III|IV)\b|unification|napoleon", answer, re.I):
            return 1, "verified attempt credit, 32/1/1 p.3"
        return None
    key, chosen = reference(scheme), option(answer)
    if not key or not chosen:
        return None
    if scheme.get("type") == "assertion_reason":
        # Never infer a paper's option order from the statement labels.
        negative = r"(?i)not (?:logically related|the correct explanation|a correct explanation)"
        if re.search(negative, answer) and not re.search(negative, scheme["marking_scheme"][0]["step"]):
            return None
    return (scheme["marks"] if key == chosen else 0), f"selected {chosen}, key {key}"
