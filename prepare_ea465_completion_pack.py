"""Prepare offline EA-465 completion artifacts without changing V7 inputs."""
from __future__ import annotations
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

import ea465_candidates as candidates
import ea465_live as live
import production_v6 as prod

PIN = live.PIN
VERSION = "20261221_v1"
RECOVERY = prod.ROOT / "data/recovery" / f"ea465_v7_missing_candidates_{VERSION}"
LEADERBOARD = prod.ROOT / "data/results/ea465_v7" / f"common_main_186_{VERSION}"
TEACHER = prod.ROOT / "data/teacher_validation" / f"ea465_v7_human50_{VERSION}"
MODEL_ROUTES = {
    "gemini-3.5-flash-lite": ("gemini", "gemini-3.5-flash-lite", "GEMINI_API_KEY", "data/quota_state.json"),
    "gemma-4-26b": ("gemini", "gemma-4-26b-a4b-it", "GEMINI_API_KEY", "data/quota_state.json"),
    "glm-4.7-flash": ("cloudflare", "@cf/zai-org/glm-4.7-flash", "CLOUDFLARE_API_TOKEN", "data/quota_state.json"),
    "gpt-oss-120b": ("groq", "openai/gpt-oss-120b", "GROQ_API_KEY", "data/quota_state_groq.json"),
    "gpt-oss-20b": ("groq", "openai/gpt-oss-20b", "GROQ_API_KEY", "data/quota_state_groq.json"),
    "minimax-m3.1-flash": ("nvidia", "minimaxai/minimax-m3.1-flash", "NVIDIA_API_KEY", "data/quota_state_nvidia.json"),
    "mistral-small-3.1": ("cloudflare", "@cf/mistralai/mistral-small-3.1-24b-instruct", "CLOUDFLARE_API_TOKEN", "data/quota_state.json"),
    "nemotron-lightning": ("nvidia", "nvidia/nemotron-3.5-lightning-30b-a3b", "NVIDIA_API_KEY", "data/quota_state_nvidia.json"),
}


def encode(rows):
    return b"".join((json.dumps(x, ensure_ascii=False, sort_keys=True) + "\n").encode() for x in rows)


def write_new(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as out:
            out.write(data)
    except FileExistsError:
        if path.read_bytes() != data:
            raise ValueError(f"Refusing to overwrite non-identical artifact: {path}")


def pystr(s):
    return '"' + str(s).replace('"', '`"') + '"'


def command_for(model, split, qids, resume=False):
    provider, model_id, key_env, quota_file = MODEL_ROUTES[model]
    benchmark = RECOVERY / "benchmarks" / f"{model}__{split}.jsonl"
    out = prod.ROOT / "data/runs/ea465_v7_candidate_recovery" / VERSION / model / split
    args = ["python -B run_model.py", "--provider", provider, "--model", pystr(model_id),
            "--benchmark", pystr(benchmark.relative_to(prod.ROOT).as_posix()),
            "--out-dir", pystr(out.relative_to(prod.ROOT).as_posix()),
            "--resume", "--max-output-tokens 4096", "--temperature 0.0",
            "--max-retries 2", "--sleep 5", "--zero-budget",
            "--quota-state", pystr(quota_file)]
    if split == "heldout":
        args.append("--include-heldout")
    if provider == "cloudflare":
        args.append("--confirm-workers-free")
    else:
        args.append("--confirm-free-tier")
    if provider == "groq":
        args.append("--rpm 5 --tpm 8000 --rpd 100 --tpd 200000")
    elif provider == "nvidia":
        # GLM 5.3 Flash intended free-tier configuration.
        args.append("--rpm 30 --tpm 6000 --rpd 1000 --tpd 6000000")
    elif provider == "gemini":
        # Conservative local ceiling; the provider still enforces the actual account tier.
        args.append("--rpm 1 --tpm 8192 --rpd 10 --tpd 20000")
    if resume:
        args.extend(["--retry-failed", "--retry-truncated"])
    return " ".join(args)


def build():
    release = live.Release()
    root = candidates.ROOT / PIN
    summary = release.summary
    ledgers = {}
    for split in ("main", "heldout"):
        ledgers[split] = [json.loads(line) for line in prod.checked(
            root / split / "ledger.jsonl", summary["files"][split + "/ledger.jsonl"]).decode().splitlines()]
    missing = [r for split in ledgers for r in ledgers[split] if r["status"] == "missing_candidate"]
    if len(missing) != 291:
        raise ValueError(f"Pinned V7 missing-candidate count changed: {len(missing)}")

    # Reconstruct model-safe benchmark rows from the verified V6 release.
    qids_by_split = {"main": release.audit.ids["expanded"], "heldout": release.audit.ids["heldout"]}
    questions = {split: {q: release.audit.questions[q] for q in qids}
                 for split, qids in qids_by_split.items()}
    grouped = defaultdict(list)
    for row in missing:
        grouped[row["model"], row["split"]].append(row["question_id"])
    route_manifest, command_lines = [], ["# EA-465 V7 missing-candidate generation", "",
        "Free-tier precondition: confirm each provider account is actually on its free tier with billing disabled/free-plan enforcement. Do not use paid fallback.",
        "First pass: run the command as written. Resume after interruption with the same command plus `--retry-failed --retry-truncated` (only this new recovery output is touched).",
        "Recovered answers remain an isolated overlay until candidate reconciliation creates a new versioned manifest; do not edit the pinned V7 manifest.", ""]
    for (model, split), qids in sorted(grouped.items()):
        qids = sorted(qids)
        bench = RECOVERY / "benchmarks" / f"{model}__{split}.jsonl"
        write_new(bench, encode(questions[split][q] for q in qids))
        route = MODEL_ROUTES[model]
        first = command_for(model, split, qids, False)
        resume = command_for(model, split, qids, True)
        route_manifest.append(dict(model_key=model, provider=route[0], model_id=route[1], split=split,
            question_ids=qids, count=len(qids), benchmark=bench.relative_to(prod.ROOT).as_posix(),
            benchmark_sha256=prod.sha(bench.read_bytes()), output_dir=(prod.ROOT / "data/runs/ea465_v7_candidate_recovery" / VERSION / model / split).relative_to(prod.ROOT).as_posix(),
            first_pass_command=first, retry_resume_command=resume, quota_state=route[3]))
        command_lines += [f"## {model} / {split} ({len(qids)})", "", "First pass:", "```powershell", first, "```", "", "Resume failed/truncated only:", "```powershell", resume, "```", ""]
    missing_counts = Counter((r["model"], r["split"]) for r in missing)
    recovery_manifest = dict(version=VERSION, v7_pin=PIN, source="pinned V7 missing_candidate ledger",
        total=len(missing), by_model_split={f"{m}|{s}": n for (m, s), n in sorted(missing_counts.items())},
        runs=route_manifest, note="Outputs are candidate recovery sources only; new V7 candidate reconciliation is required before grading.")
    write_new(RECOVERY / "recovery_manifest.json", json.dumps(recovery_manifest, indent=2, ensure_ascii=False).encode())
    write_new(RECOVERY / "commands.md", "\n".join(command_lines).encode())

    # Common main-only validated subset; never merge 2026 held-out records.
    by_model = defaultdict(list)
    for row in ledgers["main"]:
        by_model[row["model"]].append(row)
    models = sorted(by_model)
    common = set.intersection(*[{x["question_id"] for x in by_model[m] if x["status"] == "valid"}
                                for m in models])
    rows = []
    for model in models:
        grades = {x["question_id"]: x for x in by_model[model] if x["status"] == "valid"}
        earned = sum(grades[q]["marks"] for q in common)
        maximum = sum(grades[q]["max_marks"] for q in common)
        rows.append(dict(model=model, common_questions=len(common), earned_marks=earned,
                         denominator=maximum, percent=round(100 * earned / maximum, 4)))
    rows.sort(key=lambda x: (-x["percent"], x["model"]))
    for rank, row in enumerate(rows, 1): row["provisional_rank"] = rank
    question_mix = Counter((release.audit.questions[q]["subject"], release.audit.questions[q]["type"])
                           for q in common)
    board = dict(version=VERSION, v7_pin=PIN, phase="main only", common_question_count=len(common),
        question_ids=sorted(common), models=rows, composition={f"{s}|{t}": n for (s,t),n in sorted(question_mix.items())},
        caveat="Provisional comparison only: 186 shared one-mark objective questions (MCQ/assertion-reason), no English or subjective items. Not the full benchmark leaderboard.")
    write_new(LEADERBOARD / "manifest.json", json.dumps(board, indent=2, ensure_ascii=False).encode())
    with (LEADERBOARD / "leaderboard.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["provisional_rank", "model", "earned_marks", "denominator", "percent", "common_questions"])
        w.writeheader(); w.writerows(rows)

    # Teacher pack: 48 main model answers (balanced across models/statuses) + 2 disputed controls.
    candidate_path = release.manifest
    candidate_rows = [json.loads(line) for line in prod.checked(candidate_path, release.sha).decode().splitlines()]
    candidate_index = {(x["model"], x["question_id"]): x for x in candidate_rows}
    ledger_by = {(x["model"], x["question_id"]): x for x in ledgers["main"]}
    source_cache = {}
    def answer_for(model, qid):
        selected = candidate_index[model, qid]["selected"]
        if not selected: raise ValueError(f"No candidate for teacher sample: {model}/{qid}")
        path = prod.ROOT / selected["source"]
        if path not in source_cache: source_cache[path] = path.read_bytes().splitlines()
        answer = json.loads(source_cache[path][selected["line"] - 1])
        if (prod.digest(answer) != selected["row_sha256"] or
            prod.sha(answer["answer"].encode()) != selected["answer_sha256"] or
            answer["model_id"] != selected["model_id"]):
            raise ValueError("Candidate identity/hash failed during teacher pack preparation")
        return answer, selected
    sample = []
    identity = {}
    subjects = ("maths", "science", "sst", "english")
    ordered_models = sorted(models)
    for idx, model in enumerate(ordered_models):
        target = 4 if idx >= 8 else 5
        valid_n = 2 if target == 4 else 3
        chosen = []
        for status, count in (("valid", valid_n), ("manual_review", target-valid_n)):
            pool = [r for r in by_model[model] if r["status"] == status and
                    r["question_id"] not in {"2022-maths-s3-q12", "2023-maths-s1-q32"}]
            used_subjects = set()
            for _ in range(count):
                choices = [r for r in pool if r["question_id"] not in {x["question_id"] for x in chosen}]
                if not choices: raise ValueError(f"Insufficient {status} teacher examples for {model}")
                choices.sort(key=lambda r: (r["question_id"] in common,
                    r["question_id"] in {x["question_id"] for x in chosen},
                    hashlib.sha256((model+r["question_id"]+status).encode()).hexdigest()))
                # Prefer a subject not already sampled for this status.
                choices.sort(key=lambda r: (release.audit.questions[r["question_id"]]["subject"] in used_subjects,
                    hashlib.sha256((model+r["question_id"]+status).encode()).hexdigest()))
                pick = choices[0]; chosen.append(pick)
                used_subjects.add(release.audit.questions[pick["question_id"]]["subject"])
        for row in chosen:
            qid = row["question_id"]; q = release.audit.questions[qid]; scheme = release.audit.schemes[qid]
            answer, selected = answer_for(model, qid)
            hid = f"H{len(sample)+1:03d}"
            sample.append(dict(eval_id=hid, question_id=qid, split="main", subject=q["subject"],
                year=q["year"], series=q["series"], type=q["type"], max_marks=scheme["marks"],
                question=q["question"], candidate_answer=answer["answer"], marking_scheme=scheme["marking_scheme"],
                rules=scheme.get("rules", []), accepts_other_relevant=scheme.get("accepts_other_relevant", False),
                answer_sha256=selected["answer_sha256"], rubric_sha256=prod.digest(scheme),
                teacher_awarded_marks=None, teacher_notes=""))
            identity[hid] = dict(model=model, status=row["status"], previous_v7_marks=row.get("marks"),
                                source=selected["source"], candidate_row_sha256=selected["row_sha256"])

    control_path = prod.ROOT / "data/controlled_answers_v5_verified.json"
    control_sha = "2b367d74e15eee00f2feaa6876a403f58a5de7d95a4d21ebf8cf837318d65ee3"
    controls = json.loads(prod.checked(control_path, control_sha))
    for qid, hid in (("2022-maths-s3-q12", "H049"), ("2023-maths-s1-q32", "H050")):
        control = next(x for x in controls if x["question_id"] == qid and x["case_id"].endswith("__full_correct"))
        q = release.audit.questions[qid]; scheme = release.audit.schemes[qid]
        sample.append(dict(eval_id=hid, question_id=qid, split="main", subject=q["subject"],
            year=q["year"], series=q["series"], type=q["type"], max_marks=scheme["marks"],
            question=q["question"], candidate_answer=control["model_answer"],
            marking_scheme=scheme["marking_scheme"], rules=scheme.get("rules", []),
            accepts_other_relevant=scheme.get("accepts_other_relevant", False),
            answer_sha256=prod.sha(control["model_answer"].encode()), rubric_sha256=prod.digest(scheme),
            teacher_awarded_marks=None, teacher_notes=""))
        identity[hid] = dict(source="verified control", control_case=control["case_id"],
            label_status=control["label_status"], expected_marks=control["expected_marks"])
    if len(sample) != 50 or len({x["eval_id"] for x in sample}) != 50:
        raise ValueError("Teacher sample is not exactly 50 unique entries")
    write_new(TEACHER / "teacher_sheet.jsonl", encode(sample))
    write_new(TEACHER / "identity_and_prior_status.json", json.dumps(identity, indent=2, ensure_ascii=False).encode())
    write_new(TEACHER / "manifest.json", json.dumps(dict(version=VERSION, count=50, v7_pin=PIN,
        model_answer_count=48, control_count=2, split="main only", ids=[x["eval_id"] for x in sample],
        privacy_note="teacher_sheet.jsonl omits model identities, prior grades and control expected marks; identity_and_prior_status.json is separate"), indent=2).encode())
    with (TEACHER / "teacher_sheet.csv").open("w", encoding="utf-8-sig", newline="") as f:
        fields=["eval_id","question_id","subject","year","type","max_marks","question","candidate_answer","marking_scheme_json","teacher_awarded_marks","teacher_notes"]
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
        for x in sample:
            w.writerow(dict(eval_id=x["eval_id"],question_id=x["question_id"],subject=x["subject"],year=x["year"],
                type=x["type"],max_marks=x["max_marks"],question=x["question"],candidate_answer=x["candidate_answer"],
                marking_scheme_json=json.dumps(x["marking_scheme"],ensure_ascii=False),teacher_awarded_marks="",teacher_notes=""))

    manual = [x for split in ledgers for x in ledgers[split] if x["status"] == "manual_review"]
    manual_summary = Counter()
    for row in manual:
        scheme=release.audit.schemes[row["question_id"]]; q=release.audit.questions[row["question_id"]]
        if scheme.get("has_figure") or scheme.get("type")=="map_or_diagram": kind="visual_requires_source_artifact"
        elif q.get("type") in {"mcq","assertion_reason"}: kind="objective_extraction_ambiguous"
        else: kind="subjective_or_conflicting_review"
        manual_summary[kind]+=1
    write_new(TEACHER / "manual_review_triage.json", json.dumps(dict(total=len(manual),
        categories=dict(manual_summary), interpretation={
          "visual_requires_source_artifact":"49 cases; existing text alone cannot establish an unseen figure",
          "objective_extraction_ambiguous":"1,572 cases; current conservative parser abstained; teacher can resolve from the existing answer and official key",
          "subjective_or_conflicting_review":"94 cases; teacher can inspect saved answer/rubric and existing grade evidence; no fresh inference is required"}), indent=2).encode())
    print(json.dumps({"missing": len(missing), "missing_by_split": dict(Counter(x["split"] for x in missing)),
        "missing_by_model": dict(Counter(x["model"] for x in missing)), "common_main": len(common),
        "leaderboard": rows, "teacher_sheet": len(sample), "manual_review": dict(manual_summary),
        "recovery_root": str(RECOVERY), "leaderboard_root": str(LEADERBOARD), "teacher_root": str(TEACHER)}, indent=2))


if __name__ == "__main__": build()
