import json
import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from pathlib import Path

# --- Configuration ---
MASTER_LEDGER_PATH = Path("data/consolidated/verified_phase2/master_ledger.json")
MODEL_SUMMARY_PATH = Path("data/consolidated/verified_phase2/model_summary.json")
SUBJECT_SUMMARY_PATH = Path("data/consolidated/verified_phase2/subject_summary.json")

# --- Load Data ---
@st.cache_data
def load_master_ledger():
    with open(MASTER_LEDGER_PATH, encoding="utf-8") as f:
        data = json.load(f)
    return data["master_ledger"]

@st.cache_data
def load_model_summary():
    if MODEL_SUMMARY_PATH.exists():
        with open(MODEL_SUMMARY_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data.get("model_summary", {})
    return {}

@st.cache_data
def load_subject_summary():
    if SUBJECT_SUMMARY_PATH.exists():
        with open(SUBJECT_SUMMARY_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data.get("subject_summary", {})
    return {}

# --- Helpers ---
def status_badge(status):
    colors = {
        "authoritative_validated": "success",
        "provisional_valid": "info",
        "provisional_manual_review": "info",
        "manual_review": "warning",
        "historical_compatible_valid": "secondary",
        "historical_manual_review": "secondary",
        "failed_unresolved": "error",
        "missing_candidate": "error",
        "deferred": "warning",
        "unattempted": "disabled",
    }
    return f":{colors.get(status, 'gray')}: {status}"

# --- Page Configuration ---
st.set_page_config(page_title="CBSE-Bench Dashboard", page_icon="📊", layout="wide")

st.title("📊 CBSE-Bench Evaluation Dashboard")
st.caption("Master Ledger: 20,000 unique model-question pairs")

# --- Sidebar ---
st.sidebar.header("Filters")
all_models_sorted = sorted({k.split("__")[0] for k in ledger.keys()})
all_models_checkbox_key = "all_models_view"
selected_models = st.sidebar.multiselect(
    "Select Model(s)",
    options=all_models_sorted,
    default=all_models_sorted if st.sidebar.checkbox("All Models", key=all_models_checkbox_key) else (st.session_state.get("selected_models_for_dashboard", all_models_sorted[:3] if all_models_sorted else [])),
)
st.session_state["selected_models_for_dashboard"] = selected_models

# Use global ledger if "All Models" is selected, otherwise filtered ledger
if st.session_state.get(all_models_checkbox_key, False):
    display_ledger = ledger
    display_total_pairs = 20000
    filter_label = "All Models"
else:
    display_ledger = {k: v for k, v in ledger.items() if k.split("__")[0] in selected_models}
    display_total_pairs = len(display_ledger)
    filter_label = f"{len(selected_models)} models" if selected_models else "no models"

# Status categories with their display labels and colors
status_categories = [
    ("authoritative_validated", "Authoritative Validated", "#2ecc71"),
    ("provisional_valid", "Provisional Valid", "#3498db"),
    ("provisional_manual_review", "Provisional Manual Review", "#3498db"),
    ("manual_review", "Manual Review", "#e67e22"),
    ("historical_compatible_valid", "Historical Compatible Valid", "#95a5a6"),
    ("historical_manual_review", "Historical Manual Review", "#95a5a6"),
    ("failed_unresolved", "Failed Unresolved", "#e74c3c"),
    ("missing_candidate", "Missing Candidate", "#e74c3c"),
    ("deferred", "Deferred", "#f1c40f"),
    ("unattempted", "Unattempted", "#95a5a6"),
]

def status_badge(status):
    colors = {
        "authoritative_validated": "success",
        "provisional_valid": "info",
        "provisional_manual_review": "info",
        "manual_review": "warning",
        "historical_compatible_valid": "secondary",
        "historical_manual_review": "secondary",
        "failed_unresolved": "error",
        "missing_candidate": "error",
        "deferred": "warning",
        "unattempted": "disabled",
    }
    return f":{colors.get(status, 'gray')}: {status}"

# Compute counts for each status
status_counts = {}
for code, label, _ in status_categories:
    status_counts[code] = sum(1 for v in display_ledger.values() if v.get(code))

# --- KPI Row with dynamic columns and "All Models" toggle ---
st.markdown("### Overall Evaluation Progress")

# Total pairs metric - always first
c1, c2, c3 = st.columns(3)
with c1:
    st.metric("Total Pairs", f"{display_total_pairs:,}", help="Total unique model-question pairs")

# 10 status metrics in rows of 3
for i in range(0, len(status_categories), 3):
    row_categories = status_categories[i:i+3]
    cols = st.columns(3)
    for j, (code, label, color) in enumerate(row_categories):
        with cols[j]:
            count = status_counts[code]
            st.metric(label, f"{count:,}", help=f"Pairs with {label.lower()}")
st.markdown("### Overall Evaluation Progress")

# Model filter: "All Models" checkbox in sidebar
all_models_sorted = sorted({k.split("__")[0] for k in ledger.keys()})
all_models_checkbox_key = "all_models_view"
selected_models = st.sidebar.multiselect(
    "Select Model(s)",
    options=all_models_sorted,
    default=all_models_sorted if st.sidebar.checkbox("All Models", key=all_models_checkbox_key) else (st.session_state.get("selected_models_for_dashboard", all_models_sorted[:3] if all_models_sorted else [])),
)
st.session_state["selected_models_for_dashboard"] = selected_models

# Use global ledger if "All Models" is selected, otherwise filtered ledger
if st.session_state.get(all_models_checkbox_key, False):
    display_ledger = ledger
    display_total_pairs = 20000
    filter_label = "All Models"
else:
    display_ledger = {k: v for k, v in ledger.items() if k.split("__")[0] in selected_models}
    display_total_pairs = len(display_ledger)
    filter_label = f"{len(selected_models)} models" if selected_models else "no models"

# Status categories with their display labels and colors
status_categories = [
    ("authoritative_validated", "Authoritative Validated", "#2ecc71"),
    ("provisional_valid", "Provisional Valid", "#3498db"),
    ("provisional_manual_review", "Provisional Manual Review", "#3498db"),
    ("manual_review", "Manual Review", "#e67e22"),
    ("historical_compatible_valid", "Historical Compatible Valid", "#95a5a6"),
    ("historical_manual_review", "Historical Manual Review", "#95a5a6"),
    ("failed_unresolved", "Failed Unresolved", "#e74c3c"),
    ("missing_candidate", "Missing Candidate", "#e74c3c"),
    ("deferred", "Deferred", "#f1c40f"),
    ("unattempted", "Unattempted", "#95a5a6"),
]

def status_badge(status):
    colors = {
        "authoritative_validated": "success",
        "provisional_valid": "info",
        "provisional_manual_review": "info",
        "manual_review": "warning",
        "historical_compatible_valid": "secondary",
        "historical_manual_review": "secondary",
        "failed_unresolved": "error",
        "missing_candidate": "error",
        "deferred": "warning",
        "unattempted": "disabled",
    }
    return f":{colors.get(status, 'gray')}: {status}"

# Compute counts for each status
status_counts = {}
for code, label, _ in status_categories:
    status_counts[code] = sum(1 for v in display_ledger.values() if v.get(code))

# Layout: Total Pairs first, then 10 status metrics in rows of 3 using st.columns(3)
st.markdown("### Overall Evaluation Progress")

# Total pairs metric - always first
c1, c2, c3 = st.columns(3)
with c1:
    st.metric("Total Pairs", f"{display_total_pairs:,}", help="Total unique model-question pairs")

# 10 status metrics in rows of 3
for i in range(0, len(status_categories), 3):
    row_categories = status_categories[i:i+3]
    cols = st.columns(3)
    for j, (code, label, color) in enumerate(row_categories):
        with cols[j]:
            count = status_counts[code]
            st.metric(label, f"{count:,}", help=f"Pairs with {label.lower()}")

# --- Model Comparison ---
st.markdown("## 📊 Model Comparison")

if selected_model:
    model_data = []
    for model_name in selected_model:
        model_pairs = [k for k in filtered_ledger.keys() if k.split("__")[0] == model_name]
        if not model_pairs:
            continue

        md = {
            "model": model_name,
            "total_pairs": len(model_pairs),
            "auth_validated": sum(1 for k in model_pairs if filtered_ledger[k].get("authoritative_validated")),
            "provisional_valid": sum(1 for k in model_pairs if filtered_ledger[k].get("provisional_valid")),
            "provisional_manual_review": sum(1 for k in model_pairs if filtered_ledger[k].get("provisional_manual_review")),
            "manual_review": sum(1 for k in model_pairs if filtered_ledger[k].get("manual_review")),
            "historical_compatible_valid": sum(1 for k in model_pairs if filtered_ledger[k].get("historical_compatible_valid")),
            "historical_manual_review": sum(1 for k in model_pairs if filtered_ledger[k].get("historical_manual_review")),
            "failed_unresolved": sum(1 for k in model_pairs if filtered_ledger[k].get("failed_unresolved")),
            "missing_candidate": sum(1 for k in model_pairs if filtered_ledger[k].get("missing_candidate")),
            "deferred": sum(1 for k in model_pairs if filtered_ledger[k].get("deferred")),
            "unattempted": sum(1 for k in model_pairs if filtered_ledger[k].get("unattempted")),
        }
        model_data.append(md)

    if model_data:
        df = pd.DataFrame(model_data)

        fig = go.Figure()

        fig.add_trace(go.Bar(
            name="Authoritative Validated",
            x=df["model"],
            y=df["auth_validated"],
            marker_color="#2ecc71",
        ))
        fig.add_trace(go.Bar(
            name="Provisional Valid",
            x=df["model"],
            y=df["provisional_valid"],
            marker_color="#3498db",
        ))
        fig.add_trace(go.Bar(
            name="Provisional Manual Review",
            x=df["model"],
            y=df["provisional_manual_review"],
            marker_color="#3498db",
        ))
        fig.add_trace(go.Bar(
            name="Manual Review",
            x=df["model"],
            y=df["manual_review"],
            marker_color="#e67e22",
        ))
        fig.add_trace(go.Bar(
            name="Historical Compatible Valid",
            x=df["model"],
            y=df["historical_compatible_valid"],
            marker_color="#95a5a6",
        ))
        fig.add_trace(go.Bar(
            name="Historical Manual Review",
            x=df["model"],
            y=df["historical_manual_review"],
            marker_color="#95a5a6",
        ))
        fig.add_trace(go.Bar(
            name="Failed Unresolved",
            x=df["model"],
            y=df["failed_unresolved"],
            marker_color="#e74c3c",
        ))
        fig.add_trace(go.Bar(
            name="Missing Candidate",
            x=df["model"],
            y=df["missing_candidate"],
            marker_color="#e74c3c",
        ))
        fig.add_trace(go.Bar(
            name="Deferred",
            x=df["model"],
            y=df["deferred"],
            marker_color="#f1c40f",
        ))
        fig.add_trace(go.Bar(
            name="Failed/Unattempted",
            x=df["model"],
            y=[m["unattempted"] + m.get("failed_unresolved", 0) + m.get("missing_candidate", 0) for m in model_data],
            marker_color="#e74c3c",
        ))

        fig.update_layout(
            title="Evaluation Status by Model",
            barmode="stack",
            height=500,
            showlegend=True,
            margin=dict(l=50, r=50, t=50, b=50),
        )

        st.plotly_chart(fig, use_container_width=True)

        st.dataframe(
            df.rename(columns={
                "auth_validated": "Auth Validated",
                "provisional_valid": "Prov Valid",
                "provisional_manual_review": "Prov MR",
                "manual_review": "Manual Review",
                "historical_compatible_valid": "Hist Cmpt Valid",
                "historical_manual_review": "Hist MR",
                "failed_unresolved": "Failed Unresolved",
                "missing_candidate": "Missing Cand",
                "deferred": "Deferred",
                "unattempted": "Unattempted",
                "total_pairs": "Total Pairs",
            }),
            use_container_width=True,
            height=400,
        )

# --- Subject Analysis ---
st.markdown("## 📚 Subject-Wise Analysis")

def extract_subject(qid):
    parts = qid.split("-")
    if len(parts) >= 3:
        potential_subject = parts[1].lower()
        known = {"english", "maths", "science", "sst"}
        if potential_subject in known:
            return potential_subject
    return "unknown"

if selected_model:
    subject_data = {}
    for model_name in selected_model:
        model_pairs = [k for k in filtered_ledger.keys() if k.split("__")[0] == model_name]
        subject_counts = Counter()
        for k in model_pairs:
            qid = filtered_ledger[k]["question_id"]
            subj = extract_subject(qid)
            if subj != "unknown":
                subject_counts[subj] += 1

        if subject_counts:
            subject_data[model_name] = dict(Counter(subject_counts))

    if subject_data:
        fig = go.Figure()

        all_subjects = set()
        for model_data in subject_data.values():
            all_subjects.update(subject_data[model_name].keys())

        for model_name in selected_model:
            counts = subject_data.get(model_name, {})
            subjects = [s for s in all_subjects if s in counts]
            values = [counts.get(s, 0) for s in all_subjects]
            fig.add_trace(go.Bar(
                name=model_name,
                x=all_subjects,
                y=values,
                showlegend=True,
            ))

        fig.update_layout(
            title="Subject-Wise Evaluation Coverage",
            barmode="stack",
            height=500,
            showlegend=True,
            margin=dict(l=50, r=50, t=50, b=50),
            xaxis_tickangle=-45,
        )

        st.plotly_chart(fig, use_container_width=True)

    subject_rows = []
    for model_name in selected_model:
        counts = subject_data.get(model_name, {})
        total = sum(counts.values()) if counts else 0
        rows = {}
        for subj in ["english", "maths", "science", "sst"]:
            rows[subj] = counts.get(subj, 0)
        rows["total"] = sum(rows.values())
        rows["model"] = model_name
        rows["auth_validated"] = sum(1 for k in [k for k in filtered_ledger.keys() if k.split("__")[0] == model_name]
                                      if filtered_ledger[k].get("authoritative_validated"))
        rows["provisional"] = sum(1 for k in filtered_ledger.keys() if k.split("__")[0] == model_name
                                  if filtered_ledger[k].get("provisional"))
        subject_rows.append(rows)

    if subject_rows:
        df = pd.DataFrame(subject_rows)
        df_transposed = df.set_index("model").T
        st.dataframe(df_transposed, use_container_width=True)

# --- Footer ---
st.sidebar.markdown("---")
if st.session_state.get(all_models_checkbox_key, False):
    st.sidebar.caption(f"Pairs: {display_total_pairs:,} (All Models) / 20,000 total")
else:
    st.sidebar.caption(f"Pairs: {display_total_pairs:,} ({filter_label}) / 20,000 total")
st.sidebar.caption("Data source: data/consolidated/verified_phase2/master_ledger.json")
st.sidebar.caption("DO NOT make live API calls or modify evaluation files.")

if __name__ == "__main__":
    st.set_page_config(page_title="CBSE-Bench Dashboard", layout="wide")
    main()
