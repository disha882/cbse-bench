"""Aggregate auto_marker score files into a compact leaderboard.

Offline, read-only: reads scores.jsonl files and prints coverage and mean
normalized marks. Does not modify any data.

Usage:
    python aggregate_leaderboard.py
    python aggregate_leaderboard.py --json
    python aggregate_leaderboard.py --glob "data/runs/*/scores_*/scores.jsonl"
"""
from __future__ import annotations

import argparse
import json
import hashlib
import sys
from collections import Counter
from pathlib import Path

import judge_comparison as jc
from typing import Any, Dict, List, Optional

import auto_marker as am


# ─── Hash verification ────────────────────────────────────────────────────────

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_hashes(
    benchmark_path: Path,
    marking_schemes_path: Path,
    expected_benchmark_hash: Optional[str] = None,
    expected_marking_hash: Optional[str] = None,
) -> Dict[str, Any]:
    """Verify benchmark and marking scheme file hashes."""
    result = {
        "benchmark_hash": sha256_file(benchmark_path),
        "marking_schemes_hash": sha256_file(marking_schemes_path),
        "benchmark_match": False,
        "marking_match": False,
    }
    if expected_benchmark_hash:
        result["benchmark_match"] = result["benchmark_hash"] == expected_benchmark_hash
    if expected_marking_hash:
        result["marking_match"] = result["marking_hash"] == expected_marking_hash
    return result


# ─── Score loading ───────────────────────────────────────────────────────────

def load_scores(path) -> List[Dict[str, Any]]:
    path = Path(path)
    out = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            out.append(json.loads(line))
    return out


def load_benchmark(path: Path) -> List[Dict[str, Any]]:
    rows = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def extract_question_metadata(
    question_id: str,
    benchmark: List[Dict[str, Any]],
    marking_schemes: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Extract subject, type, year, and split for a question."""
    metadata: Dict[str, Any] = {
        "question_id": question_id,
        "subject": None,
        "type": None,
        "year": None,
        "split": None,
    }

    import re
    year_match = re.match(r"(\d{4})-", question_id)
    if year_match:
        metadata["year"] = int(year_match.group(1))

    for b in benchmark:
        if b.get("id") == question_id or b.get("question_id") == question_id:
            metadata["subject"] = b.get("subject") or metadata.get("subject")
            metadata["type"] = b.get("type") or metadata.get("type")
            metadata["split"] = b.get("split")
            break

    for m in marking_schemes:
        if m.get("id") == question_id:
            metadata["subject"] = m.get("subject") or metadata.get("subject")
            break

    return metadata


# ─── Summary computation ─────────────────────────────────────────────────────

def summarize(scores, total_benchmark_questions: int = 500):
    return jc.summarize(scores, total_benchmark_questions=total_benchmark_questions)


def main(argv=None) -> int:
    """CLI entry point for aggregate_leaderboard."""
    import argparse

    ap = argparse.ArgumentParser(
        description="Aggregate auto_marker score files into a compact leaderboard"
    )
    ap.add_argument(
        "--glob",
        default="data/runs/*/scores.jsonl",
        help="Glob pattern for score files",
    )
    ap.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Output as JSON instead of formatted table",
    )
    ap.add_argument(
        "--benchmark",
        default="data/benchmark/v1/benchmark.jsonl",
        help="Path to benchmark JSONL for metadata extraction",
    )
    ap.add_argument(
        "--marking-schemes",
        default="data/benchmark/v1/marking_schemes.jsonl",
        help="Path to marking schemes JSONL",
    )
    ap.add_argument(
        "--hash-verification",
        action="store_true",
        default=False,
        help="Verify benchmark and marking scheme file hashes",
    )
    ap.add_argument(
        "--expected-benchmark-hash",
        default=None,
        help="Expected SHA-256 hash for benchmark file",
    )
    ap.add_argument(
        "--expected-marking-hash",
        default=None,
        help="Expected SHA-256 hash for marking schemes file",
    )

    args = ap.parse_args(argv)

    paths = sorted(__import__("glob").glob(args.glob, recursive=True))
    print(f"Found {len(paths)} score file pattern matches.", file=sys.stderr)

    rows_out = []
    for p in paths:
        try:
            scores = load_scores(p)
        except Exception as e:
            print(f"Error loading {p}: {e}", file=sys.stderr)
            continue

        # Verify hashes if requested
        if args.hash_verification or args.expected_benchmark_hash or args.expected_marking_hash:
            hv = verify_hashes(
                Path(args.benchmark),
                Path(args.marking_schemes),
                args.expected_benchmark_hash,
                args.expected_marking_hash,
            )
            # Store hash verification result (will be included in summary)
            # We'll add it after computing summary

        s = summarize(scores, total_benchmark_questions=500)  # always use 500 as benchmark size
        s["path"] = str(p)

        if args.hash_verification or args.expected_benchmark_hash or args.expected_marking_hash:
            s["hash_verification"] = {
                "benchmark_match": hv["benchmark_match"],
                "marking_match": hv["marking_match"],
            }

        rows_out.append(s)

    if not rows_out:
        print("No score files found.")
        return 0

    if args.json:
        print(json.dumps(rows_out, indent=2))
        return 0

    jc.print_leaderboard(rows_out)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())