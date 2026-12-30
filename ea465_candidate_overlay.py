"""Immutable EA-465 candidate provenance reconciliation; never rewrites V7."""
import json
from pathlib import Path

import production_v6 as prod
from ea465_candidates import IDENTITIES, failure

VERSION = "ea465_candidate_provenance_20261222_v2"
SOURCE = prod.ROOT / "data/recovery/ea465_v7_missing_candidates_20261221_v1/recovery_manifest.json"
ROOT = prod.ROOT / "data/results/ea465_v7_candidate_overlay"
PINNED_OVERLAY_SHA256 = "8e931448770a80b9670fd3e171e1409b371abfcebc46c8a272115bfd468e284c"
MUTABLE_RUN_PROGRESS_FIELDS = frozenset({
    "started_at", "finished_at", "cumulative_tokens", "usage_totals",
})


def _stable_bytes(path):
    before = path.stat()
    raw = path.read_bytes()
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("source changed during provenance read: " + str(path))
    return raw


def _rows(raw):
    return [(n, json.loads(line)) for n, line in enumerate(raw.splitlines(), 1) if line.strip()]


def verify_minimax(release, answer_raw=None, manifest_raw=None):
    """Pin the changed run manifest only after every selected row still matches."""
    selected = [(name, x) for name, x in release.jobs["main"].items()
                if x["model"] == "minimax-m3.1-flash"]
    if len(selected) != 772:
        raise ValueError("unexpected pinned MiniMax evaluation set")
    first = release.selected["minimax-m3.1-flash", selected[0][1]["question_id"]]["selected"]
    source = prod.ROOT / first["source"]
    answer_raw = _stable_bytes(source) if answer_raw is None else answer_raw
    manifest_raw = _stable_bytes(source.with_name("run_manifest.json")) if manifest_raw is None else manifest_raw
    manifest = json.loads(manifest_raw)
    if (manifest.get("provider") != "nvidia" or
            manifest.get("model") != IDENTITIES["minimax-m3.1-flash"]["nvidia"] or
            manifest.get("mock")):
        raise ValueError("changed MiniMax provider or model")
    lines = answer_raw.splitlines()
    verified = {}
    for name, job in selected:
        candidate = release.selected[job["model"], job["question_id"]]["selected"]
        if (candidate["source"] != first["source"] or
                candidate["run_sha256"] != first["run_sha256"] or
                candidate["line"] < 1 or candidate["line"] > len(lines)):
            raise ValueError("MiniMax pinned source conflict")
        row = json.loads(lines[candidate["line"] - 1])
        if (failure(row) or prod.digest(row) != candidate["row_sha256"] or
                row.get("question_id") != job["question_id"] or
                row.get("model_id") != job["model_id"] or
                prod.sha(row["answer"].encode()) != job["answer_sha256"]):
            raise ValueError("changed MiniMax selected answer: " + name)
        verified[name] = candidate["row_sha256"]
    if len(verified) != 772:
        raise ValueError("duplicate MiniMax selected candidate")
    return dict(source=first["source"], pinned_run_sha256=first["run_sha256"],
                observed_run_sha256=prod.sha(manifest_raw),
                observed_manifest=manifest,
                selected_row_sha256=verified)


def verify_recovery(release, manifest_raw=None):
    from ea465_live import PIN
    manifest_raw = _stable_bytes(SOURCE) if manifest_raw is None else manifest_raw
    manifest = json.loads(manifest_raw)
    if manifest.get("v7_pin") != PIN or manifest.get("total") != 291:
        raise ValueError("wrong candidate recovery manifest")
    chosen = {}
    for route in manifest["runs"]:
        model, split = route["model_key"], route["split"]
        if route["model_id"] != IDENTITIES[model].get(route["provider"]):
            raise ValueError("recovery model identity mismatch")
        benchmark = prod.ROOT / route["benchmark"]
        if prod.sha(_stable_bytes(benchmark)) != route["benchmark_sha256"]:
            raise ValueError("changed recovery benchmark")
        source = prod.ROOT / route["output_dir"] / "answers.jsonl"
        if not source.is_file():
            continue
        run_raw = _stable_bytes(source.with_name("run_manifest.json"))
        run = json.loads(run_raw)
        if (run.get("provider") != route["provider"] or run.get("model") != route["model_id"] or
                run.get("benchmark_hash") != route["benchmark_sha256"] or run.get("mock")):
            raise ValueError("recovery run identity mismatch")
        rows = _rows(_stable_bytes(source))
        seen = set()
        for line, row in rows:
            qid = row.get("question_id")
            if qid not in route["question_ids"] or qid in seen:
                raise ValueError("foreign or duplicate recovery candidate")
            seen.add(qid)
            if failure(row):
                continue
            if (row.get("model_id") != route["model_id"] or
                    row.get("provider") not in (None, route["provider"]) or
                    row.get("returned_model_id") not in (None, route["model_id"]) or
                    not row.get("model_config")):
                raise ValueError("recovery candidate model or config mismatch")
            pinned = release.selected[model, qid]
            if pinned["split"] != split or pinned["selected"] is not None:
                raise ValueError("recovery duplicates a pinned valid answer")
            key = model + "__" + qid
            if key in chosen:
                raise ValueError("duplicate recovery model-question pair")
            chosen[key] = dict(model=model, question_id=qid, split=split,
                               source=source.relative_to(prod.ROOT).as_posix(), line=line,
                               run_sha256=prod.sha(run_raw), row_sha256=prod.digest(row),
                               answer_sha256=prod.sha(row["answer"].encode()),
                               provider=route["provider"], model_id=route["model_id"],
                               config=row["model_config"])
    return dict(source_manifest_sha256=prod.sha(manifest_raw), selected=chosen)


def build(write=True):
    from ea465_live import Release, PIN
    release = Release()
    document = dict(version=VERSION, v7_pin=PIN,
                    manifest_progress_fields=sorted(MUTABLE_RUN_PROGRESS_FIELDS),
                    pinned_candidate_manifest_sha256=release.sha,
                    minimax=verify_minimax(release), recovery=verify_recovery(release))
    digest = prod.digest(document)
    target = ROOT / digest / "overlay.json"
    if write:
        target.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2).encode()
        if target.exists():
            if target.read_bytes() != raw:
                raise ValueError("immutable overlay conflict")
        else:
            with target.open("xb") as out:
                out.write(raw)
    return target, document


def load_pinned_overlay():
    """Fail closed if this integration's reviewed immutable overlay is absent."""
    path = ROOT / PINNED_OVERLAY_SHA256 / "overlay.json"
    document = json.loads(path.read_bytes())
    if prod.digest(document) != PINNED_OVERLAY_SHA256 or document.get("version") != VERSION:
        raise ValueError("candidate overlay digest mismatch")
    return document


def permits_minimax_manifest(overlay, name, selected, actual_manifest_raw):
    proof = overlay["minimax"]
    if overlay.get("manifest_progress_fields") != sorted(MUTABLE_RUN_PROGRESS_FIELDS):
        return False
    try:
        actual = json.loads(actual_manifest_raw)
    except (TypeError, ValueError):
        return False
    pinned_observed = proof["observed_manifest"]
    immutable_match = (isinstance(actual, dict) and
                       set(actual) == set(pinned_observed) and
                       all(actual[key] == pinned_observed[key]
                           for key in pinned_observed
                           if key not in MUTABLE_RUN_PROGRESS_FIELDS))
    return (immutable_match and
            selected["source"] == proof["source"] and
            selected["run_sha256"] == proof["pinned_run_sha256"] and
            proof["selected_row_sha256"].get(name) == selected["row_sha256"])


def recovered_candidate(overlay, name):
    """Return a verified recovery row, never a replacement for a V7 selected row."""
    spec = overlay["recovery"]["selected"][name]
    source = prod.ROOT / spec["source"]
    if prod.sha(source.with_name("run_manifest.json").read_bytes()) != spec["run_sha256"]:
        raise ValueError("recovery run manifest drift")
    lines = source.read_bytes().splitlines()
    if not 1 <= spec["line"] <= len(lines):
        raise ValueError("recovery line missing")
    row = json.loads(lines[spec["line"] - 1])
    if (failure(row) or prod.digest(row) != spec["row_sha256"] or
            row.get("question_id") != spec["question_id"] or
            row.get("model_id") != spec["model_id"] or
            prod.sha(row["answer"].encode()) != spec["answer_sha256"]):
        raise ValueError("recovery answer drift")
    return row


if __name__ == "__main__":
    path, doc = build()
    print(path, "MiniMax selected", len(doc["minimax"]["selected_row_sha256"]),
          "recovered", len(doc["recovery"]["selected"]))
