"""Run a 50-question local Ollama pilot for gemma4:12b and compare against CBSE-Bench baselines."""
from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

HELDOUT_BENCH = Path("data/benchmark/v3_heldout2026/benchmark.jsonl")
DEFAULT_OUT = Path("data/runs/local-gemma4-12b/pilot50/answers.jsonl")
BASELINES = {
    "gemini-3.5-flash-lite": Path("data/runs/gemini-3.5-flash-lite/heldout2026/answers.jsonl"),
    "gemma-4-26b": Path("data/runs/gemini-gemma-4-26b-a4b-it/heldout2026/answers.jsonl"),
    "meta-muse-ember": Path("data/runs/meta-muse-ember-1.1-free/heldout2026/answers.jsonl"),
}


def load_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def select_balanced_sample(rows: list[dict], limit: int) -> list[dict]:
    by_subj: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_subj[str(r.get("subject") or "other")].append(r)
    for k in by_subj:
        by_subj[k].sort(key=lambda r: str(r.get("id") or ""))
    picked: list[dict] = []
    subjects = sorted(by_subj.keys())
    idx = 0
    while len(picked) < limit and any(idx < len(by_subj[s]) for s in subjects):
        for s in subjects:
            if idx < len(by_subj[s]) and len(picked) < limit:
                picked.append(by_subj[s][idx])
        idx += 1
    return picked


def call_ollama(base_url: str, model: str, question_text: str, num_ctx: int, max_tokens: int, think: bool = False) -> dict:
    url = base_url.rstrip("/") + "/api/chat"
    payload = {
        "model": model,
        "stream": False,
        "think": think,
        "options": {
            "temperature": 0.0,
            "num_ctx": num_ctx,
            "num_predict": max_tokens,
        },
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a CBSE Class 10 student answering an official board exam question. "
                    "Provide a clear, complete, step-by-step answer."
                ),
            },
            {"role": "user", "content": question_text},
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    msg = (data.get("message") or {}).get("content") or ""
    pt = int(data.get("prompt_eval_count") or 0)
    ct = int(data.get("eval_count") or 0)
    done_reason = data.get("done_reason") or "stop"
    return {
        "answer": msg,
        "latency_ms": latency_ms,
        "token_usage": {"prompt": pt, "completion": ct, "total": pt + ct},
        "finish_reason": done_reason,
        "status": "success" if msg.strip() else "empty",
    }


def summarize_records(label: str, rows: list[dict]) -> dict:
    succ = sum(1 for r in rows if r.get("status") == "success")
    trunc = sum(1 for r in rows if str(r.get("finish_reason") or "").lower() in ("length", "max_tokens"))
    lats = [float(r["latency_ms"]) for r in rows if r.get("latency_ms") is not None]
    pts = [int((r.get("token_usage") or {}).get("prompt") or 0) for r in rows]
    cts = [int((r.get("token_usage") or {}).get("completion") or 0) for r in rows]
    return {
        "model": label,
        "n": len(rows),
        "success": succ,
        "truncated": trunc,
        "avg_latency_ms": round(sum(lats) / len(lats), 1) if lats else 0.0,
        "avg_prompt_tok": round(sum(pts) / len(pts), 1) if pts else 0.0,
        "avg_comp_tok": round(sum(cts) / len(cts), 1) if cts else 0.0,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Run local gemma4:12b pilot and compare with cloud baselines")
    ap.add_argument("--model", default="gemma4:12b")
    ap.add_argument("--base-url", default="http://127.0.0.1:11434")
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument("--num-ctx", type=int, default=4096)
    ap.add_argument("--max-tokens", type=int, default=4096)
    ap.add_argument("--think", action="store_true", help="Enable Ollama thinking mode (slower)")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()

    bench = load_jsonl(HELDOUT_BENCH)
    if not bench:
        raise SystemExit(f"Benchmark file not found: {HELDOUT_BENCH}")
    sample = select_balanced_sample(bench, args.limit)
    sample_ids = {r["id"] for r in sample}

    existing_rows = load_jsonl(args.out)
    by_qid = {r["question_id"]: r for r in existing_rows if r.get("status") == "success"}
    args.out.parent.mkdir(parents=True, exist_ok=True)

    for i, q in enumerate(sample, 1):
        qid = q["id"]
        if qid in by_qid:
            continue
        qtext = q.get("question") or ""
        try:
            res = call_ollama(args.base_url, args.model, qtext, args.num_ctx, args.max_tokens, think=args.think)
        except urllib.error.URLError as exc:
            raise SystemExit(
                f"Could not reach Ollama at {args.base_url}. Start Ollama and run `ollama pull {args.model}` first.\nError: {exc}"
            )
        rec = {
            "question_id": qid,
            "model_id": args.model,
            "provider": "ollama-local",
            "run_id": "pilot50",
            **res,
        }
        by_qid[qid] = rec
        with args.out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"[{i}/{len(sample)}] {qid}: {res['status']} ({res['latency_ms']} ms, {res['token_usage']['completion']} tok)")

    local_rows = [by_qid[qid] for qid in sample_ids if qid in by_qid]
    comparisons = [summarize_records(f"{args.model} (local)", local_rows)]
    for name, path in BASELINES.items():
        b_rows = [r for r in load_jsonl(path) if (r.get("question_id") or r.get("id")) in sample_ids]
        if b_rows:
            comparisons.append(summarize_records(name, b_rows))

    print("\n=== 50-Question Pilot Comparison (Latency, Tokens, Reliability) ===")
    print(f"{'Model':<28} {'N':>4} {'Succ':>5} {'Trunc':>6} {'Avg ms':>9} {'In tok':>8} {'Out tok':>8}")
    for c in comparisons:
        print(
            f"{c['model']:<28} {c['n']:>4} {c['success']:>5} {c['truncated']:>6} "
            f"{c['avg_latency_ms']:>9.1f} {c['avg_prompt_tok']:>8.1f} {c['avg_comp_tok']:>8.1f}"
        )


if __name__ == "__main__":
    main()
