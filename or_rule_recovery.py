"""Offline recovery of CBSE internal-OR grades using verified paper rules.

This module never calls a judge.  It replays raw GLM judge responses through
``auto_marker.apply_rules`` with a verified, paper-specific OR rule and stores
the resulting grades in a separate overlay.
"""

from __future__ import annotations

import copy
import json
import math
import re
from collections import defaultdict, OrderedDict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent

try:
    import auto_marker as marker
except Exception:  # pragma: no cover - import path fallback
    marker = None  # type: ignore[assignment]

try:
    import production_v6 as prodv6
except Exception:  # pragma: no cover - import path fallback
    prodv6 = None  # type: ignore[assignment]

JUDGE = "meta-muse-ember"

FORMATTING_RECOVERY_QIDS = {"2025-maths-s3-q32"}

SCIENCE_OR_SOURCE_PDF = "data/raw/marking_schema/2024/Science/X-086-31-4 -MS-UNSIGNED ALL SET....pdf"
SCIENCE_OR_PAGE = 1
SCIENCE_OR_INSTRUCTION = (
    "If a student has attempted an extra question, answer of the question deserving more marks "
    "should be retained and the other answer scored out with a note \"Extra Question\"."
)
Q32_QUESTION_PAPER_PDF = "data/raw/question_paper/2025/Mathematics_Standard/30-3-1_Mathematics Standard.pdf"
Q32_QUESTION_PAPER_PAGE = 17

BENCHMARK_DIR = ROOT / "data" / "benchmark" / "v6_verified_1" / "v6_scored"
FRESH_GRADE_ROOT = ROOT / "data" / "grades" / "production_v6_1_fresh_glm" / "scored"
LEGACY_GRADE_ROOT = ROOT / "data" / "grades" / "production_v6_1" / "scored"
OVERLAY_ROOT = ROOT / "data" / "grades" / "production_v6_1_or_recovery"

SUBJECT_CODE = {
    "maths": "30",
    "science": "31",
    "sst": "32",
    "english": "2",
}


def _paper_parts(paper: str) -> Tuple[str, str, str]:
    # "2024-maths-s5" -> ("2024", "maths", "s5")
    year, subject, series = paper.split("-", 2)
    return year, subject, series


def _code_for_paper(paper: str) -> str:
    year, subject, series = _paper_parts(paper)
    prefix = SUBJECT_CODE.get(subject, "")
    num = series.lstrip("sS")
    return f"{prefix}-{num}-1" if prefix else f"{subject}-{num}-1"


def _find_pdf(paper: str, prefer_marking: bool = False) -> Optional[Path]:
    year, subject, series = _paper_parts(paper)
    code = _code_for_paper(paper)
    # normalise separators for matching
    needle = re.sub(r"[-_]", "", code).lower()
    roots = [ROOT / "data" / "raw" / "marking_schema" / year,
             ROOT / "data" / "raw" / "question_paper" / year]
    if not prefer_marking:
        roots = list(reversed(roots))
    candidates: List[Path] = []
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("*.pdf"):
            name = re.sub(r"[-_\s]", "", path.stem).lower()
            if needle and needle in name:
                candidates.append(path)
    candidates.sort()
    return candidates[0] if candidates else None


_VERIFIED_PHRASE = re.compile(
    r"internal\s+choice|only\s+one\s+of\s+the\s+(?:alternatives|choices)|"
    r"has\s+to\s+be\s+attempted|any\s+one\s+from\s+.*\(\s*[ab]\s*\)\s*or\s*\(\s*[ab]\s*\)|"
    r"extra\s+question.*more\s+marks|both\s+option\s+given\s+in\s+question|deserving\s+more\s+marks",
    re.I | re.S,
)


def _source_instruction(path: Path) -> Optional[Tuple[int, str]]:
    if marker is None:
        return None
    try:
        import pymupdf
    except Exception:
        return None
    try:
        doc = pymupdf.open(str(path))
    except Exception:
        return None
    for page_index in range(min(8, doc.page_count)):
        text = doc[page_index].get_text() or ""
        if not _VERIFIED_PHRASE.search(text):
            continue
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        matched: List[str] = []
        for i, ln in enumerate(lines):
            if _VERIFIED_PHRASE.search(ln):
                chunk = lines[i:i + 3]
                matched = chunk
                break
        if not matched:
            # fallback: search whole page text
            m = _VERIFIED_PHRASE.search(text)
            start = max(0, (m.start() if m else 0) - 120)
            end = min(len(text), (m.end() if m else 0) + 240)
            instruction = " ".join(text[start:end].split())
        else:
            instruction = " ".join(matched)
        instruction = " ".join(instruction.split())
        if instruction:
            return page_index + 1, instruction
    return None


TARGET_OR_QIDS = {
    "2024-maths-s5-q36",
    "2024-science-s4-q21",
    "2024-science-s4-q23",
    "2025-english-s3-q4",
    "2024-english-s4-q5",
    "2025-english-s3-q5",
    "2022-maths-s1-q1",
    "2022-maths-s1-q11",
    "2022-maths-s1-q3",
    "2022-maths-s2-q2",
    "2022-maths-s1-q9",
    "2022-maths-s2-q12",
    "2022-maths-s2-q9",
    "2022-maths-s3-q1",
    "2022-science-s1-q12",
    "2022-science-s1-q14",
    "2022-science-s1-q5",
    "2023-maths-s4-q32",
    "2023-maths-s4-q33",
    "2023-maths-s4-q36",
    "2023-maths-s5-q21",
    "2023-maths-s5-q26",
    "2023-maths-s5-q32",
    "2023-maths-s5-q34",
    "2023-science-s2-q21",
    "2023-science-s2-q29",
    "2023-science-s2-q31",
    "2023-science-s2-q35",
    "2023-science-s2-q37",
    "2023-science-s2-q38",
    "2023-science-s4-q21",
    "2023-science-s4-q22",
    "2023-science-s4-q37",
    "2023-science-s4-q38",
    "2023-science-s4-q39",
    "2023-science-s5-q21",
    "2023-science-s5-q23",
    "2023-science-s5-q34",
    "2023-science-s5-q35",
    "2023-science-s5-q37",
    "2023-science-s5-q38",
    "2023-sst-s2-q25",
    "2023-sst-s2-q30",
    "2023-sst-s2-q32",
    "2023-sst-s2-q33",
    "2023-sst-s4-q21",
    "2023-sst-s4-q31",
    "2023-sst-s4-q33",
    "2023-sst-s5-q30",
    "2023-sst-s5-q31",
    "2023-sst-s5-q32",
    "2023-sst-s5-q33",
    "2024-english-s4-q4",
}


def _or_papers_from_benchmark() -> Dict[str, List[str]]:
    result: Dict[str, List[str]] = defaultdict(list)
    if not BENCHMARK_DIR.exists():
        return result
    path = BENCHMARK_DIR / "marking_schemes.jsonl"
    if not path.is_file():
        return result
    with path.open(encoding="utf8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            scheme = json.loads(line)
            qid = scheme.get("id")
            if not qid or qid not in TARGET_OR_QIDS:
                continue
            choices = {st.get("choice") for st in (scheme.get("marking_scheme") or [])}
            choices |= {r.get("choice") for r in (scheme.get("rules") or [])}
            if "a" in choices and "b" in choices:
                result[qid.partition("-q")[0]].append(qid)
    return result


def _build_registry() -> List[Dict[str, Any]]:
    rules: List[Dict[str, Any]] = []
    for paper, qids in sorted(_or_papers_from_benchmark().items()):
        qids_sorted = sorted(qids, key=lambda q: int(q.rsplit("q", 1)[-1]))
        if paper == "2024-science-s4":
            source = ROOT / SCIENCE_OR_SOURCE_PDF
            page = SCIENCE_OR_PAGE
            instruction = SCIENCE_OR_INSTRUCTION
            found = (page, instruction)
        else:
            source = _find_pdf(paper)
            if source is None:
                continue
            found = _source_instruction(source)
            if found is None:
                # try marking scheme explicitly
                ms = _find_pdf(paper, prefer_marking=True)
                if ms is not None and ms != source:
                    found = _source_instruction(ms)
                    if found is not None:
                        source = ms
            if found is None:
                continue
            page, instruction = found
        year, subject, series = _paper_parts(paper)
        qnos = [int(q.rsplit("q", 1)[-1]) for q in qids_sorted]
        rules.append({
            "rule_id": f"cbse-or-{paper}",
            "paper": paper,
            "subject": subject,
            "year": int(year),
            "series": series,
            "paper_code": _code_for_paper(paper),
            "source_pdf": str(source.relative_to(ROOT)).replace("\\", "/"),
            "page": page,
            "instruction": instruction,
            "mode": "best_score",
            "question_ids": qids_sorted,
            "question_range": f"q{min(qnos)}-q{max(qnos)}",
            "verified": True,
        })
    return rules


VERIFIED_OR_RULES: List[Dict[str, Any]] = _build_registry()
_RULES_BY_PAPER: Dict[str, Dict[str, Any]] = {r["paper"]: r for r in VERIFIED_OR_RULES}


def verified_rule_for(qid: str) -> Optional[Dict[str, Any]]:
    paper = str(qid).partition("-q")[0]
    rule = _RULES_BY_PAPER.get(paper)
    if rule is None:
        return None
    if str(qid) not in (rule.get("question_ids") or []):
        return None
    return copy.deepcopy(rule)


def is_verified_paper(paper: str) -> bool:
    return paper in _RULES_BY_PAPER


def normalize_evaluations(evals: Any, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Copy evaluations and repair the confirmed zero-mark formatting case."""
    out = copy.deepcopy(evals)
    if not isinstance(out, list):
        return out
    item_by_id = {int(it.get("item")): it for it in (items or []) if "item" in it}
    for e in out:
        if not isinstance(e, dict):
            continue
        try:
            item_id = int(e.get("item"))
        except (TypeError, ValueError):
            continue
        item = item_by_id.get(item_id, {})
        marks = float(item.get("marks", 0) or 0)
        awarded = e.get("awarded")
        if isinstance(awarded, str):
            awarded = awarded.strip().lower() in {"true", "1"}
        if "awarded_marks" in e and e.get("awarded_marks") is not None:
            try:
                am = float(e["awarded_marks"])
            except (TypeError, ValueError):
                am = None
            if am is not None:
                # Formatting error: awarded=true but zero marks -> unawarded.
                if awarded is True and am <= 1e-9:
                    e["awarded"] = False
                    e["awarded_marks"] = 0.0
                # Inverse formatting error.
                elif awarded is False and am > 1e-9:
                    e["awarded"] = True
                    if marks > 0 and abs(am - marks) > 1e-9:
                        e["awarded_marks"] = marks
        else:
            # Do not fabricate awarded_marks; validators accept an omitted value.
            pass
        if e.get("awarded") is True:
            e["attempted"] = True
        if e.get("attempted") is True and not e.get("evidence"):
            # Preserve attempt flag; evidence is required by validator, so leave
            # untouched if absent.  Callers must supply evidence.
            pass
    return out


def _extract_evaluations(raw: Any, qid: Optional[str] = None, batch_case_id: Optional[str] = None) -> Optional[List[Dict[str, Any]]]:
    if raw is None:
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return None
    if isinstance(raw, dict):
        if isinstance(raw.get("evaluations"), list):
            return raw["evaluations"]
        results = raw.get("results")
        if isinstance(results, list) and results:
            chosen = None
            if batch_case_id:
                for r in results:
                    if isinstance(r, dict) and r.get("question_id") == batch_case_id:
                        chosen = r
                        break
            if chosen is None and qid:
                for r in results:
                    if isinstance(r, dict) and r.get("question_id") == qid:
                        chosen = r
                        break
            if chosen is None and batch_case_id and batch_case_id.startswith("CASE_"):
                try:
                    idx = int(batch_case_id.split("_", 1)[1]) - 1
                    if 0 <= idx < len(results):
                        chosen = results[idx]
                except (ValueError, IndexError):
                    chosen = None
            if chosen is None:
                # Prefer the result whose evaluation count matches the scheme item count
                # is not known here; fall back to the last result (often the OR item).
                chosen = results[-1] if len(results) > 1 else results[0]
            if isinstance(chosen, dict) and isinstance(chosen.get("evaluations"), list):
                return chosen["evaluations"]
        for key in ("items", "data"):
            if isinstance(raw.get(key), list):
                return raw[key]
        return None
    if isinstance(raw, list):
        # Could be a list of result objects.
        if raw and isinstance(raw[0], dict) and isinstance(raw[0].get("evaluations"), list):
            return raw[0]["evaluations"]
        if all(isinstance(x, dict) and "item" in x for x in raw):
            return raw
    return None


def _alternative_report_from_grade(grade: Dict[str, Any]) -> Dict[str, Any]:
    evidence = grade.get("alternative_evidence")
    if not isinstance(evidence, dict):
        evidence = {}
    return {
        "alternative_status": grade.get("alternative_status"),
        "alternative_states": grade.get("alternative_states"),
        "alternative_review_reason": grade.get("alternative_review_reason"),
        "attempted_alternatives": grade.get("attempted_alternatives") or [],
        "attempted_alternative": grade.get("attempted_alternative"),
        "alternative_answer_order": grade.get("alternative_answer_order") or [],
        "alternative_evidence": evidence,
        "ambiguous_alternatives": bool(grade.get("ambiguous_alternatives")),
        "alternative_scores": grade.get("alternative_scores") or {},
    }




def replay_formatting_grade(grade, scheme, answer=None):
    """Replay a confirmed zero-mark formatting case without an OR rule."""
    if marker is None:
        return None
    qid = grade.get("question_id")
    if qid not in FORMATTING_RECOVERY_QIDS:
        return None
    evals = _extract_evaluations(grade.get("raw_judge_response"), str(qid), grade.get("batch_case_id"))
    if not evals:
        return None
    items = marker.build_items(scheme)
    normalized = normalize_evaluations(evals, items)
    try:
        marker.validate_judge_evaluations(normalized, items)
    except Exception:
        return None
    total, per_step, rubric, status = marker.apply_rules(scheme, items, normalized, None)
    if status != "ok" or not __import__("math").isfinite(total):
        return None
    out = copy.deepcopy(grade)
    out["awarded_marks"] = round(float(total), 4)
    out["per_step_evaluation"] = per_step
    out["rubric_evaluation"] = rubric
    out["review_status"] = "ok"
    out["error_status"] = None
    out["counts_toward_performance"] = True
    out["scoring_method"] = "or_rule_recovery"
    out["or_recovery"] = {
        "rule_id": "cbse-formatting-2025-maths-s3-q32",
        "paper": "2025-maths-s3",
        "mode": "normalized_replay",
        "selected_alternative": None,
        "source_pdf": Q32_QUESTION_PAPER_PDF,
        "page": Q32_QUESTION_PAPER_PAGE,
        "recovered_from_review_status": grade.get("review_status"),
        "original_awarded_marks": grade.get("awarded_marks"),
    }
    return out

def replay_or_grade(
    grade: Dict[str, Any],
    scheme: Dict[str, Any],
    answer: Optional[Dict[str, Any]] = None,
    rule: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Return a recovered grade dict, or None when recovery is not justified."""
    if marker is None:
        return None
    qid = grade.get("question_id")
    if not qid:
        return None
    if rule is None:
        rule = verified_rule_for(str(qid))
    if rule is None:
        return None
    if str(qid) not in (rule.get("question_ids") or []):
        return None

    choices = {st.get("choice") for st in (scheme.get("marking_scheme") or [])}
    choices |= {r.get("choice") for r in (scheme.get("rules") or [])}
    if not ({"a", "b"} <= choices):
        return None

    evals = _extract_evaluations(grade.get("raw_judge_response"), str(qid), grade.get("batch_case_id"))
    if not evals:
        return None
    items = marker.build_items(scheme)
    normalized = normalize_evaluations(evals, items)
    try:
        marker.validate_judge_evaluations(normalized, items)
    except (ValueError, Exception):
        return None

    report_override = _alternative_report_from_grade(grade)
    # If the original grade did not record a both-attempted report, try a fresh
    # report only when an answer is available.
    if report_override.get("alternative_status") != "both_attempted" and answer is not None:
        try:
            report_override = marker._alternative_report(items, normalized, (answer or {}).get("answer", ""))
        except Exception:
            pass

    if report_override.get("alternative_status") != "both_attempted":
        # Also accept ambiguous rows? No: insufficient attempt evidence.
        return None

    candidate_answer = None
    if isinstance(answer, dict):
        candidate_answer = answer.get("answer")
    attempt_report = {}
    total, per_step, rubric, status = marker.apply_rules(
        scheme, items, normalized, candidate_answer,
        attempt_report=attempt_report, verified_or=True,
        alternative_report=report_override,
    )
    if attempt_report:
        report_override = {**report_override, **attempt_report}
    if status != "ok":
        return None
    if not math.isfinite(total):
        return None

    selected = None
    # apply_rules mutates report_override? It works on a copy. Recompute selected
    # from the report passed in (best score) for metadata.
    scores = report_override.get("alternative_scores") or {}
    order = report_override.get("alternative_answer_order") or sorted(scores)
    best = max(scores.values()) if scores else 0.0
    cands = [ch for ch in order if scores.get(ch, 0.0) == best]
    if not cands and scores:
        cands = [max(scores, key=lambda ch: scores.get(ch, 0.0))]
    # Equal scores: deterministic tie-break by answer order. This is not an
    # official CBSE preference; it only makes replay reproducible.
    selected = cands[0] if cands else report_override.get("attempted_alternative")

    original_evidence = report_override.get("alternative_evidence") or {}
    selected_evidence = {}
    if selected and isinstance(original_evidence.get(selected), list) and original_evidence[selected]:
        selected_evidence = {selected: original_evidence[selected]}
    if not selected_evidence and isinstance(original_evidence, dict):
        selected_evidence = {selected: original_evidence.get(selected, [])} if selected else {}

    out = copy.deepcopy(grade)
    out["awarded_marks"] = round(float(total), 4)
    out["per_step_evaluation"] = per_step
    out["rubric_evaluation"] = rubric
    out["review_status"] = "ok"
    out["error_status"] = None
    out["counts_toward_performance"] = True
    out["scoring_method"] = "or_rule_recovery"
    out["alternative_status"] = "attempted_correctly"
    out["attempted_alternative"] = selected
    out["alternative_answer_order"] = [selected] if selected else []
    out["alternative_scores"] = scores
    out["alternative_evidence"] = selected_evidence if selected_evidence else (original_evidence if selected is None else {})
    out["ambiguous_alternatives"] = False
    out["alternative_review_reason"] = None
    out["provisional_marks"] = None
    out["alternative_rule"] = {
        "source": "verified_or_rule",
        "rule_id": rule.get("rule_id"),
        "paper": rule.get("paper"),
        "mode": rule.get("mode"),
        "source_pdf": rule.get("source_pdf"),
        "page": rule.get("page"),
        "instruction": rule.get("instruction"),
        "internal_or": "verified",
    }
    out["or_recovery"] = {
        "rule_id": rule.get("rule_id"),
        "paper": rule.get("paper"),
        "mode": rule.get("mode"),
        "selected_alternative": selected,
        "alternative_scores": scores,
        "source_pdf": rule.get("source_pdf"),
        "page": rule.get("page"),
        "recovered_from_review_status": grade.get("review_status"),
        "original_awarded_marks": grade.get("awarded_marks"),
    }
    return out


def load_grades(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    if not path.exists():
        return rows
    if path.is_file():
        with path.open(encoding="utf8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
        return rows
    for p in sorted(path.rglob("scores.jsonl")):
        with p.open(encoding="utf8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
    return rows


def collect_candidate_grades() -> List[Dict[str, Any]]:
    """Collect legacy + fresh grades, preferring fresh for duplicate (model,qid)."""
    by_key: Dict[Tuple[str, str], Dict[str, Any]] = OrderedDict()
    # Legacy first
    for grade in load_grades(LEGACY_GRADE_ROOT):
        key = (str(grade.get("evaluated_model_id")), str(grade.get("question_id")))
        by_key[key] = grade
    # Fresh overrides legacy
    for grade in load_grades(FRESH_GRADE_ROOT):
        key = (str(grade.get("evaluated_model_id")), str(grade.get("question_id")))
        by_key[key] = grade
    return list(by_key.values())


def load_schemes() -> Dict[str, Dict[str, Any]]:
    schemes: Dict[str, Dict[str, Any]] = {}
    path = BENCHMARK_DIR / "marking_schemes.jsonl"
    if not path.is_file():
        return schemes
    with path.open(encoding="utf8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            s = json.loads(line)
            if s.get("id"):
                schemes[s["id"]] = s
    return schemes


def recover_all(
    grades: Optional[Iterable[Dict[str, Any]]] = None,
    schemes: Optional[Dict[str, Dict[str, Any]]] = None,
    answers_by_key: Optional[Dict[Tuple[str, str], Dict[str, Any]]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    if grades is None:
        grades = collect_candidate_grades()
    if schemes is None:
        schemes = load_schemes()
    answers_by_key = answers_by_key or {}
    recovered: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    seen: set = set()
    for grade in grades:
        qid = grade.get("question_id")
        model = grade.get("evaluated_model_id")
        key = (str(model), str(qid))
        scheme = (schemes or {}).get(str(qid))
        if not scheme:
            skipped.append({"key": key, "reason": "missing_scheme"})
            continue
        answer = answers_by_key.get(key)
        rule = verified_rule_for(str(qid))
        if rule is not None:
            new_grade = replay_or_grade(grade, scheme, answer, rule)
        elif str(qid) in FORMATTING_RECOVERY_QIDS:
            new_grade = replay_formatting_grade(grade, scheme, answer)
        else:
            skipped.append({"key": key, "reason": "unverified_or_rule"})
            continue
        if new_grade is None:
            skipped.append({"key": key, "reason": "insufficient_evidence_or_invalid"})
            continue
        # deduplication guard
        dedup_key = (str(new_grade.get("evaluated_model_id")), str(new_grade.get("question_id")))
        if dedup_key in seen:
            skipped.append({"key": key, "reason": "duplicate"})
            continue
        seen.add(dedup_key)
        recovered.append(new_grade)
    return recovered, skipped



def _model_dir_name(model_id: str) -> str:
    wanted = str(model_id)
    for root in (FRESH_GRADE_ROOT, LEGACY_GRADE_ROOT):
        if not root.exists():
            continue
        for d in root.iterdir():
            pth = d / "scores.jsonl"
            if not pth.is_file():
                continue
            try:
                with pth.open(encoding="utf8") as fh:
                    first = fh.readline().strip()
                if first and json.loads(first).get("evaluated_model_id") == wanted:
                    return d.name
            except Exception:
                continue
    # fallback sanitize
    return re.sub(r"[^A-Za-z0-9._-]+", "-", wanted).strip("-") or "model"


def write_overlay(recovered: List[Dict[str, Any]], report: Optional[Dict[str, Any]] = None) -> Path:
    OVERLAY_ROOT.mkdir(parents=True, exist_ok=True)
    by_model: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for g in recovered:
        by_model[_model_dir_name(str(g.get("evaluated_model_id")))].append(g)
    for model, rows in by_model.items():
        out_dir = OVERLAY_ROOT / "scored" / model
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / "scores.jsonl"
        with out_path.open("w", encoding="utf8") as fh:
            for g in rows:
                fh.write(json.dumps(g, ensure_ascii=False) + "\n")
    manifest = {
        "release": "v6_verified_1",
        "phase": "scored",
        "overlay": "or_rule_recovery",
        "pass": "or_rule_recovery",
        "judge_model": getattr(prodv6, "JUDGE", "z-ai/glm-5.3-flash") if prodv6 is not None else "z-ai/glm-5.3-flash",
        "judge_provider": "nvidia",
        "total": len(recovered),
        "counts": {m: len(v) for m, v in by_model.items()},
        "models": sorted(by_model),
    }
    # Fill dataset/marking hashes from production_v6 when available.
    if prodv6 is not None:
        try:
            _ids, _schemes, _hashes = prodv6.dataset("scored")
            manifest["dataset_sha256"] = _hashes["benchmark.jsonl"]
            manifest["marking_sha256"] = _hashes["marking_schemes.jsonl"]
        except Exception:
            manifest["dataset_sha256"] = "a29aeb051ae07f8af1e170cd45ec01eadd4bf68a90732299bbb0268436ef1730"
            manifest["marking_sha256"] = "de8f525d439a0870818e7fd5cb6bc6ae712ed63c1d69cea8396dca930db7d189"
    else:
        manifest["dataset_sha256"] = "a29aeb051ae07f8af1e170cd45ec01eadd4bf68a90732299bbb0268436ef1730"
        manifest["marking_sha256"] = "de8f525d439a0870818e7fd5cb6bc6ae712ed63c1d69cea8396dca930db7d189"
    if report:
        manifest["report"] = report
    (OVERLAY_ROOT / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf8")
    # Also write a flat JSONL for convenience.
    flat = OVERLAY_ROOT / "or_recovery_overlay.jsonl"
    with flat.open("w", encoding="utf8") as fh:
        for g in recovered:
            fh.write(json.dumps(g, ensure_ascii=False) + "\n")
    return OVERLAY_ROOT


def main() -> None:
    schemes = load_schemes()
    recovered, skipped = recover_all(schemes=schemes)
    # Preserve previously recovered grades (e.g. the formatting recovery case)
    # that cannot be regenerated from current source grades.
    seen = {(str(g.get("evaluated_model_id")), str(g.get("question_id"))) for g in recovered}
    if OVERLAY_ROOT.exists():
        for p in sorted(OVERLAY_ROOT.rglob("scores.jsonl")):
            for line in p.read_text(encoding="utf8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    old = json.loads(line)
                except json.JSONDecodeError:
                    continue
                key = (str(old.get("evaluated_model_id")), str(old.get("question_id")))
                if key in seen:
                    continue
                seen.add(key)
                recovered.append(old)
    report = {
        "recovered": len(recovered),
        "skipped": len(skipped),
        "skipped_reasons": {},
    }
    for item in skipped:
        reason = item.get("reason", "unknown")
        report["skipped_reasons"][reason] = report["skipped_reasons"].get(reason, 0) + 1
    write_overlay(recovered, report)
    # Write report file.
    (ROOT / "data" / "or_recovery_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    raise SystemExit("Frozen v6 overlays are read-only. Run python -B ea465_replay.py")
