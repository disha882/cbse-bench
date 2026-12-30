import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import human_eval_app as app


class HumanWorkflow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        sample = root / "sample.jsonl"
        grades = root / "grades.jsonl"
        shutil.copyfile(app.SAMPLE_PATH, sample)
        self.all_original = app.GRADES_PATH.read_bytes()
        # Only copy protected history, never new evaluator work.
        self.original = b"".join(line for line in app.GRADES_PATH.read_bytes().splitlines(True)
                                 if line.strip() and json.loads(line)["eval_id"] in app.PROTECTED)
        grades.write_bytes(self.original)
        paths = patch.multiple(app, SAMPLE_PATH=sample, GRADES_PATH=grades)
        paths.start()
        self.addCleanup(paths.stop)
        self.rows = {s["eval_id"]: s for s in app.load_sample()}

    def record(self, eid="H011", attempt="b", total=0, steps=None, rubrics=None):
        item = self.rows[eid]
        rec = {k: item[k] for k in ("eval_id", "question_id", "answer_hash", "max_marks")}
        review = attempt in app.UNRESOLVED
        return dict(rec, evaluator="test", attempted_alternative=attempt,
                    human_marks=None if review else total, component_total=total,
                    step_marks=steps or {}, rubric_marks=rubrics or {},
                    review_status="manual_review" if review else "graded")

    def test_sample_identity_and_exclusion(self):
        self.assertEqual(len(self.rows), 50)
        for raw in map(json.loads, app.SAMPLE_PATH.read_bytes().splitlines()):
            item = self.rows[raw["eval_id"]]
            for k in ("question_id", "question", "candidate_answer", "answer_hash"):
                self.assertEqual(raw[k], item[k])
            self.assertFalse(app._is_reserved_2026(item))
        with self.assertRaises(ValueError):
            app.save_grade(dict(self.record(), question_id="2026-english-s1-q1"))
        data = app.SAMPLE_PATH.read_bytes().replace(b'"year": 2025', b'"year": 2026')
        self.assertNotEqual(data, app.SAMPLE_PATH.read_bytes())
        app.SAMPLE_PATH.write_bytes(data)
        with patch.object(app, "SAMPLE_HASH", hashlib.sha256(data).hexdigest()):
            with self.assertRaises(ValueError):
                app.load_sample()

    def test_legacy_empty_selection_fields_load_from_temp_copy(self):
        grades = Path(tempfile.mkdtemp()) / "human_grades.jsonl"
        grades.write_bytes(self.all_original)
        original = grades.read_bytes()
        with patch.object(app, "GRADES_PATH", grades):
            loaded = app.load_grades(self.rows.values())
            for eid in ("H003", "H005", "H006", "H007", "H014"):
                self.assertEqual(loaded[eid]["attempted_parts"], {})
                self.assertEqual(loaded[eid]["counted_parts"], {})
                self.assertEqual(app.GRADE_LOAD_PROVENANCE[eid],
                                 "legacy_empty_selection_metadata_normalized_in_memory")
            for eid in app.PROTECTED:
                saved = next(json.loads(line) for line in original.splitlines()
                             if json.loads(line)["eval_id"] == eid)
                self.assertEqual(loaded[eid], saved)
            self.assertEqual(grades.read_bytes(), original)
            self.assertFalse(app.QUARANTINED_GRADES)

    def test_incompatible_grade_is_quarantined_without_file_changes(self):
        grades = Path(tempfile.mkdtemp()) / "human_grades.jsonl"
        rows = [json.loads(line) for line in self.all_original.splitlines()]
        next(row for row in rows if row["eval_id"] == "H005")["human_marks"] = 999
        grades.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        original = grades.read_bytes()
        with patch.object(app, "GRADES_PATH", grades):
            loaded = app.load_grades(self.rows.values())
            self.assertNotIn("H005", loaded)
            self.assertTrue(any(row["eval_id"] == "H005" for row in app.QUARANTINED_GRADES))
            self.assertEqual(grades.read_bytes(), original)

    def test_startup_with_full_historical_grade_copy(self):
        grades = Path(tempfile.mkdtemp()) / "human_grades.jsonl"
        grades.write_bytes(self.all_original)
        with patch.object(app, "GRADES_PATH", grades):
            ui = AppTest.from_string("import human_eval_app as app\napp.main()", default_timeout=10).run()
            self.assertFalse(ui.exception)
            self.assertFalse(app.QUARANTINED_GRADES)

    def test_protection_revisions_and_failure(self):
        for eid in app.PROTECTED:
            with self.assertRaises(ValueError):
                app.save_grade(self.record(eid))
        first = app.save_grade(self.record())
        self.assertEqual(first["attempt_status"], "attempted_incorrectly")
        self.assertTrue(app.GRADES_PATH.read_bytes().startswith(self.original))
        old = app.GRADES_PATH.read_bytes()
        rec = self.record(attempt="unattempted")
        for args in ({}, {"expected_revision": 1}):
            with self.assertRaises(ValueError):
                app.save_grade(rec, **args)
        with patch.object(app.os, "replace", side_effect=OSError("simulated failure")):
            with self.assertRaises(OSError):
                app.save_grade(rec, expected_revision=1, reason="Correction")
        self.assertEqual(app.GRADES_PATH.read_bytes(), old)
        app.save_grade(rec, expected_revision=1, reason="Correction")
        saved = app.load_grades()["H011"]
        self.assertEqual(saved["history"][0]["attempt_status"], "attempted_incorrectly")
        self.assertEqual(saved["attempt_status"], "unattempted")
        self.assertTrue(app.GRADES_PATH.read_bytes().startswith(self.original))

    def test_manual_and_shared(self):
        steps = {"0": 1, "1": 1, "3": 1, "4": 1, "5": 1}
        both = self.record("H003", "both", 2, steps)
        with self.assertRaises(ValueError):
            app.save_grade(dict(both, review_status="graded", human_marks=2))
        app.save_grade(both)
        saved = app.load_grades()["H003"]
        self.assertEqual(saved["alternative_scores"], {"a": 1, "b": 2})
        self.assertEqual(saved["provisional_marks"], 2)
        self.assertIsNone(saved["human_marks"])
        self.assertFalse(saved["counts_toward_performance"])
        self.assertEqual(saved["step_marks"], steps)
        app.save_grade(self.record("H003", "a", 2, {"0": 1, "5": 1}),
                       expected_revision=1, reason="Resolved")
        self.assertEqual(app.load_grades()["H003"]["human_marks"], 2)
        app.save_grade(self.record(attempt="ambiguous"))
        self.assertIsNone(app.load_grades()["H011"]["human_marks"])

    def test_invalid_marks(self):
        for val in (float("nan"), float("inf"), -1, 3, True, "1"):
            for key in ("component_total", "human_marks", "max_marks"):
                with self.assertRaises(ValueError):
                    app.save_grade(dict(self.record(), **{key: val}))
            with self.assertRaises(ValueError):
                app.save_grade(self.record(rubrics={"rubric_b_Content_5": val}))
        for bad in (self.record(total=2), self.record(total=1, rubrics={"rubric_a_Content_4": 1}),
                    self.record(total=1, steps={"0": 1}), self.record(steps={"99": 0}),
                    self.record("H003", "b", 2, {"0": 2})):
            with self.assertRaises(ValueError):
                app.save_grade(bad)
        self.assertEqual(app.GRADES_PATH.read_bytes(), self.original)

    def test_h013_any_four_counts_attempts_and_keeps_all_component_scores(self):
        item = self.rows["H013"]
        rubric_keys = {row.get("part"): key for field, key, row in app.components(item)
                       if field == "rubric_marks"}
        steps = {str(i): 0 for i, _ in enumerate(item["marking_scheme"])}
        steps.update({"0": 1, "1": 1, "4": 1, "6": 1, "7": 1})
        rubrics = {rubric_keys[p]: v for p, v in {"(a)": 1, "(b)": 0, "(c)": 1,
                                                   "(d)": 1, "(e)": 1}.items()}
        rec = self.record("H013", attempt="common", total=9, steps=steps, rubrics=rubrics)
        rec["attempted_parts"] = {"": ["(a)", "(b)", "(c)", "(d)", "(e)"]}
        total, _ = app.totals(item, rec)
        self.assertEqual(total, 9)
        derived = app.validate_grade(item, dict(rec, human_marks=9, component_total=9,
                                                 review_status="graded"))
        self.assertEqual(derived["attempted_parts"][""], ["(a)", "(b)", "(c)", "(d)", "(e)"])
        self.assertEqual(set(derived["counted_parts"][""]), {"(a)", "(c)", "(d)", "(e)"})
        self.assertEqual(rec["step_marks"]["0"], 1)
        self.assertEqual(rec["rubric_marks"][rubric_keys["(b)"]], 0)
        saved = app.save_grade(dict(rec, human_marks=9, component_total=9, review_status="graded"))
        reloaded = app.load_grades()["H013"]
        self.assertEqual(reloaded["human_marks"], 9)
        self.assertEqual(reloaded["attempted_parts"], {"": ["(a)", "(b)", "(c)", "(d)", "(e)"]})
        self.assertEqual(reloaded["counted_parts"], {"": ["(a)", "(c)", "(d)", "(e)"]})
        self.assertEqual(reloaded["step_marks"], steps)
        self.assertEqual(reloaded["rubric_marks"], rubrics)
        self.assertEqual(saved["revision"], 1)
        self.assertTrue(app.GRADES_PATH.read_bytes().startswith(self.original))

    def session(self, pos):
        ui = AppTest.from_string("import human_eval_app as app\napp.main()", default_timeout=10)
        ui.session_state["pos"] = pos
        ui.run()
        self.assertFalse(ui.exception)
        return ui

    def test_navigation_distinguishes_completed_review_and_ungraded_within_visible_items(self):
        items = [{"eval_id": key} for key in "abcde"]
        grades = {"b": {"review_status": "graded"},
                  "c": {"review_status": "manual_review"},
                  "e": {"review_status": "graded"}}
        self.assertEqual(app._next_pending_index(items, grades, 0), 2)
        self.assertEqual(app._next_pending_index(items, grades, 2), 3)
        self.assertEqual(app._next_pending_index(items[:1], {"a": {}}, 0), 0)
        self.assertEqual(app._first_ungraded_index(items, grades), 0)
        self.assertEqual(app._first_ungraded_index(items[1:], grades), 2)
        self.assertIsNone(app._next_pending_index(items, {k: {"review_status": "graded"}
                                                           for k in "abcde"}, 0))
        self.assertIsNone(app._first_ungraded_index(items, {k: {"review_status": "manual_review"}
                                                             for k in "abcde"}))

    def test_pending_and_ungraded_buttons_use_saved_statuses(self):
        sample = app.load_sample()
        grades = {
            sample[0]["eval_id"]: {"review_status": "graded"},
            sample[1]["eval_id"]: {"review_status": "manual_review"},
            sample[2]["eval_id"]: {"review_status": "graded"},
        }
        with patch.object(app, "load_grades", return_value=grades):
            ui = AppTest.from_string("import human_eval_app as app\napp.main()", default_timeout=10)
            ui.session_state["pos"] = 0
            ui.run()
            next(button for button in ui.button if button.label == "Next Pending").click().run()
            self.assertEqual(ui.session_state["pos"], 1)

        with patch.object(app, "load_grades", return_value=grades):
            ui = AppTest.from_string("import human_eval_app as app\napp.main()", default_timeout=10)
            ui.session_state["pos"] = 0
            ui.run()
            next(button for button in ui.button if button.label == "Jump to first ungraded").click().run()
            self.assertEqual(ui.session_state["pos"], 3)

    def test_navigation_buttons_keep_previous_and_next_behavior(self):
        ui = self.session(2)
        next(button for button in ui.button if button.label == "Previous").click().run()
        self.assertEqual(ui.session_state["pos"], 1)
        ui = self.session(1)
        next(button for button in ui.button if button.label == "Next").click().run()
        self.assertEqual(ui.session_state["pos"], 2)

    def test_navigation_with_dirty_assessment_requires_explicit_discard(self):
        ui = self.session(10)
        eid = app.load_sample()[10]["eval_id"]
        ui.session_state[app.DIRTY_EVALS_KEY] = {eid}
        next(button for button in ui.button if button.label == "Next").click().run()
        self.assertEqual(ui.session_state["pos"], 10)
        self.assertTrue(any("unsaved changes" in x.value.lower() for x in ui.warning))
        next(button for button in ui.button if button.label == "Stay on this assignment").click().run()
        self.assertEqual(ui.session_state["pos"], 10)
        ui.session_state[app.DIRTY_EVALS_KEY] = {eid}
        next(button for button in ui.button if button.label == "Next").click().run()
        next(button for button in ui.button if button.label == "Discard changes and continue").click().run()
        self.assertEqual(ui.session_state["pos"], 11)

    def test_h005_both_full_marks(self):
        values = [1., 2., 2., 1.] + [0.5] * 8
        marks = {str(i): v for i, v in enumerate(values)}
        ui = self.session(4)
        ui.text_input(key="evaluator").set_value("test")
        ui.selectbox(key="attempt_H005_0").select("both").run()
        for key, value in marks.items():
            ui.number_input(key=f"H005_0_step_marks_{key}").set_value(value)
        ui.checkbox(key="confirm_H005_0").check().run()
        self.assertFalse(ui.error)
        next(b for b in ui.button if b.label == "Save").click().run()
        self.assertFalse(ui.exception)
        grade = app.load_grades()["H005"]
        self.assertEqual(grade["step_marks"], marks)
        self.assertEqual(grade["alternative_scores"], {"a": 5, "b": 5})
        self.assertEqual(grade["review_status"], "manual_review")
        self.assertEqual(grade["provisional_marks"], 0)
        self.assertIsNone(grade["human_marks"])
        self.assertFalse(grade["counts_toward_performance"])
        fresh = self.session(4)
        self.assertEqual(fresh.selectbox(key="attempt_H005_1").value, "both")
        for key, value in marks.items():
            self.assertEqual(fresh.number_input(key=f"H005_1_step_marks_{key}").value, value)
        self.assertEqual(app.totals(self.rows["H017"], self.record("H017", "both", steps=marks)),
                         (0, {"": 0, "a": 5, "b": 5}))
        self.assertTrue(app.GRADES_PATH.read_bytes().startswith(self.original))

    def test_h006_selection(self):
        ui = self.session(5)
        ui.text_input(key="evaluator").set_value("test")
        ui.selectbox(key="attempt_H006_0").select("b").run()
        marks = {"2": 1., "3": .5, "4": .5, "5": 0.}
        for k, value in marks.items():
            ui.number_input(key=f"H006_0_step_marks_{k}").set_value(value)
        ui.checkbox(key="confirm_H006_0").check().run()
        self.assertFalse(ui.error)
        next(b for b in ui.button if b.label == "Save").click().run()
        saved = app.load_grades()["H006"]
        self.assertEqual(saved["human_marks"], 2)
        self.assertEqual(saved["alternative_scores"], {"a": 0, "b": 2})
        fresh = self.session(5)
        self.assertEqual(fresh.selectbox(key="attempt_H006_1").value, "b")
        for k, value in marks.items():
            self.assertEqual(fresh.number_input(key=f"H006_1_step_marks_{k}").value, value)
        item = self.rows["H006"]
        for bad in ({"3": .5, "4": .5, "5": .5}, {"0": 1}):
            with self.assertRaises(ValueError):
                app.totals(item, self.record("H006", "b", steps=bad))
        both = self.record("H006", "both", steps={**marks, "0": 1, "1": 1})
        self.assertEqual(app.totals(item, both), (0, {"": 0, "a": 2, "b": 2}))

    def test_automated_scope(self):
        import auto_marker as am
        import production_v6 as prod
        from rubric_scope import step_scope
        _, schemes, _ = prod.dataset("expanded")
        affected = {qid for qid, s in schemes.items() for r in s["rules"]
                    if r.get("any_n") and step_scope(s["marking_scheme"], s["rules"], r).independent}
        self.assertEqual(affected, {"2024-science-s5-q23", "2022-science-s2-q5"})
        for qid in affected | {self.rows[k]["question_id"] for k in ("H005", "H017")}:
            scheme = schemes[qid]
            items = am.build_items(scheme)
            for choice in ("a", "b"):
                ev = [dict(item=i["item"], awarded=i["choice"] == choice,
                           attempted=i["choice"] == choice,
                           evidence="my response" if i["choice"] == choice else None) for i in items]
                total, steps, _, status = am.apply_rules(scheme, items, ev, "my response")
                self.assertEqual((total, status), (scheme["marks"], "ok"))
                if qid in affected and choice == "b":
                    self.assertEqual([s["awarded_marks"] for s in steps if s["choice"] == "b"],
                                     [1, .5, .5, 0])
                    next(e for e in ev if e["awarded"])["awarded"] = False
                    self.assertEqual(am.apply_rules(scheme, items, ev, "my response")[0], 1)

    def test_or_limits(self):
        item = self.rows["H005"]
        for rule, steps in [
            (dict(choice="a", part="", cap=1), {"0": 1, "1": 1}),
            (dict(choice="b", part="(i)(I)", cap=0.5), {"4": 0.5, "5": 0.5}),
            (dict(choice="b", part="(i)(I)", any_n=1), {"4": 0.5, "5": 0.5}),
            (dict(choice="a", select_n=1), {"1": 1, "2": 1}),
        ]:
            with self.assertRaises(ValueError):
                app.totals(dict(item, rules=[rule]), self.record("H005", "both", steps=steps))

    def test_fresh_session(self):
        ui = self.session(10)
        ui.text_input(key="evaluator").set_value("test")
        ui.selectbox(key="attempt_H011_0").select("b").run()
        self.assertEqual([x.label for x in ui.number_input],
                         ["Content (max 2)", "Organisation (max 2)", "Accuracy (max 1)"])
        for widget, value in zip(ui.number_input, [1., 2., .5]):
            widget.set_value(value)
        ui.checkbox(key="confirm_H011_0").check().run()
        next(b for b in ui.button if b.label == "Save").click().run()
        self.assertFalse(ui.exception)
        self.assertEqual(app.load_grades()["H011"]["human_marks"], 3.5)
        fresh = self.session(10)
        self.assertEqual(fresh.selectbox(key="attempt_H011_1").value, "b")
        self.assertEqual([x.value for x in fresh.number_input], [1., 2., .5])
        app.save_grade(self.record("H003", "both", 1, {"0": 1, "1": 1, "3": 1}))
        fresh = self.session(2)
        self.assertEqual(fresh.selectbox(key="attempt_H003_1").value, "both")
        self.assertEqual(fresh.number_input(key="H003_1_step_marks_0").value, 1)
        self.assertTrue(any("Shared compulsory" in x.value for x in fresh.markdown))

    def test_all_assigned_screens(self):
        ui = self.session(0)
        for pos, eid in enumerate(self.rows):
            with self.subTest(eid=eid):
                ui.session_state["pos"] = pos
                ui.run()
                self.assertFalse(ui.exception)
                self.assertTrue(any(f"Evaluation ID: {eid}" in x.value for x in ui.markdown))
                self.assertEqual(any(b.label == "Save" for b in ui.button), eid not in app.PROTECTED)
        self.assertEqual(app.GRADES_PATH.read_bytes(), self.original)
