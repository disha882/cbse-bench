"""Blind internal human evaluation interface for CBSE-Bench."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import streamlit as st
from rubric_scope import step_scope

import hashlib
import math
import tempfile
from filelock import FileLock, Timeout

BASE = Path(__file__).resolve().parent
SAMPLE_PATH = BASE / "data/teacher_validation/internal_human50/sample.jsonl"
GRADES_PATH = SAMPLE_PATH.with_name("human_grades.jsonl")
RELEASE = BASE / "data/benchmark/v6_verified_1/v6_scored"
PROTECTED = {"H001", "H002"}
UNRESOLVED = {"both", "ambiguous"}
SCHEME_HASH = "de8f525d439a0870818e7fd5cb6bc6ae712ed63c1d69cea8396dca930db7d189"
QUESTION_HASH = "a29aeb051ae07f8af1e170cd45ec01eadd4bf68a90732299bbb0268436ef1730"
SAMPLE_HASH = "8151f2496c95d7b809916427b96292ec2999d362bcfe8b4ce1e5e792a4521559"
GRADE_LOAD_PROVENANCE = {}
QUARANTINED_GRADES = []


def checked_rows(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Integrity mismatch in {path.name}")
    return [json.loads(line) for line in data.splitlines() if line.strip()]


def load_sample():
    rows = checked_rows(SAMPLE_PATH, SAMPLE_HASH)
    questions = {r["id"]: r for r in checked_rows(RELEASE / "benchmark.jsonl", QUESTION_HASH)}
    schemes = {r["id"]: r for r in checked_rows(RELEASE / "marking_schemes.jsonl", SCHEME_HASH)}
    for item in rows:
        qid = item["question_id"]
        q = questions.get(qid)
        scheme = schemes.get(qid)
        if (not q or not scheme or _is_reserved_2026(item) or str(q["year"]) == "2026"
                or q.get("split") == "heldout" or q["question"] != item["question"]
                or scheme["marks"] != item["max_marks"]
                or hashlib.sha256(item["candidate_answer"].encode()).hexdigest() != item["answer_hash"]):
            raise ValueError(f"Invalid or held-out assignment {item['eval_id']}")
        for key in ("marking_scheme", "rules", "scheme_rule", "accepts_other_relevant"):
            item[key] = scheme.get(key, [] if key == "rules" else "")
        item.pop("marking_scheme_text", None)
        item["marking_scheme_hash"] = hashlib.sha256(
            json.dumps(scheme, sort_keys=True).encode()).hexdigest()
    return rows


def components(item):
    for i, step in enumerate(item["marking_scheme"]):
        yield "step_marks", str(i), step
    rules = (r for r in item["rules"] if r.get("kind") == "rubric")
    for i, rule in enumerate(rules):
        key = f"rubric_{rule.get('choice') or 'common'}_{rule.get('label', 'Rubric')}_{i}"
        yield "rubric_marks", key, rule


def maximum(row):
    return float(row.get("marks", row.get("cap", 0)) or 0)


def choices(item):
    return {r.get("choice") for _, _, r in components(item)} - {"", None}


def number(value, limit):
    if type(value) not in (int, float) or not 0 <= value <= limit or not math.isfinite(value):
        raise ValueError("Invalid or out-of-range marks")
    return value


def totals(item, record):
    options = choices(item)
    attempt = record.get("attempted_alternative")
    allowed = options | UNRESOLVED | {"unattempted"} if options else {"common"}
    if attempt not in allowed:
        raise ValueError("Select the attempted alternative")
    spec = {(field, key): r for field, key, r in components(item)}
    scores = {"": 0.0, **dict.fromkeys(options, 0.0)}
    positive = []
    part_scores = {}
    for field in ("step_marks", "rubric_marks"):
        values = record.get(field, {})
        if not isinstance(values, dict):
            raise ValueError("Missing component mapping")
        for key, value in values.items():
            row = spec.get((field, key))
            if row is None:
                raise ValueError("Unknown component")
            value = number(value, maximum(row))
            if not value:
                continue
            ch = row.get("choice") or ""
            if ch and attempt not in {ch, "both"}:
                raise ValueError("Credit for an inactive alternative")
            scores[ch] += value
            positive.append((ch, row.get("part", "")))
            part_scores[(ch, row.get("part", ""))] = part_scores.get((ch, row.get("part", "")), 0.0) + value
    counted_parts = {}
    for rule in item["rules"]:
        if rule.get("kind") == "rubric":
            continue
        choice = rule.get("choice") or ""
        if rule.get("select_n"):
            for branch in ({choice} if choice else options or {""}):
                available = {r.get("part", "") for _, _, r in components(item)
                             if (r.get("choice") or "") == branch}
                attempts = record.get("attempted_parts")
                explicit_attempts = isinstance(attempts, dict) and isinstance(attempts.get(branch), list)
                if not explicit_attempts:
                    attempts = {branch: sorted({p for ch, p in positive if ch == branch})}
                attempted = set(attempts[branch])
                if not attempted <= available:
                    raise ValueError("Unknown attempted part")
                scores_by_part = {p: sum(v for (ch, part), v in part_scores.items()
                                          if ch == branch and part == p) for p in attempted}
                n = int(rule["select_n"])
                if not explicit_attempts and len(attempted) > n:
                    raise ValueError("Too many selected parts")
                selected = sorted(attempted, key=lambda p: (-scores_by_part[p], p))[:n]
                counted_parts[branch] = selected
                scores[branch] = sum(scores_by_part[p] for p in selected)
            continue
        scope = step_scope(item["marking_scheme"], item["rules"], rule)
        values = record.get("step_marks", {})
        group = {i: values.get(str(i), 0) for i in scope.members}
        selected = sum(v > 0 for i, v in group.items() if i not in scope.independent)
        if ((rule.get("any_n") and selected > rule["any_n"])
                or (rule.get("cap") and sum(group.values()) > rule["cap"] + 1e-9)):
            raise ValueError("Step count or part cap exceeded")
    for ch in options:
        number(round(scores[""] + scores[ch], 9), item["max_marks"])
    total = round(scores[""] + scores.get(attempt, 0), 9)
    return number(total, item["max_marks"]), scores


def validate_grade(item, record):
    if (any(record.get(k) != item[k] for k in ("eval_id", "question_id", "answer_hash", "max_marks"))
            or not str(record.get("evaluator") or "").strip()):
        raise ValueError("Missing evaluator or assignment mismatch")
    number(record["max_marks"], item["max_marks"])
    total, scores = totals(item, record)
    if number(record.get("component_total"), item["max_marks"]) != total:
        raise ValueError("Component total mismatch")
    attempt = record["attempted_alternative"]
    status = record.get("review_status")
    if status not in ("graded", "manual_review") or (attempt in UNRESOLVED and status != "manual_review"):
        raise ValueError("Unresolved alternatives require manual review")
    if status == "graded":
        if number(record.get("human_marks"), item["max_marks"]) != total:
            raise ValueError("Awarded marks must equal the component total")
    elif record.get("human_marks") is not None:
        raise ValueError("Manual review cannot have a final grade")
    outcome = attempt
    if attempt in choices(item):
        outcome = "attempted_with_credit" if scores[attempt] else "attempted_incorrectly"
    counted_parts = {}
    for rule in item["rules"]:
        if rule.get("select_n"):
            ch = rule.get("choice") or ""
            raw = record.get("attempted_parts", {}).get(ch, [])
            comp = {}
            for field, key, row in components(item):
                if (row.get("choice") or "") == ch:
                    comp[row.get("part", "")] = comp.get(row.get("part", ""), 0) + record.get(field, {}).get(key, 0)
            counted_parts[ch] = sorted(set(raw), key=lambda p: (-comp.get(p, 0), p))[:rule["select_n"]]
    return dict(attempt_status=outcome, alternative_scores={k: v for k, v in scores.items() if k},
                attempted_parts=record.get("attempted_parts", {}), counted_parts=counted_parts,
                counts_toward_performance=status == "graded",
                provisional_marks=total if status == "manual_review" else None,
                marking_scheme_hash=item["marking_scheme_hash"])


def load_grades(sample=None):
    GRADE_LOAD_PROVENANCE.clear()
    QUARANTINED_GRADES.clear()
    if not GRADES_PATH.exists():
        return {}
    assignments = {s["eval_id"]: s for s in (load_sample() if sample is None else sample)}
    grades = {}
    for line in GRADES_PATH.read_bytes().splitlines():
        if not line.strip():
            continue
        try:
            grade = json.loads(line)
        except (TypeError, ValueError) as exc:
            QUARANTINED_GRADES.append({"eval_id": None, "reason": f"Invalid JSON: {exc}", "raw": line.decode(errors="replace")})
            continue
        eid = grade.get("eval_id") if isinstance(grade, dict) else None
        if not isinstance(grade, dict) or eid not in assignments or grade.get("question_id") != assignments[eid]["question_id"]:
            QUARANTINED_GRADES.append({"eval_id": eid, "reason": "Unknown or mismatched assignment", "record": grade})
            continue
        if eid in grades:
            QUARANTINED_GRADES.append({"eval_id": eid, "reason": "Duplicate saved grade", "record": grades.pop(eid)})
            QUARANTINED_GRADES.append({"eval_id": eid, "reason": "Duplicate saved grade", "record": grade})
            GRADE_LOAD_PROVENANCE.pop(eid, None)
            continue
        if eid in PROTECTED:
            GRADE_LOAD_PROVENANCE[eid] = "protected_historical_grade_preserved"
        else:
            try:
                derived = validate_grade(assignments[eid], grade)
                mismatches = {}
                legacy_empty_fields = []
                for key, expected in derived.items():
                    if key not in grade and key in ("attempted_parts", "counted_parts") and expected == {}:
                        legacy_empty_fields.append(key)
                        continue
                    if grade.get(key) != expected:
                        mismatches[key] = {"stored": grade.get(key, "<missing>"), "derived": expected}
                if mismatches:
                    raise ValueError("Stored grade does not match its verified scheme: " + json.dumps(mismatches, ensure_ascii=False))
                if legacy_empty_fields:
                    grade = dict(grade, **{key: {} for key in legacy_empty_fields})
                    GRADE_LOAD_PROVENANCE[eid] = "legacy_empty_selection_metadata_normalized_in_memory"
                else:
                    GRADE_LOAD_PROVENANCE[eid] = "verified_current_scheme"
            except Exception as exc:
                QUARANTINED_GRADES.append({"eval_id": eid, "reason": str(exc), "record": grade})
                continue
        grades[eid] = grade
    return grades


def save_grade(record, *, expected_revision=0, reason=""):
    eid = record["eval_id"]
    if eid in PROTECTED:
        raise ValueError("Protected historical grade")
    sample = load_sample()
    item = next((s for s in sample if s["eval_id"] == eid), None)
    if not item:
        raise ValueError("Unknown assignment")
    derived = validate_grade(item, record)
    GRADES_PATH.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(GRADES_PATH) + ".lock", timeout=3):
        loaded = load_grades(sample)
        if any(row.get("eval_id") == eid for row in QUARANTINED_GRADES):
            raise ValueError("Existing grade is quarantined for manual review")
        existing = loaded.get(eid)
        revision = existing["revision"] if existing else 0
        if revision != expected_revision:
            raise ValueError("Grade changed. Reload before editing.")
        if existing and not reason.strip():
            raise ValueError("Explain the revision")
        history = [] if not existing else [*existing["history"],
                     {k: v for k, v in existing.items() if k != "history"}]
        saved = dict(record, **derived, revision=revision + 1, revision_reason=reason.strip(),
                     history=history, timestamp=datetime.now(timezone.utc).isoformat())
        # Store the revision and its history in one atomic replacement. Keep all
        # other lines byte-identical, including the original protected grades.
        data = GRADES_PATH.read_bytes() if GRADES_PATH.exists() else b""
        lines = [line for line in data.splitlines(True)
                 if not line.strip() or json.loads(line)["eval_id"] != eid]
        payload = b"".join(lines)
        if payload and not payload.endswith(b"\n"):
            payload += b"\n"
        payload += json.dumps(saved, ensure_ascii=False, allow_nan=False).encode() + b"\n"
        tmp = tempfile.NamedTemporaryFile(dir=GRADES_PATH.parent, delete=False)
        try:
            with tmp:
                tmp.write(payload)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp.name, GRADES_PATH)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return saved


def _parse_latex_command(s: str, i: int) -> int:
    """Return end index after a raw LaTeX command starting at i (including args)."""
    n = len(s)
    if i >= n or s[i] != "\\" or i + 1 >= n or not s[i + 1].isalpha():
        return i
    j = i + 1
    while j < n and s[j].isalpha():
        j += 1
    k = j
    changed = True
    while changed:
        changed = False
        while k < n and s[k].isspace():
            k += 1
        if k < n and s[k] == "[":
            depth = 0
            while k < n:
                if s[k] == "[":
                    depth += 1
                elif s[k] == "]":
                    depth -= 1
                    if depth == 0:
                        k += 1
                        break
                k += 1
            changed = True
        while k < n and s[k].isspace():
            k += 1
        if k < n and s[k] == "{":
            depth = 0
            while k < n:
                if s[k] == "{":
                    depth += 1
                elif s[k] == "}":
                    depth -= 1
                    if depth == 0:
                        k += 1
                        break
                k += 1
            changed = True
    return k


def _wrap_raw_commands(text: str) -> str:
    """Wrap raw backslash LaTeX commands (with their arguments) in inline math."""
    res = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "\\" and i + 1 < n:
            if text[i + 1].isalpha():
                k = _parse_latex_command(text, i)
                if k > i:
                    res.append("$" + text[i:k] + "$")
                    i = k
                    continue
            elif text[i + 1] in ",;:!":
                res.append("$" + text[i:i + 2] + "$")
                i += 2
                continue
        res.append(text[i])
        i += 1
    return "".join(res)


def _wrap_raw_superscripts(text: str) -> str:
    """Wrap bare superscript/subscript notation in inline math."""
    return re.sub(
        r"(?<![\w$])([A-Za-z0-9]+(?:\^|\_)(?:\{[^}]*\}|[A-Za-z0-9]+))",
        r"$\1$",
        text,
    )


def render_math_text(text: str, for_table: bool = False) -> str:
    """Normalize mixed text/LaTeX into Streamlit-friendly Markdown."""
    if not text:
        return text

    # 1. Convert escaped parenthesis delimiters (inline).
    text = re.sub(r"\\\((.*?)\\\)", r"$\1$", text, flags=re.DOTALL)

    # 2. Protect existing block math ($$...$$ and \[...\]) as placeholders,
    #    converting \[...\] to $$...$$ in the stored value.
    placeholders = []

    def store_block(m):
        val = m.group(0)
        if val.startswith("\\["):
            val = "$$" + val[2:-2] + "$$"
        placeholders.append(val)
        return "\x00MATH%d\x00" % (len(placeholders) - 1)

    text = re.sub(r"\$\$.*?\$\$|\\\[.*?\\\]", store_block, text, flags=re.DOTALL)

    # 3. Protect inline math $...$ as placeholders.
    def store_inline(m):
        placeholders.append(m.group(0))
        return "\x00MATH%d\x00" % (len(placeholders) - 1)

    text = re.sub(r"\$[^$]*?\$", store_inline, text, flags=re.DOTALL)

    # 4. Wrap raw \begin{...}...\end{...} environments (outside math) in block math.
    text = re.sub(
        r"(?<!\x00)(\\begin\{[a-zA-Z]+\}.*?\\end\{[a-zA-Z]+\})(?!\x00)",
        r"$$\1$$",
        text,
        flags=re.DOTALL,
    )

    # Protect block math created by environment wrapping.
    text = re.sub(r"\$\$.*?\$\$", store_block, text, flags=re.DOTALL)

    # 5. Process non-math gaps: wrap raw commands and bare super/subscripts.
    parts = re.split(r"(\x00MATH\d+\x00)", text)
    out = []
    for part in parts:
        if re.fullmatch(r"\x00MATH\d+\x00", part):
            out.append(part)
        else:
            part = _wrap_raw_commands(part)
            part = _wrap_raw_superscripts(part)
            if for_table:
                part = part.replace("\n", "<br>")
            out.append(part)
    text = "".join(out)

    # 6. Restore math segments.
    def restore(m):
        idx = int(m.group(0).strip("\x00MATH").strip("\x00"))
        return placeholders[idx]

    text = re.sub(r"\x00MATH\d+\x00", restore, text)
    if for_table:
        text = text.replace("\n", " ")
    return text


def render_math(text: str, for_table: bool = False):
    """Render text with LaTeX/math via Markdown."""
    st.markdown(render_math_text(text, for_table=for_table))


SUBJECT_OPTIONS = ["All Subjects", "Mathematics", "Science", "Social Science", "English"]
SUBJECT_MAP = {"Mathematics": "maths", "Science": "science", "Social Science": "sst", "English": "english"}
STATUS_OPTIONS = ["All", "Pending", "Completed"]
DIRTY_EVALS_KEY = "_human_eval_dirty_ids"
PENDING_NAV_KEY = "_human_eval_pending_navigation"


def _is_completed_grade(grade):
    return grade.get("review_status") == "graded"


def _next_pending_index(items, grades, pos):
    """Return the next pending item after pos, wrapping within visible items."""
    if not items:
        return None
    for offset in range(1, len(items)):
        index = (pos + offset) % len(items)
        if not _is_completed_grade(grades.get(items[index]["eval_id"], {})):
            return index
    if 0 <= pos < len(items) and not _is_completed_grade(grades.get(items[pos]["eval_id"], {})):
        return pos
    return None


def _first_ungraded_index(items, grades):
    """An ungraded item has no saved assessment, including no manual review."""
    return next((i for i, item in enumerate(items) if item["eval_id"] not in grades), None)


def _mark_assessment_dirty(eval_id):
    dirty = set(st.session_state.get(DIRTY_EVALS_KEY, set()))
    dirty.add(eval_id)
    st.session_state[DIRTY_EVALS_KEY] = dirty


def _is_dirty(eval_id):
    return eval_id in st.session_state.get(DIRTY_EVALS_KEY, set())


def _guard_filter_change(key):
    committed_key = f"_{key}_committed"
    previous = st.session_state.get(committed_key, st.session_state[key])
    requested = st.session_state[key]
    current = st.session_state.get("_human_eval_current_id")
    if current and _is_dirty(current):
        st.session_state[PENDING_NAV_KEY] = {"filter": key, "value": requested, "eval_id": current}
        st.session_state[key] = previous
    else:
        st.session_state[committed_key] = requested


def _is_reserved_2026(item):
    if str(item.get("year")) == "2026":
        return True
    qid = str(item.get("question_id", ""))
    return qid.startswith("2026-") or "-2026-" in qid


def main():
    st.set_page_config(page_title="CBSE-Bench Internal Human Evaluation", layout="wide")
    sample = [r for r in load_sample() if not _is_reserved_2026(r)]
    grades = load_grades(sample)
    if QUARANTINED_GRADES:
        ids = sorted({str(row.get("eval_id") or "unknown record") for row in QUARANTINED_GRADES})
        st.warning("Some saved grades are quarantined for manual review: " + ", ".join(ids))
    completed_ids = {k for k, v in grades.items() if _is_completed_grade(v)}

    if "evaluator" not in st.session_state:
        st.session_state.evaluator = ""
    if "subject_filter" not in st.session_state:
        st.session_state.subject_filter = "All Subjects"
    if "status_filter" not in st.session_state:
        st.session_state.status_filter = "All"
    if "pos" not in st.session_state:
        st.session_state.pos = 0
    st.session_state.setdefault("_subject_filter_committed", st.session_state.subject_filter)
    st.session_state.setdefault("_status_filter_committed", st.session_state.status_filter)

    st.title("CBSE-Bench Internal Human Evaluation")

    st.text_input("Evaluator name / ID", key="evaluator")
    evaluator = st.session_state.evaluator.strip()

    f1, f2 = st.columns(2)
    with f1:
        st.selectbox("Subject", SUBJECT_OPTIONS, key="subject_filter",
                     on_change=_guard_filter_change, args=("subject_filter",))
    with f2:
        st.selectbox("Evaluation status", STATUS_OPTIONS, key="status_filter",
                     on_change=_guard_filter_change, args=("status_filter",))

    subject_filter = st.session_state.subject_filter
    status_filter = st.session_state.status_filter

    # Subject-wise progress (all non-2026 assigned questions).
    st.subheader("Subject-wise progress")
    progress_cols = st.columns(4)
    for i, label in enumerate(["Mathematics", "Science", "Social Science", "English"]):
        subj = SUBJECT_MAP[label]
        subj_items = [r for r in sample if r.get("subject") == subj]
        completed = sum(1 for r in subj_items if r["eval_id"] in completed_ids)
        remaining = len(subj_items) - completed
        with progress_cols[i]:
            st.metric(label, f"{completed}/{len(subj_items)}", f"{remaining} remaining")

    total_all = len(sample)
    completed_all = sum(1 for r in sample if r["eval_id"] in completed_ids)
    st.write(f"Overall progress: {completed_all} / {total_all} graded")

    # Filtered navigation list.
    filtered = []
    for item in sample:
        if subject_filter != "All Subjects" and item.get("subject") != SUBJECT_MAP[subject_filter]:
            continue
        is_done = item["eval_id"] in completed_ids
        if status_filter == "Pending" and is_done:
            continue
        if status_filter == "Completed" and not is_done:
            continue
        filtered.append(item)

    if not filtered:
        st.info("No questions match the selected filters.")
        return

    pos = max(0, min(st.session_state.pos, len(filtered) - 1))
    st.session_state.pos = pos
    ids = [row["eval_id"] for row in filtered]
    jump = st.selectbox("Jump to evaluation", ids, index=None, key=f"jump_{pos}")
    if jump and ids.index(jump) != pos:
        if _is_dirty(filtered[pos]["eval_id"]):
            st.session_state[PENDING_NAV_KEY] = {
                "target": ids.index(jump), "eval_id": filtered[pos]["eval_id"]}
        else:
            st.session_state.pos = ids.index(jump)
            st.rerun()
    item = filtered[pos]
    st.session_state["_human_eval_current_id"] = item["eval_id"]
    grade = grades.get(item["eval_id"], {})
    quarantined = [row for row in QUARANTINED_GRADES if row.get("eval_id") == item["eval_id"]]
    st.write(f"Item {pos + 1} of {len(filtered)} (filtered) — Evaluation ID: {item['eval_id']}")

    # Full-width question at top
    st.subheader("Question")
    meta_cols = st.columns(4)
    meta_cols[0].write(f"Subject: {item['subject']}")
    meta_cols[1].write(f"Type: {item['type']}")
    meta_cols[2].write(f"Year: {item['year']}")
    meta_cols[3].write(f"Maximum marks: {item['max_marks']}")
    render_math(item["question"])

    st.divider()

    # Two columns: left model answer, right marking scheme
    left, right = st.columns([1, 1])
    with left:
        st.subheader("Model-generated answer")
        render_math(item["candidate_answer"])
    with right:
        st.subheader("Official marking scheme (step-wise)")

        eid = item["eval_id"]
        revision = grade.get("revision", 0)
        prefix = f"{eid}_{revision}"
        protected = eid in PROTECTED or bool(quarantined)
        if quarantined:
            st.error("This saved grade is quarantined for manual review: " + "; ".join(row["reason"] for row in quarantined))
        elif GRADE_LOAD_PROVENANCE.get(eid) == "legacy_empty_selection_metadata_normalized_in_memory":
            st.caption("Grade verified against its marking scheme; empty legacy selection fields were normalized in memory only.")
        options = choices(item)
        attempt = "common"
        if options:
            labels = {"ambiguous": "Ambiguous / uncertain", "both": "Both attempted",
                      "unattempted": "Neither attempted", "a": "A attempted", "b": "B attempted"}
            opts = ["ambiguous", "unattempted", *sorted(options), "both"]
            attempt = st.selectbox("Attempted alternative", opts,
                index=opts.index(grade.get("attempted_alternative", "ambiguous")),
                format_func=labels.get, key=f"attempt_{prefix}", disabled=protected,
                on_change=_mark_assessment_dirty, args=(eid,))
            st.caption("Select A or B even for an incorrect attempt worth zero marks.")
        if item.get("scheme_rule"):
            st.info(item["scheme_rule"])
        attempted_parts = {}
        for select_rule in (r for r in item["rules"] if r.get("select_n")):
            branch = select_rule.get("choice") or ""
            parts = sorted({r.get("part", "") for _, _, r in components(item)
                            if (r.get("choice") or "") == branch})
            attempted_parts[branch] = [part for part in parts if st.checkbox(
                f"Attempted {part or 'common part'}", value=part in grade.get("attempted_parts", {}).get(branch, []),
                key=f"{prefix}_attempted_{branch}_{part}", disabled=protected,
                on_change=_mark_assessment_dirty, args=(eid,))]
        for rule in item["rules"]:
            if rule.get("select_n"):
                st.caption(f"Count {rule['select_n']} of {rule.get('of')} parts.")
                st.caption("If extra parts were attempted, count the parts with the highest marks under the CBSE extra-question rule.")
            elif rule.get("any_n") or rule.get("cap"):
                group = (rule.get("choice") or "").upper() + " " + rule.get("part", "")
                scope = step_scope(item["marking_scheme"], item["rules"], rule)
                text = (scope.guidance(rule["any_n"], offset=1) if scope.independent else
                        f"Up to {rule.get('any_n') or 'all'} steps")
                st.caption(f"{group} {text}" + (f" Maximum {rule['cap']} marks" if rule.get("cap") else ""))
        if item["accepts_other_relevant"]:
            st.caption("Other relevant points may be credited.")
        marks = {"step_marks": {}, "rubric_marks": {}}
        for ch in ["", *sorted(options)]:
            group = [(f, k, r) for f, k, r in components(item) if (r.get("choice") or "") == ch]
            if not group:
                continue
            heading = f"Alternative {ch.upper()}" if ch else ("Shared compulsory parts" if options else "Components")
            st.markdown(f"**{heading}**")
            active = not ch or attempt in {ch, "both"}
            if not active:
                st.caption("Excluded from scoring")
            # Display Content first while retaining the original rubric indices.
            group.sort(key=lambda x: {"Content": 1, "Organisation": 2, "Accuracy": 3}.get(
                x[2].get("label"), 0 if x[0] == "step_marks" else 2))
            for field, key, row in group:
                limit = maximum(row)
                text = row.get("step") or row.get("label") or "Rubric"
                label = f"{row.get('part', '')} {text}".strip()
                if field == "step_marks":
                    render_math(label)
                    label = f"Step {int(key)+1}"
                if limit and active:
                    marks[field][key] = st.number_input(
                        f"{label} (max {limit:g})", min_value=0.0, max_value=limit,
                        value=float(grade.get(field, {}).get(key, 0)), step=min(0.5, limit),
                        format="%.4f", disabled=protected, key=f"{prefix}_{field}_{key}",
                        on_change=_mark_assessment_dirty, args=(eid,))
                elif field == "rubric_marks":
                    st.caption(f"{label} (max {limit:g})")
        with st.expander("Source references"):
            for paths in item["source_refs"].values():
                for path in paths:
                    st.code(path)

    st.divider()
    if quarantined:
        st.info("Saving is disabled until this record has been reviewed and recovered.")
    elif eid in PROTECTED:
        st.info(f"Protected historical grade ? {grade.get('human_marks')} marks")
    else:
        record = {k: item[k] for k in ("eval_id", "question_id", "answer_hash", "max_marks")}
        record.update(marks, attempted_alternative=attempt, attempted_parts=attempted_parts, evaluator=evaluator)
        try:
            total, scores = totals(item, record)
        except ValueError as exc:
            st.error(str(exc))
        else:
            if attempt in options and not scores[attempt]:
                st.caption("Attempted incorrectly ? 0 alternative marks")
            if attempt == "both":
                st.write(f"A {scores['a']:g}  ?  B {scores['b']:g}  ?  Both excluded pending review")
            unresolved = attempt in UNRESOLVED
            review = unresolved or st.checkbox("Needs manual review",
                value=grade.get("review_status") == "manual_review", key=f"review_{prefix}",
                on_change=_mark_assessment_dirty, args=(eid,))
            if review:
                st.warning(f"Manual review ? provisional marks {total:g}. No final grade.")
            else:
                st.write(f"Final marks from components ? {total:g} / {item['max_marks']}")
            record.update(component_total=total, human_marks=None if review else total,
                          review_status="manual_review" if review else "graded")
            record["comments"] = st.text_area("Comments", grade.get("comments", ""), key=f"notes_{prefix}",
                                               on_change=_mark_assessment_dirty, args=(eid,))
            reason = st.text_input("Revision reason", key=f"reason_{prefix}") if grade else ""
            confirmed = st.checkbox("Confirm this assessment", key=f"confirm_{prefix}")
            if st.button("Save", disabled=not confirmed):
                try:
                    save_grade(record, expected_revision=revision, reason=reason)
                except (ValueError, OSError, Timeout) as exc:
                    st.error(str(exc))
                else:
                    dirty = set(st.session_state.get(DIRTY_EVALS_KEY, set()))
                    dirty.discard(eid)
                    st.session_state[DIRTY_EVALS_KEY] = dirty
                    st.rerun()
    c2, c3 = st.columns(2)
    navigation_target = None
    if c2.button("Previous") and pos > 0:
        navigation_target = pos - 1
    if c3.button("Next") and pos < len(filtered) - 1:
        navigation_target = pos + 1
    if st.button("Next Pending"):
        navigation_target = _next_pending_index(filtered, grades, pos)
        if navigation_target is None:
            st.info("No other pending assignments match the active filters.")
    if st.button("Jump to first ungraded"):
        navigation_target = _first_ungraded_index(filtered, grades)
        if navigation_target is None:
            st.info("No ungraded assignments match the active filters.")
    if navigation_target is not None and navigation_target != pos:
        if _is_dirty(eid):
            st.session_state[PENDING_NAV_KEY] = {"target": navigation_target, "eval_id": eid}
        else:
            st.session_state.pos = navigation_target
            st.rerun()

    pending_navigation = st.session_state.get(PENDING_NAV_KEY)
    if pending_navigation:
        st.warning("This assessment has unsaved changes. Discard them before navigating?")
        confirm_col, cancel_col = st.columns(2)
        if confirm_col.button("Discard changes and continue"):
            dirty = set(st.session_state.get(DIRTY_EVALS_KEY, set()))
            dirty.discard(pending_navigation["eval_id"])
            st.session_state[DIRTY_EVALS_KEY] = dirty
            if "filter" in pending_navigation:
                key = pending_navigation["filter"]
                st.session_state[key] = pending_navigation["value"]
                st.session_state[f"_{key}_committed"] = pending_navigation["value"]
            else:
                st.session_state.pos = pending_navigation["target"]
            del st.session_state[PENDING_NAV_KEY]
            st.rerun()
        if cancel_col.button("Stay on this assignment"):
            del st.session_state[PENDING_NAV_KEY]
            st.rerun()


if __name__ == "__main__":
    main()
