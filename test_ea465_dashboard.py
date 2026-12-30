"""Offline regression for V7 dashboard checkpoint version selection and status counting."""
import json
import pytest

import ea465_dashboard as dash
import ea465_live as live


class Stub:
    def __init__(self, trigger_button: bool = False):
        self.captions, self.warnings, self.subheaders, self.dataframes = [], [], [], []
        self.text_calls = []
        self.sidebar = type('obj', (object,), {'multiselect': lambda self, *a, **kw: []})()
        self.errors = []
        self._trigger_button = trigger_button

    def header(self, *a, **kw):
        pass

    def caption(self, text, *a, **kw):
        self.captions.append(text)

    def text(self, text, *a, **kw):
        self.text_calls.append(text)

    def subheader(self, text, *a, **kw):
        self.subheaders.append(text)

    def warning(self, text, *a, **kw):
        self.warnings.append(text)

    def progress(self, *a, **kw):
        pass

    def dataframe(self, data, *a, **kw):
        self.dataframes.append(data)

    def write(self, *a, **kw):
        pass

    def button(self, *a, **kw):
        return self._trigger_button

    def error(self, text, *a, **kw):
        self.errors.append(text)


def test_primary_status_priority():
    """Verify primary status selection priority order."""
    record1 = {'provisional_valid': True, 'historical_compatible_valid': True}
    assert dash.get_primary_status(record1) == 'provisional_valid'

    record2 = {'provisional_valid': True, 'historical_manual_review': True}
    assert dash.get_primary_status(record2) == 'provisional_valid'

    record3 = {'authoritative_validated': True, 'provisional_valid': True}
    assert dash.get_primary_status(record3) == 'authoritative_validated'


def test_compute_status_counts_reconciliation():
    """Verify compute_status_counts returns counts that sum to total unique pairs."""
    ledger = dash.load_master_ledger()
    counts, total_pairs, multi_count = dash.compute_status_counts(ledger)

    # Sum of primary status counts must equal total unique pairs
    assert sum(counts.values()) == total_pairs
    assert total_pairs == 20000
    assert multi_count == 3

    main_counts, main_total, _ = dash.compute_status_counts(ledger, split="main")
    held_counts, held_total, _ = dash.compute_status_counts(ledger, split="heldout")
    assert main_total == 16700
    assert held_total == 3300
    assert sum(main_counts.values()) == main_total
    assert sum(held_counts.values()) == held_total
    assert main_total + held_total == total_pairs


def test_dashboard_render_unfiltered():
    """Verify dashboard render executes without errors on default Stub and includes combined GLM leaderboard."""
    stub = Stub()
    try:
        dash.render(stub)
        assert True
    except Exception as e:
        pytest.fail(f"Dashboard render failed: {e}")
    assert len(stub.errors) == 0, f"Dashboard rendered with errors: {stub.errors}"
    assert "Main" in stub.subheaders
    assert "2026 held-out" in stub.subheaders
    assert "Overall Combined Leaderboard (All 2,000 Questions: Main + 2026 Held-out)" in stub.subheaders
    assert "Combined GLM Leaderboard (GLM-evaluated / AI-graded)" in stub.subheaders
    assert "2026 Held-out Evaluation & GLM Leaderboard (SEPARATE)" in stub.subheaders
    overall_table = next(df for df in stub.dataframes if df and "Main %" in df[0] and "2026 %" in df[0])
    assert len(overall_table) == 10
    assert all(r["Total"].endswith("/2000") for r in overall_table)
    assert any("Main (2022-2025) — 16,700 pairs" in c for c in stub.captions)
    assert any("2026 Held-out — 3,300 pairs" in c for c in stub.captions)
    assert any("Global Master Ledger Total" in c and "20,000" in c for c in stub.captions)
    assert any("Disclosure (records preserved):" in w and "previously exposed in controlled or pilot evaluations" in w for w in stub.warnings)
    # Clean summary tables and detailed 2026 heldout table should all contain 10 models
    v7_tables = [df for df in stub.dataframes if df and "Valid coverage" in df[0]]
    assert len(v7_tables) == 2 and all(len(t) == 10 for t in v7_tables)
    held_table = next(df for df in stub.dataframes if df and "Flagged Invalid" in df[0])
    assert len(held_table) == 10
    assert all(r["Flagged Invalid"] == 1 for r in held_table)
    for r in held_table:
        if r["Status"] != "—":
            assert isinstance(r["Score %"], (int, float))
            assert r["Marks"] != "—"
            assert "z-ai/glm-5.3-flash" in r["Judge"]
            assert r["OR-resolved"] >= 0
        else:
            assert r["Score %"] == "No grades yet"
            assert r["Marks"] == "—"
    assert any("2026-english-s1-q1" in c and "10 existing grade(s) flagged invalid" in c for c in stub.captions)
    assert any("Provisional 2026 ledger states:" in c for c in stub.captions)
    assert any("GLM-evaluated (AI-graded)" in c and "not teacher-validated" in c for c in stub.captions)
    assert any("Main comparison exclusions" in c and "8 defective question(s) excluded" in c for c in stub.captions)
    assert any("Common compatible GLM questions across all 10 models:" in c for c in stub.captions)


def test_combined_glm_section_handles_missing_and_corrupt_cache(tmp_path):
    """Verify missing or partially written cache/source files are handled safely and refresh updates counts."""
    root = tmp_path / "proj"
    (root / "data" / "project_tracking").mkdir(parents=True)
    (root / "data" / "project_tracking" / "model_registry.json").write_text(
        json.dumps({"models": [{"key": "m1", "name": "Model One", "model_id": "org/m1"}]}),
        encoding="utf-8",
    )
    (root / "data" / "benchmark" / "v6_verified_1" / "v6_scored").mkdir(parents=True)
    (root / "data" / "benchmark" / "v6_verified_1" / "v6_scored" / "marking_schemes.jsonl").write_text(
        json.dumps({"id": "q1", "marks": 4}) + "\n", encoding="utf-8"
    )
    sdir = root / "data" / "grades" / "production_v6_1" / "scored" / "m1"
    sdir.mkdir(parents=True)
    # Include a partially written (truncated) JSON line alongside a valid record
    (sdir / "scores.jsonl").write_text(
        json.dumps({"question_id": "q1", "evaluated_model_id": "org/m1", "judge_model_id": "z-ai/glm-5.3-flash",
                    "judge_provider": "nvidia", "scoring_method": "ai_judge", "review_status": "ok",
                    "awarded_marks": 4.0, "max_marks": 4.0, "scoring_engine_version": "scoring_engine_v6_1_verified_or"}) + "\n"
        + '{"question_id": "q2", "broken_truncated',
        encoding="utf-8",
    )
    (root / "data" / "results" / "ea465_v7" / dash.PIN / "main").mkdir(parents=True)
    (root / "data" / "results" / "ea465_v7" / dash.PIN / "main" / "ledger.jsonl").write_text(
        json.dumps({"model": "m1", "question_id": "q1", "split": "main", "status": "pending_glm", "max_marks": 4}) + "\n",
        encoding="utf-8",
    )

    cache = root / "data" / "leaderboard" / "v1" / "combined_glm_leaderboard.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    # Partially written / corrupt cache file
    cache.write_text('{"version": "partial', encoding="utf-8")

    stub = Stub(trigger_button=False)
    dash.render_combined_glm_section(stub, root=root, cache_path=cache)
    assert any("Combined GLM Leaderboard (GLM-evaluated / AI-graded)" in s for s in stub.subheaders)
    # Table should show 1 scored for m1 despite corrupt cache and truncated line in scores.jsonl
    main_rows = stub.dataframes[0]
    assert main_rows[0]["Model"] == "m1"
    assert main_rows[0]["Total"] == "1/1670"

