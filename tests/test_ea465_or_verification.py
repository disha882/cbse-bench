import json
from pathlib import Path

import ea465_live as live
import ea465_or_verification as orv
import ea465_v3_heldout_eval as he


def test_verify_or_item_checks_evidence_policy_and_overlap():
    item = {"name": "m1__2023-maths-s1-q25", "question_id": "2023-maths-s1-q25"}
    rec = {
        "binding": {"candidate": "a" * 64},
        "grade": {
            "max_marks": 3.0,
            "alternative_scores": {"a": 1.0, "b": 2.0},
            "alternative_evidence": {"a": [{"quote": "step a"}], "b": [{"quote": "step b"}]},
        },
    }
    b, r = orv.verify_or_item(item, rec, 3.0, set(), set())
    assert b == "passes_all_checks" and r == []

    # Missing evidence on branch b
    rec_no_ev = {
        "binding": {"candidate": "a" * 64},
        "grade": {
            "max_marks": 3.0,
            "alternative_scores": {"a": 1.0, "b": 2.0},
            "alternative_evidence": {"a": [{"quote": "step a"}], "b": []},
        },
    }
    b2, r2 = orv.verify_or_item(item, rec_no_ev, 3.0, set(), set())
    assert b2 == "missing_or_ambiguous_evidence"

    # 2023 maths Q1-20 uses first-attempt-only policy
    item_q10 = {"name": "m1__2023-maths-s1-q10", "question_id": "2023-maths-s1-q10"}
    b3, _ = orv.verify_or_item(item_q10, rec, 3.0, set(), set())
    assert b3 == "different_or_unverified_or_policy"

    # Overlap with existing valid or excluded
    b4, _ = orv.verify_or_item(item, rec, 3.0, {"m1__2023-maths-s1-q25"}, set())
    assert b4 == "overlaps_with_valid_or_excluded"


def test_or_resolved_leaderboard_views_isolation_dedup_and_exclusions(tmp_path):
    root = tmp_path / "proj"
    (root / "data" / "project_tracking").mkdir(parents=True)
    (root / "data" / "project_tracking" / "model_registry.json").write_text(
        json.dumps({"models": [{"key": "m1", "name": "Model One", "model_id": "org/m1"}]}),
        encoding="utf-8",
    )
    (root / "data" / "benchmark" / "v3_full2000").mkdir(parents=True)
    (root / "data" / "benchmark" / "v3_full2000" / "marking_schemes.jsonl").write_text(
        "\n".join([
            json.dumps({"id": "2023-maths-s1-q25", "marks": 3}),
            json.dumps({"id": "2023-maths-s1-q10", "marks": 1}),
            json.dumps({"id": "2024-english-s1-q6", "marks": 5}),
            json.dumps({"id": "2023-science-s1-q22", "marks": 3}),
            json.dumps({"id": "2023-sst-s1-q21", "marks": 3}),
            json.dumps({"id": "2026-science-s1-q22", "marks": 3}),
        ]) + "\n",
        encoding="utf-8",
    )
    (root / "data" / "results" / "ea465_v7" / live.PIN / "main").mkdir(parents=True)
    (root / "data" / "results" / "ea465_v7" / live.PIN / "main" / "ledger.jsonl").write_text("", encoding="utf-8")
    (root / "data" / "results" / "ea465_v7" / live.PIN / "heldout").mkdir(parents=True)
    (root / "data" / "results" / "ea465_v7" / live.PIN / "heldout" / "ledger.jsonl").write_text("", encoding="utf-8")

    # Incomplete-question exclusion
    (root / "data" / "consolidated").mkdir(parents=True)
    (root / "data" / "consolidated" / "comparison_exclusions_v1.json").write_text(
        json.dumps({"version": "comparison_exclusions_v1", "excluded_questions": {"2024-english-s1-q6": {"split": "main"}}}),
        encoding="utf-8",
    )

    base = tmp_path / "live"
    main_comp = base / "vercel" / he.V3 / "provisional" / "main" / "completed"
    held_comp = base / "vercel" / he.V3 / "provisional_heldout" / "heldout" / "completed"
    main_comp.mkdir(parents=True)
    held_comp.mkdir(parents=True)

    def _write_cp(comp_dir, name, status, max_m, alt_scores, ev_b=True):
        (comp_dir / f"{name}.json").write_text(json.dumps({
            "binding": {"candidate": "a" * 64},
            "status": status,
            "grade": {
                "max_marks": max_m,
                "alternative_status": "both_attempted",
                "alternative_scores": alt_scores,
                "provisional_marks": 0.0,
                "alternative_evidence": {"a": [{"quote": "ans a"}], "b": [{"quote": "ans b"}] if ev_b else []},
            },
        }), encoding="utf-8")

    # 1. Valid main OR case -> included (+1)
    _write_cp(main_comp, "m1__2023-maths-s1-q25", "manual_review", 3.0, {"a": 1.0, "b": 2.5})
    # 2. 2023 Maths Q1-Q20 exception -> excluded
    _write_cp(main_comp, "m1__2023-maths-s1-q10", "manual_review", 1.0, {"a": 1.0, "b": 0.0})
    # 3. Incomplete-question exclusion -> excluded
    _write_cp(main_comp, "m1__2024-english-s1-q6", "manual_review", 5.0, {"a": 2.0, "b": 3.0})
    # 4. Ambiguous/missing branch evidence -> excluded
    _write_cp(main_comp, "m1__2023-science-s1-q22", "manual_review", 3.0, {"a": 1.0, "b": 2.0}, ev_b=False)
    # 5. Already counted valid grade (duplicate) -> excluded
    _write_cp(main_comp, "m1__2023-sst-s1-q21", "valid", 3.0, {"a": 1.0, "b": 2.0})
    # 6. 2026 held-out OR case -> kept separate from main
    _write_cp(held_comp, "m1__2026-science-s1-q22", "manual_review", 3.0, {"a": 1.5, "b": 2.0})

    res_path = root / "data" / "consolidated" / "or_max_resolution_v1.json"
    res_path.write_text(json.dumps({
        "main_2022_2025": {"resolved_items": [
            {"name": "m1__2023-maths-s1-q25", "model": "m1", "question_id": "2023-maths-s1-q25"},
            {"name": "m1__2023-maths-s1-q25", "model": "m1", "question_id": "2023-maths-s1-q25"},  # duplicate entry
            {"name": "m1__2023-maths-s1-q10", "model": "m1", "question_id": "2023-maths-s1-q10"},
            {"name": "m1__2024-english-s1-q6", "model": "m1", "question_id": "2024-english-s1-q6"},
            {"name": "m1__2023-science-s1-q22", "model": "m1", "question_id": "2023-science-s1-q22"},
            {"name": "m1__2023-sst-s1-q21", "model": "m1", "question_id": "2023-sst-s1-q21"},
            {"name": "m1__2026-science-s1-q22", "model": "m1", "question_id": "2026-science-s1-q22"},  # wrong split
        ]},
        "heldout_2026": {"resolved_items": [
            {"name": "m1__2026-science-s1-q22", "model": "m1", "question_id": "2026-science-s1-q22"},
            {"name": "m1__2023-maths-s1-q25", "model": "m1", "question_id": "2023-maths-s1-q25"},  # wrong split
        ]},
    }), encoding="utf-8")
    ver_path = root / "data" / "consolidated" / "or_max_verification_v1.json"
    ver_path.write_text(json.dumps({"version": "or_max_verification_v1"}), encoding="utf-8")

    views = orv.compute_or_resolved_leaderboard_views(root=root, base=base, verification_path=ver_path, resolution_path=res_path)
    assert views["label"] == "OR-resolved, AI-graded"
    mv = views["main_2022_2025"]
    hv = views["heldout_2026"]
    assert mv["total_or_newly_included"] == 1
    assert mv["recheck_counts"]["different_or_unverified_or_policy"] == 1
    assert mv["recheck_counts"]["missing_or_ambiguous_evidence"] == 1
    assert mv["recheck_counts"]["overlaps_with_valid_or_excluded"] == 2
    assert mv["recheck_counts"]["duplicate_or_entry"] == 1
    assert mv["recheck_counts"]["wrong_split_rejected"] == 1
    assert mv["models"][0]["after_marks"] == 2.5 and mv["models"][0]["after_possible"] == 3.0

    assert hv["total_or_newly_included"] == 1
    assert hv["recheck_counts"]["wrong_split_rejected"] == 1
    assert hv["models"][0]["after_marks"] == 2.0 and hv["models"][0]["after_possible"] == 3.0
