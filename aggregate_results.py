"""Aggregate CBSE-Bench results from saved files into data/results/summary.json."""
from __future__ import annotations
import json
import hashlib
from pathlib import Path
try:
    import migration_utils as _migration_utils
except Exception:
    _migration_utils = None
from collections import defaultdict

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OUT = DATA / "results" / "summary.json"

CANONICAL = [
    ("Gemini 3.5 Flash Lite", "gemini-3.5-flash-lite", "Google AI Studio"),
    ("GPT-OSS 120B", "openai/gpt-oss-120b", "Groq"),
    ("GPT-OSS 20B", "openai/gpt-oss-20b", "Groq"),
    ("Mistral Small 3.1", "@cf/mistralai/mistral-small-3.1-24b-instruct", "Cloudflare"),
    ("Llama 4 Scout", "@cf/meta/llama-4-scout-17b-16e-instruct", "Cloudflare"),
    ("Meta Muse Ember", "meta/muse-ember-1.1:free", "OpenRouter"),
    ("Gemma 4 26B", "gemma-4-26b-a4b-it", "Google AI Studio"),
    ("GLM 4.7 Flash", "@cf/zai-org/glm-4.7-flash", "Cloudflare"),
    ("Nemotron Lightning", "nvidia/nemotron-3.5-lightning-30b-a3b", "NVIDIA"),
    ("MiniMax M3.1 Flash", "minimaxai/minimax-m3.1-flash", "NVIDIA"),
]
MODEL_ID_TO_NAME = {mid: name for name, mid, _ in CANONICAL}
MODEL_ID_TO_PROVIDER = {mid: prov for _, mid, prov in CANONICAL}

EXCLUDED = ("/pilot", "/mock", "consistency", "recovery", "controlled", "backup_")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_jsonl(p):
    if not p or not Path(p).exists():
        return []
    out = []
    for line in Path(p).read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except Exception:
                pass
    return out


def load_json(p):
    if not p or not Path(p).exists():
        return None
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return None


def _excluded(path: Path) -> bool:
    s = str(path).lower().replace("\\", "/")
    return any(t in s for t in EXCLUDED)


def main():
    DATA.joinpath("results").mkdir(parents=True, exist_ok=True)
    v2_main_hash = sha256_file(DATA / "benchmark" / "v2_main" / "benchmark.jsonl")
    v3_hash = sha256_file(DATA / "benchmark" / "v3_full2000" / "benchmark.jsonl")

    # answers per model/bucket
    answers_by_model_bucket = {mid: {"main500": {}, "full2000": {}} for _, mid, _ in CANONICAL}
    for answers_path in sorted((DATA / "runs").glob("**/answers.jsonl")):
        if _excluded(answers_path):
            continue
        run_dir = answers_path.parent
        manifest = load_json(run_dir / "run_manifest.json") or {}
        checkpoint = load_json(run_dir / "checkpoint.json") or {}
        answers = load_jsonl(answers_path)
        model_id = manifest.get("model") or checkpoint.get("model")
        if model_id is None and answers:
            model_id = answers[0].get("model_id")
        if model_id not in MODEL_ID_TO_NAME:
            continue
        if bool(manifest.get("mock")) or any(bool(a.get("mock")) for a in answers[:10]):
            continue
        bench_hash = manifest.get("benchmark_hash") or checkpoint.get("benchmark_hash")
        if bench_hash == v2_main_hash:
            bucket = "main500"
            ids = {r.get("id") for r in load_jsonl(DATA / "benchmark" / "v2_main" / "benchmark.jsonl")}
        elif bench_hash == v3_hash:
            bucket = "full2000"
            ids = {r.get("id") for r in load_jsonl(DATA / "benchmark" / "v3_full2000" / "benchmark.jsonl")}
        else:
            continue
        by_q = answers_by_model_bucket[model_id][bucket]
        for a in answers:
            qid = a.get("question_id")
            if qid not in ids:
                continue
            existing = by_q.get(qid)
            if existing is None:
                by_q[qid] = a
            elif a.get("status") == "success" and existing.get("status") != "success":
                by_q[qid] = a
            elif a.get("status") == existing.get("status"):
                if (a.get("timestamp") or "") > (existing.get("timestamp") or ""):
                    by_q[qid] = a

    # grades
    grades_by_model = {mid: {"main500": {}, "full2000": {}} for _, mid, _ in CANONICAL}
    for scores_path in sorted((DATA / "grades").glob("**/scores.jsonl")):
        if _excluded(scores_path):
            continue
        records = load_jsonl(scores_path)
        for r in records:
            if r.get("mock") or r.get("answer_mock"):
                continue
            mid = r.get("evaluated_model_id")
            if mid not in MODEL_ID_TO_NAME:
                continue
            if not any(r.get(k) for k in ("run_id", "generation_run_id", "answer_id", "answer_run_id", "generation_run", "grading_run_id", "eval_id")):
                continue
            qid = r.get("question_id")
            if qid is None:
                continue
            # decide bucket by presence in v2_main/full? Use v2_main ids for main500
            v2_ids = {r.get("id") for r in load_jsonl(DATA / "benchmark" / "v2_main" / "benchmark.jsonl")}
            v3_ids = {r.get("id") for r in load_jsonl(DATA / "benchmark" / "v3_full2000" / "benchmark.jsonl")}
            if qid in v2_ids:
                bucket = "main500"
            elif qid in v3_ids:
                bucket = "full2000"
            else:
                continue
            by_q = grades_by_model[mid][bucket]
            existing = by_q.get(qid)
            if existing is None:
                by_q[qid] = r
            else:
                if r.get("counts_toward_performance") and not existing.get("counts_toward_performance"):
                    by_q[qid] = r
                elif r.get("counts_toward_performance") == existing.get("counts_toward_performance"):
                    if (r.get("timestamp") or "") > (existing.get("timestamp") or ""):
                        by_q[qid] = r

    v2_bench_rows = load_jsonl(DATA / "benchmark" / "v2_main" / "benchmark.jsonl")
    v3_bench_rows = load_jsonl(DATA / "benchmark" / "v3_full2000" / "benchmark.jsonl")
    meta_by_bucket = {
        "main500": {r.get("id"): r for r in v2_bench_rows if r.get("id")},
        "full2000": {r.get("id"): r for r in v3_bench_rows if r.get("id")},
    }
    failure_categories: defaultdict = defaultdict(int)

    summary = {"models": {}, "benchmarks": {}, "failure_categories": {}}
    for name, mid, provider in CANONICAL:
        summary["models"].setdefault(name, {})
        for bench in ("main500", "full2000"):
            ans_map = answers_by_model_bucket[mid][bench]
            # For main500, if no direct run, full2000 answers may cover; but keep separate
            answers = list(ans_map.values())
            succ = sum(1 for a in answers if a.get("status") == "success")
            empty = sum(1 for a in answers if a.get("status") == "empty")
            trunc = sum(1 for a in answers if (_migration_utils.is_truncated_answer(a) if _migration_utils is not None else (a.get("finish_reason") == "length" or a.get("status") == "truncated")))
            failed = sum(1 for a in answers if a.get("status") not in ("success", "empty", "truncated"))
            grade_map = grades_by_model[mid][bench]
            grades = list(grade_map.values())
            valid = sum(1 for g in grades if g.get("counts_toward_performance"))
            marks = sum(g.get("awarded_marks", 0) for g in grades if g.get("counts_toward_performance"))
            maxm = sum(g.get("max_marks", 0) for g in grades if g.get("counts_toward_performance"))

            subject_breakdown: defaultdict = defaultdict(lambda: {"questions": 0, "valid": 0, "marks_earned": 0.0, "max_marks": 0.0})
            type_breakdown: defaultdict = defaultdict(lambda: {"questions": 0, "valid": 0, "marks_earned": 0.0, "max_marks": 0.0})
            year_breakdown: defaultdict = defaultdict(lambda: {"questions": 0, "valid": 0, "marks_earned": 0.0, "max_marks": 0.0})
            split_breakdown: defaultdict = defaultdict(lambda: {"questions": 0, "valid": 0, "marks_earned": 0.0, "max_marks": 0.0})
            for g in grades:
                qid = g.get("question_id")
                meta = meta_by_bucket.get(bench, {}).get(qid, {})
                subject = meta.get("subject") or "unknown"
                qtype = meta.get("type") or g.get("type") or "unknown"
                year = meta.get("year")
                year_key = str(year) if year is not None else "unknown"
                split = meta.get("split") or ("newest" if (isinstance(year, int) and year >= 2026) else "older")
                is_valid = bool(g.get("counts_toward_performance"))
                awarded = float(g.get("awarded_marks", 0)) if is_valid else 0.0
                max_marks = float(g.get("max_marks", 0)) if is_valid else 0.0
                for bucket, key in ((subject_breakdown, subject), (type_breakdown, qtype),
                                    (year_breakdown, year_key), (split_breakdown, split)):
                    bucket[key]["questions"] += 1
                    if is_valid:
                        bucket[key]["valid"] += 1
                        bucket[key]["marks_earned"] += awarded
                        bucket[key]["max_marks"] += max_marks
                if not is_valid:
                    failure_categories[str(g.get("review_status") or "unknown")] += 1

            def _finalize(bucket):
                out = {}
                for key, value in bucket.items():
                    mm = value["max_marks"]
                    out[key] = {
                        "questions": value["questions"],
                        "valid": value["valid"],
                        "marks_earned": round(value["marks_earned"], 2),
                        "max_marks": round(mm, 2),
                        "normalized_out_of_80": round(value["marks_earned"] / mm * 80, 2) if mm else None,
                    }
                return dict(sorted(out.items()))

            summary["models"][name][bench] = {
                "provider": provider,
                "answers_total": len(answers),
                "success": succ,
                "empty": empty,
                "truncated": trunc,
                "failed": failed,
                "grades_total": len(grades),
                "valid_grades": valid,
                "marks_earned": round(marks, 2),
                "max_marks": round(maxm, 2),
                "normalized_out_of_80": round(marks / maxm * 80, 2) if maxm else None,
                "subject_breakdown": _finalize(subject_breakdown),
                "type_breakdown": _finalize(type_breakdown),
                "year_breakdown": _finalize(year_breakdown),
                "split_breakdown": _finalize(split_breakdown),
            }

    summary["failure_categories"] = dict(sorted(failure_categories.items()))
    OUT.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print("written", OUT)


if __name__ == "__main__":
    main()