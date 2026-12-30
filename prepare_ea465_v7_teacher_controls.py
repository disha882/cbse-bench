"""Prepare an isolated, blinded teacher-validation set for NVIDIA V7 batches.

Offline only: reads the immutable V7 candidate manifest and official rubric
snapshot. It does not call a provider or write grade/pilot/quota records.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import auto_marker as marker
import ea465_live as live
import ea465_v7_batch5 as batch5
import production_v6 as prod

VERSION = "ea465_v7_nvidia_teacher_controls_20261221_v1"
OUTPUT = prod.ROOT / "data/teacher_validation" / VERSION
SPECS = [
    ("maths", "2025-maths-s6-q5", "meta-muse-ember"),
    ("maths", "2024-maths-s3-q11", "gpt-oss-20b"),
    ("maths", "2022-maths-s1-q6", "glm-4.7-flash"),
    ("maths", "2023-maths-s4-q29", "meta-muse-ember"),
    ("maths", "2024-maths-s5-q11", "gemini-3.5-flash-lite"),
    ("science", "2024-science-s1-q6", "minimax-m3.1-flash"),
    ("science", "2023-science-s6-q16", "gemma-4-26b"),
    ("science", "2022-science-s1-q4", "glm-4.7-flash"),
    ("science", "2023-science-s5-q23", "meta-muse-ember"),
    ("science", "2023-science-s4-q11", "minimax-m3.1-flash"),
    ("sst", "2023-sst-s1-q20", "meta-muse-ember"),
    ("sst", "2023-sst-s2-q9", "gpt-oss-20b"),
    ("sst", "2023-sst-s5-q22", "meta-muse-ember"),
    ("sst", "2023-sst-s5-q23", "meta-muse-ember"),
    ("sst", "2023-sst-s1-q18", "gemini-3.5-flash-lite"),
    ("english", "2022-english-s3-q5", "gemma-4-26b"),
    ("english", "2022-english-s4-q5", "gemma-4-26b"),
    ("english", "2022-english-s3-q4", "gemma-4-26b"),
    ("english", "2024-english-s4-q5", "gpt-oss-20b"),
    ("english", "2022-english-s2-q5", "gemma-4-26b"),
]


def prior_control_questions(release: live.Release) -> set[str]:
    old = json.loads(prod.checked(
        prod.ROOT / "data/controlled_answers_v5_verified.json", live.CONTROL_SHA))
    qids = {x["question_id"] for x in old}
    for path in (prod.ROOT / "data/teacher_validation/ea465_v7_human50_20261221_v1/teacher_sheet.jsonl",):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                qids.add(json.loads(line)["question_id"])
    qids.update(x["question_id"] for x in release.jobs["pilot"].values())
    return qids


def verified_candidate(release: live.Release, model: str, qid: str) -> tuple[dict[str, Any], dict[str, Any]]:
    row = release.selected.get((model, qid))
    if not row or row["split"] != "main":
        raise ValueError(f"candidate is not in the V7 main manifest: {model}/{qid}")
    identity = row["selected"]
    source = prod.ROOT / identity["source"]
    prod.checked(source.with_name("run_manifest.json"), identity["run_sha256"])
    lines = source.read_bytes().splitlines()
    candidate = json.loads(lines[identity["line"] - 1])
    if (prod.digest(candidate) != identity["row_sha256"]
            or candidate.get("question_id") != qid
            or candidate.get("model_id") != live.IDENTITIES[model][identity["provider"]]
            or prod.sha(candidate.get("answer", "").encode("utf-8")) != identity["answer_sha256"]
            or live.failure(candidate)):
        raise ValueError(f"candidate identity/hash/status failed V7 verification: {model}/{qid}")
    return candidate, identity


def partition_cases(cases: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Find a left-to-right 3–5 case partition using the real V7 prompt builder."""
    def fits(group: list[dict[str, Any]]) -> bool:
        try:
            batch = batch5.build_batch(_CaseRelease(group), "main", [x["pair_key"] for x in group])
        except batch5.TokenBudgetError:
            return False
        return batch["reserved_tokens"] <= live.LIMITS["tpm"]

    memo: dict[int, list[list[dict[str, Any]]] | None] = {}
    def solve(i: int) -> list[list[dict[str, Any]]] | None:
        if i == len(cases):
            return []
        if i in memo:
            return memo[i]
        for size in (5, 4, 3):
            group = cases[i:i + size]
            if len(group) != size or not fits(group):
                continue
            rest = solve(i + size)
            if rest is not None:
                memo[i] = [group, *rest]
                return memo[i]
        memo[i] = None
        return None
    result = solve(0)
    if result is None:
        raise ValueError("20 cases cannot fit adaptive 3–5 case batches within NVIDIA TPM envelope")
    return result


class _CaseRelease:
    """Small adapter lets the production batch builder measure exact prompts."""
    def __init__(self, entries: list[dict[str, Any]]):
        self.audit = type("AuditView", (), {"questions": {}, "schemes": {}})()
        self.jobs: dict[str, dict[str, Any]] = {"main": {}}
        self._candidates: dict[str, dict[str, Any]] = {}
        for entry in entries:
            key = entry["pair_key"]
            self.jobs["main"][key] = entry["job"]
            self.audit.questions[entry["job"]["question_id"]] = entry["question"]
            self.audit.schemes[entry["job"]["question_id"]] = entry["scheme"]
            self._candidates[key] = entry["candidate"]
    def prepare(self, phase: str, name: str):
        job = self.jobs[phase][name]
        return job, self._candidates[name], {}, 0


def build_artifacts(release: live.Release) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if len(SPECS) != 20 or len({qid for _, qid, _ in SPECS}) != 20:
        raise ValueError("control selection must contain exactly 20 unique questions")
    excluded = prior_control_questions(release)
    cases: list[dict[str, Any]] = []
    pair_keys: set[tuple[str, str]] = set()
    for index, (subject, qid, model) in enumerate(SPECS, 1):
        if qid in excluded:
            raise ValueError(f"control repeats an existing control question: {qid}")
        question = release.audit.questions.get(qid)
        scheme = release.audit.schemes.get(qid)
        if not question or not scheme or question.get("subject") != subject:
            raise ValueError(f"question/rubric subject mismatch: {qid}")
        if qid not in release.audit.ids["expanded"] or qid in release.audit.ids["heldout"]:
            raise ValueError(f"held-out or unpinned question in teacher control: {qid}")
        candidate, selected = verified_candidate(release, model, qid)
        pair_keys.add((model, qid))
        key = f"teacher-{index:02d}"
        job = {"question_id": qid, "model": model, "model_id": candidate["model_id"],
               "split": "main", "rubric_sha256": prod.digest(scheme),
               "candidate_sha256": prod.digest(candidate), "output_cap": 4096}
        cases.append({
            "eval_id": f"TV{index:02d}", "pair_key": key, "job": job,
            "question": question, "scheme": scheme, "candidate": candidate,
            "teacher_view": {
                "eval_id": f"TV{index:02d}", "subject": subject,
                "year": question.get("year"), "series": question.get("series"),
                "question_number": question.get("qno"), "question_type": question.get("type"),
                "question": question.get("question"), "max_marks": scheme["marks"],
                "official_marking_scheme": scheme.get("marking_scheme", []),
                "official_reference_answer": scheme.get("reference_answer", ""),
                "official_scheme_rule": scheme.get("scheme_rule", ""),
                "official_rules": scheme.get("rules", []),
                "accepts_other_relevant": scheme.get("accepts_other_relevant", False),
                "candidate_answer": candidate.get("answer", ""),
                "teacher_awarded_marks": None, "teacher_evidence_by_marking_point": [],
                "teacher_notes": "", "teacher_confidence": None,
                "question_sha256": prod.digest(question),
                "official_scheme_sha256": prod.digest(scheme),
                "candidate_answer_sha256": selected["answer_sha256"],
            },
            "provenance": {"question_id": qid, "model": model,
                           "model_id": candidate["model_id"], "provider": selected["provider"],
                           "provider_origin": selected.get("provider_origin"),
                           "source_path": selected["source"], "source_line": selected["line"],
                           "candidate_row_sha256": selected["row_sha256"],
                           "candidate_answer_sha256": selected["answer_sha256"],
                           "candidate_run_manifest_sha256": selected["run_sha256"],
                           "official_scheme_sha256": prod.digest(scheme)},
        })
    if len(pair_keys) != 20:
        raise ValueError("selected model-question identities must be unique")
    groups = partition_cases(cases)
    plan: list[dict[str, Any]] = []
    for number, group in enumerate(groups, 1):
        names = [x["pair_key"] for x in group]
        built = batch5.build_batch(_CaseRelease(group), "main", names)
        plan.append({"batch": number, "eval_ids": [x["eval_id"] for x in group],
                     "case_count": len(group), "prompt_sha256": built["binding"]["prompt_sha256"],
                     "input_token_reservation": built["binding"]["input_reservation"],
                     "adaptive_output_cap": built["binding"]["output_cap"],
                     "total_token_reservation": built["reserved_tokens"],
                     "tpm_limit": live.LIMITS["tpm"]})
    hidden = {
        x["eval_id"]: {"question_id": x["job"]["question_id"], "model": x["job"]["model"],
                       "pair_key": x["pair_key"], "split": "main",
                       "question_type": x["question"].get("type"),
                       "contains_internal_choice": any(bool(y.get("choice")) for y in x["scheme"].get("marking_scheme", [])),
                       "candidate_sha256": x["provenance"]["candidate_answer_sha256"],
                       "rubric_sha256": x["provenance"]["official_scheme_sha256"]}
        for x in cases
    }
    manifest = {
        "version": VERSION, "v7_snapshot": live.PIN,
        "batch_config_version": batch5.CONFIG_VERSION,
        "batch_config_sha256": batch5.CONFIG_SHA256,
        "count": 20, "subject_counts": {s: 5 for s in ("maths", "science", "sst", "english")},
        "heldout_count": 0, "duplicate_of_previous_controls": 0,
        "teacher_sheet_is_blinded": True,
        "no_expected_scores_or_prior_scores_in_teacher_sheet": True,
        "selection_identity_map": hidden,
        "batch_plan": plan,
        "nvidia_shared_quota_limits": dict(live.LIMITS),
        "quota_scope": "existing account-shared NVIDIA limiter; key changes do not create separate quota",
        "actual_prompt_estimation": batch5.CONFIG["prompt_token_reservation"],
        "teacher_label_policy": "teacher enters marks and verbatim candidate evidence; no existing label is changed",
        "output_is_separate_from_grades_and_pilots": True,
    }
    return cases, manifest


def write_artifacts(out: Path = OUTPUT) -> None:
    if out.exists():
        raise FileExistsError(f"refusing to overwrite teacher-control artifacts: {out}")
    release = live.Release()
    cases, manifest = build_artifacts(release)
    out.mkdir(parents=True, exist_ok=False)
    rows = [x["teacher_view"] for x in cases]
    with (out / "teacher_sheet.jsonl").open("x", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    with (out / "teacher_sheet.csv").open("x", encoding="utf-8-sig", newline="") as f:
        fields = ["eval_id", "subject", "year", "series", "question_number", "question_type",
                  "question", "max_marks", "official_marking_scheme", "official_reference_answer",
                  "official_scheme_rule", "official_rules", "candidate_answer", "teacher_awarded_marks",
                  "teacher_evidence_by_marking_point", "teacher_notes", "teacher_confidence"]
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v
                             for k, v in row.items()})
    (out / "selection_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "instructions.md").write_text(
        "# NVIDIA V7 teacher-validation controls\n\n"
        "Grade each answer independently using only the displayed question and official CBSE scheme. "
        "Enter a numeric score from 0 through the stated maximum. For each awarded mark, cite exact "
        "candidate wording in `teacher_evidence_by_marking_point`; for a point not earned, record why. "
        "Do not infer evidence from an omitted diagram or answer. For internal choices, identify which "
        "branch the student attempted and apply the paper's choice rule; if applicability is unclear, "
        "record uncertainty and request adjudication. Preserve the scheme's point values and note any "
        "scheme ambiguity instead of inventing a breakdown. Leave confidence as high, medium or low.\n\n"
        "This file intentionally omits model names, old judge marks, expected control labels and answer "
        "strata. The identity mapping is in `selection_manifest.json` and must remain with the coordinator.\n",
        encoding="utf-8")


if __name__ == "__main__":
    write_artifacts()
    print(OUTPUT)
