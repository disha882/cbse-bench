"""Create an isolated three-case Gonka pilot from verified V6 schemes."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCE = ROOT / "data" / "benchmark" / "v6_verified_1"
DEFAULT_PRIOR_INPUT = ROOT / "data" / "results" / "attempt_detection_pilot" / "input"
DEFAULT_OUT = ROOT / "data" / "results" / "attempt_detection_pilot_gonkabroker" / "input"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--prior-input", type=Path, default=DEFAULT_PRIOR_INPUT)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    sums = {}
    for line in (args.source / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, relative = line.split(None, 1)
        sums[relative.strip().lstrip("*")] = digest
    subdir = args.source / "v6_full2000"
    benchmark_path = subdir / "benchmark.jsonl"
    schemes_path = subdir / "marking_schemes.jsonl"
    for name, path in (("v6_full2000/benchmark.jsonl", benchmark_path),
                       ("v6_full2000/marking_schemes.jsonl", schemes_path)):
        if sha256(path) != sums.get(name):
            raise SystemExit(f"verified V6 hash mismatch: {name}")

    prior_bench = load_jsonl(args.prior_input / "benchmark.jsonl")
    prior_answers = load_jsonl(args.prior_input / "answers.jsonl")
    ids = [row["id"] for row in prior_bench]
    if len(ids) != 3 or len(set(ids)) != 3:
        raise SystemExit("attempt-detection pilot must contain exactly three distinct cases")
    if {row.get("question_id") for row in prior_answers} != set(ids):
        raise SystemExit("pilot answer IDs do not exactly match the three pilot cases")
    v6_bench = {row["id"]: row for row in load_jsonl(benchmark_path)}
    v6_schemes = {row["id"]: row for row in load_jsonl(schemes_path)}
    if any(qid not in v6_bench or qid not in v6_schemes for qid in ids):
        raise SystemExit("one or more pilot cases are absent from verified V6")
    bench_rows = [v6_bench[qid] for qid in ids]
    scheme_rows = [v6_schemes[qid] for qid in ids]
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)
    payloads = {
        "benchmark.jsonl": bench_rows,
        "marking_schemes.jsonl": scheme_rows,
        "answers.jsonl": prior_answers,
    }
    for filename, rows in payloads.items():
        text = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)
        (out / filename).write_text(text, encoding="utf-8", newline="\n")
    manifest = {
        "pilot": "attempt-detection-3-case-gonkabroker",
        "question_ids": ids,
        "case_count": 3,
        "scheme_source": str(schemes_path.relative_to(ROOT)),
        "verified_v6_manifest_sha256": sha256(subdir / "manifest.json"),
        "benchmark_sha256": sha256(out / "benchmark.jsonl"),
        "marking_schemes_sha256": sha256(out / "marking_schemes.jsonl"),
        "answers_sha256": sha256(out / "answers.jsonl"),
    }
    (out / "pilot_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Prepared three-case pilot: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
