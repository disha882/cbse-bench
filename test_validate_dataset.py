"""Offline unit tests for validate_dataset.py.

No network, no API, no PDFs and no writes outside a temporary directory: every
test builds a small synthetic dataset in ``tempfile.TemporaryDirectory()`` and
runs the validator over it.

Run with
    python test_validate_dataset.py
    python -m unittest test_validate_dataset -v
    python -m pytest test_validate_dataset.py      (if pytest is available)
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import validate_dataset as vd  # noqa: E402

HEADER = [
    "year",
    "subject",
    "series",
    "qp_file",
    "ms_file",
    "qp_type",
    "qp_pages",
    "ms_type",
    "ms_pages",
    "issues",
]


def question(
    *,
    qno: str = "1",
    subject: str = "science",
    year: int = 2026,
    series: int = 2,
    marks: float = 1,
    qtype: str = "mcq",
    text: str | None = None,
    scheme: list[dict] | None = None,
    rules: list[dict] | None = None,
    reference: str = "(A)",
    has_figure: bool = False,
    schema: int | None = 3,
    needs_review: bool = False,
    review_reasons: list[str] | None = None,
    include: bool | None = True,
    **extra: object,
) -> dict:
    """A schema-3 question record shaped exactly like the extracted data."""
    if text is None:
        text = (
            f"Question {qno}: which of the following statements is correct? "
            "(A) one (B) two (C) three (D) four"
        )
    if scheme is None:
        scheme = [{"part": "", "choice": "", "step": "(A) one", "marks": marks}]
    if rules is None:
        rules = [{"part": "", "choice": "", "any_n": None, "cap": marks}]
    record: dict = {
        "qno": qno,
        "section": "A",
        "marks": marks,
        "type": qtype,
        "question": text,
        "has_figure": has_figure,
        "marking_scheme": scheme,
        "rules": rules,
        "scheme_rule": "",
        "accepts_other_relevant": False,
        "reference_answer": reference,
        "schema": schema,
        "id": vd.question_id_for(year, subject, series, qno),
        "year": year,
        "subject": subject,
        "series": series,
        "split": vd.new_year_split(year),
        "needs_review": needs_review,
        "review_reasons": list(review_reasons or []),
    }
    record[vd.INCLUDE_FLAG_FIELD] = include
    record.update(extra)
    return record


class DatasetCase(unittest.TestCase):
    """Builds a throw-away dataset on disk for each test."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.questions_dir = self.root / "data" / "questions"
        self.questions_dir.mkdir(parents=True)
        self.manifest_path = self.root / "data" / "manifest.csv"
        self.rows: list[dict] = []

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # -- dataset construction ------------------------------------------
    def add_paper(
        self,
        year: int,
        subject: str,
        series: int,
        questions: list,
        *,
        manifest_row: bool = True,
        qp_name: str | None = None,
        ms_name: str | None = None,
        create_sources: bool = True,
        issues: str = "",
    ) -> str:
        name = f"{year}_{subject}_s{series}.json"
        (self.questions_dir / name).write_text(
            json.dumps(questions, indent=1), encoding="utf-8"
        )
        if manifest_row:
            code = vd.SUBJECT_CODES[subject]
            qp = qp_name or f"{code}_{series}_1 {subject}.pdf"
            ms = ms_name or f"MS_086_{code}_{series}_1.pdf"
            self.add_row(year, subject, series, qp, ms, issues=issues)
            if create_sources:
                for rel in (qp, ms):
                    path = self.root / "data" / "raw" / rel
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"%PDF-1.4 stub")
        return name

    def add_row(
        self,
        year: int,
        subject: str,
        series: int,
        qp: str,
        ms: str,
        *,
        issues: str = "",
    ) -> None:
        self.rows.append(
            {
                "year": str(year),
                "subject": subject,
                "series": str(series),
                "qp_file": f"data/raw/{qp}",
                "ms_file": f"data/raw/{ms}",
                "qp_type": "text",
                "qp_pages": "12",
                "ms_type": "text",
                "ms_pages": "10",
                "issues": issues,
            }
        )

    def write_manifest(self, columns: list[str] | None = None) -> None:
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        with self.manifest_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle, fieldnames=columns or HEADER, extrasaction="ignore"
            )
            writer.writeheader()
            for row in self.rows:
                writer.writerow(row)

    # -- running -------------------------------------------------------
    def year_totals(self) -> dict[int, float]:
        totals: dict[int, float] = {}
        for path in sorted(self.questions_dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if not isinstance(data, list):
                continue
            for record in data:
                if not isinstance(record, dict):
                    continue
                marks = record.get("marks")
                if isinstance(marks, (int, float)) and not isinstance(marks, bool):
                    totals[record.get("year")] = totals.get(record.get("year"), 0) + marks
        return totals

    def run_validator(
        self,
        *,
        official_marks: bool = False,
        paper_totals: dict[int, float] | None = None,
        **kwargs,
    ) -> vd.Report:
        """Run the validator with a paper total that fits the synthetic data.

        ``paper_totals`` says what every paper of a year is expected to total;
        by default each year is expected to total the sum of its own questions,
        which is right when a year has a single paper in the fixture.
        """
        self.write_manifest()
        if official_marks:
            expected = vd.expected_paper_marks
        elif paper_totals is not None:
            expected = lambda year: paper_totals.get(year, 0)  # noqa: E731
        else:
            expected = lambda year: self.year_totals().get(year, 0)  # noqa: E731
        return vd.validate_dataset(
            self.questions_dir, self.manifest_path, expected_marks=expected, **kwargs
        )

    # -- assertions ----------------------------------------------------
    def question_codes(self, report: vd.Report) -> set[str]:
        return set(report.code_counts)

    def all_codes(self, report: vd.Report) -> set[str]:
        return {finding.code for finding in report.all_findings}

    def find(self, report: vd.Report, question_id: str) -> vd.Question:
        return next(q for q in report.questions if q.question_id == question_id)

    def check(self, report: vd.Report, name: str) -> vd.Reconciliation:
        return next(c for c in report.reconciliation if c.name == name)


class ContractTests(unittest.TestCase):
    """The constants are contract, so pin the ones that decide eligibility."""

    def test_official_paper_totals(self) -> None:
        self.assertEqual(vd.expected_paper_marks(2022), 40)  # Term II papers
        self.assertEqual(vd.expected_paper_marks(2025), 80)
        self.assertEqual(vd.expected_paper_marks(2026), 80)

    def test_split_is_year_based(self) -> None:
        self.assertEqual(vd.new_year_split(2026), "newest")
        self.assertEqual(vd.new_year_split(2025), "older")

    def test_question_id_matches_extractor(self) -> None:
        self.assertEqual(vd.question_id_for(2026, "sst", 1, "5(a)"), "2026-sst-s1-q5a")
        self.assertEqual(vd.question_id_for(2024, "maths", 4, 31), "2024-maths-s4-q31")

    def test_paper_file_names(self) -> None:
        self.assertEqual(vd.parse_paper_file_name("2026_sst_s1.json"), (2026, "sst", 1))
        self.assertEqual(vd.parse_paper_file_name("notes.json"), (None, None, None))

    def test_paper_code_in_file_name(self) -> None:
        self.assertTrue(vd.paper_code_in_name("30-2-1 Maths Standard.pdf", "maths", 2))
        self.assertTrue(vd.paper_code_in_name("2_4_1 English L & L.pdf", "english", 4))
        self.assertFalse(vd.paper_code_in_name("mystery paper.pdf", "maths", 2))

    def test_normalise_text_ignores_case_and_punctuation(self) -> None:
        self.assertEqual(
            vd.normalise_question_text("Define  Photosynthesis, please!"),
            "define photosynthesis please",
        )

    def test_every_excluding_code_has_one_category(self) -> None:
        for code, category in vd.CODE_CATEGORY.items():
            self.assertIn(category, vd.CATEGORY_ORDER, code)
        self.assertFalse(set(vd.CODE_CATEGORY) & vd.REPORT_ONLY_CODES)


class CleanDatasetTests(DatasetCase):
    def test_clean_dataset_has_no_errors_and_reconciles(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [question(qno="1"), question(qno="2", marks=2, scheme=None, rules=None)],
        )
        report = self.run_validator()
        self.assertEqual(report.total, 2)
        self.assertEqual(report.eligible, 2)
        self.assertEqual(report.error_count, 0, [str(f) for f in report.errors])
        for check in report.reconciliation:
            self.assertTrue(check.ok, f"{check.name}: {check.detail}")

    def test_validator_does_not_touch_the_dataset(self) -> None:
        self.add_paper(2025, "maths", 2, [question(subject="maths", year=2025)])
        self.write_manifest()
        before = {
            str(p.relative_to(self.root)): p.read_bytes()
            for p in self.root.rglob("*")
            if p.is_file()
        }
        self.run_validator()
        after = {
            str(p.relative_to(self.root)): p.read_bytes()
            for p in self.root.rglob("*")
            if p.is_file()
        }
        self.assertEqual(before, after)

    def test_json_report_is_serialisable(self) -> None:
        self.add_paper(2026, "sst", 1, [question(subject="sst", series=1)])
        report = self.run_validator()
        payload = json.loads(json.dumps(report.to_dict()))
        for key in (
            "questions_total",
            "eligibility",
            "exclusion_reasons",
            "reconciliation",
            "visual",
            "review",
            "duplicates",
            "findings",
        ):
            self.assertIn(key, payload)
        self.assertEqual(payload["questions_total"], 1)


class SchemaTests(DatasetCase):
    """Check 1: schema versions."""

    def test_missing_and_drifted_schema_are_excluded(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [question(qno="1", schema=None), question(qno="2", schema=2)],
        )
        self.add_paper(
            2025,
            "science",
            1,
            [
                question(
                    qno="1",
                    year=2025,
                    series=1,
                    text="Name the process by which plants lose water vapour through their leaves.",
                )
            ],
        )
        report = self.run_validator()
        self.assertIn("schema_missing", self.question_codes(report))
        self.assertIn("schema_drift", self.question_codes(report))
        self.assertEqual(self.find(report, "2026-science-s2-q1").category, "schema_unsupported")
        self.assertEqual(self.find(report, "2026-science-s2-q2").category, "schema_unsupported")
        self.assertTrue(self.find(report, "2025-science-s1-q1").eligible)
        self.assertEqual(report.eligible, 1)

    def test_mixed_schema_inside_one_paper(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [question(qno="1"), question(qno="2", schema=2)],
        )
        report = self.run_validator()
        self.assertIn("schema_mixed", {f.code for f in report.papers[0].findings})
        self.assertEqual(report.eligible, 0)
        self.assertEqual(report.categories["schema_unsupported"], 2)


class IdentityTests(DatasetCase):
    """Check 2: unique ids, ids derived from the paper and question number."""

    def test_id_must_match_paper_and_qno(self) -> None:
        self.add_paper(
            2026, "science", 2, [question(qno="1", id="2026-science-s2-q9")]
        )
        report = self.run_validator()
        self.assertIn("id_format", self.question_codes(report))
        self.assertEqual(report.eligible, 0)

    def test_duplicate_ids_across_papers(self) -> None:
        self.add_paper(2026, "science", 2, [question(qno="1")])
        self.add_paper(2026, "science", 3, [question(qno="1", series=3)])
        # Same id on purpose: rewrite the second record's id to the first.
        path = self.questions_dir / "2026_science_s3.json"
        record = question(qno="1", series=3, text="Name the unit of electric current.")
        record["id"] = "2026-science-s2-q1"
        record["qno"] = "1"
        path.write_text(json.dumps([record]), encoding="utf-8")
        report = self.run_validator(paper_totals={2026: 1})
        self.assertIn("id_duplicate", self.question_codes(report))
        self.assertEqual(report.code_counts["id_duplicate"], 1)

    def test_paper_fields_must_match_the_file(self) -> None:
        self.add_paper(2026, "science", 2, [question(qno="1", year=2025)])
        report = self.run_validator()
        self.assertIn("year_mismatch", self.question_codes(report))
        self.assertEqual(report.eligible, 0)


class TextAndMarksTests(DatasetCase):
    """Check 3: valid question text and marks."""

    def test_empty_text_bad_marks_and_bad_type(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [
                question(qno="1", text=""),
                question(qno="2", marks=0),
                question(qno="3", marks=25),
                question(qno="4", qtype="essay"),
                question(qno=""),
            ],
        )
        report = self.run_validator()
        codes = self.question_codes(report)
        for code in (
            "text_empty",
            "marks_invalid",
            "marks_out_of_range",
            "type_invalid",
            "qno_invalid",
        ):
            self.assertIn(code, codes)
        self.assertEqual(report.eligible, 0)
        self.assertEqual(report.categories["structure_invalid"], 5)

    def test_missing_required_field_is_reported(self) -> None:
        record = question(qno="1")
        for name in ("section", "scheme_rule", "accepts_other_relevant"):
            record.pop(name)
        self.add_paper(2026, "science", 2, [record])
        report = self.run_validator()
        self.assertEqual(report.code_counts["field_missing"], 3)
        self.assertEqual(report.eligible, 0)

    def test_short_text_is_only_a_warning(self) -> None:
        self.add_paper(2026, "science", 2, [question(qno="1", text="Define")])
        report = self.run_validator()
        self.assertIn("text_too_short", self.question_codes(report))
        self.assertEqual(report.error_count, 0)
        self.assertEqual(report.eligible, 1)


class SchemeTests(DatasetCase):
    """Check 4: official marking-scheme completeness."""

    def test_missing_scheme_steps_and_reference_answer(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [
                question(qno="1", scheme=[]),
                question(qno="2", scheme=[{"part": "", "choice": "", "step": "", "marks": 1}]),
                question(
                    qno="3",
                    scheme=[{"part": "", "choice": "", "step": "point", "marks": None}],
                ),
                question(qno="4", reference=""),
            ],
        )
        report = self.run_validator()
        codes = self.question_codes(report)
        for code in (
            "scheme_missing",
            "step_text_empty",
            "step_marks_invalid",
            "reference_answer_missing",
        ):
            self.assertIn(code, codes)
        self.assertEqual(report.categories["scheme_incomplete"], 4)

    def test_step_tags_are_validated(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [
                question(
                    qno="1",
                    scheme=[{"part": 7, "choice": "c", "step": "point", "marks": 1}],
                )
            ],
        )
        report = self.run_validator()
        codes = self.question_codes(report)
        self.assertIn("step_choice_invalid", codes)
        self.assertIn("step_part_invalid", codes)

    def test_zero_mark_step_is_a_warning_only(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [
                question(
                    qno="1",
                    marks=1,
                    scheme=[
                        {"part": "", "choice": "", "step": "the answer", "marks": 1},
                        {"part": "", "choice": "", "step": "notation", "marks": 0},
                    ],
                )
            ],
        )
        report = self.run_validator()
        self.assertIn("step_marks_zero", self.question_codes(report))
        self.assertEqual(report.error_count, 0)

    def test_unsure_reference_answer_needs_review(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [question(qno="1", reference="CHECK: scheme unclear")],
        )
        report = self.run_validator()
        self.assertIn("reference_answer_unsure", self.question_codes(report))
        # No defect that blocks scoring, but the extractor flags it for review.
        self.assertIn("review_flag_not_recorded", self.question_codes(report))
        self.assertTrue(self.find(report, "2026-science-s2-q1").eligible)


class RuleTests(DatasetCase):
    """Check 5: marking rules, internal choices and partial credit."""

    def test_branch_total_mismatch(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [question(qno="1", marks=1, rules=[{"part": "", "choice": "", "any_n": None, "cap": 2}])],
        )
        report = self.run_validator()
        self.assertIn("branch_total_mismatch", self.question_codes(report))
        self.assertEqual(report.categories["rules_inconsistent"], 1)

    def test_points_short_of_cap(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [
                question(
                    qno="1",
                    marks=3,
                    scheme=[{"part": "", "choice": "", "step": "one point", "marks": 1}],
                    rules=[{"part": "", "choice": "", "any_n": None, "cap": 3}],
                )
            ],
        )
        report = self.run_validator()
        self.assertIn("points_short_of_cap", self.question_codes(report))

    def test_any_n_must_match_points_and_cap(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [
                question(
                    qno="1",
                    marks=3,
                    qtype="short",
                    scheme=[
                        {"part": "", "choice": "", "step": "point one", "marks": 1.5},
                        {"part": "", "choice": "", "step": "point two", "marks": 1.5},
                    ],
                    rules=[{"part": "", "choice": "", "any_n": 3, "cap": 3}],
                )
            ],
        )
        report = self.run_validator()
        codes = self.question_codes(report)
        self.assertIn("any_n_cap_mismatch", codes)
        self.assertIn("any_n_exceeds_points", codes)

    def test_any_n_of_enough_points_is_fine(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [
                question(
                    qno="1",
                    marks=4,
                    qtype="short",
                    scheme=[
                        {"part": "", "choice": "", "step": f"point {index}", "marks": 2}
                        for index in range(5)
                    ],
                    rules=[{"part": "", "choice": "", "any_n": 2, "cap": 4}],
                )
            ],
        )
        report = self.run_validator()
        self.assertEqual(report.error_count, 0, [str(f) for f in report.errors])
        self.assertEqual(report.eligible, 1)

    def test_over_listed_points_for_all_needed(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [
                question(
                    qno="1",
                    marks=1,
                    scheme=[
                        {"part": "", "choice": "", "step": f"point {index}", "marks": 1}
                        for index in range(3)
                    ],
                    rules=[{"part": "", "choice": "", "any_n": None, "cap": 1}],
                )
            ],
        )
        report = self.run_validator()
        self.assertIn("over_listed_points", self.question_codes(report))

    def test_internal_choice_must_be_tagged(self) -> None:
        text = "Attempt either of the following.\n\nDescribe A.\n\nOR\n\nDescribe B."
        self.add_paper(
            2026,
            "science",
            2,
            [question(qno="1", marks=1, qtype="short", text=text)],
        )
        report = self.run_validator()
        self.assertIn("or_steps_untagged", self.question_codes(report))

    def test_internal_choice_with_branches_is_fine(self) -> None:
        text = "Attempt either of the following.\n\nDescribe A.\n\nOR\n\nDescribe B."
        self.add_paper(
            2026,
            "science",
            2,
            [
                question(
                    qno="1",
                    marks=3,
                    qtype="short",
                    text=text,
                    scheme=[
                        {"part": "", "choice": "a", "step": "point a1", "marks": 2},
                        {"part": "", "choice": "a", "step": "point a2", "marks": 1},
                        {"part": "", "choice": "b", "step": "point b1", "marks": 3},
                    ],
                    rules=[
                        {"part": "", "choice": "a", "any_n": None, "cap": 3},
                        {"part": "", "choice": "b", "any_n": None, "cap": 3},
                    ],
                )
            ],
        )
        report = self.run_validator()
        self.assertEqual(report.error_count, 0, [str(f) for f in report.errors])
        self.assertEqual(report.eligible, 1)

    def test_select_n_total(self) -> None:
        scheme = [
            {"part": f"(i{i})", "choice": "", "step": f"answer {i}", "marks": 1}
            for i in range(5)
        ]
        rules = [{"part": "", "choice": "", "select_n": 4, "of": 5}] + [
            {"part": f"(i{i})", "choice": "", "any_n": None, "cap": 1} for i in range(5)
        ]
        self.add_paper(
            2026,
            "science",
            2,
            [question(qno="1", marks=4, qtype="very_short", scheme=scheme, rules=rules)],
        )
        report = self.run_validator()
        self.assertEqual(report.error_count, 0, [str(f) for f in report.errors])
        self.assertEqual(report.eligible, 1)

    def test_select_n_total_mismatch_and_multiple_select_rules(self) -> None:
        scheme = [
            {"part": f"(i{i})", "choice": "", "step": f"answer {i}", "marks": 1}
            for i in range(5)
        ]
        rules = [
            {"part": "", "choice": "", "select_n": 4, "of": 5},
            {"part": "", "choice": "", "select_n": 3, "of": 5},
        ] + [
            {"part": f"(i{i})", "choice": "", "any_n": None, "cap": 1} for i in range(5)
        ]
        self.add_paper(
            2026,
            "science",
            2,
            [question(qno="1", marks=9, qtype="very_short", scheme=scheme, rules=rules)],
        )
        report = self.run_validator()
        codes = self.question_codes(report)
        self.assertIn("select_n_multiple", codes)
        self.assertIn("select_n_total_mismatch", codes)

    def test_rubric_marks_are_part_of_the_total(self) -> None:
        self.add_paper(
            2026,
            "english",
            2,
            [
                question(
                    qno="1",
                    subject="english",
                    marks=5,
                    qtype="long",
                    scheme=[
                        {"part": "", "choice": "", "step": "content point", "marks": 3}
                    ],
                    rules=[
                        {"part": "", "choice": "", "any_n": None, "cap": 3},
                        {
                            "part": "",
                            "choice": "",
                            "kind": "rubric",
                            "label": "Expression",
                            "marks": 2,
                        },
                    ],
                )
            ],
        )
        report = self.run_validator()
        self.assertEqual(report.error_count, 0, [str(f) for f in report.errors])
        self.assertEqual(report.eligible, 1)

    def test_rubric_must_use_marks_not_cap(self) -> None:
        self.add_paper(
            2026,
            "english",
            2,
            [
                question(
                    qno="1",
                    subject="english",
                    marks=4,
                    rules=[
                        {"part": "", "choice": "", "any_n": None, "cap": 3},
                        {"part": "", "choice": "", "kind": "rubric", "cap": 1},
                    ],
                )
            ],
        )
        report = self.run_validator()
        codes = self.question_codes(report)
        self.assertIn("rubric_missing_marks", codes)
        self.assertIn("rubric_has_cap", codes)

    def test_rule_without_cap_or_steps(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [
                question(
                    qno="1",
                    marks=2,
                    scheme=[
                        {"part": "(i)", "choice": "", "step": "one", "marks": 1},
                        {"part": "(ii)", "choice": "", "step": "two", "marks": 1},
                    ],
                    rules=[
                        {"part": "(i)", "choice": "", "any_n": None, "cap": 1},
                        {"part": "(ii)", "choice": "", "any_n": None, "cap": 1},
                        {"part": "(iii)", "choice": "", "any_n": None, "cap": 1},
                        {"part": "(iv)", "choice": "", "any_n": None},
                    ],
                )
            ],
        )
        report = self.run_validator()
        codes = self.question_codes(report)
        self.assertIn("rule_no_steps", codes)
        self.assertIn("rule_cap_missing", codes)

    def test_analyse_rules_shared_step_with_named_parts(self) -> None:
        # A rule with no part covers only the unlabelled steps once sibling
        # rules name parts (the 'setup mark plus part marks' shape).
        steps = [
            {"part": "", "choice": "", "step": "setup", "marks": 1},
            {"part": "(i)", "choice": "", "step": "part one", "marks": 2},
            {"part": "(ii)", "choice": "", "step": "part two", "marks": 2},
        ]
        rules = [
            {"part": "", "choice": "", "any_n": None, "cap": 1},
            {"part": "(i)", "choice": "", "any_n": None, "cap": 2},
            {"part": "(ii)", "choice": "", "any_n": None, "cap": 2},
        ]
        result = vd.analyse_rules(steps, rules, 5)
        self.assertEqual(result.problems, [])
        self.assertEqual(result.totals, {"": 5})
        self.assertEqual(result.uncovered_steps, 0)

    def test_analyse_rules_reports_uncovered_steps(self) -> None:
        # Parts (i) and (ii) are covered by rules, part (iii) is not.
        steps = [
            {"part": "(i)", "choice": "", "step": "one", "marks": 1},
            {"part": "(ii)", "choice": "", "step": "two", "marks": 1},
            {"part": "(iii)", "choice": "", "step": "three", "marks": 1},
        ]
        rules = [
            {"part": "(i)", "choice": "", "any_n": None, "cap": 1},
            {"part": "(ii)", "choice": "", "any_n": None, "cap": 1},
        ]
        result = vd.analyse_rules(steps, rules, 2)
        self.assertEqual(result.uncovered_steps, 1)


class FlagTests(DatasetCase):
    """Check 6: review flags and explicit benchmark exclusion flags."""

    def test_missing_include_flag_blocks_eligibility(self) -> None:
        record = question(qno="1")
        record.pop(vd.INCLUDE_FLAG_FIELD)
        self.add_paper(2026, "science", 2, [record])
        report = self.run_validator()
        self.assertIn("include_flag_missing", self.question_codes(report))
        self.assertEqual(report.eligible, 0)
        self.assertEqual(report.categories["structure_invalid"], 1)
        self.assertFalse(self.check(report, "review flag coverage").ok)

    def test_included_while_flagged_is_an_error(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [
                question(
                    qno="1",
                    needs_review=True,
                    review_reasons=["extractor unsure of the answer"],
                    include=True,
                )
            ],
        )
        report = self.run_validator()
        self.assertIn("included_but_flagged", self.question_codes(report))
        self.assertEqual(report.eligible, 0)

    def test_needs_review_must_match_reasons(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [question(qno="1", needs_review=True, review_reasons=[], include=True)],
        )
        report = self.run_validator()
        self.assertIn("needs_review_inconsistent", self.question_codes(report))

    def test_explicit_exclusion_is_its_own_category(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [
                question(
                    qno="1",
                    needs_review=True,
                    review_reasons=["topic left out of the benchmark"],
                    include=False,
                )
            ],
        )
        report = self.run_validator()
        self.assertEqual(report.categories["explicitly_excluded"], 1)
        self.assertIn("review_flag_unreproducible", self.question_codes(report))

    def test_exclusion_without_reason_is_reported(self) -> None:
        self.add_paper(2026, "science", 2, [question(qno="1", include=False)])
        report = self.run_validator()
        self.assertIn("exclusion_without_review", self.question_codes(report))
        self.assertEqual(report.categories["explicitly_excluded"], 1)

    def test_recorded_review_flag_must_be_reproducible(self) -> None:
        # A rule defect that the stored flag does not mention.
        self.add_paper(
            2026,
            "science",
            2,
            [
                question(
                    qno="1",
                    marks=1,
                    rules=[{"part": "", "choice": "", "any_n": None, "cap": 2}],
                    needs_review=False,
                    include=True,
                )
            ],
        )
        report = self.run_validator()
        self.assertIn("review_flag_not_recorded", self.question_codes(report))
        self.assertFalse(self.check(report, "stored review flags reproduce").ok)
        self.assertEqual(report.categories["rules_inconsistent"], 1)


class DuplicateTests(DatasetCase):
    """Check 7: duplicate question content."""

    shared = (
        "Read the passage and answer the question that follows. "
        "Plastic pollution has become one of the most pressing environmental issues."
    )

    def test_duplicate_wording_is_excluded_everywhere(self) -> None:
        self.add_paper(2025, "science", 2, [question(qno="1", year=2025, text=self.shared)])
        self.add_paper(2026, "science", 2, [question(qno="1", text=self.shared)])
        report = self.run_validator()
        self.assertEqual(report.categories["duplicate_content"], 2)
        self.assertEqual(report.code_counts["duplicate_content"], 1)
        self.assertEqual(report.code_counts["split_leak"], 2)
        self.assertEqual(report.eligible, 0)
        self.assertTrue(self.check(report, "duplicate groups reconcile").ok)

    def test_duplicate_inside_one_paper(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [question(qno="1", text=self.shared), question(qno="2", text=self.shared)],
        )
        report = self.run_validator()
        self.assertEqual(report.categories["duplicate_content"], 2)
        self.assertNotIn("split_leak", self.question_codes(report))
        follower = self.find(report, "2026-science-s2-q2")
        self.assertEqual(follower.duplicate_of, "2026-science-s2-q1")

    def test_short_repeated_stem_is_not_a_duplicate(self) -> None:
        self.add_paper(
            2025,
            "science",
            2,
            [question(qno="1", year=2025, text="Define photosynthesis.")],
        )
        self.add_paper(
            2026,
            "science",
            2,
            [question(qno="1", text="Define photosynthesis.")],
        )
        report = self.run_validator()
        self.assertNotIn("duplicate_content", self.question_codes(report))
        self.assertEqual(report.eligible, 2)


class VisualTests(DatasetCase):
    """Check 8: required visual content and its availability."""

    def test_figure_question_without_asset_is_unavailable(self) -> None:
        self.add_paper(2026, "maths", 1, [question(subject="maths", series=1, has_figure=True)])
        report = self.run_validator()
        self.assertIn("visual_required_unavailable", self.question_codes(report))
        self.assertEqual(report.categories["visual_unavailable"], 1)
        self.assertEqual(report.visual_required[0].question_id, "2026-maths-s1-q1")
        self.assertEqual(len(report.visual_available), 0)
        self.assertTrue(self.check(report, "visual availability partition").ok)

    def test_figure_question_with_existing_asset_is_eligible(self) -> None:
        asset = self.root / "figures" / "q1.png"
        asset.parent.mkdir(parents=True)
        asset.write_bytes(b"\x89PNG\r\n")
        self.add_paper(
            2026,
            "maths",
            1,
            [
                question(
                    subject="maths",
                    series=1,
                    has_figure=True,
                    figure_asset=str(asset),
                )
            ],
        )
        report = self.run_validator()
        self.assertEqual(report.categories["visual_unavailable"], 0)
        self.assertEqual(report.eligible, 1)

    def test_declared_asset_that_is_missing_is_an_error(self) -> None:
        self.add_paper(
            2026,
            "maths",
            1,
            [
                question(
                    subject="maths",
                    series=1,
                    has_figure=True,
                    figure_asset=str(self.root / "figures" / "gone.png"),
                )
            ],
        )
        report = self.run_validator()
        self.assertIn("visual_asset_missing", self.question_codes(report))
        self.assertEqual(report.categories["visual_unavailable"], 1)

    def test_text_cue_without_the_flag_is_reported_not_assumed(self) -> None:
        self.add_paper(
            2026,
            "maths",
            1,
            [
                question(
                    subject="maths",
                    series=1,
                    text="Study the diagram below and find the value of x. (A) 1 (B) 2 (C) 3 (D) 4",
                )
            ],
        )
        report = self.run_validator()
        self.assertIn("visual_cue_without_flag", self.question_codes(report))
        self.assertEqual(report.eligible, 1)  # reported for a human, not assumed
        self.assertEqual(report.visual_required, [])

    def test_non_boolean_figure_flag_is_an_error(self) -> None:
        self.add_paper(2026, "maths", 1, [question(subject="maths", series=1, has_figure="yes")])
        report = self.run_validator()
        self.assertIn("figure_flag_invalid", self.question_codes(report))
        self.assertEqual(report.eligible, 0)


class SplitTests(DatasetCase):
    """Check 9: historical and newest-year separation."""

    def test_split_must_follow_the_year(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [
                question(
                    qno="1",
                    split="older",
                    text="State the law of conservation of mass in one sentence, with an example.",
                )
            ],
        )
        self.add_paper(
            2025,
            "science",
            2,
            [
                question(
                    qno="1",
                    year=2025,
                    split="older",
                    text="Name the gas released when zinc reacts with dilute hydrochloric acid.",
                )
            ],
        )
        report = self.run_validator()
        self.assertEqual(report.code_counts["split_year_mismatch"], 1)
        self.assertFalse(self.check(report, "split agrees with year").ok)
        self.assertEqual(report.by("split"), {"older": 2})


class ManifestTests(DatasetCase):
    """Check 10: manifest path resolution and paper-code matching."""

    def test_paper_without_manifest_row(self) -> None:
        self.add_paper(2026, "science", 2, [question(qno="1")], manifest_row=False)
        report = self.run_validator()
        self.assertIn("manifest_unresolved_paper", self.all_codes(report))
        self.assertEqual(report.categories["manifest_unresolved"], 1)

    def test_missing_source_file(self) -> None:
        self.add_paper(
            2026, "science", 2, [question(qno="1")], create_sources=False
        )
        report = self.run_validator()
        self.assertIn("source_file_missing", self.all_codes(report))
        self.assertEqual(report.categories["manifest_unresolved"], 1)

    def test_question_paper_name_must_state_the_code(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [question(qno="1")],
            qp_name="mystery paper.pdf",
        )
        report = self.run_validator()
        self.assertIn("paper_code_mismatch", self.all_codes(report))
        self.assertEqual(report.eligible, 0)

    def test_combined_scheme_name_is_only_a_warning(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [question(qno="1")],
            ms_name="Science(MS) Set 1.pdf",
        )
        report = self.run_validator()
        self.assertIn("scheme_code_not_in_name", self.all_codes(report))
        self.assertEqual(report.eligible, 1)

    def test_missing_manifest_column(self) -> None:
        self.add_paper(2026, "science", 2, [question(qno="1")])
        report_columns = [name for name in HEADER if name != "issues"]
        self.write_manifest(report_columns)
        report = vd.validate_dataset(
            self.questions_dir,
            self.manifest_path,
            expected_marks=lambda year: self.year_totals().get(year, 0),
        )
        self.assertIn("manifest_columns_missing", self.all_codes(report))
        self.assertEqual(report.manifest_rows, 0)

    def test_duplicate_manifest_key_and_bad_row(self) -> None:
        self.add_paper(2026, "science", 2, [question(qno="1")])
        self.add_row(2026, "science", 2, "30_2_1.pdf", "ms.pdf")
        self.add_row(2026, "history", 1, "h.pdf", "hms.pdf")
        report = self.run_validator()
        codes = self.all_codes(report)
        self.assertIn("manifest_duplicate_key", codes)
        self.assertIn("manifest_row_invalid", codes)
        self.assertEqual(report.manifest_rows, 1)

    def test_manifest_row_without_extracted_paper_is_still_checked(self) -> None:
        self.add_paper(2026, "science", 2, [question(qno="1")])
        self.add_row(2023, "maths", 1, "gone.pdf", "gone_ms.pdf")
        report = self.run_validator()
        self.assertIn("source_file_missing", self.all_codes(report))
        self.assertIn("papers_not_extracted", self.all_codes(report))
        self.assertEqual(report.manifest_rows, 2)
        self.assertEqual(len(report.manifest_only_keys), 1)

    def test_manifest_issues_column_is_surfaced(self) -> None:
        self.add_paper(
            2026, "science", 2, [question(qno="1")], issues="several question papers"
        )
        report = self.run_validator()
        self.assertIn("manifest_row_incomplete", self.all_codes(report))


class CountTests(DatasetCase):
    """Checks 11 and 12: exact counts and reconciled breakdowns."""

    def _mixed_dataset(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [
                question(qno="1"),
                question(qno="2", has_figure=True),
                question(
                    qno="3",
                    needs_review=True,
                    review_reasons=["topic left out"],
                    include=False,
                ),
                question(qno="4", marks=1, rules=[{"part": "", "choice": "", "cap": 2}]),
            ],
        )
        self.add_paper(
            2025,
            "maths",
            2,
            [
                question(
                    qno="1",
                    subject="maths",
                    year=2025,
                    marks=1,
                    text="Find the value of sin 30 degrees, showing your working.",
                )
            ],
        )

    def test_counts_partition_the_corpus(self) -> None:
        self._mixed_dataset()
        report = self.run_validator()
        self.assertEqual(report.total, 5)
        self.assertEqual(report.eligible, 2)
        self.assertEqual(report.excluded, 3)
        self.assertEqual(
            report.categories,
            {
                "eligible": 2,
                "visual_unavailable": 1,
                "explicitly_excluded": 1,
                "rules_inconsistent": 1,
            },
        )
        for name in (
            "eligibility partition",
            "eligible + excluded",
            "exclusion reasons sum to excluded",
            "every excluded question has a reason",
            "eligible questions are clean",
            "category assignment consistent with findings",
            "by year",
            "by subject",
            "by split",
            "by type",
            "by schema",
            "per-paper question counts",
            "subject x year cross-tab",
            "eligible breakdowns",
        ):
            self.assertTrue(self.check(report, name).ok, self.check(report, name).detail)

    def test_paper_mark_totals_use_the_official_total(self) -> None:
        self.add_paper(2025, "maths", 2, [question(qno="1", subject="maths", year=2025)])
        report = self.run_validator(official_marks=True)
        self.assertIn("paper_marks_mismatch", self.all_codes(report))
        self.assertEqual(report.categories["manifest_unresolved"], 1)
        self.assertTrue(self.check(report, "paper marks totals").ok)

    def test_repeated_question_number_inside_a_paper(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [question(qno="1"), question(qno="1", text="A different question entirely, "
             "with enough text to avoid duplicate detection.")],
        )
        report = self.run_validator()
        self.assertIn("paper_qno_duplicate", self.all_codes(report))
        self.assertEqual(report.eligible, 0)

    def test_empty_dataset_yields_no_questions(self) -> None:
        report = self.run_validator()
        self.assertEqual(report.total, 0)
        self.assertEqual(report.eligible, 0)
        self.assertEqual(report.excluded, 0)
        self.assertTrue(self.check(report, "eligibility partition").ok)


class CommandLineTests(DatasetCase):
    def _run(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = vd.main([str(arg) for arg in argv])
        return code, out.getvalue()

    def test_paper_total_mismatch_exits_one(self) -> None:
        self.add_paper(2026, "science", 2, [question(qno="1")])
        self.write_manifest()
        code, output = self._run(
            "--questions-dir",
            self.questions_dir,
            "--manifest",
            self.manifest_path,
        )
        # One mark cannot be the official total of a paper.
        self.assertEqual(code, 1)
        self.assertIn("paper_marks_mismatch", output)

    def test_clean_official_dataset_exits_zero(self) -> None:
        self.add_paper(
            2026,
            "science",
            2,
            [question(qno=str(number), marks=20) for number in range(1, 5)],
        )
        self.write_manifest()
        code, output = self._run(
            "--questions-dir",
            self.questions_dir,
            "--manifest",
            self.manifest_path,
        )
        self.assertEqual(code, 0, output)
        self.assertIn("RESULT: no error-level findings", output)

    def test_json_output_is_valid_json(self) -> None:
        self.add_paper(2026, "science", 2, [question(qno="1")])
        self.write_manifest()
        code, output = self._run(
            "--questions-dir",
            self.questions_dir,
            "--manifest",
            self.manifest_path,
            "--json",
        )
        self.assertIn(code, (0, 1))
        payload = json.loads(output)
        self.assertEqual(payload["questions_total"], 1)

    def test_missing_directory_exits_two(self) -> None:
        self.write_manifest()
        code, _ = self._run(
            "--questions-dir",
            self.root / "nope",
            "--manifest",
            self.manifest_path,
        )
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
