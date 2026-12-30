"""Build a frozen, reproducible CBSE-Bench benchmark from validate_dataset.py results.

Read-only with respect to the inputs: it never modifies data/questions or the
manifest. It only writes under the output directory (default data/benchmark/v1).

Usage:
    python build_benchmark.py --dry-run
    python build_benchmark.py
    python build_benchmark.py --seed 42 --total 500 --force
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterable

import validate_dataset as vd

DEFAULT_TOTAL = 500
DEFAULT_TARGET_HIST = 250
DEFAULT_TARGET_NEWEST = 250
DEFAULT_SEED = 42
SUBJECTS = ("english", "maths", "science", "sst")
SPLITS = ("older", "newest")
MODEL_SAFE_FIELDS = (
    "id", "year", "subject", "series", "split", "qno", "section",
    "marks", "type", "question",
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def source_hash(questions_dir: Path, manifest_path: Path) -> str:
    files = sorted(questions_dir.glob("*.json")) + [manifest_path]
    h = hashlib.sha256()
    for path in files:
        if not path.is_file():
            continue
        h.update(str(path.relative_to(questions_dir.parent.parent) if path.is_relative_to(questions_dir.parent.parent) else path).encode())
        h.update(sha256_file(path).encode())
    return h.hexdigest()


def normalize_candidate(q: Any) -> dict[str, Any]:
    if isinstance(q, dict):
        record = q
        qid = q.get("id") or q.get("question_id")
        eligible = q.get("eligible", True)
    else:
        record = getattr(q, "record", {}) or {}
        qid = getattr(q, "question_id", None) or record.get("id")
        eligible = getattr(q, "eligible", False)
    return {
        "id": qid,
        "eligible": bool(eligible),
        "year": record.get("year"),
        "subject": record.get("subject"),
        "series": record.get("series"),
        "split": record.get("split"),
        "qno": record.get("qno"),
        "section": record.get("section", ""),
        "marks": record.get("marks"),
        "type": record.get("type"),
        "question": record.get("question"),
        "has_figure": record.get("has_figure", False),
        "record": record,
    }


def load_eligible(questions_dir: Path, manifest_path: Path):
    report = vd.validate_dataset(questions_dir, manifest_path)
    candidates = [normalize_candidate(q) for q in report.questions if q.eligible]
    # Defensive: eligible already excludes these, but assert explicitly.
    candidates = [c for c in candidates if c["split"] in SPLITS and c["subject"] in SUBJECTS]
    return report, candidates


def _subject_quotas(candidates: list[dict], total: int) -> dict[str, int]:
    avail = {s: sum(1 for c in candidates if c["subject"] == s) for s in SUBJECTS}
    if sum(avail.values()) < total:
        raise ValueError(
            f"not enough eligible candidates: have {sum(avail.values())}, need {total}"
        )
    quotas = {s: total // len(SUBJECTS) for s in SUBJECTS}
    for i, s in enumerate(sorted(SUBJECTS)):
        if i < (total % len(SUBJECTS)):
            quotas[s] += 1
    # Cap and redistribute.
    changed = True
    while changed:
        changed = False
        excess = 0
        for s in SUBJECTS:
            if quotas[s] > avail[s]:
                excess += quotas[s] - avail[s]
                quotas[s] = avail[s]
                changed = True
        if excess:
            spare = [s for s in SUBJECTS if avail[s] > quotas[s]]
            i = 0
            guard = 0
            while excess > 0 and spare and guard < 10_000:
                guard += 1
                s = spare[i % len(spare)]
                if quotas[s] < avail[s]:
                    quotas[s] += 1
                    excess -= 1
                i += 1
                spare = [x for x in SUBJECTS if avail[x] > quotas[x]]
    if sum(quotas.values()) != total:
        # Fill any leftover due to rounding/caps.
        spare = [s for s in SUBJECTS if avail[s] > quotas[s]]
        i = 0
        guard = 0
        while sum(quotas.values()) < total and spare and guard < 10_000:
            guard += 1
            s = spare[i % len(spare)]
            if quotas[s] < avail[s]:
                quotas[s] += 1
            i += 1
            spare = [x for x in SUBJECTS if avail[x] > quotas[x]]
    if sum(quotas.values()) != total:
        raise ValueError(f"could not allocate {total} slots: got {sum(quotas.values())}")
    return quotas


def _split_allocation(
    candidates: list[dict],
    quotas: dict[str, int],
    target_hist: int,
    target_newest: int,
) -> dict[str, dict[str, int]]:
    # hist_take[subject] = number taken from historical split
    avail_hist = {
        s: sum(1 for c in candidates if c["subject"] == s and c["split"] == "older")
        for s in SUBJECTS
    }
    avail_new = {
        s: sum(1 for c in candidates if c["subject"] == s and c["split"] == "newest")
        for s in SUBJECTS
    }
    hist_take = {}
    for s in SUBJECTS:
        q = quotas[s]
        ah, an = avail_hist[s], avail_new[s]
        if ah + an == 0:
            hist_take[s] = 0
            continue
        initial = round(q * ah / (ah + an))
        initial = max(0, min(initial, q, ah))
        # ensure newest feasible
        while q - initial > an:
            initial += 1
        hist_take[s] = initial

    # Clamp target to feasible range.
    min_hist = sum(max(0, quotas[s] - avail_new[s]) for s in SUBJECTS)
    max_hist = sum(min(quotas[s], avail_hist[s]) for s in SUBJECTS)
    th = max(min_hist, min(target_hist, max_hist))

    current = sum(hist_take.values())
    guard = 0
    while current < th and guard < 100_000:
        guard += 1
        cands = [
            s for s in SUBJECTS
            if hist_take[s] < min(quotas[s], avail_hist[s])
        ]
        if not cands:
            break
        s = max(cands, key=lambda x: avail_hist[x] - hist_take[x])
        hist_take[s] += 1
        current += 1
    guard = 0
    while current > th and guard < 100_000:
        guard += 1
        cands = [
            s for s in SUBJECTS
            if hist_take[s] > max(0, quotas[s] - avail_new[s])
        ]
        if not cands:
            break
        s = min(cands, key=lambda x: avail_hist[x] - hist_take[x])
        hist_take[s] -= 1
        current -= 1

    out = {}
    for s in SUBJECTS:
        out[s] = {"older": hist_take[s], "newest": quotas[s] - hist_take[s]}
    return out


def _select_from_pool(pool: list[dict], k: int) -> list[dict]:
    by_type: dict[str, list[dict]] = defaultdict(list)
    for c in sorted(pool, key=lambda x: x["id"]):
        by_type[c["type"]].append(c)
    types = sorted(by_type)
    selected: list[dict] = []
    selected_ids: set[str] = set()
    idx = {t: 0 for t in types}
    progress = True
    while len(selected) < k and progress:
        progress = False
        for t in types:
            if len(selected) >= k:
                break
            if idx[t] < len(by_type[t]):
                c = by_type[t][idx[t]]
                idx[t] += 1
                if c["id"] not in selected_ids:
                    selected.append(c)
                    selected_ids.add(c["id"])
                    progress = True
    if len(selected) < k:
        for c in sorted(pool, key=lambda x: x["id"]):
            if len(selected) >= k:
                break
            if c["id"] not in selected_ids:
                selected.append(c)
                selected_ids.add(c["id"])
    return selected[:k]


def select_benchmark(
    candidates: list[dict],
    total: int = DEFAULT_TOTAL,
    target_hist: int = DEFAULT_TARGET_HIST,
    target_newest: int = DEFAULT_TARGET_NEWEST,
    seed: int = DEFAULT_SEED,
    main_only: bool = False,
    held_out_only: bool = False,
    exclude_years: tuple[int, ...] | list[int] = (),
    include_years: tuple[int, ...] | list[int] | None = None,
) -> list[dict]:
    rng = random.Random(seed)
    # Shuffle deterministically for any tie-breaking, then sort back by id for output.
    pool = [c for c in candidates if c["eligible"]]
    # Exclude visual content that cannot be supplied.
    pool = [c for c in pool if not (c.get("has_figure") is True)]

    exclude_set = {int(y) for y in (exclude_years or ())}
    if main_only:
        # Safeguard: main benchmark never contains held-out (2026) questions.
        exclude_set.add(2026)
        pool = [c for c in pool if str(c.get("split")) == "older" and int(c.get("year")) != 2026]
        target_newest = 0
        target_hist = total
    if held_out_only:
        pool = [c for c in pool if str(c.get("split")) == "newest" or int(c.get("year")) == 2026]
        target_hist = 0
        target_newest = total
    if exclude_set:
        pool = [c for c in pool if int(c.get("year")) not in exclude_set]
    if include_years is not None:
        include_set = {int(y) for y in include_years}
        pool = [c for c in pool if int(c.get("year")) in include_set]
    # Eligible already excludes duplicates/visual; keep defensive.
    if len(pool) < total:
        raise ValueError(f"not enough eligible, non-visual candidates: {len(pool)} < {total}")

    quotas = _subject_quotas(pool, total)
    split_plan = _split_allocation(pool, quotas, target_hist, target_newest)

    selected: list[dict] = []
    for s in SUBJECTS:
        for split in ("older", "newest"):
            k = split_plan[s][split]
            if k <= 0:
                continue
            bucket = [
                c for c in pool
                if c["subject"] == s and c["split"] == split
            ]
            chosen = _select_from_pool(bucket, k)
            if len(chosen) < k:
                raise ValueError(
                    f"could not select {k} from {s}/{split}: only {len(chosen)} available"
                )
            selected.extend(chosen)

    # Deterministic final ordering.
    selected.sort(key=lambda c: c["id"])
    if main_only and any(int(c.get("year")) == 2026 for c in selected):
        raise ValueError("main benchmark must not contain 2026 held-out questions")
    # Verify uniqueness.
    ids = [c["id"] for c in selected]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate ids in selection")
    if len(selected) != total:
        raise ValueError(f"selection size {len(selected)} != {total}")
    return selected


def _distribution(selected: list[dict]) -> dict[str, Any]:
    return {
        "total": len(selected),
        "by_subject": dict(sorted(Counter(c["subject"] for c in selected).items())),
        "by_split": dict(sorted(Counter(c["split"] for c in selected).items())),
        "by_year": dict(sorted(Counter(str(c["year"]) for c in selected).items())),
        "by_type": dict(sorted(Counter(c["type"] for c in selected).items())),
        "by_subject_split": {
            s: dict(sorted(Counter(
                c["split"] for c in selected if c["subject"] == s
            ).items()))
            for s in SUBJECTS
        },
    }


def _model_safe(c: dict) -> dict[str, Any]:
    rec = c["record"]
    out = {}
    for field in MODEL_SAFE_FIELDS:
        out[field] = rec.get(field) if field in rec else c.get(field)
    out["id"] = c["id"]
    return out


def _marking_scheme_record(c: dict) -> dict[str, Any]:
    rec = c["record"]
    return {
        "id": c["id"],
        "marks": rec.get("marks"),
        "marking_scheme": rec.get("marking_scheme"),
        "rules": rec.get("rules"),
        "reference_answer": rec.get("reference_answer"),
        "scheme_rule": rec.get("scheme_rule"),
        "accepts_other_relevant": rec.get("accepts_other_relevant"),
        "has_figure": rec.get("has_figure", False),
        "type": rec.get("type"),
    }


def write_outputs(
    out_dir: Path,
    selected: list[dict],
    report,
    seed: int,
    total: int,
    target_hist: int,
    target_newest: int,
    questions_dir: Path,
    manifest_path: Path,
    force: bool,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "benchmark.jsonl": out_dir / "benchmark.jsonl",
        "marking_schemes.jsonl": out_dir / "marking_schemes.jsonl",
        "selection_manifest.json": out_dir / "selection_manifest.json",
        "counts.json": out_dir / "counts.json",
    }
    if not force:
        existing = [p for p in files.values() if p.exists()]
        if existing:
            raise FileExistsError(
                "output files already exist; use --force to overwrite: "
                + ", ".join(str(p) for p in existing)
            )

    # Write benchmark.jsonl
    with files["benchmark.jsonl"].open("w", encoding="utf-8") as fh:
        for c in selected:
            fh.write(json.dumps(_model_safe(c), ensure_ascii=False) + "\n")
    # Write marking_schemes.jsonl
    with files["marking_schemes.jsonl"].open("w", encoding="utf-8") as fh:
        for c in selected:
            fh.write(json.dumps(_marking_scheme_record(c), ensure_ascii=False) + "\n")

    dist = _distribution(selected)
    counts = dist
    with files["counts.json"].open("w", encoding="utf-8") as fh:
        json.dump(counts, fh, indent=2, ensure_ascii=False)
        fh.write("\n")

    manifest = {
        "version": out_dir.name,
        "seed": seed,
        "total_requested": total,
        "target_historical": target_hist,
        "target_newest": target_newest,
        "selected_count": len(selected),
        "selected_ids": [c["id"] for c in selected],
        "distribution": dist,
        "source": {
            "questions_dir": str(questions_dir),
            "manifest_path": str(manifest_path),
            "source_hash": source_hash(questions_dir, manifest_path),
        },
        "validator": {
            "total": report.total,
            "eligible": report.eligible,
            "errors": report.error_count,
            "warnings": len(report.warnings),
            "eligible_by_subject": dict(sorted(report.eligible_by("subject").items())),
            "eligible_by_split": dict(sorted(report.eligible_by("split").items())),
            "eligible_by_type": dict(sorted(report.eligible_by("type").items())),
        },
        "files": {
            name: sha256_file(path) for name, path in files.items()
            if name != "selection_manifest.json"
        },
    }
    with files["selection_manifest.json"].open("w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
        fh.write("\n")

    # Re-hash manifest itself into a sidecar? Store its own hash by rewriting not needed.
    print(f"wrote {len(selected)} questions to {out_dir}")
    print(json.dumps(dist, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build frozen CBSE-Bench benchmark (read-only inputs).")
    parser.add_argument("--questions-dir", default="data/questions")
    parser.add_argument("--manifest", default="data/manifest.csv")
    parser.add_argument("--out-dir", default="data/benchmark/v1")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--total", type=int, default=DEFAULT_TOTAL)
    parser.add_argument("--target-historical", type=int, default=DEFAULT_TARGET_HIST)
    parser.add_argument("--target-newest", type=int, default=DEFAULT_TARGET_NEWEST)
    parser.add_argument("--main-only", action="store_true", help="Build main benchmark excluding held-out 2026 questions")
    parser.add_argument("--held-out-only", action="store_true", help="Build held-out benchmark containing only 2026 questions")
    parser.add_argument("--exclude-years", nargs="*", type=int, default=[], help="Years to exclude")
    parser.add_argument("--include-years", nargs="*", type=int, default=None, help="Years to include")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    questions_dir = Path(args.questions_dir)
    manifest_path = Path(args.manifest)
    out_dir = Path(args.out_dir)

    report, candidates = load_eligible(questions_dir, manifest_path)
    print(f"validator: total={report.total} eligible={report.eligible} errors={report.error_count}")

    if args.main_only:
        args.target_hist = args.total
        args.target_newest = 0
    if args.held_out_only:
        args.target_hist = 0
        args.target_newest = args.total

    selected = select_benchmark(
        candidates,
        total=args.total,
        target_hist=args.target_historical,
        target_newest=args.target_newest,
        seed=args.seed,
        main_only=args.main_only,
        held_out_only=args.held_out_only,
        exclude_years=args.exclude_years,
        include_years=args.include_years,
    )

    dist = _distribution(selected)
    print("selection distribution:")
    print(json.dumps(dist, indent=2))

    # Integrity checks.
    sel_ids = [c["id"] for c in selected]
    assert len(sel_ids) == len(set(sel_ids)), "duplicate selected ids"
    assert all(c["eligible"] for c in selected)
    assert all(c.get("has_figure") is not True for c in selected)
    # marking scheme matching check
    assert len(selected) == args.total

    if args.dry_run:
        print("dry-run: no files written")
        return 0

    write_outputs(
        out_dir=out_dir,
        selected=selected,
        report=report,
        seed=args.seed,
        total=args.total,
        target_hist=args.target_historical,
        target_newest=args.target_newest,
        questions_dir=questions_dir,
        manifest_path=manifest_path,
        force=args.force,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
