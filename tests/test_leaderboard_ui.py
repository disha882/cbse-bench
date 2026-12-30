from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
from pandas.io.formats.style import Styler

import ea465_dashboard as dash


class _StubStreamlit:
    """Minimal Streamlit stub with container, expander, toggle, and column_config."""

    def __init__(self):
        import streamlit as real_st

        self.column_config = real_st.column_config
        self.calls = []
        self.containers_entered = 0
        self.expanders = []

    def container(self):
        self.containers_entered += 1
        return nullcontext()

    def expander(self, label, expanded=False):
        self.expanders.append((label, expanded))
        return nullcontext()

    def toggle(self, label, value=False, key=None):
        return False

    def subheader(self, *a, **kw):
        pass

    def button(self, *a, **kw):
        return False

    def caption(self, *a, **kw):
        pass

    def warning(self, *a, **kw):
        pass

    def dataframe(self, data, **kw):
        self.calls.append((data, kw))


def test_status_indicator_dots():
    assert dash._status_indicator(10, 5, 2, has_scored=True)[0] == "🟢"
    assert dash._status_indicator(10, 0, 1, has_scored=True)[0] == "🔵"
    assert dash._status_indicator(0, 5, 0, has_scored=True)[0] == "🟡"
    assert dash._status_indicator(0, 0, 0, has_scored=False, failed_n=0)[0] == "⚪"
    assert dash._status_indicator(0, 0, 0, has_scored=False, failed_n=3)[0] == "🔴"


def test_render_leaderboard_table_simplification_and_styling():
    st_stub = _StubStreamlit()
    rows = [
        {"Rank": 1, "Model": "model-alpha", "Score %": 84.12, "Total (N)": "2000/2000", "Status": "🟢"},
        {"Rank": 2, "Model": "model-beta", "Score %": 71.5, "Total (N)": "1990/2000", "Status": "🔵"},
    ]
    dash._render_leaderboard_table(st_stub, rows)

    assert st_stub.containers_entered == 1
    assert len(st_stub.calls) == 1
    data, kw = st_stub.calls[0]
    assert isinstance(data, Styler)
    assert list(data.data.columns) == ["Rank", "Model", "Score %", "Total (N)", "Status"]

    col_cfg = kw["column_config"]
    assert set(col_cfg.keys()) == {"Rank", "Model", "Score %", "Total (N)", "Status"}
    assert col_cfg["Model"]["width"] == "large"
    assert col_cfg["Model"]["pinned"] is True
    assert col_cfg["Rank"]["pinned"] is True
    assert col_cfg["Score %"]["type_config"]["format"] == "%.2f%%"


def test_render_all_combined_section_uses_simplified_columns_and_details_expander(monkeypatch):
    monkeypatch.setattr(
        dash,
        "load_or_compute_combined_glm",
        lambda *a, **kw: {
            "models": [
                {
                    "model": "gemini-3.5-flash-lite",
                    "marks": 1200.0,
                    "possible": 1500.0,
                    "pct": 80.0,
                    "scored_n": 1600,
                    "total_eligible": 1670,
                    "glm_valid_n": 1400,
                    "deterministic_valid_n": 150,
                    "or_resolved_valid_n": 50,
                }
            ],
            "common_questions": {
                "rows": [{"model": "gemini-3.5-flash-lite", "n": 200}],
            },
        },
    )
    monkeypatch.setattr(
        dash.cbse_lb,
        "compute_heldout_glm_leaderboard",
        lambda *a, **kw: {
            "models": [
                {
                    "model": "gemini-3.5-flash-lite",
                    "marks": 240.0,
                    "possible": 300.0,
                    "pct": 80.0,
                    "scored_n": 320,
                    "eligible": 330,
                    "glm_valid_n": 280,
                    "det_added_n": 30,
                    "or_resolved_valid_n": 10,
                }
            ],
            "common_questions": {
                "rows": [{"model": "gemini-3.5-flash-lite", "n": 50}],
            },
        },
    )

    st_stub = _StubStreamlit()
    dash.render_all_combined_section(st_stub, root=Path("."))

    assert len(st_stub.calls) == 1
    data, _ = st_stub.calls[0]
    assert isinstance(data, Styler)
    assert list(data.data.columns) == ["Rank", "Model", "Score %", "Mem-Risk Index", "Common Set Count"]
    assert data.data.iloc[0]["Common Set Count"] == 250
    assert data.data.iloc[0]["Mem-Risk Index"] == 1.0
    assert any(label.startswith("Details — gemini-3.5-flash-lite") for label, _ in st_stub.expanders)


def test_build_infra_heatmap_rows_flags_over_5_percent():
    models = [{"key": "m1", "name": "Model One"}, {"key": "m2", "name": "Model Two"}]
    gen_data = {
        "m1": {
            "merged": {
                **{f"q{i}": {"status": "success", "finish_reason": "stop"} for i in range(18)},
                "q18": {"status": "failed", "reason": "timeout"},
                "q19": {"status": "success", "finish_reason": "length"},
            }
        },
        "m2": {
            "merged": {f"q{i}": {"status": "success", "finish_reason": "stop"} for i in range(25)}
        },
    }
    glm_data = {
        "m1": {"by_q": {"q0": {"review_status": "judge_error"}}},
        "m2": {"by_q": {}},
    }

    rows = dash.build_infra_heatmap_rows(models, gen_data, glm_data)
    assert rows[0]["Failure Rate %"] == 10.0
    assert rows[0]["Alert"] == "🔴 >5%"
    assert rows[0]["Judge Errors"] == 1
    assert rows[0]["Truncated"] == 1
    assert rows[1]["Failure Rate %"] == 0.0
    assert rows[1]["Alert"] == "🟢 ≤5%"


def test_get_recent_model_failures_returns_last_10_sorted():
    merged = {
        f"q{i}": {
            "question_id": f"2024-maths-q{i}",
            "status": "failed" if i % 2 == 0 else "success",
            "finish_reason": "error" if i % 2 == 0 else "length",
            "reason": f"err-{i}" if i % 2 == 0 else None,
            "timestamp": f"2026-12-01T00:{i:02d}:00Z",
        }
        for i in range(15)
    }
    merged["ok"] = {"question_id": "2024-eng-q1", "status": "success", "finish_reason": "stop", "timestamp": "2026-12-02T00:00:00Z"}

    recent = dash.get_recent_model_failures(merged, limit=10)
    assert len(recent) == 10
    assert recent[0]["Question ID"] == "2024-maths-q14"
    assert recent[1]["Status"] == "truncated"
    assert recent[1]["Finish Reason"] == "length"


def test_build_config_correlation_rows():
    models = [{"key": "m1", "name": "Model One"}]
    gen_data = {
        "m1": {
            "runs": [
                {"reasoning_effort": "low", "thinking_level": None, "total_answers": 100, "failed_answers": 2, "truncated_answers": 1},
                {"reasoning_effort": "high", "thinking_level": None, "total_answers": 50, "failed_answers": 3, "truncated_answers": 7},
            ]
        }
    }
    rows = dash.build_config_correlation_rows(models, gen_data)
    by_setting = {r["Setting"]: r for r in rows}
    assert by_setting["reasoning:low"]["Failure Rate %"] == 3.0
    assert by_setting["reasoning:high"]["Failure Rate %"] == 20.0
    assert by_setting["reasoning:high"]["Truncation Rate %"] == 14.0


def test_grace_period_9_of_10_common_set_and_ledger_integrity():
    import cbse_leaderboard as cl

    models = [f"m{i}" for i in range(10)]
    qmaps = {m: {"q_all10": {}, "q_9of10": {}, "q_8of10": {}} for m in models}
    # m9 is missing q_9of10 and q_8of10; m8 is missing q_8of10
    del qmaps["m9"]["q_9of10"]
    del qmaps["m9"]["q_8of10"]
    del qmaps["m8"]["q_8of10"]

    common = cl.select_common_question_ids(qmaps, models, grace_period=True)
    assert common == {"q_all10", "q_9of10"}

    strict = cl.select_common_question_ids(qmaps, models, grace_period=False)
    assert strict == {"q_all10"}

    # Master Ledger totals remain strictly accurate to raw status counts
    ledger = {}
    for i, m in enumerate(models):
        ledger[f"{m}__2024-q1"] = {"model": m, "question_id": "2024-q1", "split": "main", "authoritative_validated": True}
        if i < 9:
            ledger[f"{m}__2024-q2"] = {"model": m, "question_id": "2024-q2", "split": "main", "provisional_valid": True}
        else:
            ledger[f"{m}__2024-q2"] = {"model": m, "question_id": "2024-q2", "split": "main", "provisional_manual_review": True}

    raw_counts, raw_total, _ = dash.compute_status_counts(ledger, split="main", grace_period=False)
    grace_counts, grace_total, _ = dash.compute_status_counts(ledger, split="main", grace_period=True)
    assert raw_counts == grace_counts
    assert raw_total == grace_total == 20
    assert raw_counts["provisional_manual_review"] == 1
    assert dash.compute_grace_common_qids(ledger, split="main", min_models=9) == {"2024-q1", "2024-q2"}


def test_memorization_index_and_conditional_formatting():
    # Insufficient questions -> None
    assert dash.compute_memorization_index(80.0, 50.0, main_n=100, heldout_n=5) is None
    # Moderate risk (<0.85) -> yellow
    idx_mod = dash.compute_memorization_index(80.0, 64.0, main_n=100, heldout_n=50)
    assert idx_mod == 0.8
    assert "#fef3c7" in dash._mem_risk_cell_style(idx_mod)
    # High risk (<0.70) -> red
    idx_high = dash.compute_memorization_index(80.0, 50.0, main_n=100, heldout_n=50)
    assert idx_high == 0.625
    assert "#fde8e8" in dash._mem_risk_cell_style(idx_high)
    # Low risk (>=0.85) -> green
    idx_ok = dash.compute_memorization_index(80.0, 76.0, main_n=100, heldout_n=50)
    assert idx_ok == 0.95
    assert "#ecfdf5" in dash._mem_risk_cell_style(idx_ok)


def test_build_cognitive_failure_clusters():
    models = [{"key": "m1", "name": "Model One"}, {"key": "m2", "name": "Model Two"}]
    glm_data = {
        "m1": {
            "by_q": {
                "q1": {"question_id": "q1", "counts_toward_performance": True, "awarded_marks": 1.0, "max_marks": 5.0},
                "q2": {"question_id": "q2", "counts_toward_performance": True, "awarded_marks": 4.0, "max_marks": 4.0},
            }
        },
        "m2": {
            "by_q": {
                "q1": {"question_id": "q1", "counts_toward_performance": True, "awarded_marks": 2.0, "max_marks": 5.0},
            }
        },
    }
    q_meta = {
        "q1": {"id": "q1", "type": "Case-based"},
        "q2": {"id": "q2", "type": "MCQ"},
    }
    clusters = dash.build_cognitive_failure_clusters(models, glm_data, q_meta)
    assert clusters[0]["Type"] == "Case-based"
    assert clusters[0]["Failures (awarded < max)"] == 2
    assert clusters[0]["Avg Score %"] == 30.0
    assert clusters[1]["Type"] == "MCQ"
    assert clusters[1]["Failures (awarded < max)"] == 0
