import json
from pathlib import Path

import ea465_live as live
import ea465_or_resolution as orr
import ea465_v3_heldout_eval as he


def test_resolve_or_max_from_grade_caps_at_max_marks():
    ok, marks, reason = orr.resolve_or_max_from_grade({
        "alternative_status": "both_attempted",
        "alternative_scores": {"a": 1.5, "b": 3.0},
        "provisional_marks": 1.0,
        "max_marks": 3.0,
    })
    assert ok is True
    assert marks == 3.0
    assert reason == "resolved_max_ab"

    ok2, marks2, _ = orr.resolve_or_max_from_grade({
        "alternative_status": "both_attempted",
        "alternative_scores": {"a": 1.5, "b": 2.5},
        "provisional_marks": 0.0,
        "max_marks": 3.0,
    })
    assert ok2 is True and marks2 == 2.5


def test_compute_or_max_report_separates_main_and_2026(tmp_path):
    v3_root = tmp_path / "vercel" / he.V3
    main_comp = v3_root / "provisional" / "main" / "completed"
    held_comp = v3_root / "provisional_heldout" / "heldout" / "completed"
    main_comp.mkdir(parents=True)
    held_comp.mkdir(parents=True)

    (main_comp / "m1__2022-sci-q1.json").write_text(json.dumps({
        "status": "manual_review",
        "grade": {
            "alternative_status": "both_attempted",
            "alternative_scores": {"a": 1.0, "b": 2.0},
            "provisional_marks": 0.0,
            "max_marks": 3.0,
        },
    }), encoding="utf-8")
    (held_comp / "m1__2026-sci-q1.json").write_text(json.dumps({
        "status": "manual_review",
        "grade": {
            "alternative_status": "both_attempted",
            "alternative_scores": {"a": 2.0, "b": 1.0},
            "provisional_marks": 0.0,
            "max_marks": 3.0,
        },
    }), encoding="utf-8")

    rep = orr.compute_or_max_report(Path("."), base=tmp_path)
    assert rep["main_2022_2025"]["stats"]["or_both_attempted_resolved"] == 1
    assert rep["heldout_2026"]["stats"]["or_both_attempted_resolved"] == 1
    assert rep["main_2022_2025"]["by_model"]["m1"]["or_both_attempted_marks"] == 2.0
    assert rep["heldout_2026"]["by_model"]["m1"]["or_both_attempted_marks"] == 2.0
