"""Read-only sources, deterministic precedence, immutable content-addressed snapshot."""
import json
from collections import defaultdict
from pathlib import Path

import production_v6 as p
import progress_aggregation as progress
from run_production_evaluation import MODELS_V3, MODELS_HELDOUT

ROOT = p.ROOT / "data/results/ea465_v7"
IDENTITIES = {
    "gemini-3.5-flash-lite": {"gemini": "gemini-3.5-flash-lite"},
    "gpt-oss-120b": {"groq": "openai/gpt-oss-120b"},
    "gpt-oss-20b": {"groq": "openai/gpt-oss-20b"},
    "mistral-small-3.1": {"cloudflare": "@cf/mistralai/mistral-small-3.1-24b-instruct"},
    "llama-4-scout": {"cloudflare": "@cf/meta/llama-4-scout-17b-16e-instruct"},
    "meta-muse-ember": {"openrouter": "meta/muse-ember-1.1:free"},
    "gemma-4-26b": {"gemini": "gemma-4-26b-a4b-it", "cloudflare": "@cf/google/gemma-4-26b-a4b-it",
                    "openrouter": "google/gemma-4-26b-a4b-it:free"},
    "glm-4.7-flash": {"cloudflare": "@cf/zai-org/glm-4.7-flash"},
    "nemotron-lightning": {"nvidia": "nvidia/nemotron-3.5-lightning-30b-a3b"},
    "minimax-m3.1-flash": {"nvidia": "minimaxai/minimax-m3.1-flash"},
}


def freeze(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as stream:
            stream.write(data)
    except FileExistsError:
        p.checked(path, p.sha(data))


def encode(rows):
    return b"".join((json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n").encode() for row in rows)


def failure(row):
    if not row:
        return "missing"
    if row.get("mock") or row.get("answer_mock"):
        return "mock"
    finish = str(row.get("finish_reason") or "").lower().split(".")[-1]
    if row.get("truncated") or progress._is_truncated(row) or finish in {
        "max_tokens", "length", "token_limit", "max_output_tokens", "maxtokens"
    }:
        return "truncated"
    if (row.get("status") != "success" or row.get("error") or
            finish not in {"", "stop", "end_turn", "completed"} or
            not isinstance(row.get("answer"), str) or
            (row.get("http_status") is not None and not str(row["http_status"]).startswith("2"))):
        return "failed"
    if not row["answer"].strip() and finish not in {"stop", "end_turn", "completed"}:
        return "unverified_blank"
    return None


def resolve(options):
    usable = [x for x in options if not x["failure"]]
    if not usable:
        return None, "unusable" if options else "missing"
    # Order is canonical, registered recovery, then registered diagnostics.
    # Never pick by grade or by answer length.
    best = usable[0]
    conflict = len({x["answer_sha256"] for x in usable}) > 1
    return best, best["kind"] + ("_wins_conflict" if conflict else "")


def snapshot():
    ids, _, hashes = p.dataset("expanded")
    main = set(ids)
    questions = {q["id"]: q for q in p.rows(p.checked(
        p.RELEASE / "v6_full2000/benchmark.jsonl", hashes["benchmark.jsonl"]))}
    held = set(p.dataset("heldout")[0])
    if main & held or set(dict(MODELS_V3)) != IDENTITIES.keys() or set(dict(MODELS_HELDOUT)) != IDENTITIES.keys():
        raise ValueError("release registration mismatch")
    attempts = defaultdict(list)
    originals = {}
    sources = [(m, p.ROOT / f, "canonical", ids) for models, ids in
               [(MODELS_V3, main), (MODELS_HELDOUT, held)] for m, f in models]
    for kind in ("recovery", "diagnostic"):
        for spec in progress.RECOVERY_SPECS.values():
            for label, path in progress._recovery_answer_files(spec):
                if label == kind:
                    run = json.loads(path.with_name("run_manifest.json").read_bytes())
                    if any(run.get(k) != v for k, v in spec["expected_manifest"].items()):
                        raise ValueError(f"incompatible registered configuration {path}")
                    sources.append((spec["model_key"], path, label, main))
    for model, path, kind, ids in sources:
        source = path.relative_to(p.ROOT).as_posix()
        raw = path.with_name("run_manifest.json").read_bytes()
        run = json.loads(raw)
        provider = run.get("provider")
        if run.get("mock") or not provider or IDENTITIES[model].get(provider) != run.get("model"):
            raise ValueError(f"unregistered run {source}")
        benchmark = (p.ROOT / run["benchmark"]).resolve()
        if not benchmark.is_relative_to(p.ROOT):
            raise ValueError("benchmark outside workspace")
        subset = p.rows(p.checked(benchmark, run["benchmark_hash"]))
        available = {q["id"] for q in subset}
        if len(available) != len(subset) or any(questions.get(q["id"]) != q for q in subset):
            raise ValueError(f"changed question in {benchmark}")
        for n, line in enumerate(path.read_bytes().splitlines(), 1):
            if not line.strip():
                continue
            row = json.loads(line)
            qid = row["question_id"]
            if qid not in ids or qid not in available:
                raise ValueError(f"wrong split {source}:{n}")
            reason = failure(row)
            if (row.get("model_id") != run["model"] or row.get("provider") not in (None, provider)
                    or row.get("returned_model_id") not in (None, run["model"]) or not row.get("model_config")):
                reason = "identity_or_config"
            item = dict(source=source, line=n, kind=kind, run_sha256=p.sha(raw),
                        row_sha256=p.digest(row), provider=provider,
                        provider_origin="row" if row.get("provider") else "manifest",
                        model_id=row.get("model_id"), returned_model_id=row.get("returned_model_id"),
                        config=row.get("model_config"), failure=reason,
                        answer_sha256=p.sha(row["answer"].encode()) if isinstance(row.get("answer"), str) else None)
            attempts[model, qid].append(item)
            originals[source, n] = row
    rows = []
    answers = {}
    for model in sorted(IDENTITIES):
        for qid in sorted(main | held):
            key = model, qid
            chosen, resolution = resolve(attempts[key])
            rows.append(dict(model=model, question_id=qid, split="main" if qid in main else "heldout",
                             resolution=resolution, selected=chosen, attempts=attempts[key]))
            if chosen:
                answers[key] = originals[chosen["source"], chosen["line"]]
    data = encode(rows)
    path = ROOT / ("candidates-" + p.sha(data) + ".jsonl")
    freeze(path, data)
    return path, answers


if __name__ == "__main__":
    path, answers = snapshot()
    print(path, len(answers))
