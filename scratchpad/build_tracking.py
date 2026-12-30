import json, os, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
TRACK = DATA / "project_tracking"
TRACK.mkdir(parents=True, exist_ok=True)

TEN_MODELS = [
    {"key": "gemini-3.5-flash-lite", "name": "Gemini 3.5 Flash Lite", "platform": "Google AI Studio", "model_id": "gemini-3.5-flash-lite", "canonical_run_dir": "data/runs/gemini-3.5-flash-lite", "canonical_run": "full2000", "benchmark": "data/benchmark/v3_full2000/benchmark.jsonl"},
    {"key": "gpt-oss-120b", "name": "GPT-OSS 120B", "platform": "Groq", "model_id": "openai/gpt-oss-120b", "canonical_run_dir": "data/runs/groq-openai-gpt-oss-120b", "canonical_run": "full2000", "benchmark": "data/benchmark/v3_full2000/benchmark.jsonl"},
    {"key": "gpt-oss-20b", "name": "GPT-OSS 20B", "platform": "Groq", "model_id": "openai/gpt-oss-20b", "canonical_run_dir": "data/runs/groq-openai-gpt-oss-20b", "canonical_run": "full2000", "benchmark": "data/benchmark/v3_full2000/benchmark.jsonl"},
    {"key": "mistral-small-3.1", "name": "Mistral Small 3.1", "platform": "Cloudflare", "model_id": "@cf/mistralai/mistral-small-3.1-24b-instruct", "canonical_run_dir": "data/runs/cloudflare/mistral-small-3.1", "canonical_run": "full2000", "benchmark": "data/benchmark/v3_full2000/benchmark.jsonl"},
    {"key": "llama-4-scout", "name": "Llama 4 Scout", "platform": "Cloudflare", "model_id": "@cf/meta/llama-4-scout-17b-16e-instruct", "canonical_run_dir": "data/runs/cloudflare/llama-4-scout", "canonical_run": "full2000", "benchmark": "data/benchmark/v3_full2000/benchmark.jsonl"},
    {"key": "meta-muse-ember", "name": "Meta Muse Ember", "platform": "OpenRouter", "model_id": "meta/muse-ember-1.1:free", "canonical_run_dir": "data/runs/meta-muse-ember-1.1-free", "canonical_run": "full2000_meta_upstream", "benchmark": "data/benchmark/v3_full2000/benchmark.jsonl", "notes": "Canonical Meta route uses full2000_meta_upstream (Meta upstream). Source run full2000_8192 preserved. Legacy full2000 excluded."},
    {"key": "gemma-4-26b", "name": "Gemma 4 26B", "platform": "Google AI Studio", "model_id": "gemma-4-26b-a4b-it", "canonical_run_dir": "data/runs/gemini-gemma-4-26b-a4b-it", "canonical_run": "full2000", "benchmark": "data/benchmark/v3_full2000/benchmark.jsonl", "alt_run_dir": "data/runs/gemma-4-26b"},
    {"key": "glm-4.7-flash", "name": "GLM 4.7 Flash", "platform": "Cloudflare", "model_id": "@cf/zai-org/glm-4.7-flash", "canonical_run_dir": "data/runs/cloudflare/glm-4.7-flash", "canonical_run": "full2000", "benchmark": "data/benchmark/v3_full2000/benchmark.jsonl"},
    {"key": "nemotron-lightning", "name": "Nemotron Lightning", "platform": "NVIDIA", "model_id": "nvidia/nemotron-3.5-lightning-30b-a3b", "canonical_run_dir": "data/runs/nvidia/nemotron-3.5-lightning", "canonical_run": "full2000", "benchmark": "data/benchmark/v3_full2000/benchmark.jsonl"},
    {"key": "minimax-m3.1-flash", "name": "MiniMax M3.1 Flash", "platform": "NVIDIA", "model_id": "minimaxai/minimax-m3.1-flash", "canonical_run_dir": "data/runs/nvidia/minimax-m3.1-flash", "canonical_run": "full2000", "benchmark": "data/benchmark/v3_full2000/benchmark.jsonl", "reconciled_run": "main500_reconciled", "reconciled_benchmark": "data/benchmark/v2/benchmark.jsonl", "notes": "main500_reconciled uses v2 benchmark (initial 500), not v3_full2000. Do not count original 500 twice."},
]

def load_json(p):
    p = ROOT / p if not Path(p).is_absolute() else Path(p)
    if not p.exists(): return None
    try: return json.loads(p.read_text(encoding="utf-8"))
    except Exception: return None

def load_jsonl(p):
    p = ROOT / p if not Path(p).is_absolute() else Path(p)
    out=[]
    if not p.exists(): return out
    for line in p.read_text(encoding="utf-8").splitlines():
        line=line.strip()
        if line:
            try: out.append(json.loads(line))
            except Exception: pass
    return out

# Build model_registry.json
registry = {
    "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "eligible_total": 1670,
    "reserved_2026_total": 330,
    "v3_benchmark": "data/benchmark/v3_full2000/benchmark.jsonl",
    "v2_benchmark": "data/benchmark/v2/benchmark.jsonl",
    "v2_scored_benchmark": "data/benchmark/v2_scored/benchmark.jsonl",
    "models": []
}
for m in TEN_MODELS:
    run_dir = ROOT / m["canonical_run_dir"]
    answers_path = run_dir / m["canonical_run"] / "answers.jsonl"
    manifest = load_json(run_dir / m["canonical_run"] / "run_manifest.json") or {}
    checkpoint = load_json(run_dir / m["canonical_run"] / "checkpoint.json") or {}
    answers = load_jsonl(answers_path)
    successes = sum(1 for a in answers if a.get("status")=="success")
    mcopy = dict(m)
    mcopy["answers_path"] = str(answers_path.relative_to(ROOT))
    mcopy["manifest_exists"] = (run_dir / m["canonical_run"] / "run_manifest.json").exists()
    mcopy["checkpoint_exists"] = (run_dir / m["canonical_run"] / "checkpoint.json").exists()
    mcopy["answers_count"] = len(answers)
    mcopy["success_count"] = successes
    mcopy["stopped_reason"] = manifest.get("stopped_reason")
    mcopy["finished_at"] = manifest.get("finished_at")
    mcopy["is_active"] = (manifest.get("finished_at") is None and manifest.get("stopped_reason") is None)
    registry["models"].append(mcopy)

(TRACK / "model_registry.json").write_text(json.dumps(registry, indent=2, ensure_ascii=False), encoding="utf-8")

# project_status.json
status = {
    "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "generation": {},
    "evaluation": {},
    "blockers": [
        "Pre-existing test_dataset_separation.test_reproducible_selection failure",
        "Meta generation running as PID 30248 (do not interrupt)",
        "Mistral missing 2 questions: 2025-maths-s4-q28, 2025-science-s5-q34",
        "MiniMax 89 failed in main500_reconciled, 18 failed in full2000",
        "Controlled V5 GLM evaluation and human grading pending",
    ],
    "quotas": {},
}
# generation progress per model from canonical runs
for m in TEN_MODELS:
    run_dir = ROOT / m["canonical_run_dir"]
    answers = load_jsonl(run_dir / m["canonical_run"] / "answers.jsonl")
    manifest = load_json(run_dir / m["canonical_run"] / "run_manifest.json") or {}
    checkpoint = load_json(run_dir / m["canonical_run"] / "checkpoint.json") or {}
    from collections import Counter
    st = Counter(a.get("status") for a in answers)
    truncated = sum(1 for a in answers if (a.get("finish_reason")=="length") or a.get("status")=="truncated")
    status["generation"][m["key"]] = {
        "run_dir": f"{m['canonical_run_dir']}/{m['canonical_run']}",
        "processed": len(answers),
        "success": st.get("success",0),
        "failed": sum(v for k,v in st.items() if k!="success"),
        "truncated": truncated,
        "eligible_total": 1670,
        "coverage_pct": round(100.0*st.get("success",0)/1670,2),
        "stopped_reason": manifest.get("stopped_reason"),
        "finished_at": manifest.get("finished_at"),
        "is_active": manifest.get("finished_at") is None and manifest.get("stopped_reason") is None,
        "cumulative_tokens": checkpoint.get("cumulative_tokens") or manifest.get("cumulative_tokens"),
    }
# evaluation progress: count grade dirs
grade_root = DATA / "grades"
eval_runs = []
for scores_path in sorted(grade_root.glob("**/scores.jsonl")):
    if any(tok in str(scores_path).lower() for tok in ("backup","before_recovery","mock")):
        continue
    run_dir = scores_path.parent
    manifest = load_json(run_dir / "run_manifest.json") or {}
    ckpt = load_json(run_dir / "checkpoint.json") or {}
    records = load_jsonl(scores_path)
    eval_runs.append({
        "run_dir": str(run_dir.relative_to(ROOT)),
        "judge_model": manifest.get("judge_model") or (records[0].get("judge_model_id") if records else None),
        "evaluated_model": manifest.get("evaluated_model") or (records[0].get("evaluated_model_id") if records else None),
        "records": len(records),
        "valid": sum(1 for r in records if r.get("counts_toward_performance") is True),
        "failed": sum(1 for r in records if r.get("review_status") in ("judge_error","invalid_judge_response")),
        "total": manifest.get("total_cases") or (len(ckpt.get("completed",[])) if ckpt else None),
        "finished_at": manifest.get("finished_at"),
    })
status["evaluation"]["runs"] = eval_runs
status["evaluation"]["total_runs"] = len(eval_runs)
(TRACK / "project_status.json").write_text(json.dumps(status, indent=2, ensure_ascii=False), encoding="utf-8")

# task_tracker.json
tasks = [
    {"id":"T1","task":"Meta generation (PID 30248) complete and verify","status":"in_progress","priority":"high"},
    {"id":"T2","task":"Mistral resume for 2 missing questions","status":"pending","priority":"high"},
    {"id":"T3","task":"MiniMax retry with --request-timeout 120 (full2000 + main500_reconciled)","status":"pending","priority":"high"},
    {"id":"T4","task":"Controlled V5 GLM evaluation","status":"pending","priority":"medium"},
    {"id":"T5","task":"Human grading remaining 48 cases","status":"pending","priority":"medium"},
    {"id":"T6","task":"Production GLM 5.3 Flash grading (5 models)","status":"pending","priority":"medium"},
    {"id":"T7","task":"Project tracking system (this)","status":"completed","priority":"high"},
    {"id":"T8","task":"Pre-existing test_dataset_separation failure","status":"blocked","priority":"low"},
]
(TRACK / "task_tracker.json").write_text(json.dumps({"generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "tasks": tasks}, indent=2, ensure_ascii=False), encoding="utf-8")

# experiment_registry.json
experiments = [
    {"id":"EXP1","name":"Controlled V5 verified batch5","path":"data/grades/glm-5.3-flash/controlled_v5_verified_batch5","status":"completed","judge":"z-ai/glm-5.3-flash","provider":"nvidia"},
    {"id":"EXP2","name":"Meta upstream migration","path":"data/runs/meta-muse-ember-1.1-free/full2000_meta_upstream","status":"in_progress","notes":"Source preserved at full2000_8192"},
]
(TRACK / "experiment_registry.json").write_text(json.dumps({"generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "experiments": experiments}, indent=2, ensure_ascii=False), encoding="utf-8")

# progress_history.jsonl
entry = {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "event": "tracking_system_created", "details": "Initial project tracking files created."}
with (TRACK / "progress_history.jsonl").open("a", encoding="utf-8") as f:
    f.write(json.dumps(entry, ensure_ascii=False)+"\n")

# change_log.jsonl
change = {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "change": "Created persistent project tracking system under data/project_tracking/", "files": ["model_registry.json","project_status.json","task_tracker.json","experiment_registry.json","progress_history.jsonl","change_log.jsonl"]}
with (TRACK / "change_log.jsonl").open("a", encoding="utf-8") as f:
    f.write(json.dumps(change, ensure_ascii=False)+"\n")

print("done")
