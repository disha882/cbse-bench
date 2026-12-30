"""Isolated, quota-accounted V7 NVIDIA batch-of-five preparation.

This module reuses V7's pinned queue, prompt builder, response parser and
validator. It never writes to the original V7 live-grade directories.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import auto_marker as marker
import ea465_live as live
import production_v6 as prod

CONFIG_VERSION = "nvidia_glm_v7_batch5_v1_1"
BATCH_SIZE = 5
CHAT_OVERHEAD_RESERVE = 256
CONFIG = {
    "version": CONFIG_VERSION,
    "snapshot": live.PIN,
    "provider": "nvidia",
    "judge_model": prod.JUDGE,
    "endpoint": live.URL,
    "temperature": 0,
    "reasoning_effort": "low",
    "clear_thinking": True,
    "prompt_version": marker.PROMPT_VERSION,
    "schema_version": marker.JUDGE_SCHEMA_VERSION,
    "scoring_engine_version": marker.SCORING_ENGINE_VERSION,
    "batch_size": BATCH_SIZE,
    "output_caps": list(prod.FRESH_OUTPUT_CAPS),
    "quota_limits": dict(live.LIMITS),
    "prompt_token_reservation": "assembled_prompt_chars_div_4_floor_plus_256_chat_tokens",
    "max_retries": 0,
    "completed_control_policy": "refuse_repetition",
    "inflight_policy": "fail_closed_no_automatic_retry",
    "output_root": f"data/grades/ea465_v7_batch5/{live.PIN}",
}
CONFIG_SHA256 = prod.digest(CONFIG)
CONFIG_ROOT = prod.ROOT / "data/grades/ea465_v7_batch5" / live.PIN / CONFIG_SHA256


class TokenBudgetError(ValueError):
    pass


def prompt_reservation(prompt: str) -> int:
    """Reserve input tokens from the exact assembled prompt sent to NVIDIA.

    NVIDIA does not publish its tokenizer with this hosted endpoint. The V7
    queue already uses a character-derived estimate; batching applies that
    estimate to the *combined transmitted prompt* with a 256-token chat-frame
    reserve. Response prompt_tokens is reconciled to the shared limiter after
    each response, so subsequent batches use observed provider usage.
    """
    if not isinstance(prompt, str) or not prompt:
        raise ValueError("empty transmitted batch prompt")
    return len(prompt) // 4 + CHAT_OVERHEAD_RESERVE


def _entry(release: live.Release, phase: str, name: str) -> dict[str, Any]:
    x, candidate, _single_body, _single_reserved = release.prepare(phase, name)
    qid = x["question_id"]
    scheme = release.audit.schemes[qid]
    if prod.digest(scheme) != x["rubric_sha256"]:
        raise ValueError(f"rubric changed for {name}")
    return {
        "name": name,
        "job": x,
        "candidate": candidate,
        "question": release.audit.questions[qid],
        "scheme": scheme,
        "items": marker.build_items(scheme),
    }


def build_batch(release: live.Release, phase: str, names: list[str]) -> dict[str, Any]:
    if not names or len(names) > BATCH_SIZE or len(names) != len(set(names)):
        raise ValueError("batch must contain 1-5 unique cases")
    entries = [_entry(release, phase, name) for name in names]
    if phase != "pilot":
        pairs = [(entry["job"].get("model"), entry["job"]["question_id"]) for entry in entries]
        if len(pairs) != len(set(pairs)):
            raise ValueError("duplicate production model-question pair in batch")
    prompt_cases = [dict(question=e["question"], scheme=e["scheme"],
                         candidate=e["candidate"], items=e["items"]) for e in entries]
    prompt = marker.build_batch_judge_prompt(prompt_cases)
    input_reservation = prompt_reservation(prompt)
    output_cap = next((cap for cap in prod.FRESH_OUTPUT_CAPS
                       if input_reservation + cap <= live.LIMITS["tpm"]), None)
    if output_cap is None:
        raise TokenBudgetError(
            f"batch prompt reservation {input_reservation} leaves no safe V7 output cap "
            f"within {live.LIMITS['tpm']} TPM")
    body = dict(model=prod.JUDGE, messages=[dict(role="user", content=prompt)],
                temperature=0, max_tokens=output_cap,
                response_format={"type": "json_object"}, reasoning_effort="low",
                chat_template_kwargs={"clear_thinking": True})
    reserved = input_reservation + output_cap
    if reserved > live.LIMITS["tpm"]:
        raise ValueError("batch quota reservation exceeds NVIDIA TPM limit")
    labels = [f"CASE_{i}" for i in range(1, len(entries) + 1)]
    binding = {
        "config_sha256": CONFIG_SHA256,
        "snapshot": live.PIN,
        "phase": phase,
        "names": names,
        "jobs": [prod.digest(e["job"]) for e in entries],
        "candidates": [prod.digest(e["candidate"]) for e in entries],
        "rubrics": [prod.digest(e["scheme"]) for e in entries],
        "labels": labels,
        "prompt_sha256": prod.sha(prompt.encode("utf-8")),
        "request_sha256": prod.digest(body),
        "input_reservation": input_reservation,
        "output_cap": output_cap,
        "reserved_tokens": reserved,
        "batch_size": BATCH_SIZE,
    }
    batch_id = prod.digest(binding)
    return dict(batch_id=batch_id, binding=binding, entries=entries,
                body=body, labels=labels, items_by_label={
                    label: entry["items"] for label, entry in zip(labels, entries)},
                reserved_tokens=reserved)


def plan_batches(release: live.Release, phase: str) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    if phase not in release.jobs:
        raise ValueError(f"unknown V7 phase: {phase}")
    names = list(release.jobs[phase])
    if len(names) != len(set(names)):
        raise ValueError("duplicate case in pinned queue")
    batches: list[dict[str, Any]] = []
    deferred: list[dict[str, str]] = []
    pending: list[str] = []
    for name in names:
        if len(pending) == BATCH_SIZE:
            batches.append(build_batch(release, phase, pending))
            pending = []
        proposed = pending + [name]
        try:
            build_batch(release, phase, proposed)
        except TokenBudgetError:
            if pending:
                batches.append(build_batch(release, phase, pending))
                pending = [name]
                try:
                    build_batch(release, phase, pending)
                except TokenBudgetError as error:
                    deferred.append({"name": name, "reason": str(error)})
                    pending = []
            else:
                deferred.append({"name": name, "reason": "single case exceeds safe batch reservation"})
        else:
            pending = proposed
    if pending:
        batches.append(build_batch(release, phase, pending))
    planned = [name for batch in batches for name in batch["binding"]["names"]]
    if len(planned) != len(set(planned)) or set(planned) & {d["name"] for d in deferred}:
        raise ValueError("batch planner duplicated a case")
    if set(planned) | {d["name"] for d in deferred} != set(names):
        raise ValueError("batch plan lost a pinned queue case")
    return batches, deferred


def validate_batch_response(batch: dict[str, Any], response: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(response, dict) or response.get("model") != batch["body"]["model"]:
        raise ValueError("wrong returned judge model")
    choices = response.get("choices")
    if not isinstance(choices, list) or len(choices) != 1:
        raise ValueError("response must contain exactly one choice")
    choice = choices[0]
    if choice.get("finish_reason") != "stop" or response.get("error"):
        raise ValueError("incomplete batch response")
    raw = (choice.get("message") or {}).get("content")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("missing batch response content")
    parsed = marker.parse_batch_judge_response(raw, batch["labels"], batch["items_by_label"])
    for label, evaluations in parsed.items():
        entry = batch["entries"][batch["labels"].index(label)]
        answer = entry["candidate"].get("answer", "")
        for evaluation in evaluations:
            evidence = evaluation.get("evidence")
            if evidence and (not isinstance(evidence, str) or evidence not in answer):
                raise ValueError(f"unmatched candidate evidence for {label}")
    return parsed


def _usage_values(response: dict[str, Any]) -> tuple[int, int, int]:
    usage = response.get("usage") or {}
    if not isinstance(usage, dict):
        return 0, 0, 0
    prompt = usage.get("prompt_tokens", usage.get("prompt", 0))
    completion = usage.get("completion_tokens", usage.get("completion", 0))
    total = usage.get("total_tokens", usage.get("total"))
    prompt = prompt if type(prompt) is int and prompt >= 0 else 0
    completion = completion if type(completion) is int and completion >= 0 else 0
    total = total if type(total) is int and total >= 0 else prompt + completion
    return prompt, completion, total


def reserve_shared_quota(limiter, batch: dict[str, Any]) -> None:
    """Reserve actual assembled-prompt plus output budget in V7's shared NVIDIA scope."""
    limiter.acquire(prod.JUDGE, batch["reserved_tokens"], live.LIMITS)


def _distribute(total: int, weights: list[int]) -> list[int]:
    if not weights or total <= 0:
        return [0] * len(weights)
    denominator = sum(max(1, value) for value in weights)
    exact = [total * max(1, value) / denominator for value in weights]
    shares = [int(value) for value in exact]
    order = sorted(range(len(weights)), key=lambda i: (exact[i] - shares[i], -i), reverse=True)
    for index in order[:total - sum(shares)]:
        shares[index] += 1
    return shares


def grade_batch(release: live.Release, phase: str, batch: dict[str, Any],
                response: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Turn a complete batch response into independently V7-validated grades."""
    vercel = batch["body"]["model"] == live.gateway.MODEL
    if vercel:
        live.gateway.verify(response, batch["body"])
    parsed = validate_batch_response(batch, response)
    raw = response["choices"][0]["message"]["content"]
    prompt_usage, completion_usage, _ = _usage_values(response)
    prompt_weights = [
        len(json.dumps({"question": e["question"], "scheme": e["scheme"],
                        "candidate": e["candidate"]}, ensure_ascii=False).encode("utf-8"))
        for e in batch["entries"]
    ]
    completion_weights = [len(json.dumps(parsed[label], ensure_ascii=False).encode("utf-8"))
                          for label in batch["labels"]]
    prompt_shares = _distribute(prompt_usage, prompt_weights)
    completion_shares = _distribute(completion_usage, completion_weights)
    grades: list[dict[str, Any]] = []
    statuses: list[str] = []
    phase_key = "heldout" if phase == "heldout" else "expanded"
    for index, (entry, label) in enumerate(zip(batch["entries"], batch["labels"])):
        case_response = {
            "model": batch["body"]["model"],
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"results": [{"question_id": "CASE_1", "evaluations": parsed[label]}]},
                ensure_ascii=False)}}],
            "usage": {},
        }
        if vercel:
            case_response.update(usage=response["usage"],
                                 provider_metadata=live.gateway.gateway_metadata(response))
        prepared = (entry["job"], entry["candidate"], batch["body"], batch["reserved_tokens"])
        status, grade = live.evaluate(release, phase, prepared, case_response)
        cfg = grade["production"]["judge_config"]
        cfg.update(batch_size=len(batch["entries"]) if vercel else BATCH_SIZE, request_sha256=prod.digest(batch["body"]),
                   prompt_sha256=batch["binding"]["prompt_sha256"],
                   batch_config_sha256=batch["binding"]["config_sha256"], batch_id=batch["batch_id"],
                   batch_case_label=label, max_output_tokens=batch["body"]["max_tokens"])
        grade["production"] = prod.provenance(
            phase_key, entry["job"].get("model", "controlled"),
            release.audit.datasets[phase_key][2], entry["scheme"], entry["candidate"], cfg,
            marker.SCORING_ENGINE_VERSION, marker.PROMPT_VERSION)
        grade.update(raw_judge_response=raw, batch_case_id=label,
                     batch_question_ids=[row["job"]["question_id"] for row in batch["entries"]],
                     batch_id=batch["batch_id"], batch_size=len(batch["entries"]),
                     token_usage={"prompt": prompt_shares[index],
                                  "completion": completion_shares[index],
                                  "total": prompt_shares[index] + completion_shares[index]})
        if status == "valid":
            live.validate_live(release, phase_key, entry["job"].get("model", "controlled"),
                               entry["candidate"], grade, batch["body"], cfg)
        else:
            live.check(status == "manual_review" and not grade["counts_toward_performance"],
                        "unsafe non-valid batch grade")
        grades.append(grade)
        statuses.append(status)
    return grades, statuses


def shared_nvidia_limiter(api_key: str):
    """Use the same persisted NVIDIA/model quota scope as the existing V7 runner."""
    if not api_key:
        raise ValueError("NVIDIA API key is required")
    return live.QuotaLimiter(str(prod.ROOT / "data/quota_state_nvidia.json"),
                             provider="nvidia", project="default", api_key=api_key)


def _validate_saved(release: live.Release, phase: str, batch: dict[str, Any], record: dict[str, Any]):
    if record.get("binding") != batch["binding"]:
        raise ValueError("stale or foreign batch checkpoint")
    grades, statuses = grade_batch(release, phase, batch, record.get("response"))
    saved = record.get("grades")
    if not isinstance(saved, list) or len(saved) != len(grades):
        raise ValueError("batch checkpoint grade count mismatch")
    for new, old in zip(grades, saved):
        if not isinstance(old, dict):
            raise ValueError("invalid saved batch grade")
        new["timestamp"] = old.get("timestamp")
        if prod.digest(new) != prod.digest(old):
            raise ValueError("batch checkpoint replay mismatch")
    if record.get("statuses") != statuses:
        raise ValueError("batch checkpoint status mismatch")
    return record


def completed_batches(release: live.Release, phase: str, batches: list[dict[str, Any]],
                      output_root: Path = CONFIG_ROOT) -> dict[str, dict[str, Any]]:
    expected = {batch["batch_id"]: batch for batch in batches}
    result: dict[str, dict[str, Any]] = {}
    seen_cases: set[str] = set()
    folder = output_root / phase / "completed"
    for path in sorted(folder.glob("*.json")) if folder.exists() else []:
        if path.stem not in expected or path.stem in result:
            raise ValueError("foreign or duplicate completed batch")
        record = json.loads(path.read_bytes())
        _validate_saved(release, phase, expected[path.stem], record)
        names = record["binding"]["names"]
        if seen_cases.intersection(names):
            raise ValueError("duplicate model-question case across completed batches")
        seen_cases.update(names)
        result[path.stem] = record
    return result


def execute_batches(release: live.Release, phase: str, limiter, send, *,
                    output_root: Path = CONFIG_ROOT, writer_lock: Path | None = None) -> int:
    """Single-worker, one-shot batch runner. Uncertain sends stay reserved for inspection."""
    batches, deferred = plan_batches(release, phase)
    if phase == "pilot" and deferred:
        print("Pilot not dispatched: one or more controls exceed the safe quota envelope.")
        return 2
    if phase in ("main", "heldout") and not pilot_report(release, output_root)["passed"]:
        print("Production stopped: isolated V7 batch-size-5 pilot has not passed.")
        return 2
    lock_path = writer_lock or live.LIVE / "writer.lock"
    with live._FileLock(lock_path, timeout=0):
        if phase == "pilot" and any((live.LIVE / "pilot" / "inflight").glob("*.json")):
            raise TimeoutError("the original V7 pilot has an unresolved in-flight case")
        if phase == "pilot":
            completed_names = {path.stem for path in
                               (live.LIVE / "pilot" / "completed").glob("*.json")}
            repeated = completed_names & {name for batch in batches
                                          for name in batch["binding"]["names"]}
            if repeated:
                raise ValueError("batch pilot would repeat completed V7 controls; prepare a distinct control set")
        done = completed_batches(release, phase, batches, output_root)
        folder = output_root / phase
        for batch in batches:
            batch_id = batch["batch_id"]
            if batch_id in done:
                continue
            inflight = folder / "inflight" / (batch_id + ".json")
            if inflight.exists():
                raise ValueError("unresolved batch send; inspect its receipt before resuming")
            try:
                reserve_shared_quota(limiter, batch)
            except (live.DailyQuotaExhausted, live.ProviderQuotaExhausted, TimeoutError):
                print("Stopped before batch dispatch", batch_id)
                return 2
            live.freeze(inflight, json.dumps(batch["binding"], sort_keys=True).encode("utf-8"))
            try:
                response = send(batch["body"])
                _prompt, _completion, actual = _usage_values(response)
                if actual > 0:
                    limiter.reconcile(prod.JUDGE, estimated_tokens=batch["reserved_tokens"],
                                      actual_tokens=actual, limits=live.LIMITS)
                grades, statuses = grade_batch(release, phase, batch, response)
            except Exception as error:
                failure_path = folder / "failures" / (batch_id + ".json")
                live.freeze(failure_path, json.dumps({"binding": batch["binding"],
                    "error_type": type(error).__name__, "error": str(error)[:240]},
                    ensure_ascii=False, sort_keys=True).encode("utf-8"))
                print("Stopped safely; batch remains in-flight for inspection", batch_id,
                      type(error).__name__)
                return 2
            complete_path = folder / "completed" / (batch_id + ".json")
            live.freeze(complete_path, json.dumps({"binding": batch["binding"],
                "statuses": statuses, "grades": grades, "response": response},
                ensure_ascii=False, sort_keys=True).encode("utf-8"))
            inflight.unlink()
            print(phase, len(done) + 1, "/", len(batches), batch_id, statuses)
            done[batch_id] = {"binding": batch["binding"], "statuses": statuses,
                              "grades": grades, "response": response}
    return 0 if len(done) == len(batches) and not deferred else 2


def pilot_report(release: live.Release, output_root: Path = CONFIG_ROOT) -> dict[str, Any]:
    batches, deferred = plan_batches(release, "pilot")
    done = completed_batches(release, "pilot", batches, output_root)
    by_name = {}
    for batch in batches:
        record = done.get(batch["batch_id"])
        if record is None:
            continue
        for name, grade in zip(batch["binding"]["names"], record["grades"]):
            if name in by_name:
                raise ValueError("duplicate control grade")
            by_name[name] = grade
    mismatches = [name for name, job in release.jobs["pilot"].items()
                  if name not in by_name or not live.matched(job,
                      {"status": "manual_review" if by_name[name]["review_status"] == "manual_review" else "valid",
                       "grade": by_name[name]})]
    return {"completed": len(by_name), "expected": len(release.jobs["pilot"]),
            "deferred": len(deferred), "mismatches": mismatches,
            "passed": len(by_name) == len(release.jobs["pilot"]) and not deferred and not mismatches}


def manifest_for(release: live.Release, phase: str) -> dict[str, Any]:
    batches, deferred = plan_batches(release, phase)
    rows = [{"batch_id": b["batch_id"], "binding": b["binding"]} for b in batches]
    return {
        "config": CONFIG,
        "config_sha256": CONFIG_SHA256,
        "phase": phase,
        "expected_cases": len(release.jobs[phase]),
        "batches": rows,
        "deferred": deferred,
        "planned_cases": sum(len(b["binding"]["names"]) for b in batches),
        "request_count": len(batches),
        "manifest_sha256": prod.digest(rows),
    }


def write_manifest(release: live.Release, phase: str) -> Path:
    manifest = manifest_for(release, phase)
    path = CONFIG_ROOT / f"{phase}_manifest.json"
    live.freeze(path, json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8"))
    return path


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("pilot", "main", "heldout"), default="pilot", nargs="?")
    parser.add_argument("--run-live", action="store_true",
                        help="explicitly dispatch requests after all safety gates pass")
    parser.add_argument("--confirm-free-tier", action="store_true")
    args = parser.parse_args(argv)
    release = live.Release()
    path = write_manifest(release, args.phase)
    result = json.loads(path.read_text(encoding="utf-8"))
    sizes = [len(row["binding"]["names"]) for row in result["batches"]]
    print(json.dumps({"config": CONFIG_VERSION, "config_sha256": CONFIG_SHA256,
                      "manifest": str(path), "phase": args.phase,
                      "expected_cases": result["expected_cases"],
                      "planned_cases": result["planned_cases"],
                      "batch_sizes": sizes, "requests": result["request_count"],
                      "deferred": len(result["deferred"])}, indent=2))
    if args.run_live:
        if not args.confirm_free_tier:
            parser.error("live evaluation requires --run-live --confirm-free-tier")
        if prod.JUDGE not in marker.FREE_TIER_MODELS:
            parser.error("GLM judge is not on the configured free-tier allowlist")
        key = os.environ.get("NVIDIA_API_KEY")
        if not key:
            parser.error("NVIDIA_API_KEY is required")
        try:
            return execute_batches(release, args.phase, shared_nvidia_limiter(key),
                                   lambda body: live.transmit(body, key))
        except TimeoutError as error:
            print("Stopped before dispatch:", str(error))
            return 2
    return 0 if not result["deferred"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

