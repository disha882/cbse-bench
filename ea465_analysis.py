"""Build offline EA-465 analysis deliverables from validated v6 grades."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

import aggregate_production_v6 as aggregation
import production_v6 as prod
from run_production_evaluation import MODELS


OUT = prod.ROOT / "data/results/ea465_analysis"
MODEL_KEYS = [key for key, _ in MODELS]


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_scored():
    ids, schemes, hashes = prod.dataset("scored")
    questions = {q["id"]: q for q in prod.rows(
        prod.checked(prod.RELEASE / "v6_scored/benchmark.jsonl", hashes["benchmark.jsonl"]))}
    plan = prod.recovery()
    recovery_index = prod.primary_index(plan)
    decisions = aggregation.mappings(plan, ids, schemes)
    prior_schemes_path = prod.ROOT / "data/benchmark/v2_scored/marking_schemes.jsonl"
    prior_schemes = {s["id"]: s for s in prod.rows(prod.checked(
        prior_schemes_path, "c3585a8fd8aa2d9eb28d5569316b0768eaaae29ec0a6778ad3258d4f52268e96"))}
    accepted, records, coverage = {}, {}, {}
    for model in MODEL_KEYS:
        old = aggregation.scores(prod.LEGACY / (model + "_initial") / "scores.jsonl", set(ids))
        new = aggregation.scores(prod.GRADES / "scored" / model / "scores.jsonl", set(ids))
        by_id = old | new
        accepted[model] = {}
        records[model] = {}
        for qid, grade in by_id.items():
            recovery_row = recovery_index.get((model, qid))
            is_valid = (prod.current_allowed(grade, schemes[qid], "scored", model, hashes, recovery_row)
                        if qid in new else aggregation.legacy_allowed(
                            grade, recovery_row, decisions, schemes[qid], prior_schemes.get(qid)))
            reason = None
            if not is_valid:
                reason = (recovery_row["correction_reason"] if recovery_row and qid not in new
                          else "Not a validated grade")
            records[model][qid] = {"grade": grade, "valid": is_valid, "reason": reason,
                                   "source": "new" if qid in new else "legacy"}
            if is_valid:
                accepted[model][qid] = grade
        coverage[model] = {
            "eligible": len(ids), "processed": len(by_id), "valid": len(accepted[model]),
            "excluded": len(by_id) - len(accepted[model]), "missing": len(ids) - len(by_id),
            "coverage_pct": round(len(accepted[model]) * 100 / len(ids), 2),
            "marks": round(sum(g["awarded_marks"] for g in accepted[model].values()), 2),
            "max_marks": round(sum(g["max_marks"] for g in accepted[model].values()), 2),
            "score_pct": (round(sum(g["awarded_marks"] for g in accepted[model].values()) * 100 /
                                 sum(g["max_marks"] for g in accepted[model].values()), 2)
                          if accepted[model] else None),
        }
    return ids, schemes, hashes, questions, accepted, records, coverage, plan


def _score_row(model, qids, grades, questions, field, value):
    selected = [q for q in qids if (questions[q].get(field) or "unknown") == value]
    marks = sum(grades[model][q]["awarded_marks"] for q in selected)
    maximum = sum(grades[model][q]["max_marks"] for q in selected)
    return {"model": model, "group": value, "n": len(selected),
            "marks": round(marks, 2), "max_marks": round(maximum, 2),
            "score_pct": round(marks * 100 / maximum, 2) if maximum else None}


def _descriptive_breakdown(model, grades, questions, field):
    groups = sorted({questions[q].get(field) or "unknown" for q in grades[model]})
    rows = []
    for group in groups:
        qids = {q for q in grades[model] if (questions[q].get(field) or "unknown") == group}
        rows.append(_score_row(model, qids, grades, questions, field, group))
    return rows


def _leaderboard(qids, cohort, grades, questions, field):
    groups = sorted({questions[q].get(field) or "unknown" for q in qids})
    rows = []
    for group in groups:
        per_model = [_score_row(model, qids, grades, questions, field, group) for model in cohort]
        per_model.sort(key=lambda row: (row["score_pct"] is None, -(row["score_pct"] or 0), row["model"]))
        for rank, row in enumerate(per_model, 1):
            rows.append({**row, "rank": rank, "inference_floor_met": row["n"] >= 15})
    return rows


def _common_mark_loss(qids, cohort, grades, questions):
    """Describe repeated partial/zero credit using only paired validated grades."""
    groups = defaultdict(lambda: {"pairs": 0, "loss_pairs": 0, "questions": set(),
                                  "models": set(), "loss_fraction_sum": 0.0})
    by_question = []
    for qid in sorted(qids):
        question = questions[qid]
        question_losses = []
        loss_fraction_sum = 0.0
        for model in cohort:
            grade = grades[model][qid]
            maximum = float(grade.get("max_marks") or 0)
            awarded = float(grade.get("awarded_marks") or 0)
            loss_fraction = max(0.0, maximum - awarded) / maximum if maximum > 0 else 0.0
            group = groups[(question.get("subject") or "unknown", question.get("type") or "unknown")]
            group["pairs"] += 1
            group["loss_fraction_sum"] += loss_fraction
            loss_fraction_sum += loss_fraction
            if loss_fraction > 0:
                group["loss_pairs"] += 1
                group["questions"].add(qid)
                group["models"].add(model)
                question_losses.append(model)
        by_question.append({
            "question_id": qid,
            "year": question.get("year"),
            "subject": question.get("subject") or "unknown",
            "type": question.get("type") or "unknown",
            "models_with_mark_loss": len(question_losses),
            "paired_models": len(cohort),
            "mean_awarded_pct": round(100 * (1 - loss_fraction_sum / len(cohort)), 2) if cohort else None,
            "models": question_losses,
        })
    patterns = []
    for (subject, qtype), group in groups.items():
        patterns.append({
            "subject": subject, "type": qtype,
            "common_questions": sum(1 for qid in qids
                                     if (questions[qid].get("subject") or "unknown") == subject
                                     and (questions[qid].get("type") or "unknown") == qtype),
            "question_model_pairs_with_mark_loss": group["loss_pairs"],
            "distinct_questions_with_mark_loss": len(group["questions"]),
            "models_affected": len(group["models"]),
            "mean_mark_loss_pct": round(100 * group["loss_fraction_sum"] / group["pairs"], 2)
                                  if group["pairs"] else None,
        })
    patterns.sort(key=lambda x: (-x["question_model_pairs_with_mark_loss"],
                                 -x["distinct_questions_with_mark_loss"], x["subject"], x["type"]))
    by_question.sort(key=lambda x: (-x["models_with_mark_loss"], x["mean_awarded_pct"], x["question_id"]))
    return patterns[:10], by_question[:10]


def build_report():
    ids, schemes, hashes, questions, grades, records, coverage, plan = load_scored()
    models_processed = [m for m in MODEL_KEYS if coverage[m]["processed"] == len(ids)]
    models_with_valid = [m for m in MODEL_KEYS if grades[m]]
    common_processed = set.intersection(*(set(grades[m]) for m in models_processed)) if models_processed else set()
    common_evaluated = set.intersection(*(set(grades[m]) for m in models_with_valid)) if models_with_valid else set()
    common_all = set.intersection(*(set(grades[m]) for m in MODEL_KEYS)) if MODEL_KEYS else set()

    failure_counts = Counter()
    failure_rows = defaultdict(list)
    model_failure_status = Counter()
    pattern_groups = defaultdict(lambda: {"records": 0, "questions": set(), "models": set()})
    for model in MODEL_KEYS:
        for qid, entry in records[model].items():
            if entry["valid"]:
                continue
            failure_counts[qid] += 1
            failure_rows[qid].append({"model": model,
                                      "status": entry["grade"].get("review_status") or "unknown",
                                      "reason": entry["reason"]})
            status = entry["grade"].get("review_status") or "unknown"
            model_failure_status[status] += 1
            pattern_key = (entry["reason"], questions[qid].get("subject") or "unknown",
                           questions[qid].get("type") or "unknown", status)
            pattern_groups[pattern_key]["records"] += 1
            pattern_groups[pattern_key]["questions"].add(qid)
            pattern_groups[pattern_key]["models"].add(model)
    top_patterns = []
    for (reason, subject, qtype, status), group in sorted(
            pattern_groups.items(), key=lambda item: (-item[1]["records"], item[0]))[:10]:
        top_patterns.append({"pattern": reason, "subject": subject, "type": qtype,
                             "grade_status": status, "excluded_records": group["records"],
                             "distinct_questions": len(group["questions"]),
                             "models_affected": len(group["models"])})
    patterns = []
    for qid, failures in sorted(failure_rows.items(), key=lambda item: (-len(item[1]), item[0]))[:10]:
        reason_counts = Counter(x["reason"] for x in failures)
        patterns.append({"question_id": qid, "subject": questions[qid].get("subject") or "unknown",
                         "type": questions[qid].get("type") or "unknown",
                         "year": questions[qid].get("year"), "models_with_grade": len(records_by_qid(records, qid)),
                         "models_excluded": len(failures), "status_counts": dict(Counter(
                             x["status"] for x in failures)),
                         "top_exclusion_reason": reason_counts.most_common(1)[0][0],
                         "reason_counts": dict(reason_counts)})

    subject_leaderboard = _leaderboard(common_processed, models_processed, grades, questions, "subject")
    type_leaderboard = _leaderboard(common_processed, models_processed, grades, questions, "type")
    mark_loss_patterns, common_loss_questions = _common_mark_loss(
        common_processed, models_processed, grades, questions)
    eligible_by_subject = dict(Counter(questions[q].get("subject") or "unknown" for q in ids))
    eligible_by_type = dict(Counter(questions[q].get("type") or "unknown" for q in ids))

    heldout_ids, heldout_schemes, heldout_hashes = prod.dataset("heldout")
    heldout_dir = prod.GRADES / "heldout"
    heldout_rows = {}
    for model in MODEL_KEYS:
        path = heldout_dir / model / "scores.jsonl"
        held_grades = aggregation.scores(path, set(heldout_ids))
        held_valid = [g for q, g in held_grades.items() if prod.current_allowed(
            g, heldout_schemes[q], "heldout", model, heldout_hashes, None)]
        held_marks = sum(g["awarded_marks"] for g in held_valid)
        held_max = sum(g["max_marks"] for g in held_valid)
        heldout_rows[model] = {"eligible": len(heldout_ids), "processed": len(held_grades),
                               "valid": len(held_valid), "excluded": len(held_grades) - len(held_valid),
                               "missing": len(heldout_ids) - len(held_grades),
                               "score_pct": round(held_marks * 100 / held_max, 2) if held_max else None}
    heldout_valid_ids = {}
    for model in MODEL_KEYS:
        path = heldout_dir / model / "scores.jsonl"
        held_grades = aggregation.scores(path, set(heldout_ids))
        heldout_valid_ids[model] = {q for q, g in held_grades.items() if prod.current_allowed(
            g, heldout_schemes[q], "heldout", model, heldout_hashes, None)}

    report = {
        "status": "PRELIMINARY",
        "as_of": "2026-12-19",
        "dataset": prod.VERSION,
        "judge": prod.JUDGE,
        "hashes": hashes,
        "eligible_subject": eligible_by_subject,
        "eligible_type": eligible_by_type,
        "coverage": coverage,
        "paired_cohort": {"models": models_processed, "common_valid_questions": len(common_processed),
                           "all_evaluated_models": models_with_valid,
                           "common_valid_across_evaluated_models": len(common_evaluated),
                           "common_valid_across_all_10": len(common_all)},
        "subject_leaderboard_common_subset": subject_leaderboard,
        "question_type_leaderboard_common_subset": type_leaderboard,
        "subject_by_model_descriptive": {m: _descriptive_breakdown(m, grades, questions, "subject")
                                         for m in MODEL_KEYS},
        "question_type_by_model_descriptive": {m: _descriptive_breakdown(m, grades, questions, "type")
                                              for m in MODEL_KEYS},
        "top_10_excluded_grade_questions": patterns,
        "top_10_exclusion_patterns": top_patterns,
        "top_10_validated_mark_loss_patterns": mark_loss_patterns,
        "top_10_validated_mark_loss_questions": common_loss_questions,
        "invalid_status_counts": dict(model_failure_status),
        "older_vs_2026": {
            "older_phase": {m: {"eligible": coverage[m]["eligible"],
                                 "processed": coverage[m]["processed"],
                                 "valid": coverage[m]["valid"],
                                 "score_pct": coverage[m]["score_pct"]} for m in MODEL_KEYS},
            "heldout_phase": heldout_rows,
            "heldout_eligible_total": len(heldout_ids),
            "heldout_dataset_hashes": heldout_hashes,
            "historical_heldout_quarantined": sum(bool(row["heldout"]) for row in plan),
            "paired_valid_questions_per_model": {
                m: len(set(grades[m]) & heldout_valid_ids[m]) for m in MODEL_KEYS},
            "score_differences_estimable": False,
            "comparison_status": "NOT_ESTIMABLE_NO_VALIDATED_HELDOUT_GRADES",
        },
        "methodology": [
            "Only production_v6 validated grades are scored; invalid and missing grades are not zero marks.",
            "The paired subject/type leaderboards use the same question IDs valid for every fully processed model.",
            "Common mark-loss patterns use validated grades only and the same paired question/model outcomes as the leaderboards.",
            "A mark loss means awarded marks are below the recorded maximum; it is not a semantic error diagnosis.",
            "Model-specific profiles and coverage are descriptive because valid question subsets differ.",
            "Subgroups with n < 15 are descriptive only; no significance tests or causal claims are made.",
            "2026 held-out scores are unavailable, so older-versus-held-out score differences are not estimable.",
            "Score differences alone cannot establish memorisation.",
        ],
    }
    return report


def records_by_qid(records, qid):
    return [model for model in records if qid in records[model]]


def _table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    out.extend("| " + " | ".join(str(x) for x in row) + " |" for row in rows)
    return "\n".join(out)


def render_markdown(r):
    artifact_stem = r.get("artifact_stem", f"ea465_analysis_{r['as_of']}")
    out = [
        "# EA-465 Analysis Deliverables",
        "",
        f"**Status: {r['status']}** · as of {r['as_of']} · dataset `{r['dataset']}` · judge `{r['judge']}`.",
        "",
        "These are preliminary analyses of validated grades. Missing grades are coverage gaps, not zero marks.",
        "",
        "## 1–2. Subject and question-type leaderboards",
        "",
        f"The comparable cohort is the {len(r['paired_cohort']['models'])} models with complete processing coverage: "
        f"{', '.join(r['paired_cohort']['models'])}. All use the same {r['paired_cohort']['common_valid_questions']} valid question IDs. "
        "Scores are marks-weighted percentages on that shared subset; ranks are descriptive, not significance claims. ",
        f"The 8-model intersection is n={r['paired_cohort']['common_valid_across_evaluated_models']}; "
        f"the 10-model intersection is n={r['paired_cohort']['common_valid_across_all_10']}.",
        "",
        "### Subject-wise (paired common subset)",
        "",
        _table(["Subject", "Rank", "Model", "Common n", "Marks %", "Inference floor"], [
            [x["group"], x["rank"], x["model"], x["n"], x["score_pct"],
             "n≥15" if x["inference_floor_met"] else "descriptive"]
            for x in r["subject_leaderboard_common_subset"]]),
        "",
        "### Question-type-wise (paired common subset)",
        "",
        _table(["Type", "Rank", "Model", "Common n", "Marks %", "Inference floor"], [
            [x["group"], x["rank"], x["model"], x["n"], x["score_pct"],
             "n≥15" if x["inference_floor_met"] else "descriptive"]
            for x in r["question_type_leaderboard_common_subset"]]),
        "",
        "Model-specific subject/type profiles for all ten models are in the companion JSON. Those use each model’s own validated subset and should not be rank-compared.",
        "",
        "## 3. Top ten recurring question-level mark-loss patterns",
        "",
        f"Patterns use only validated grades for the same {r['paired_cohort']['common_valid_questions']} questions across the {len(r['paired_cohort']['models'])}-model complete-processing cohort. A mark loss is awarded marks below the recorded maximum; it is not a semantic diagnosis.",
        "",
        _table(["Subject", "Type", "Common questions", "Question-model pairs losing marks", "Questions affected", "Models affected", "Mean mark loss %"], [
            [x["subject"], x["type"], x["common_questions"],
             x["question_model_pairs_with_mark_loss"], x["distinct_questions_with_mark_loss"],
             x["models_affected"], x["mean_mark_loss_pct"]]
            for x in r["top_10_validated_mark_loss_patterns"]]),
        "",
        "Most commonly under-scored question IDs in that same paired subset:",
        "",
        _table(["Question", "Year", "Subject", "Type", "Models losing marks", "Paired models", "Mean awarded %"], [
            [x["question_id"], x["year"], x["subject"], x["type"],
             x["models_with_mark_loss"], x["paired_models"], x["mean_awarded_pct"]]
            for x in r["top_10_validated_mark_loss_questions"]]),
        "",
        "Excluded-grade validation reasons remain in the JSON companion under `top_10_exclusion_patterns` and `top_10_excluded_grade_questions`; these describe evaluation-record quality, not model answer failures.",
        "",
        "## 4. Older papers versus 2026 held-out",
        "",
        f"The older scored subset contains {r['coverage'][MODEL_KEYS[0]]['eligible']} eligible questions (2022-2025). The verified 2026 held-out set contains {r['older_vs_2026']['heldout_eligible_total']} eligible questions.",
        f"Validated held-out grades currently total {sum(x['valid'] for x in r['older_vs_2026']['heldout_phase'].values())}. No older-versus-held-out score comparison is made without validated held-out grades and a comparable subject/type subset. Earlier held-out records remain excluded unless validated against the current release. Score differences alone would not prove memorisation.",
        "",
        "### Older scored results and held-out coverage",
        "",
        _table(["Model", "Older eligible", "Older valid", "Older marks %", "2026 eligible", "2026 valid", "2026 missing"], [
            [m, r["older_vs_2026"]["older_phase"][m]["eligible"],
             r["older_vs_2026"]["older_phase"][m]["valid"],
             r["older_vs_2026"]["older_phase"][m]["score_pct"],
             r["older_vs_2026"]["heldout_phase"][m]["eligible"],
             r["older_vs_2026"]["heldout_phase"][m]["valid"],
             r["older_vs_2026"]["heldout_phase"][m]["missing"]] for m in MODEL_KEYS]),
        "",
        "## 5. Evaluation coverage and missing data",
        "",
        _table(["Model", "Eligible", "Processed", "Valid", "Excluded", "Missing", "Valid coverage %", "Marks % on valid"], [
            [m, *(r["coverage"][m][k] for k in ("eligible", "processed", "valid", "excluded", "missing", "coverage_pct", "score_pct"))]
            for m in MODEL_KEYS]),
        "",
        f"Totals: {sum(x['eligible'] for x in r['coverage'].values())} eligible model-question slots; "
        f"{sum(x['processed'] for x in r['coverage'].values())} processed, "
        f"{sum(x['valid'] for x in r['coverage'].values())} valid, "
        f"{sum(x['excluded'] for x in r['coverage'].values())} excluded, "
        f"{sum(x['missing'] for x in r['coverage'].values())} missing. Invalid status counts: "
        + ", ".join(f"{k}: {v}" for k,v in sorted(r["invalid_status_counts"].items())) + " excluded-record status counts.",
        "",
        "## 6. Methodology and limitations",
        "",
        "- Input benchmark and marking-scheme hashes are pinned in the JSON companion. Scored population: 487 older questions; held-out population: 330 questions from 2026.",
        "- Grade inclusion follows `aggregate_production_v6`: current grades require production provenance and `current_allowed`; legacy grades require the recovery plan, verified batch mapping where applicable, and compatible historical marking schemes.",
        "- Marks percentages use only validated grades and their recorded maximum marks. Coverage distinguishes valid, excluded, and missing records. Missing grades never enter score numerators or denominators.",
        "- Paired leaderboards use identical valid question IDs for the five models with complete processing coverage. Other model profiles use differing subsets and are descriptive only. Subgroups under 15 are descriptive; no inferential tests were run.",
        "- The scored older phase is a subset of the full 1,670 main questions. Held-out scores are included only when current-release validation passes; historical records that fail validation remain excluded.",
        "- Coverage is incomplete, so these results are PRELIMINARY, not final leaderboard results. The available scores cannot establish memorisation, causal effects, or generalisation beyond the sampled questions.",
        "",
        "## Artifacts",
        "",
        f"- `{artifact_stem}.json` - complete tables and counts, including descriptive profiles for all models.",
        f"- `{artifact_stem}.md` - this report.",
    ]
    return "\n".join(out) + "\n"


def main():
    report = build_report()
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = "2026-12-19"
    json_path = OUT / f"ea465_analysis_{stamp}.json"
    md_path = OUT / f"ea465_analysis_{stamp}.md"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
                         encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    print(md_path)
    print(json_path)
    print("paired cohort", report["paired_cohort"])
    print("coverage", {k: (v["processed"], v["valid"], v["missing"]) for k,v in report["coverage"].items()})


if __name__ == "__main__":
    main()
