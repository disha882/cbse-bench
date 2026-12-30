"""CBSE-Bench Combined GLM Leaderboard Dashboard (PROVISIONAL, offline/read-only).

Run: streamlit run leaderboard_app.py
Refresh: click 'Refresh from saved evaluation records' (no API calls, no credential access).
"""
import json
import subprocess
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "data" / "leaderboard" / "v1" / "combined_glm_leaderboard.json"

st.set_page_config(page_title="CBSE-Bench Combined GLM Leaderboard (PROVISIONAL)", layout="wide")
st.title("CBSE-Bench Combined GLM Leaderboard — PROVISIONAL")
st.caption(
    "Reconciled GLM-judge evaluations (`z-ai/glm-5.3-flash`) across compatible verified providers. "
    "Deterministic auto-marker grades, 2026 held-out questions, and pilot/diagnostic fixtures are excluded."
)

if st.button("Refresh from saved evaluation records (offline, no API calls)"):
    with st.spinner("Recomputing from saved evaluation records..."):
        subprocess.run(
            [sys.executable, str(ROOT / "cbse_leaderboard.py"), "--combined-glm", "--refresh", "--root", str(ROOT)],
            check=True,
            capture_output=True,
        )
    st.success("Refreshed from saved evaluation records.")

if not CACHE.exists():
    with st.spinner("Building initial combined GLM view from saved evaluation records..."):
        subprocess.run(
            [sys.executable, str(ROOT / "cbse_leaderboard.py"), "--combined-glm", "--refresh", "--root", str(ROOT)],
            check=True,
            capture_output=True,
        )

data = json.loads(CACHE.read_text(encoding="utf-8"))
st.warning(f"**{data['status_label']}** (`v3_pilot_approval_status: {data['v3_pilot_approval_status']}`)")
st.caption(f"Last refresh: {data['generated_at']} | Scope: {data['scope']}")

tab_combined, tab_providers, tab_conflicts = st.tabs([
    "Combined GLM Leaderboard (PROVISIONAL)",
    "Separate Provider & Config Views",
    "Conflicts & Included/Excluded Counts",
])

with tab_combined:
    st.subheader("A. Combined Compatible GLM Leaderboard (Non-2026 Main, out of 1,670)")
    rows = []
    for m in data["models"]:
        rows.append({
            "Rank": m["rank"],
            "Model": m["model"],
            "Name": m["name"],
            "Scored": m["coverage"],
            "Marks": f"{m['marks']}/{m['possible']}",
            "Score %": m["pct"],
            "Provisional": m["provisional_n"],
            "Manual Review": m["manual_review_n"],
            "Failed": m["failed_n"],
            "Conflicts": m["conflict_n"],
            "By Provider": ", ".join(f"{k}:{v}" for k, v in m["by_provider"].items()) or "—",
            "By Configuration": ", ".join(f"{k}:{v}" for k, v in m["by_config"].items()) or "—",
        })
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    cq = data["common_questions"]
    st.subheader("B. Fair Common-Question Comparison (All 10 Models)")
    st.write(
        f"Compatible, non-conflicted, numerically graded GLM questions across **all 10 models**: "
        f"**{cq['count']}** questions."
    )
    st.caption(
        f"Grade provider breakdown in common set: {cq['grade_provider_counts']} | "
        f"Config breakdown: {cq['grade_config_counts']} | {cq['caveat']}"
    )
    if cq["count"] > 0:
        st.dataframe(pd.DataFrame(cq["rows"]), use_container_width=True, hide_index=True)
    else:
        st.info("No common questions graded across all 10 models yet.")

with tab_providers:
    sv = data["separate_views"]
    nv = sv["nvidia_and_beatapi"]["providers"]["nvidia"]
    ba = sv["nvidia_and_beatapi"]["providers"]["beatapi"]
    v2 = sv["vercel_v2_grouped"]
    inc = data["provider_accounting"]["included"]

    st.subheader("1. Vercel GLM Runs")
    st.write(
        f"- **Vercel V3 Provisional (`boundless_reasoning_low_v3_spans_v1` — INCLUDED in combined):** "
        f"valid={inc['vercel_v3_provisional'].get('included_valid', 0)}, "
        f"manual_review={inc['vercel_v3_provisional'].get('included_manual_review', 0)}, "
        f"failed={inc['vercel_v3_provisional'].get('included_failed', 0)}."
    )
    st.write(
        f"- **Vercel V2 Grouped (`{v2['config']}` — EXCLUDED from combined):** "
        f"valid={v2['valid_n']} ({v2['marks']}/{v2['possible']}, {v2['pct']}%), "
        f"manual_review={v2['manual_review_n']}, failed={v2['failed_n']}. "
        f"Reason: {v2['excluded_reason']}"
    )

    st.subheader("2. NVIDIA GLM Runs")
    st.caption(f"Provider: `nvidia` | Endpoint: `{nv['endpoint']}` | Judge: `{nv['judge_model']}`")
    for key, badge in (("v6_1", "INCLUDED (compatible V6.1)"), ("v4_v5", "EXCLUDED (incompatible V4/V5 ruleset)")):
        rs = nv["rulesets"][key]
        st.markdown(f"**{rs['label']} — {badge}**")
        nv_rows = [{
            "Model": m["model"],
            "Scored": m["coverage"],
            "Marks": f"{m['marks']}/{m['possible']}",
            "Score %": m["pct"],
            "Provisional": m["provisional_n"],
            "Manual Review": m["manual_review_n"],
            "Failed": m["failed_n"],
            "Conflicts": m["conflict_n"],
            "Configuration": ", ".join(m["configs"]) or "—",
        } for m in rs["models"]]
        st.dataframe(pd.DataFrame(nv_rows), use_container_width=True, hide_index=True)

    st.markdown("**NVIDIA V7 Controlled Pilot / Diagnostic (`evaluated_model_id == 'controlled'`, excluded from 10-model leaderboard)**")
    st.dataframe(pd.DataFrame(nv["controlled_runs"]), use_container_width=True, hide_index=True)

    st.subheader("3. BeatAPI GLM Runs")
    st.caption(f"Provider: `beatapi` | Endpoint: `{ba['endpoint']}` | Judge: `{ba['judge_model']}`")
    st.info(ba["note"])
    st.dataframe(pd.DataFrame(ba["controlled_runs"]), use_container_width=True, hide_index=True)

with tab_conflicts:
    pa = data["provider_accounting"]
    st.subheader("Included & Excluded Counts by Provider / Configuration")
    st.json(pa)

    st.subheader("Flagged Conflicts (Excluded from Combined Score)")
    conflicts = data["conflicts"]
    if not conflicts:
        st.write("No conflicting `(model, question_id)` grades detected.")
    else:
        st.warning(f"{len(conflicts)} `(model, question_id)` pairs are flagged and excluded from the combined score.")
        flat = [{
            "Model": c["model"],
            "Question ID": c["question_id"],
            "Reason": c["reason"],
            "Providers": ", ".join(c["providers"]),
            "Competing Records": " | ".join(
                f"{r['provider']}:{r['status']}(marks={r['awarded_marks']}, {r['scoring_method']}, {r['source']})"
                for r in c["records"]
            ),
        } for c in conflicts]
        st.dataframe(pd.DataFrame(flat), use_container_width=True, hide_index=True)
