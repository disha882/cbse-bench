"""Validate the extracted CBSE-Bench dataset. Read-only, offline, standalone.

It reads only what the extraction pipeline already wrote:

    data/questions/<year>_<subject>_s<series>.json   one JSON list per paper
    data/manifest.csv                                paper/manifest pairing

and it re-checks the data on its own terms. It does not import extract_one.py,
does not call an AI provider, does not re-read any PDF and never writes to disk.

The twelve checks, in report order:

     1. schema versions               every question is on the supported schema
     2. unique question ids           no id repeats, every id matches its paper
     3. question text and marks       text present, marks a sane positive number
     4. marking scheme completeness   steps, step marks, reference answer
     5. marking rules / choices       caps add up, any-N, select-N, rubric, OR
     6. review and exclusion flags    needs_review, review_reasons, include flag
     7. duplicate question content    identical wording, across the whole corpus
     8. required visual content       how many need a figure, and is one available
     9. historical / newest split     2026 vs earlier, no leakage between them
    10. manifest resolution           paper codes resolve to real source files
    11. eligible / excluded counts    exact, mutually exclusive, exhaustive
    12. statistical reconciliation    every breakdown sums back to the total

Exit codes: 0 = no error-level finding, 1 = error-level findings, 2 = the
dataset or the manifest could not be read at all.

Usage
    python validate_dataset.py
    python validate_dataset.py --json
    python validate_dataset.py --questions-dir data/questions --manifest data/manifest.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

# ---------------------------------------------------------------------------
# The dataset contract
#
# These are properties of the extraction pipeline, not expectations about the
# numbers. Provenance:
#   extract_one.py  NEWEST_YEAR = 2026
#   extract_one.py  parse_and_tag(): id = "<year>-<subject>-s<series>-q<qno slug>",
#                   split = "newest" if year == NEWEST_YEAR else "older", schema = 3
#   extract_one.py  expected_total(): 40 for the 2022 Term-II papers, else 80
#   extract_one.py  check_question(): the fields a schema-3 record must carry
#   autofix.py      include_in_benchmark = not needs_review
#   build_manifest.py / data/manifest.csv columns
# ---------------------------------------------------------------------------

CURRENT_SCHEMA = 3
NEWEST_YEAR = 2026
SUBJECTS = ("english", "maths", "science", "sst")
SUBJECT_CODES = {"english": "2", "maths": "30", "science": "31", "sst": "32"}
VALID_TYPES = (
    "mcq",
    "assertion_reason",
    "very_short",
    "short",
    "long",
    "case_based",
    "map_or_diagram",
)
VALID_SPLITS = ("newest", "older")
VALID_CHOICES = ("", "a", "b")
VALID_RULE_KINDS = ("", "rubric")
DEFAULT_PAPER_MARKS = 80
PAPER_MARKS_BY_YEAR = {2022: 40}  # 2022 papers are Term-II papers
EPS = 1e-9

REQUIRED_QUESTION_FIELDS = (
    "id",
    "year",
    "subject",
    "series",
    "split",
    "qno",
    "section",
    "marks",
    "type",
    "question",
    "has_figure",
    "marking_scheme",
    "rules",
    "scheme_rule",
    "accepts_other_relevant",
    "reference_answer",
    "schema",
    "needs_review",
    "review_reasons",
)
# Checked separately so a missing flag gets its own, actionable code.
INCLUDE_FLAG_FIELD = "include_in_benchmark"

MANIFEST_REQUIRED_COLUMNS = (
    "year",
    "subject",
    "series",
    "qp_file",
    "ms_file",
    "qp_type",
    "ms_type",
    "issues",
)

PAPER_FILE_RE = re.compile(
    r"^(?P<year>\d{4})_(?P<subject>maths|science|sst|english)_s(?P<series>\d+)\.json$"
)

# A record may reference a figure asset under any of these keys. The current
# schema writes none of them, so figure questions are reported as unverified.
VISUAL_ASSET_FIELDS = (
    "figure_asset",
    "figure_path",
    "figure_image",
    "image_path",
    "image_asset",
    "visual_asset",
)
VISUAL_CUE_RE = re.compile(
    r"\b(figure|figures|graph|diagram|map|maps|picture|cartoon|flowchart|flow chart)\b",
    re.IGNORECASE,
)

# Short stems ("Define photosynthesis.") legitimately repeat between sets, so
# duplicate detection only compares questions with at least this much text.
DUPLICATE_MIN_CHARS = 40

# ---------------------------------------------------------------------------
# Finding codes and the exclusion category each one belongs to.
# ---------------------------------------------------------------------------

MANIFEST_CODES = frozenset(
    {
        "manifest_missing",
        "manifest_columns_missing",
        "manifest_unreadable",
        "manifest_row_invalid",
        "manifest_duplicate_key",
        "manifest_row_incomplete",
        "manifest_unresolved_paper",
        "source_file_missing",
        "paper_code_mismatch",
        "paper_marks_mismatch",
        "paper_qno_duplicate",
        "paper_unreadable",
        "paper_shape_invalid",
        "question_not_object",
        "paper_name_invalid",
    }
)
SCHEMA_CODES = frozenset({"schema_missing", "schema_drift", "schema_mixed"})
STRUCTURE_CODES = frozenset(
    {
        "field_missing",
        "id_missing",
        "id_format",
        "id_duplicate",
        "year_mismatch",
        "subject_mismatch",
        "series_mismatch",
        "split_invalid",
        "split_year_mismatch",
        "qno_invalid",
        "text_empty",
        "text_too_short",
        "marks_invalid",
        "marks_out_of_range",
        "type_invalid",
        "section_invalid",
        "figure_flag_invalid",
        "needs_review_missing",
        "needs_review_inconsistent",
        "review_reasons_missing",
        "review_reasons_invalid",
        "include_flag_missing",
        "included_but_flagged",
        "unclassified_finding",
    }
)
SCHEME_CODES = frozenset(
    {
        "scheme_missing",
        "step_not_object",
        "step_text_empty",
        "step_marks_invalid",
        "step_marks_negative",
        "step_marks_zero",
        "step_choice_invalid",
        "step_part_invalid",
        "reference_answer_missing",
        "reference_answer_unsure",
        "rules_missing",
        "rule_not_object",
        "rule_choice_invalid",
        "rule_part_invalid",
        "rule_kind_invalid",
        "rule_cap_missing",
        "rule_cap_invalid",
        "rule_any_n_invalid",
        "rubric_missing_marks",
        "rubric_marks_invalid",
        "rubric_has_cap",
        "select_n_invalid",
        "select_n_multiple",
        "scheme_rule_invalid",
        "accepts_other_relevant_invalid",
    }
)
RULE_CODES = frozenset(
    {
        "rule_no_steps",
        "branch_total_mismatch",
        "points_short_of_cap",
        "any_n_cap_mismatch",
        "any_n_exceeds_points",
        "over_listed_points",
        "select_n_total_mismatch",
        "or_steps_untagged",
        "rule_uncovered_steps",
    }
)
DUPLICATE_CODES = frozenset({"duplicate_content", "split_leak"})
VISUAL_CODES = frozenset({"visual_required_unavailable", "visual_asset_missing"})

# Non-defect codes: reported, never used to exclude a question.
REPORT_ONLY_CODES = frozenset(
    {
        "visual_cue_without_flag",
        "scheme_code_not_in_name",
        "review_flag_unreproducible",
        "review_flag_not_recorded",
        "exclusion_without_review",
        "count_reconciliation_failed",
        "papers_not_extracted",
    }
)

# Codes whose presence a stored needs_review flag should reproduce. This is the
# set extract_one.check_question() itself flags, so a mismatch means the saved
# flags and the saved records have drifted apart (recheck.py was not re-run).
PARITY_CODES = frozenset(
    {
        "scheme_missing",
        "reference_answer_unsure",
        "rules_missing",
        "rule_no_steps",
        "rule_cap_missing",
        "points_short_of_cap",
        "over_listed_points",
        "any_n_cap_mismatch",
        "select_n_total_mismatch",
        "branch_total_mismatch",
        "or_steps_untagged",
    }
)

# Category order is also the precedence order: the first group a question hits
# names its single exclusion reason. Every question gets exactly one category.
CATEGORY_ORDER = (
    "manifest_unresolved",
    "schema_unsupported",
    "structure_invalid",
    "scheme_incomplete",
    "rules_inconsistent",
    "duplicate_content",
    "visual_unavailable",
    "explicitly_excluded",
)
ELIGIBLE = "eligible"
ALL_CATEGORIES = CATEGORY_ORDER + (ELIGIBLE,)


def _code_categories() -> dict[str, str]:
    """Map every excluding code to the category it belongs to."""
    mapping: dict[str, str] = {}
    groups = (
        ("manifest_unresolved", MANIFEST_CODES),
        ("schema_unsupported", SCHEMA_CODES),
        ("structure_invalid", STRUCTURE_CODES),
        ("scheme_incomplete", SCHEME_CODES),
        ("rules_inconsistent", RULE_CODES),
        ("duplicate_content", DUPLICATE_CODES),
        ("visual_unavailable", VISUAL_CODES),
    )
    for category, codes in groups:
        for code in codes:
            if code in mapping:
                raise RuntimeError(f"code {code!r} is in two categories")
            mapping[code] = category
    return mapping


CODE_CATEGORY = _code_categories()
KNOWN_CODES = frozenset(CODE_CATEGORY) | REPORT_ONLY_CODES


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _num(value: Any) -> float | None:
    """Numeric value, or None. Booleans are not numbers here."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _int(value: Any) -> int | None:
    number = _num(value)
    if number is None or number != int(number):
        return None
    return int(number)


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _int_field(value: Any) -> int | None:
    """Integer from a JSON value or a CSV string, or None."""
    if isinstance(value, str):
        text = value.strip()
        if not re.fullmatch(r"[+-]?\d+", text or ""):
            return None
        return int(text)
    return _int(value)


def _is_bool(value: Any) -> bool:
    return isinstance(value, bool)


def expected_paper_marks(year: int) -> int:
    """Official total for a paper (mirrors extract_one.expected_total)."""
    return PAPER_MARKS_BY_YEAR.get(int(year), DEFAULT_PAPER_MARKS)


def new_year_split(year: int, newest_year: int = NEWEST_YEAR) -> str:
    return "newest" if int(year) == int(newest_year) else "older"


def parse_paper_file_name(name: str) -> tuple[int | None, str | None, int | None]:
    """<year>_<subject>_s<series>.json -> (year, subject, series)."""
    match = PAPER_FILE_RE.match(name)
    if not match:
        return None, None, None
    return int(match.group("year")), match.group("subject"), int(match.group("series"))


def question_id_for(year: Any, subject: Any, series: Any, qno: Any) -> str:
    """The id extract_one.parse_and_tag builds for a question."""
    slug = re.sub(r"[^0-9A-Za-z]", "", str(qno))
    return f"{year}-{subject}-s{series}-q{slug}"


def normalise_question_text(text: str) -> str:
    """Compare wording, not spacing or punctuation."""
    lowered = text.lower()
    squeezed = re.sub(r"\s+", " ", lowered)
    return re.sub(r"[^a-z0-9 ]", "", squeezed).strip()


def paper_code_in_name(name: str, subject: str | None, series: int | None) -> bool:
    """Does a file name state the paper code (e.g. 30-2-1 or 2_4_1)?"""
    code = SUBJECT_CODES.get(subject or "")
    if not code or series is None:
        return False
    stem = re.sub(r"[_\s]+", "-", name)
    pattern = rf"(?<!\d)0?{code}\D{{0,2}}{int(series)}\D{{0,2}}\d"
    return re.search(pattern, stem, re.IGNORECASE) is not None


def normalized_relative_path(raw: str) -> str:
    return str(raw or "").replace("\\", "/").strip()


def resolve_source_file(raw: str, bases: Sequence[Path]) -> tuple[Path | None, list[Path]]:
    """Resolve a manifest path (written with Windows separators) on disk."""
    rel = normalized_relative_path(raw)
    tried: list[Path] = []
    if not rel:
        return None, tried
    candidate = Path(rel)
    if candidate.is_absolute():
        tried.append(candidate)
        return (candidate if candidate.exists() else None), tried
    for base in bases:
        path = (base / rel)
        tried.append(path)
        if path.exists():
            return path, tried
    return None, tried


def source_bases(manifest_path: Path) -> list[Path]:
    """Directories a relative manifest path may be relative to, in order.

    build_manifest.py writes paths such as ``data\\raw\\...`` relative to the
    directory it was run from, and the manifest itself lives in ``data/``.
    """
    candidates = [manifest_path.parent.parent, manifest_path.parent, Path.cwd()]
    bases: list[Path] = []
    for candidate in candidates:
        if candidate not in bases:
            bases.append(candidate)
    return bases


def steps_for_rule(
    steps: Sequence[Mapping[str, Any]],
    choice: str,
    part: str,
    sibling_parts: bool,
) -> list[Mapping[str, Any]]:
    """Steps a rule covers, mirroring extract_one._group.

    A rule without a part covers the whole branch (whatever parts its steps
    carry) unless another rule of the same branch names parts: then it covers
    only the steps with no part label.
    """
    if part == "" and sibling_parts:
        return [s for s in steps if s.get("choice") == choice and s.get("part") == ""]
    return [
        s
        for s in steps
        if s.get("choice") == choice and (part == "" or s.get("part") == part)
    ]


# ---------------------------------------------------------------------------
# Findings, papers and questions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Finding:
    """One check result.

    ``level`` is error (the data is wrong), warning (a human must look, or the
    property cannot be proven) or info (reported only).
    """

    level: str
    code: str
    message: str
    question_id: str = ""
    paper: str = ""

    def __str__(self) -> str:
        where = self.question_id or self.paper or "dataset"
        return f"[{self.level}] {self.code} ({where}): {self.message}"

    def as_dict(self) -> dict[str, str]:
        out = {"level": self.level, "code": self.code, "message": self.message}
        if self.question_id:
            out["question_id"] = self.question_id
        if self.paper:
            out["paper"] = self.paper
        return out


@dataclass
class Paper:
    path: Path
    name: str
    year: int | None
    subject: str | None
    series: int | None
    questions: list[dict[str, Any]] = field(default_factory=list)
    non_objects: int = 0
    load_error: str = ""
    findings: list[Finding] = field(default_factory=list)
    manifest_row: dict[str, Any] | None = None

    @property
    def code(self) -> str:
        if None in (self.year, self.subject, self.series):
            return self.name
        return f"{self.year}-{self.subject}-s{self.series}"

    @property
    def key(self) -> tuple[int, str, int] | None:
        if None in (self.year, self.subject, self.series):
            return None
        return int(self.year), str(self.subject), int(self.series)

    @property
    def error_codes(self) -> set[str]:
        return {f.code for f in self.findings if f.level == "error"}


@dataclass
class Question:
    record: dict[str, Any]
    paper: Paper
    question_id: str
    year: Any
    subject: Any
    series: Any
    split: Any
    qno: Any
    qtype: Any
    marks: Any
    findings: list[Finding] = field(default_factory=list)
    category: str = ELIGIBLE
    visual_required: bool = False
    visual_available: bool = False
    review_expected: bool = False
    duplicate_of: str = ""
    duplicate_group: int = 0

    @property
    def error_codes(self) -> set[str]:
        return {f.code for f in self.findings if f.level == "error"}

    @property
    def all_error_codes(self) -> set[str]:
        return self.error_codes | self.paper.error_codes

    @property
    def eligible(self) -> bool:
        return self.category == ELIGIBLE

    @property
    def needs_review(self) -> Any:
        return self.record.get("needs_review")

    @property
    def include_flag(self) -> Any:
        return self.record.get(INCLUDE_FLAG_FIELD)


@dataclass
class RuleArithmetic:
    """Result of re-adding the marking rules for one question."""

    problems: list[tuple[str, str]] = field(default_factory=list)
    uncovered_steps: int = 0
    totals: dict[str, float] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Check 5 core: rule arithmetic (pure, so it can be unit-tested on its own)
# ---------------------------------------------------------------------------


def analyse_rules(
    steps: Sequence[Mapping[str, Any]],
    rules: Sequence[Mapping[str, Any]],
    marks: float | None,
) -> RuleArithmetic:
    """Re-add the caps of every rule group and compare with the question marks.

    Mirrors extract_one.check_question so a disagreement means the stored data
    is wrong, not that the two checkers use different arithmetic.
    """
    result = RuleArithmetic()
    normal = [
        r
        for r in rules
        if isinstance(r, dict) and r.get("select_n") is None and r.get("kind") != "rubric"
    ]
    rubric = [r for r in rules if isinstance(r, dict) and r.get("kind") == "rubric"]
    select = [r for r in rules if isinstance(r, dict) and r.get("select_n") is not None]

    named = {r.get("choice") for r in normal if r.get("part")}
    caps: dict[str, float] = defaultdict(float)
    covered: set[int] = set()

    for rule in normal:
        choice = rule.get("choice") if rule.get("choice") in VALID_CHOICES else ""
        part = rule.get("part") if isinstance(rule.get("part"), str) else ""
        label = f"{choice}{part}".strip() or "whole question"
        cap = _num(rule.get("cap"))
        raw_any_n = rule.get("any_n")
        any_n = _num(raw_any_n)

        group = steps_for_rule(steps, choice, part, sibling_parts=choice in named)
        covered.update(id(step) for step in group)
        if not group:
            result.problems.append(
                ("rule_no_steps", f"rule {label!r} matches no marking-scheme step")
            )
            continue
        if cap is None:
            continue

        caps[choice] += cap
        available = sum(_num(step.get("marks")) or 0.0 for step in group)
        if available + EPS < cap:
            result.problems.append(
                (
                    "points_short_of_cap",
                    f"rule {label!r}: listed points give {available:g}, cap is {cap:g}",
                )
            )
        if raw_any_n is not None and any_n is None:
            continue  # malformed any_n is reported as a scheme defect
        if any_n is None:
            if available - cap > 1 + EPS:
                result.problems.append(
                    (
                        "over_listed_points",
                        f"rule {label!r}: all {len(group)} points give {available:g}, "
                        f"cap is {cap:g}",
                    )
                )
        else:
            if any_n > len(group):
                result.problems.append(
                    (
                        "any_n_exceeds_points",
                        f"rule {label!r}: any {any_n:g} of {len(group)} listed points",
                    )
                )
            point = max((_num(step.get("marks")) or 0.0) for step in group)
            if abs(any_n * point - cap) > EPS:
                result.problems.append(
                    (
                        "any_n_cap_mismatch",
                        f"rule {label!r}: any {any_n:g} x {point:g} is not cap {cap:g}",
                    )
                )

    rubric_by_branch: dict[str, float] = defaultdict(float)
    rubric_by_part: dict[tuple[str, str], float] = defaultdict(float)
    for rule in rubric:
        choice = rule.get("choice") if rule.get("choice") in VALID_CHOICES else ""
        part = rule.get("part") if isinstance(rule.get("part"), str) else ""
        value = _num(rule.get("marks")) or 0.0
        rubric_by_branch[choice] += value
        rubric_by_part[(choice, part)] += value

    if select:
        count = _int(select[0].get("select_n")) or 0
        sel_part = select[0].get("part") if isinstance(select[0].get("part"), str) else ""
        all_parts = [r.get("part") for r in normal if r.get("part")]
        def in_select(rule):
            part = rule.get("part") if isinstance(rule.get("part"), str) else ""
            if sel_part:
                return part.startswith(sel_part)
            nested = any(str(x).count("(") >= 2 for x in all_parts)
            groups = {str(x)[:3] for x in all_parts if str(x).startswith("(") and str(x)[2:3] == ")"}
            if nested and "(a)" in groups and "(b)" in groups:
                return part.startswith("(b)")
            return True
        fixed_total = sum(
            _num(rule.get("cap")) or 0.0
            for rule in normal
            if rule.get("part") and _num(rule.get("cap")) is not None and not in_select(rule)
        )
        part_totals = sorted(
            (
                (_num(rule.get("cap")) or 0.0)
                + rubric_by_part[
                    (
                        rule.get("choice") if rule.get("choice") in VALID_CHOICES else "",
                        rule.get("part") if isinstance(rule.get("part"), str) else "",
                    )
                ]
                for rule in normal
                if rule.get("part") and _num(rule.get("cap")) is not None and in_select(rule)
            ),
            reverse=True,
        )
        if select[0].get("cap") is not None:
            total = _num(select[0].get("cap"))
        elif count > 0 and len(part_totals) >= count:
            total = fixed_total + sum(part_totals[:count])
        else:
            total = None
        if total is None:
            result.problems.append(
                (
                    "select_n_total_mismatch",
                    f"select_n={count}: the total cannot be worked out from the rules",
                )
            )
        else:
            result.totals["select"] = total
            if marks and abs(total - marks) > EPS:
                result.problems.append(
                    (
                        "select_n_total_mismatch",
                        f"select_n={count}: best {count} parts give {total:g}, "
                        f"question is {marks:g}",
                    )
                )

    else:
        for branch, value in rubric_by_branch.items():
            caps[branch] += value
        shared = caps.get("", 0.0)
        if {"a", "b"} & set(caps):
            totals = {ch: shared + cap for ch, cap in caps.items() if ch in ("a", "b")}
        else:
            totals = dict(caps)
        result.totals = dict(totals)
        if not totals:
            result.problems.append(
                ("branch_total_mismatch", "no rule caps to compare with the marks")
            )
        for choice, total in totals.items():
            if marks and abs(total - marks) > EPS:
                result.problems.append(
                    (
                        "branch_total_mismatch",
                        f"choice {choice or '-'!r}: caps add to {total:g}, "
                        f"question is {marks:g}",
                    )
                )

    result.uncovered_steps = sum(1 for step in steps if id(step) not in covered)
    return result


# ---------------------------------------------------------------------------
# Checks 1-9, per question
# ---------------------------------------------------------------------------


@dataclass
class QuestionCheck:
    findings: list[Finding]
    visual_required: bool
    visual_available: bool
    review_expected: bool


def check_question(
    record: Mapping[str, Any],
    *,
    paper: Paper,
    newest_year: int = NEWEST_YEAR,
    schema_version: int = CURRENT_SCHEMA,
) -> QuestionCheck:
    """Check one question record against the schema-3 contract."""
    raw_id = record.get("id")
    qid = str(raw_id) if raw_id not in (None, "") else ""
    findings: list[Finding] = []

    def add(level: str, code: str, message: str) -> None:
        findings.append(
            Finding(level, code, message, question_id=qid or "<no id>", paper=paper.name)
        )

    for name in REQUIRED_QUESTION_FIELDS:
        if name not in record:
            add("error", "field_missing", f"required field {name!r} is absent")

    # 1. schema version -----------------------------------------------------
    schema = _int(record.get("schema"))
    if record.get("schema") is None:
        add("error", "schema_missing", "no 'schema' field")
    elif schema is None:
        add("error", "schema_missing", f"schema is {record.get('schema')!r}, expected an integer")
    elif schema != schema_version:
        add(
            "error",
            "schema_drift",
            f"schema {schema} but this validator supports {schema_version}",
        )

    # 2. identity -----------------------------------------------------------
    if not qid:
        add("error", "id_missing", "no 'id' field")
    elif paper.key is not None:
        expected = question_id_for(paper.year, paper.subject, paper.series, record.get("qno"))
        if qid != expected:
            add("error", "id_format", f"id {qid!r} should be {expected!r} for {paper.name}")
    for name, expected_value in (
        ("year", paper.year),
        ("subject", paper.subject),
        ("series", paper.series),
    ):
        if name not in record:
            continue
        actual = record.get(name)
        if expected_value is not None and actual != expected_value:
            add(
                "error",
                {
                    "year": "year_mismatch",
                    "subject": "subject_mismatch",
                    "series": "series_mismatch",
                }[name],
                f"{name} {actual!r} does not match the paper ({expected_value!r})",
            )

    # 3. question text and marks -------------------------------------------
    qno = record.get("qno")
    if "qno" in record and (not isinstance(qno, str) or not qno.strip()):
        add("error", "qno_invalid", f"qno is {qno!r}, expected a non-empty string")
    text = record.get("question")
    if not isinstance(text, str) or not text.strip():
        add("error", "text_empty", "question text is empty or not a string")
        text = ""
    elif len(text.strip()) < 8:
        add("warning", "text_too_short", f"question text is only {len(text.strip())} characters")

    marks = _num(record.get("marks"))
    if marks is None or marks <= 0:
        add("error", "marks_invalid", f"marks is {record.get('marks')!r}, expected a positive number")
    elif marks > 20:
        add("error", "marks_out_of_range", f"{marks:g} marks is not a single-question total")

    qtype = record.get("type")
    if "type" in record and qtype not in VALID_TYPES:
        add("error", "type_invalid", f"type {qtype!r} is not one of {sorted(VALID_TYPES)}")
    if "section" in record and not isinstance(record.get("section"), str):
        add("error", "section_invalid", f"section is {record.get('section')!r}, expected a string")

    # 6. review and exclusion flags ----------------------------------------
    needs_review = record.get("needs_review")
    if not _is_bool(needs_review):
        add("error", "needs_review_missing", f"needs_review is {needs_review!r}, expected a bool")
    reasons = record.get("review_reasons")
    if not isinstance(reasons, list):
        add("error", "review_reasons_missing", f"review_reasons is {reasons!r}, expected a list")
        reasons = []
    elif any(not isinstance(r, str) or not r.strip() for r in reasons):
        add("error", "review_reasons_invalid", "review_reasons holds an empty or non-string entry")
    if _is_bool(needs_review) and needs_review != bool(reasons):
        add(
            "error",
            "needs_review_inconsistent",
            f"needs_review={needs_review} but {len(reasons)} review reason(s) are stored",
        )
    included = record.get(INCLUDE_FLAG_FIELD)
    if INCLUDE_FLAG_FIELD not in record or not _is_bool(included):
        add(
            "error",
            "include_flag_missing",
            f"{INCLUDE_FLAG_FIELD} is {included!r}, expected a bool"
            " (autofix.py stamps it; unstamped papers cannot be counted as eligible)",
        )
    elif included is True and needs_review is True:
        add(
            "error",
            "included_but_flagged",
            f"{INCLUDE_FLAG_FIELD} is true while needs_review is true",
        )

    # 9. split separation ---------------------------------------------------
    split = record.get("split")
    if split not in VALID_SPLITS:
        add("error", "split_invalid", f"split {split!r} is not one of {list(VALID_SPLITS)}")
    elif paper.year is not None:
        expected_split = new_year_split(int(paper.year), newest_year)
        if split != expected_split:
            add(
                "error",
                "split_year_mismatch",
                f"split {split!r} but a {paper.year} paper is {expected_split!r}",
            )

    # 4. marking-scheme completeness ---------------------------------------
    scheme = record.get("marking_scheme")
    steps: list[Mapping[str, Any]] = []
    if not isinstance(scheme, list) or not scheme:
        add("error", "scheme_missing", "marking_scheme is empty or not a list")
    else:
        for index, step in enumerate(scheme):
            if not isinstance(step, dict):
                add("error", "step_not_object", f"marking_scheme[{index}] is not an object")
                continue
            steps.append(step)
            if not _text(step.get("step")):
                add("error", "step_text_empty", f"marking_scheme[{index}] has no step text")
            step_marks = _num(step.get("marks"))
            if step_marks is None:
                add(
                    "error",
                    "step_marks_invalid",
                    f"marking_scheme[{index}] marks is {step.get('marks')!r}",
                )
            elif step_marks < 0:
                add(
                    "error",
                    "step_marks_negative",
                    f"marking_scheme[{index}] has negative marks {step_marks:g}",
                )
            elif step_marks == 0:
                add(
                    "warning",
                    "step_marks_zero",
                    f"marking_scheme[{index}] is worth 0 marks and cannot be scored",
                )
            if step.get("choice") not in VALID_CHOICES:
                add(
                    "error",
                    "step_choice_invalid",
                    f"marking_scheme[{index}] choice {step.get('choice')!r} is not ''/'a'/'b'",
                )
            if not isinstance(step.get("part"), str):
                add(
                    "error",
                    "step_part_invalid",
                    f"marking_scheme[{index}] part is {step.get('part')!r}, expected a string",
                )

    reference = record.get("reference_answer")
    if not isinstance(reference, str) or not reference.strip():
        add("error", "reference_answer_missing", "reference_answer is empty")
    elif reference.strip().upper().startswith("CHECK"):
        add(
            "warning",
            "reference_answer_unsure",
            f"reference_answer starts with CHECK: {reference.strip()[:70]!r}",
        )
    if "scheme_rule" in record and not isinstance(record.get("scheme_rule"), str):
        add("warning", "scheme_rule_invalid", "scheme_rule is not a string")
    if "accepts_other_relevant" in record and not _is_bool(record.get("accepts_other_relevant")):
        add(
            "warning",
            "accepts_other_relevant_invalid",
            "accepts_other_relevant is not a bool",
        )

    # 5. rules, internal choices, partial credit ---------------------------
    rules = record.get("rules")
    clean_rules: list[Mapping[str, Any]] = []
    select_rules: list[Mapping[str, Any]] = []
    if not isinstance(rules, list) or not rules:
        detail = "rules is empty or not a list"
        if _text(record.get("scheme_rule")):
            detail += f" (scheme_rule says: {_text(record.get('scheme_rule'))[:60]!r})"
        add("error", "rules_missing", detail)
    else:
        for index, rule in enumerate(rules):
            if not isinstance(rule, dict):
                add("error", "rule_not_object", f"rules[{index}] is not an object")
                continue
            clean_rules.append(rule)
            choice = rule.get("choice")
            if choice not in VALID_CHOICES:
                add(
                    "error",
                    "rule_choice_invalid",
                    f"rules[{index}] choice {choice!r} is not ''/'a'/'b'",
                )
            if not isinstance(rule.get("part"), str):
                add("error", "rule_part_invalid", f"rules[{index}] part is not a string")
            kind = rule.get("kind", "")
            if kind not in VALID_RULE_KINDS:
                add("error", "rule_kind_invalid", f"rules[{index}] kind {kind!r}")

            if rule.get("select_n") is not None:
                select_rules.append(rule)
                count = _int(rule.get("select_n"))
                total = _int(rule.get("of"))
                if count is None or count < 1:
                    add(
                        "error",
                        "select_n_invalid",
                        f"rules[{index}] select_n is {rule.get('select_n')!r}",
                    )
                if total is None or total < 1:
                    add("error", "select_n_invalid", f"rules[{index}] 'of' is {rule.get('of')!r}")
                elif count is not None and count > total:
                    add(
                        "error",
                        "select_n_invalid",
                        f"rules[{index}] select_n {count} exceeds of {total}",
                    )
                continue

            if kind == "rubric":
                rubric_marks = _num(rule.get("marks"))
                if rubric_marks is None or rubric_marks <= 0:
                    add(
                        "error",
                        "rubric_missing_marks",
                        f"rules[{index}] rubric marks is {rule.get('marks')!r}",
                    )
                if "cap" in rule:
                    add(
                        "error",
                        "rubric_has_cap",
                        f"rules[{index}] rubric uses 'cap'; rubric marks are added with "
                        "'marks', so a cap here is silently ignored",
                    )
                continue

            cap = _num(rule.get("cap"))
            if "cap" not in rule:
                add("error", "rule_cap_missing", f"rules[{index}] has no cap")
            elif cap is None or cap <= 0:
                add("error", "rule_cap_invalid", f"rules[{index}] cap is {rule.get('cap')!r}")
            raw_any_n = rule.get("any_n")
            if raw_any_n is not None:
                any_n = _int(raw_any_n)
                if any_n is None or any_n < 1:
                    add(
                        "error",
                        "rule_any_n_invalid",
                        f"rules[{index}] any_n is {raw_any_n!r}",
                    )

        if len(select_rules) > 1:
            add(
                "error",
                "select_n_multiple",
                f"{len(select_rules)} select_n rules; expected one per question",
            )

    arithmetic = RuleArithmetic()
    if steps and clean_rules:
        arithmetic = analyse_rules(steps, clean_rules, marks)
        for code, message in arithmetic.problems:
            add("error", code, message)
        if arithmetic.uncovered_steps:
            add(
                "warning",
                "rule_uncovered_steps",
                f"{arithmetic.uncovered_steps} marking-scheme step(s) no rule covers",
            )

    # Internal choice (OR) needs both alternatives tagged in the scheme.
    if re.search(r"(^|\n)\s*OR\s*(\n|$)", text, re.IGNORECASE):
        choices = {step.get("choice") for step in steps}
        if not {"a", "b"} <= choices:
            add(
                "error",
                "or_steps_untagged",
                "question contains an OR choice but steps are not tagged 'a' and 'b'",
            )

    # 8. required visual content and its availability -----------------------
    has_figure = record.get("has_figure")
    visual_required = has_figure is True
    if "has_figure" in record and not _is_bool(has_figure):
        add(
            "error",
            "figure_flag_invalid",
            f"has_figure is {has_figure!r}, expected a bool",
        )
    visual_available = True
    if visual_required:
        declared, asset = False, ""
        for key in VISUAL_ASSET_FIELDS:
            value = record.get(key)
            if isinstance(value, str) and value.strip():
                declared, asset = True, value.strip()
                break
            if value:
                declared, asset = True, str(value)
                break
        visual_available = declared
        if declared and asset and not Path(asset).exists():
            add("error", "visual_asset_missing", f"declared visual asset {asset!r} is missing")
            visual_available = False
        elif not declared:
            add(
                "warning",
                "visual_required_unavailable",
                "has_figure is true but the record references no figure asset, "
                "so the image cannot be supplied to a model",
            )
    elif text and VISUAL_CUE_RE.search(text):
        add(
            "warning",
            "visual_cue_without_flag",
            "text mentions a figure/graph/map/diagram but has_figure is false; "
            "a human must decide whether visual input is required",
        )

    # A stored needs_review flag must be reproducible from the record itself.
    codes = {finding.code for finding in findings}
    return QuestionCheck(
        findings=findings,
        visual_required=visual_required,
        visual_available=visual_available,
        review_expected=bool(codes & PARITY_CODES),
    )


# ---------------------------------------------------------------------------
# Loading: papers and manifest (checks 1, 2, 3, 10)
# ---------------------------------------------------------------------------


def load_papers(questions_dir: Path) -> tuple[list[Paper], list[Finding]]:
    findings: list[Finding] = []
    papers: list[Paper] = []
    if not questions_dir.is_dir():
        findings.append(
            Finding(
                "error",
                "papers_not_extracted",
                f"{questions_dir} is not a directory",
            )
        )
        return papers, findings

    for path in sorted(questions_dir.glob("*.json")):
        year, subject, series = parse_paper_file_name(path.name)
        paper = Paper(path=path, name=path.name, year=year, subject=subject, series=series)
        if year is None:
            findings.append(
                Finding(
                    "error",
                    "paper_name_invalid",
                    f"{path.name} does not match <year>_<subject>_s<series>.json",
                    paper=path.name,
                )
            )
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            paper.load_error = str(exc)
            findings.append(
                Finding("error", "paper_unreadable", f"{path.name}: {exc}", paper=path.name)
            )
            papers.append(paper)
            continue
        if not isinstance(data, list):
            paper.load_error = "top level is not a list"
            findings.append(
                Finding(
                    "error",
                    "paper_shape_invalid",
                    f"{path.name}: expected a JSON list of questions, got {type(data).__name__}",
                    paper=path.name,
                )
            )
            papers.append(paper)
            continue
        paper.questions = [q for q in data if isinstance(q, dict)]
        paper.non_objects = len(data) - len(paper.questions)
        if paper.non_objects:
            findings.append(
                Finding(
                    "error",
                    "question_not_object",
                    f"{path.name}: {paper.non_objects} entry/entries are not objects",
                    paper=path.name,
                )
            )
        papers.append(paper)
    return papers, findings


def load_manifest(
    manifest_path: Path, *, bases: Sequence[Path]
) -> tuple[dict[tuple[int, str, int], dict[str, Any]], list[Finding]]:
    findings: list[Finding] = []
    rows: dict[tuple[int, str, int], dict[str, Any]] = {}
    if not manifest_path.is_file():
        findings.append(
            Finding("error", "manifest_missing", f"{manifest_path} does not exist")
        )
        return rows, findings
    try:
        with manifest_path.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            columns = list(reader.fieldnames or [])
            missing = [name for name in MANIFEST_REQUIRED_COLUMNS if name not in columns]
            if missing:
                findings.append(
                    Finding(
                        "error",
                        "manifest_columns_missing",
                        f"{manifest_path.name} lacks column(s): {', '.join(missing)}",
                    )
                )
                return rows, findings
            raw_rows = list(reader)
    except OSError as exc:
        findings.append(
            Finding("error", "manifest_unreadable", f"{manifest_path}: {exc}")
        )
        return rows, findings

    for line, row in enumerate(raw_rows, start=2):
        year = _int_field(row.get("year"))
        series = _int_field(row.get("series"))
        if year is None or series is None:
            findings.append(
                Finding(
                    "error",
                    "manifest_row_invalid",
                    f"line {line}: year/series are not integers "
                    f"({row.get('year')!r}/{row.get('series')!r})",
                )
            )
            continue
        subject = str(row.get("subject") or "").strip()
        if subject not in SUBJECTS:
            findings.append(
                Finding(
                    "error",
                    "manifest_row_invalid",
                    f"line {line}: unknown subject {subject!r}",
                )
            )
            continue
        if series < 1:
            findings.append(
                Finding(
                    "error",
                    "manifest_row_invalid",
                    f"line {line}: series must be >= 1, got {series}",
                )
            )
            continue
        key = (year, subject, series)
        if key in rows:
            findings.append(
                Finding(
                    "error",
                    "manifest_duplicate_key",
                    f"line {line}: duplicate paper {year} {subject} series {series}",
                )
            )
            continue
        for field_name in ("qp_file", "ms_file"):
            if not normalized_relative_path(row.get(field_name) or ""):
                findings.append(
                    Finding(
                        "error",
                        "manifest_row_incomplete",
                        f"line {line}: {year} {subject} series {series} has no {field_name}",
                    )
                )
        rows[key] = dict(row)
    return rows, findings


# ---------------------------------------------------------------------------
# Dataset validation
# ---------------------------------------------------------------------------


@dataclass
class Reconciliation:
    name: str
    ok: bool
    detail: str

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "ok": self.ok, "detail": self.detail}


@dataclass
class Report:
    questions_dir: Path
    manifest_path: Path
    papers: list[Paper]
    questions: list[Question]
    dataset_findings: list[Finding]
    manifest_findings: list[Finding]
    manifest_rows: int
    extracted_keys: list[tuple[int, str, int]]
    manifest_only_keys: list[tuple[int, str, int]]
    reconciliation: list[Reconciliation] = field(default_factory=list)

    # -- counts ---------------------------------------------------------
    @property
    def total(self) -> int:
        return len(self.questions)

    @property
    def eligible(self) -> int:
        return sum(1 for q in self.questions if q.eligible)

    @property
    def excluded(self) -> int:
        return self.total - self.eligible

    @property
    def categories(self) -> Counter:
        return Counter(q.category for q in self.questions)

    @property
    def code_counts(self) -> Counter:
        return Counter(f.code for q in self.questions for f in q.findings)

    @property
    def all_findings(self) -> list[Finding]:
        out = list(self.dataset_findings) + list(self.manifest_findings)
        for paper in self.papers:
            out.extend(paper.findings)
        for question in self.questions:
            out.extend(question.findings)
        return out

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.all_findings if f.level == "error"]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.all_findings if f.level == "warning"]

    @property
    def infos(self) -> list[Finding]:
        return [f for f in self.all_findings if f.level == "info"]

    @property
    def error_count(self) -> int:
        return len(self.errors)

    # -- breakdowns -----------------------------------------------------
    def by(self, name: str) -> Counter:
        return Counter(str(q.record.get(name)) for q in self.questions)

    def eligible_by(self, name: str) -> Counter:
        return Counter(
            str(q.record.get(name)) for q in self.questions if q.eligible
        )

    @property
    def by_paper(self) -> Counter:
        return Counter(q.paper.name for q in self.questions)

    @property
    def eligible_by_paper(self) -> Counter:
        return Counter(q.paper.name for q in self.questions if q.eligible)

    @property
    def visual_required(self) -> list[Question]:
        return [q for q in self.questions if q.visual_required]

    @property
    def visual_available(self) -> list[Question]:
        return [q for q in self.visual_required if q.visual_available]

    @property
    def duplicate_questions(self) -> list[Question]:
        return [q for q in self.questions if q.duplicate_group]

    def to_dict(self) -> dict[str, Any]:
        visual = self.visual_required
        return {
            "questions_dir": str(self.questions_dir),
            "manifest": str(self.manifest_path),
            "paper_files": len(self.papers),
            "papers_matched_to_manifest": sum(
                1 for p in self.papers if p.manifest_row is not None
            ),
            "manifest_rows": self.manifest_rows,
            "manifest_only_papers": [
                {"year": y, "subject": s, "series": n} for y, s, n in self.manifest_only_keys
            ],
            "questions_total": self.total,
            "by_year": dict(sorted(self.by("year").items())),
            "by_subject": dict(sorted(self.by("subject").items())),
            "by_split": dict(sorted(self.by("split").items())),
            "by_type": dict(sorted(self.by("type").items())),
            "by_schema": dict(sorted(self.by("schema").items())),
            "by_paper": dict(sorted(self.by_paper.items())),
            "eligible_by_year": dict(sorted(self.eligible_by("year").items())),
            "eligible_by_subject": dict(sorted(self.eligible_by("subject").items())),
            "eligible_by_split": dict(sorted(self.eligible_by("split").items())),
            "eligible_by_type": dict(sorted(self.eligible_by("type").items())),
            "eligible_by_paper": dict(sorted(self.eligible_by_paper.items())),
            "eligibility": {
                category: self.categories.get(category, 0)
                for category in ALL_CATEGORIES
            },
            "eligible": self.eligible,
            "excluded": self.excluded,
            "exclusion_reasons": {
                category: self.categories.get(category, 0)
                for category in CATEGORY_ORDER
            },
            "finding_counts": dict(sorted(self.code_counts.items())),
            "errors": self.error_count,
            "warnings": len(self.warnings),
            "visual": {
                "required": len(visual),
                "available": len(self.visual_available),
                "unverified": len(visual) - len(self.visual_available),
                "by_subject": dict(
                    sorted(Counter(str(q.record.get("subject")) for q in visual).items())
                ),
                "by_year": dict(
                    sorted(Counter(str(q.record.get("year")) for q in visual).items())
                ),
                "unverified_question_ids": [
                    q.question_id for q in visual if not q.visual_available
                ],
                "cue_without_flag": [
                    q.question_id
                    for q in self.questions
                    if any(f.code == "visual_cue_without_flag" for f in q.findings)
                ],
            },
            "review": {
                "needs_review_true": sum(1 for q in self.questions if q.needs_review is True),
                "include_true": sum(1 for q in self.questions if q.include_flag is True),
                "include_false": sum(1 for q in self.questions if q.include_flag is False),
                "include_missing": sum(
                    1 for q in self.questions if not _is_bool(q.include_flag)
                ),
                "flag_mismatches": [
                    q.question_id
                    for q in self.questions
                    if _is_bool(q.needs_review) and q.needs_review != q.review_expected
                ],
            },
            "duplicates": {
                "questions_in_groups": len(self.duplicate_questions),
                "groups": sorted({q.duplicate_group for q in self.duplicate_questions}),
                "by_paper": dict(
                    sorted(Counter(q.paper.name for q in self.duplicate_questions).items())
                ),
                "pairs": [
                    {"question_id": q.question_id, "same_as": q.duplicate_of}
                    for q in self.duplicate_questions
                    if q.duplicate_of
                ],
            },
            "reconciliation": [check.as_dict() for check in self.reconciliation],
            "papers": [
                {
                    "paper": p.name,
                    "code": p.code,
                    "questions": len(p.questions),
                    "eligible": self.eligible_by_paper.get(p.name, 0),
                    "manifest_row": p.manifest_row is not None,
                    "problems": [f"{f.code}: {f.message}" for f in p.findings],
                }
                for p in self.papers
            ],
            "findings": [f.as_dict() for f in self.all_findings],
        }

    # -- text report ----------------------------------------------------
    def render(self, examples: int = 5) -> str:
        out: list[str] = []
        add = out.append

        add("=" * 78)
        add("CBSE-Bench dataset validation (read-only, offline)")
        add("=" * 78)
        add(f"questions dir        : {self.questions_dir}")
        add(f"manifest             : {self.manifest_path}")
        add(f"paper files          : {len(self.papers)}")
        add(f"questions loaded     : {self.total}")
        add(f"manifest rows        : {self.manifest_rows}")
        add(f"error findings       : {self.error_count}")
        add(f"warning findings     : {len(self.warnings)}")

        add("")
        add("1-3. SCHEMA, IDS, TEXT AND MARKS")
        add(f"  schema versions     : {dict(sorted(self.by('schema').items()))}")
        add(f"  by year             : {dict(sorted(self.by('year').items()))}")
        add(f"  by subject          : {dict(sorted(self.by('subject').items()))}")
        add(f"  by split            : {dict(sorted(self.by('split').items()))}")
        add(f"  by type             : {dict(sorted(self.by('type').items()))}")
        add(f"  by paper            : {len(self.papers)} files")
        for code in (
            "schema_missing",
            "schema_drift",
            "schema_mixed",
            "id_missing",
            "id_format",
            "id_duplicate",
            "field_missing",
            "qno_invalid",
            "text_empty",
            "text_too_short",
            "marks_invalid",
            "marks_out_of_range",
            "type_invalid",
            "section_invalid",
        ):
            if self.code_counts.get(code):
                add(f"    {code:26s}: {self.code_counts[code]}")

        add("")
        add("4-5. MARKING SCHEME, RULES, INTERNAL CHOICES, PARTIAL CREDIT")
        for code in (
            "scheme_missing",
            "step_not_object",
            "step_text_empty",
            "step_marks_invalid",
            "step_marks_negative",
            "step_marks_zero",
            "step_choice_invalid",
            "step_part_invalid",
            "reference_answer_missing",
            "reference_answer_unsure",
            "rules_missing",
            "rule_cap_missing",
            "rule_cap_invalid",
            "rule_any_n_invalid",
            "rubric_missing_marks",
            "rubric_has_cap",
            "select_n_invalid",
            "select_n_multiple",
            "rule_no_steps",
            "branch_total_mismatch",
            "points_short_of_cap",
            "any_n_cap_mismatch",
            "any_n_exceeds_points",
            "over_listed_points",
            "select_n_total_mismatch",
            "or_steps_untagged",
            "rule_uncovered_steps",
        ):
            if self.code_counts.get(code):
                add(f"    {code:26s}: {self.code_counts[code]}")

        add("")
        add("6. REVIEW AND EXCLUSION FLAGS")
        review_true = sum(1 for q in self.questions if q.needs_review is True)
        include_true = sum(1 for q in self.questions if q.include_flag is True)
        include_false = sum(1 for q in self.questions if q.include_flag is False)
        include_missing = sum(1 for q in self.questions if not _is_bool(q.include_flag))
        add(f"  needs_review=true   : {review_true}")
        add(f"  include=true        : {include_true}")
        add(f"  include=false       : {include_false}")
        add(f"  include flag absent : {include_missing}")
        add(f"  needs_review true but validator finds no parity defect: "
            f"{sum(1 for q in self.questions if q.needs_review is True and not q.review_expected)}")
        add(f"  parity defect but needs_review false: "
            f"{sum(1 for q in self.questions if q.needs_review is False and q.review_expected)}")
        for code in (
            "needs_review_missing",
            "needs_review_inconsistent",
            "review_reasons_missing",
            "review_reasons_invalid",
            "include_flag_missing",
            "included_but_flagged",
            "exclusion_without_review",
        ):
            if self.code_counts.get(code):
                add(f"    {code:26s}: {self.code_counts[code]}")
        reasons = Counter(
            str(reason)
            for q in self.questions
            if q.needs_review is True
            for reason in (q.record.get("review_reasons") or [])
        )
        if reasons:
            add("  stored review reasons (verbatim, top 8):")
            for reason, count in reasons.most_common(8):
                add(f"    {count:3d}  {reason[:90]}")

        add("")
        add("7. DUPLICATE QUESTION CONTENT")
        groups = sorted({q.duplicate_group for q in self.duplicate_questions})
        add(f"  duplicate groups    : {len(groups)}")
        add(f"  questions in groups : {len(self.duplicate_questions)}")
        add(f"  duplicate copies    : {self.code_counts.get('duplicate_content', 0)}")
        add(f"  cross-split leaks   : {self.code_counts.get('split_leak', 0)}")
        for question in self.duplicate_questions[:examples]:
            if question.duplicate_of:
                add(f"    {question.question_id} == {question.duplicate_of}")

        add("")
        add("8. REQUIRED VISUAL CONTENT (availability reported separately)")
        visual = self.visual_required
        available = self.visual_available
        add(f"  has_figure=true     : {len(visual)}")
        add(f"  figure supplied     : {len(available)}")
        add(f"  availability unproven: {len(visual) - len(available)}")
        if visual:
            add(f"  by subject          : "
                f"{dict(sorted(Counter(str(q.record.get('subject')) for q in visual).items()))}")
            add(f"  by year             : "
                f"{dict(sorted(Counter(str(q.record.get('year')) for q in visual).items()))}")
        add(f"  text cues but has_figure=false: "
            f"{self.code_counts.get('visual_cue_without_flag', 0)}")
        add("  NOTE: schema 3 stores no figure asset, so no figure question can be")
        add("        given to a model as-is. They are excluded as 'visual_unavailable'")
        add("        and are NOT assumed to have images.")

        add("")
        add("9. HISTORICAL / NEWEST-YEAR SEPARATION")
        by_split = self.by("split")
        add(f"  newest (2026)       : {by_split.get('newest', 0)}")
        add(f"  historical (< 2026) : {by_split.get('older', 0)}")
        add(f"  eligible newest     : {self.eligible_by('split').get('newest', 0)}")
        add(f"  eligible historical : {self.eligible_by('split').get('older', 0)}")
        for code in ("split_invalid", "split_year_mismatch", "split_leak"):
            if self.code_counts.get(code):
                add(f"    {code:26s}: {self.code_counts[code]}")

        add("")
        add("10. MANIFEST AND PAPER CODES")
        matched = sum(1 for p in self.papers if p.manifest_row is not None)
        add(f"  manifest rows        : {self.manifest_rows}")
        add(f"  paper files          : {len(self.papers)}")
        add(f"  matched to a row     : {matched}")
        add(f"  rows without a paper : {len(self.manifest_only_keys)} (available, not extracted)")
        for code in (
            "manifest_missing",
            "manifest_columns_missing",
            "manifest_unreadable",
            "manifest_row_invalid",
            "manifest_duplicate_key",
            "manifest_row_incomplete",
            "manifest_unresolved_paper",
            "source_file_missing",
            "paper_code_mismatch",
            "scheme_code_not_in_name",
            "paper_marks_mismatch",
            "paper_qno_duplicate",
            "paper_name_invalid",
            "paper_unreadable",
            "paper_shape_invalid",
            "question_not_object",
        ):
            if self.code_counts.get(code):
                add(f"    {code:26s}: {self.code_counts[code]}")
        for paper in self.papers:
            problems = [f"{f.code}: {f.message}" for f in paper.findings]
            if problems:
                add(f"    {paper.name}: {'; '.join(problems)}")

        add("")
        add("11. ELIGIBLE AND EXCLUDED COUNTS")
        add(f"  total                : {self.total}")
        add(f"  eligible             : {self.eligible}")
        add(f"  excluded             : {self.excluded}")
        for category in CATEGORY_ORDER:
            count = self.categories.get(category, 0)
            add(f"    {category:22s}: {count}")
        add(f"  eligible by subject  : {dict(sorted(self.eligible_by('subject').items()))}")
        add(f"  eligible by year     : {dict(sorted(self.eligible_by('year').items()))}")
        add(f"  eligible by type     : {dict(sorted(self.eligible_by('type').items()))}")
        figure_free = sum(1 for q in self.questions if q.category == "visual_unavailable")
        if figure_free:
            add(f"  eligible if figures were supplied: {self.eligible + figure_free}"
                f"  (+{figure_free} visual_unavailable)")

        add("")
        add("12. RECONCILIATION")
        for check in self.reconciliation:
            add(f"  {'PASS' if check.ok else 'FAIL'}  {check.name}: {check.detail}")

        add("")
        add("FINDINGS BY CODE")
        if not self.code_counts:
            add("  none")
        for code, count in sorted(self.code_counts.items(), key=lambda kv: (-kv[1], kv[0])):
            add(f"  {code:32s} {count}")
        for code, count in sorted(Counter(f.code for f in self.all_findings).items()):
            if not self.code_counts.get(code):
                add(f"  {code:32s} {count}  (dataset/paper level)")

        errors = self.errors
        if errors:
            add("")
            add(f"ERRORS (showing {min(examples, len(errors))} of {len(errors)})")
            for finding in errors[:examples]:
                add(f"  {finding}")
        warnings = self.warnings
        if warnings:
            add("")
            add(f"WARNINGS (showing {min(examples, len(warnings))} of {len(warnings)})")
            for finding in warnings[:examples]:
                add(f"  {finding}")

        add("")
        add("=" * 78)
        if self.error_count:
            add(f"RESULT: {self.error_count} error-level finding(s); see above")
        else:
            add("RESULT: no error-level findings")
        add("=" * 78)
        return "\n".join(out)


def validate_dataset(
    questions_dir: Path | str = Path("data/questions"),
    manifest_path: Path | str = Path("data/manifest.csv"),
    *,
    expected_marks: Callable[[int], float] | None = None,
    newest_year: int = NEWEST_YEAR,
    schema_version: int = CURRENT_SCHEMA,
) -> Report:
    """Validate the dataset and its manifest. Never writes anything."""
    questions_dir = Path(questions_dir)
    manifest_path = Path(manifest_path)
    paper_marks = expected_marks or expected_paper_marks
    bases = source_bases(manifest_path)

    dataset_findings: list[Finding] = []
    papers, paper_load_findings = load_papers(questions_dir)
    dataset_findings.extend(paper_load_findings)
    manifest, manifest_findings = load_manifest(manifest_path, bases=bases)

    # 10. manifest resolution and paper-code matching ---------------------
    for paper in papers:
        if paper.load_error:
            continue
        if paper.key is None:
            paper.findings.append(
                Finding(
                    "error",
                    "manifest_unresolved_paper",
                    f"{paper.name} cannot be matched to a paper code",
                    paper=paper.name,
                )
            )
        elif paper.key not in manifest:
            paper.findings.append(
                Finding(
                    "error",
                    "manifest_unresolved_paper",
                    f"{paper.year} {paper.subject} series {paper.series} "
                    "has no manifest row",
                    paper=paper.name,
                )
            )
        else:
            row = manifest[paper.key]
            paper.manifest_row = row
            for field_name in ("qp_file", "ms_file"):
                raw = str(row.get(field_name) or "")
                if not normalized_relative_path(raw):
                    paper.findings.append(
                        Finding(
                            "error",
                            "source_file_missing",
                            f"manifest {field_name} is empty",
                            paper=paper.name,
                        )
                    )
                    continue
                resolved, tried = resolve_source_file(raw, bases)
                if resolved is None:
                    paper.findings.append(
                        Finding(
                            "error",
                            "source_file_missing",
                            f"manifest {field_name} {raw!r} does not exist "
                            f"(tried {', '.join(str(p) for p in tried[:2])})",
                            paper=paper.name,
                        )
                    )
            qp_name = Path(normalized_relative_path(row.get("qp_file") or "")).name
            ms_name = Path(normalized_relative_path(row.get("ms_file") or "")).name
            if qp_name and not paper_code_in_name(qp_name, paper.subject, paper.series):
                paper.findings.append(
                    Finding(
                        "error",
                        "paper_code_mismatch",
                        f"question-paper file {qp_name!r} does not state paper code "
                        f"{SUBJECT_CODES.get(str(paper.subject), '?')}-{paper.series}",
                        paper=paper.name,
                    )
                )
            if ms_name and not paper_code_in_name(ms_name, paper.subject, paper.series):
                paper.findings.append(
                    Finding(
                        "warning",
                        "scheme_code_not_in_name",
                        f"scheme file {ms_name!r} does not state set {paper.series}; "
                        "confirm the extracted set matches the question paper",
                        paper=paper.name,
                    )
                )
            issues = _text(row.get("issues"))
            if issues:
                paper.findings.append(
                    Finding(
                        "warning",
                        "manifest_row_incomplete",
                        f"manifest row records issues: {issues}",
                        paper=paper.name,
                    )
                )

        # Paper-level integrity: marks total, repeated question numbers, schema mix.
        marks_total = sum(_num(q.get("marks")) or 0.0 for q in paper.questions)
        if paper.year is not None:
            official = paper_marks(int(paper.year))
            if abs(marks_total - official) > EPS:
                paper.findings.append(
                    Finding(
                        "error",
                        "paper_marks_mismatch",
                        f"question marks add to {marks_total:g}, official paper total is {official:g}",
                        paper=paper.name,
                    )
                )
        qnos = Counter(_text(q.get("qno")) for q in paper.questions)
        repeated = sorted(qno for qno, count in qnos.items() if count > 1 and qno)
        if repeated:
            paper.findings.append(
                Finding(
                    "error",
                    "paper_qno_duplicate",
                    f"question numbers repeat: {', '.join(repeated[:6])}",
                    paper=paper.name,
                )
            )
        schemas = {str(q.get("schema")) for q in paper.questions}
        if len(schemas) > 1:
            paper.findings.append(
                Finding(
                    "error",
                    "schema_mixed",
                    f"paper mixes schema versions {sorted(schemas)}",
                    paper=paper.name,
                )
            )

    # Manifest rows with no extracted paper are not in the benchmark yet, but
    # the same manifest drives extraction, so their sources must resolve too.
    covered = {paper.key for paper in papers if paper.key is not None}
    for key, row in sorted(manifest.items()):
        if key in covered:
            continue
        year, subject, series = key
        label = f"{year}_{subject}_s{series}"
        for field_name in ("qp_file", "ms_file"):
            raw = str(row.get(field_name) or "")
            if not normalized_relative_path(raw):
                manifest_findings.append(
                    Finding(
                        "error",
                        "source_file_missing",
                        f"{label}: manifest {field_name} is empty",
                        paper=label,
                    )
                )
                continue
            resolved, tried = resolve_source_file(raw, bases)
            if resolved is None:
                manifest_findings.append(
                    Finding(
                        "error",
                        "source_file_missing",
                        f"{label}: {raw!r} does not exist "
                        f"(tried {', '.join(str(p) for p in tried[:2])})",
                        paper=label,
                    )
                )
        qp_name = Path(normalized_relative_path(row.get("qp_file") or "")).name
        if qp_name and not paper_code_in_name(qp_name, subject, series):
            manifest_findings.append(
                Finding(
                    "error",
                    "paper_code_mismatch",
                    f"{label}: question-paper file {qp_name!r} does not state code "
                    f"{SUBJECT_CODES.get(subject, '?')}-{series}",
                    paper=label,
                )
            )
    not_extracted = len(set(manifest) - covered)
    if not_extracted:
        dataset_findings.append(
            Finding(
                "info",
                "papers_not_extracted",
                f"{not_extracted} of {len(manifest)} manifest rows have no extracted "
                "paper yet",
            )
        )

    # 1-9. per-question checks -------------------------------------------
    questions: list[Question] = []
    seen_ids: dict[str, str] = {}
    for paper in papers:
        for record in paper.questions:
            raw_id = record.get("id")
            qid = str(raw_id) if raw_id not in (None, "") else ""
            result = check_question(
                record,
                paper=paper,
                newest_year=newest_year,
                schema_version=schema_version,
            )
            question = Question(
                record=record,
                paper=paper,
                question_id=qid,
                year=record.get("year"),
                subject=record.get("subject"),
                series=record.get("series"),
                split=record.get("split"),
                qno=record.get("qno"),
                qtype=record.get("type"),
                marks=record.get("marks"),
                findings=list(result.findings),
                visual_required=result.visual_required,
                visual_available=result.visual_available,
                review_expected=result.review_expected,
            )
            if qid:
                if qid in seen_ids:
                    question.findings.append(
                        Finding(
                            "error",
                            "id_duplicate",
                            f"id {qid!r} also appears in {seen_ids[qid]}",
                            question_id=qid,
                            paper=paper.name,
                        )
                    )
                else:
                    seen_ids[qid] = paper.name
            questions.append(question)

    # 7. duplicate content (exact wording after normalisation) -----------
    groups: dict[str, list[Question]] = defaultdict(list)
    for question in questions:
        text = question.record.get("question")
        if not isinstance(text, str):
            continue
        normalised = normalise_question_text(text)
        if len(normalised) < DUPLICATE_MIN_CHARS:
            continue
        groups[normalised].append(question)

    group_index = 0
    for members in groups.values():
        if len(members) < 2:
            continue
        group_index += 1
        leader = members[0]
        for member in members:
            member.duplicate_group = group_index
            if member is not leader:
                member.duplicate_of = leader.question_id
                member.findings.append(
                    Finding(
                        "warning",
                        "duplicate_content",
                        f"identical wording to {leader.question_id} ({leader.paper.name})",
                        question_id=member.question_id,
                        paper=member.paper.name,
                    )
                )
        if len(members) > 1:
            splits = {str(member.split) for member in members}
            if {"newest", "older"} <= splits:
                for member in members:
                    member.findings.append(
                        Finding(
                            "error",
                            "split_leak",
                            "identical wording appears in both the newest and the "
                            "historical split",
                            question_id=member.question_id,
                            paper=member.paper.name,
                        )
                    )

    # 6. does the stored review flag match what the record shows? --------
    for question in questions:
        if not _is_bool(question.needs_review):
            continue
        if question.needs_review and not question.review_expected:
            question.findings.append(
                Finding(
                    "warning",
                    "review_flag_unreproducible",
                    "needs_review is true but no marking-scheme/rule defect is "
                    "reproducible from the stored record",
                    question_id=question.question_id,
                    paper=question.paper.name,
                )
            )
        elif question.needs_review is False and question.review_expected:
            question.findings.append(
                Finding(
                    "warning",
                    "review_flag_not_recorded",
                    "the stored record has a marking-scheme/rule defect but "
                    "needs_review is false (re-run recheck.py)",
                    question_id=question.question_id,
                    paper=question.paper.name,
                )
            )

    # 11. classify every question into exactly one category --------------
    for question in questions:
        codes = question.all_error_codes
        unknown = codes - set(CODE_CATEGORY)
        if unknown:
            question.findings.append(
                Finding(
                    "error",
                    "unclassified_finding",
                    f"unclassified error code(s): {', '.join(sorted(unknown))}",
                    question_id=question.question_id,
                    paper=question.paper.name,
                )
            )
        for category in CATEGORY_ORDER:
            if any(CODE_CATEGORY.get(code) == category for code in codes):
                question.category = category
                break
        else:
            if question.duplicate_group:
                question.category = "duplicate_content"
            elif question.visual_required and not question.visual_available:
                question.category = "visual_unavailable"
            elif question.include_flag is False:
                question.category = "explicitly_excluded"
                if not (question.record.get("review_reasons") or []):
                    question.findings.append(
                        Finding(
                            "warning",
                            "exclusion_without_review",
                            "include_in_benchmark is false but review_reasons is empty",
                            question_id=question.question_id,
                            paper=question.paper.name,
                        )
                    )
            else:
                question.category = ELIGIBLE

    # 12. reconciliation --------------------------------------------------
    report = Report(
        questions_dir=questions_dir,
        manifest_path=manifest_path,
        papers=papers,
        questions=questions,
        dataset_findings=dataset_findings,
        manifest_findings=manifest_findings,
        manifest_rows=len(manifest),
        extracted_keys=sorted({p.key for p in papers if p.key is not None}),
        manifest_only_keys=sorted(set(manifest) - {p.key for p in papers if p.key is not None}),
    )
    report.reconciliation = _reconcile(report)
    failed = [check for check in report.reconciliation if not check.ok]
    if failed:
        report.dataset_findings.append(
            Finding(
                "error",
                "count_reconciliation_failed",
                "breakdowns do not reconcile: " + ", ".join(c.name for c in failed),
            )
        )
    return report


def _reconcile(report: Report) -> list[Reconciliation]:
    """Every statistical breakdown must sum back to the number of questions."""
    checks: list[Reconciliation] = []
    total = report.total

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append(Reconciliation(name=name, ok=ok, detail=detail))

    def counter_detail(counter: Counter) -> str:
        return f"{dict(sorted(counter.items(), key=lambda kv: str(kv[0])))} = {sum(counter.values())}"

    by_year = report.by("year")
    by_subject = report.by("subject")
    by_split = report.by("split")
    by_type = report.by("type")
    by_schema = report.by("schema")
    by_paper = report.by_paper
    categories = report.categories

    add("per-paper question counts", sum(by_paper.values()) == total,
        f"{len(by_paper)} papers = {sum(by_paper.values())}")
    add("per-file record counts",
        sum(len(p.questions) + p.non_objects for p in report.papers) == total,
        f"{sum(len(p.questions) + p.non_objects for p in report.papers)} records in "
        f"{len(report.papers)} files = {total} questions")
    add("by year", sum(by_year.values()) == total, counter_detail(by_year))
    add("by subject", sum(by_subject.values()) == total, counter_detail(by_subject))
    add("by split", sum(by_split.values()) == total, counter_detail(by_split))
    add("by type", sum(by_type.values()) == total, counter_detail(by_type))
    add("by schema", sum(by_schema.values()) == total, counter_detail(by_schema))

    newest_year = max((int(q.record["year"]) for q in report.questions if _int(q.record.get("year"))), default=NEWEST_YEAR)
    add("split agrees with year",
        by_split.get("newest", 0) == sum(
            1 for q in report.questions if _int(q.record.get("year")) == newest_year
        ),
        f"newest {by_split.get('newest', 0)} vs year=={newest_year} "
        f"{sum(1 for q in report.questions if _int(q.record.get('year')) == newest_year)}")

    subject_year = Counter(
        (str(q.record.get("year")), str(q.record.get("subject"))) for q in report.questions
    )
    add("subject x year cross-tab",
        sum(subject_year.values()) == total and set(subject_year) <= {
            (year, subject) for year in by_year for subject in by_subject
        },
        f"{len(subject_year)} cells = {sum(subject_year.values())}")

    add("eligibility partition", sum(categories.values()) == total,
        counter_detail(Counter({c: categories.get(c, 0) for c in ALL_CATEGORIES})))
    add("eligible + excluded", report.eligible + report.excluded == total,
        f"{report.eligible} + {report.excluded} = {report.eligible + report.excluded}")
    add("exclusion reasons sum to excluded",
        sum(categories.get(c, 0) for c in CATEGORY_ORDER) == report.excluded,
        f"{sum(categories.get(c, 0) for c in CATEGORY_ORDER)} = {report.excluded}")

    # Every excluded question must carry a reason; no eligible one may be defective.
    def has_reason(question: Question) -> bool:
        return bool(
            question.all_error_codes
            or question.duplicate_group
            or (question.visual_required and not question.visual_available)
            or question.include_flag is False
        )

    unreasoned = [
        q.question_id
        for q in report.questions
        if not q.eligible and not has_reason(q)
    ]
    add("every excluded question has a reason", not unreasoned,
        f"{len(unreasoned)} unexplained exclusion(s)"
        + (f": {', '.join(unreasoned[:5])}" if unreasoned else ""))

    defective_eligible = [
        q.question_id
        for q in report.questions
        if q.eligible
        and (
            q.all_error_codes
            or q.needs_review is True
            or q.include_flag is False
            or not _is_bool(q.include_flag)
        )
    ]
    add("eligible questions are clean", not defective_eligible,
        f"{len(defective_eligible)} eligible question(s) carry a defect or a review flag"
        + (f": {', '.join(defective_eligible[:5])}" if defective_eligible else ""))

    # A question may only sit in a category its own record justifies, and an
    # eligible question must have no reason at all.
    inconsistent: list[str] = []
    for question in report.questions:
        code_categories = {
            CODE_CATEGORY.get(code) for code in question.all_error_codes
        } - {None}
        if question.category == ELIGIBLE:
            if (
                code_categories
                or question.duplicate_group
                or (question.visual_required and not question.visual_available)
                or question.include_flag is False
                or not _is_bool(question.include_flag)
            ):
                inconsistent.append(question.question_id)
            continue
        if question.category in code_categories:
            continue
        if question.category == "duplicate_content" and question.duplicate_group:
            continue
        if (
            question.category == "visual_unavailable"
            and question.visual_required
            and not question.visual_available
        ):
            continue
        if question.category == "explicitly_excluded" and question.include_flag is False:
            continue
        inconsistent.append(question.question_id)
    add("category assignment consistent with findings",
        not inconsistent,
        f"{len(inconsistent)} question(s) sit in a category their record does not "
        "justify" + (f": {', '.join(inconsistent[:5])}" if inconsistent else ""))

    # Review flags: coverage and parity.
    stamped_true = sum(1 for q in report.questions if q.include_flag is True)
    stamped_false = sum(1 for q in report.questions if q.include_flag is False)
    unstamped = sum(1 for q in report.questions if not _is_bool(q.include_flag))
    add("review flag coverage",
        stamped_true + stamped_false + unstamped == total and unstamped == 0,
        f"{stamped_true} include=true + {stamped_false} include=false + "
        f"{unstamped} missing = {stamped_true + stamped_false + unstamped}")

    mismatched = [
        q.question_id
        for q in report.questions
        if _is_bool(q.needs_review) and q.needs_review != q.review_expected
    ]
    add("stored review flags reproduce",
        not mismatched,
        f"{len(mismatched)} question(s) disagree with the recomputed marking-scheme "
        f"verdict" + (f": {', '.join(mismatched[:5])}" if mismatched else ""))

    # Visual content.
    visual = report.visual_required
    available = report.visual_available
    cue_only = sum(
        1
        for q in report.questions
        if any(f.code == "visual_cue_without_flag" for f in q.findings)
    )
    add("visual availability partition",
        len(available) + (len(visual) - len(available)) == len(visual)
        and len(visual) == sum(1 for q in report.questions if q.record.get("has_figure") is True),
        f"{len(available)} available + {len(visual) - len(available)} unverified = "
        f"{len(visual)} required (+{cue_only} text-cue candidates)")

    # Duplicates.
    in_groups = sum(1 for q in report.questions if q.duplicate_group)
    followers = sum(1 for q in report.questions if q.duplicate_of)
    known_ids = {q.question_id for q in report.questions if q.question_id}
    dangling = [
        q.question_id
        for q in report.questions
        if q.duplicate_of and q.duplicate_of not in known_ids
    ]
    add("duplicate groups reconcile",
        not dangling and followers <= in_groups,
        f"{in_groups} questions in groups, {followers} copies point at a leader, "
        f"{len(dangling)} dangling reference(s)")

    # Paper codes and manifest coverage.
    matched = sum(1 for p in report.papers if p.manifest_row is not None)
    add("manifest coverage",
        matched + (len(report.papers) - matched) == len(report.papers)
        and matched == len(report.extracted_keys),
        f"{matched} of {len(report.papers)} paper files matched a manifest row; "
        f"{len(report.manifest_only_keys)} manifest rows have no extracted paper")

    paper_total_ok = 0
    paper_total_bad = 0
    for paper in report.papers:
        if any(f.code == "paper_marks_mismatch" for f in paper.findings):
            paper_total_bad += 1
        else:
            paper_total_ok += 1
    add("paper marks totals", paper_total_ok + paper_total_bad == len(report.papers),
        f"{paper_total_ok} papers add up, {paper_total_bad} do not")

    add("eligible breakdowns", 
        sum(report.eligible_by("subject").values()) == report.eligible
        and sum(report.eligible_by("year").values()) == report.eligible
        and sum(report.eligible_by("split").values()) == report.eligible
        and sum(report.eligible_by("type").values()) == report.eligible
        and sum(report.eligible_by_paper.values()) == report.eligible,
        f"eligible {report.eligible} by subject {dict(sorted(report.eligible_by('subject').items()))}")

    return checks


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate the extracted CBSE-Bench dataset (read-only, offline, no API)."
    )
    parser.add_argument(
        "--questions-dir",
        default=str(Path("data") / "questions"),
        help="folder of <year>_<subject>_s<series>.json papers",
    )
    parser.add_argument(
        "--manifest",
        default=str(Path("data") / "manifest.csv"),
        help="manifest CSV pairing papers with their source PDFs",
    )
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    parser.add_argument(
        "--examples",
        type=int,
        default=5,
        help="how many example findings to print (default 5)",
    )
    args = parser.parse_args(argv)

    report = validate_dataset(Path(args.questions_dir), Path(args.manifest))
    if args.json:
        print(json.dumps(report.to_dict(), indent=1, ensure_ascii=False))
    else:
        print(report.render(examples=args.examples))
    if not report.papers or not report.questions:
        return 2
    return 0 if report.error_count == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
