"""Independently gated adaptive Boundless batches using the shared V7 queue and budget."""
import argparse
from datetime import datetime, timezone
import json
import os

import ea465_live as live
import ea465_vercel as gateway
import ea465_v7_batch5 as batching
import production_v6 as prod

VERSION = "boundless_adaptive_v1"
CONFIG = prod.digest([VERSION, gateway.MODEL, gateway.URL, "boundless", batching.CONFIG_SHA256])
PENDING_BATCH_ID = "b37de2afe6428c6e0230b47ae0dec9fc434829da1584c296d9722bdf8824d031"
PENDING_BATCH_COST = 805854


def build(release, phase, names):
    batch = batching.build_batch(release, phase, names)
    if len({entry["job"]["question_id"] for entry in batch["entries"]}) != len(names):
        raise ValueError("duplicate question within a batch")
    body = gateway.payload(batch["body"])
    body["max_tokens"] = min(body["max_tokens"], *(release.prepare(phase, name)[2]["max_tokens"] for name in names))
    batch["body"] = body
    batch["binding"].update(config_sha256=CONFIG, request_sha256=prod.digest(body),
                            batch_size=len(names), output_cap=body["max_tokens"])
    batch["batch_id"] = prod.digest(batch["binding"])
    return batch


def plan(release, phase, pending, allowed):
    index = 0
    while pending:
        ceiling = (1, 2, 3, 4, 5)[min(index, 4)] if phase == "pilot" else 5
        chosen, questions = [], set()
        for name in pending:
            qid = release.jobs[phase][name]["question_id"]
            if qid not in questions:
                chosen.append(name)
                questions.add(qid)
            if len(chosen) == ceiling:
                break
        for size in sorted(allowed, reverse=True):
            if size > len(chosen):
                continue
            try:
                batch = build(release, phase, chosen[:size])
            except batching.TokenBudgetError:
                continue
            yield batch
            used = set(chosen[:size])
            pending = [name for name in pending if name not in used]
            break
        else:
            raise ValueError("no pilot-validated size fits next request")
        index += 1


def replay(release, root, phase, allowed=None):
    rows, sizes = {}, set()
    for path in (root / phase / "completed").glob("*.json"):
        record = json.loads(path.read_bytes())
        names = record["binding"]["names"]
        batch = build(release, phase, names)
        live.check(path.stem == batch["batch_id"] and record["binding"] == batch["binding"]
                   and not rows.keys() & set(names), "foreign or duplicate batch")
        live.check(allowed is None or len(names) in allowed, "unvalidated batch size")
        grades, statuses = batching.grade_batch(release, phase, batch, record["response"])
        live.check(len(record["grades"]) == len(names) and statuses == record["statuses"], "batch status")
        for name, grade, saved, status in zip(names, grades, record["grades"], statuses):
            grade["timestamp"] = saved["timestamp"]
            live.check(prod.digest(grade) == prod.digest(saved), "batch grade replay")
            rows[name] = dict(grade=grade, status=status)
        sizes.add(len(names))
    return rows, sizes


def gate(release, root):
    rows, sizes = replay(release, root, "pilot")
    decision_root = root.parent / gateway.VERSION
    report = gateway.adjudicated_report(release, decision_root, rows)
    live.check(report["passed"] and len(rows) == 20, "adaptive pilot incomplete or mismatched")
    return sizes


def production_rows(release, base, phase):
    root = base / "vercel" / VERSION
    if not (root / phase / "completed").exists():
        return {}
    return replay(release, root, phase, gate(release, root))[0]


def reconcile_pending_pilot_batch():
    """Offline-settle the billed, reasoning-exhausted adaptive pilot batch.

    The saved response is preserved. No grade is created and no charge is
    recorded. The receipt is archived through the existing retired-inflight
    mechanism. Repeated calls are idempotent.
    """
    folder = live.LIVE / "vercel" / VERSION / "pilot"
    prefix = f"{live.PIN}/{VERSION}/pilot/"
    ticket = prefix + PENDING_BATCH_ID
    inflight = folder / "inflight" / (PENDING_BATCH_ID + ".json")
    retired = folder / "retired_inflight" / (PENDING_BATCH_ID + ".json")
    response_path = folder / "responses" / (PENDING_BATCH_ID + ".json")
    completed = folder / "completed" / (PENDING_BATCH_ID + ".json")
    if not response_path.is_file() or completed.exists():
        raise ValueError("saved response missing or a completion already exists")
    if inflight.is_file():
        receipt_bytes = inflight.read_bytes()
    elif retired.is_file():
        receipt_bytes = retired.read_bytes()
    else:
        raise ValueError("adaptive batch receipt missing")
    receipt = json.loads(receipt_bytes)
    if (not isinstance(receipt, dict) or receipt.get("snapshot") != live.PIN
            or receipt.get("phase") != "pilot"
            or not isinstance(receipt.get("names"), list) or not receipt["names"]):
        raise ValueError("malformed adaptive batch receipt")
    release = live.Release().routed("vercel")
    batch = build(release, "pilot", receipt["names"])
    if batch["batch_id"] != PENDING_BATCH_ID or batch["binding"] != receipt:
        raise ValueError("adaptive batch identity or hash mismatch")
    if receipt["request_sha256"] != prod.digest(batch["body"]):
        raise ValueError("adaptive batch request digest mismatch")
    if any((folder / "completed" / (name + ".json")).exists() for name in receipt["names"]):
        raise ValueError("adaptive batch case already has a completion")
    response = json.loads(response_path.read_bytes())
    try:
        gateway.verify(response, batch["body"])
        charge = gateway.usage_cost(response, batch["body"])
    except Exception as error:
        raise ValueError("saved adaptive response failed gateway verification") from error
    if charge != PENDING_BATCH_COST:
        raise ValueError("unexpected adaptive batch billed amount")
    choice = response["choices"][0]
    message = choice.get("message") or {}
    usage = response.get("usage") or {}
    details = usage.get("completion_tokens_details") or {}
    evidence = dict(finish_reason=choice.get("finish_reason"), content=message.get("content"),
                    reasoning_tokens=details.get("reasoning_tokens"),
                    completion_tokens=usage.get("completion_tokens"),
                    max_tokens=batch["body"]["max_tokens"])
    if not (evidence["finish_reason"] == "length" and evidence["content"] == ""
            and evidence["reasoning_tokens"] == evidence["completion_tokens"]
            and evidence["completion_tokens"] == evidence["max_tokens"]):
        raise ValueError("saved adaptive response is not reasoning-exhausted")
    try:
        batching.grade_batch(release, "pilot", batch, response)
    except ValueError as error:
        if str(error) != "incomplete batch response":
            raise
    else:
        raise ValueError("saved adaptive response unexpectedly contains a grade")
    response_digest = prod.digest(response)
    with live._FileLock(live.LIVE / "writer.lock", timeout=0):
        with gateway.budget_lock():
            ledger = gateway.load_budget()
            other_pending = [key for key, row in ledger.items()
                             if key.startswith(prefix) and key != ticket
                             and row.get("state") in ("reserved", "billed_pending_validation")]
            if other_pending:
                raise ValueError("unexpected pending adaptive pilot batch")
            entry = ledger.get(ticket)
            if (not isinstance(entry, dict) or entry.get("phase") != "pilot"
                    or entry.get("request") != receipt["request_sha256"]
                    or entry.get("cases") != len(receipt["names"])):
                raise ValueError("adaptive batch ledger binding mismatch")
            if entry.get("state") == gateway.BILLED_FAILED:
                marker = entry.get("reconciliation") or {}
                if (entry.get("amount") != charge
                        or entry.get("outcome") != "failed_terminal_no_grade"
                        or marker.get("outcome") != "failed_terminal_no_grade"
                        or marker.get("response_sha256") != response_digest
                        or marker.get("receipt_sha256") != prod.digest(receipt)
                        or marker.get("request") != receipt["request_sha256"]
                        or marker.get("reported_cost_nanodollars") != charge
                        or marker.get("retired_inflight") != str(retired)
                        or marker.get("completion_checkpoint_created") is not False
                        or inflight.exists() or not retired.is_file()
                        or retired.read_bytes() != receipt_bytes):
                    raise ValueError("existing adaptive batch settlement conflicts")
                return dict(status="already_reconciled", batch_id=PENDING_BATCH_ID,
                            reported_cost_nanodollars=charge, state=entry["state"],
                            retired_inflight=str(retired))
            if entry.get("state") != "billed_pending_validation" or entry.get("amount") != charge:
                raise ValueError("adaptive batch is not in the expected billed-pending state")
            if inflight.is_file():
                live.freeze(retired, receipt_bytes)
                inflight.unlink()
            elif not retired.is_file() or retired.read_bytes() != receipt_bytes:
                raise ValueError("adaptive batch inflight receipt mismatch")
            entry.update(state=gateway.BILLED_FAILED, outcome="failed_terminal_no_grade",
                         reconciliation=dict(
                             method="offline_reasoning_exhausted_adaptive_pilot_batch",
                             outcome="failed_terminal_no_grade",
                             response_sha256=response_digest,
                             receipt_sha256=prod.digest(receipt),
                             request=receipt["request_sha256"],
                             reserved_nanodollars=gateway.reserve_cost(batch["body"]),
                             reported_cost_nanodollars=charge,
                             evidence=evidence,
                             retired_inflight=str(retired),
                             completion_checkpoint_created=False,
                             timestamp=datetime.now(timezone.utc).isoformat()))
            live.atomic(gateway.BUDGET, ledger)
    return dict(status="reconciled", batch_id=PENDING_BATCH_ID,
                reported_cost_nanodollars=charge, state=gateway.BILLED_FAILED,
                retired_inflight=str(retired))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("plan", "pilot", "revalidate", "main", "heldout", "reconcile"))
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    release = live.Release().routed("vercel")
    root = live.LIVE / "vercel" / VERSION
    phase = args.phase
    sizes = set(range(1, 6))
    if phase == "reconcile":
        if args.live:
            parser.error("--live is not valid for offline batch reconciliation")
        print(json.dumps(reconcile_pending_pilot_batch(), sort_keys=True))
        return 0
    if phase == "plan":
        print([len(b["entries"]) for b in plan(release, "pilot", list(release.jobs["pilot"]), sizes)])
        return
    if phase == "revalidate":
        print("Approved sizes", sorted(gate(release, root)))
        return
    if not args.live or not os.getenv("AI_GATEWAY_API_KEY"):
        parser.error("explicit --live and AI_GATEWAY_API_KEY required")
    with live._FileLock(live.LIVE / "writer.lock", timeout=0):
        ledger = gateway.load_budget()
        live.check(bool(ledger) and any(x["state"] == "settled" and x.get("phase") == "diagnostic" for x in ledger.values())
                   and live.completed(release, "diagnostic", root.parent / gateway.VERSION), "gateway diagnostic required")
        live.check(not gateway.inflight_claims(phase), "unresolved production request")
        if phase == "pilot":
            done = replay(release, root, phase)[0]
        else:
            sizes = gate(release, root)
            if phase == "heldout":
                live.check(len(live.merged(release, "main", live.LIVE)) == len(release.jobs["main"]), "main incomplete")
            done = live.merged(release, phase, live.LIVE)
        pending = [name for name in release.jobs[phase] if name not in done]
        # Keep pilot groups stable across restart.
        if phase == "pilot":
            pending = list(release.jobs[phase])
        for batch in plan(release, phase, pending, sizes):
            names = batch["binding"]["names"]
            if all(name in done for name in names):
                continue
            live.check(not any(name in done for name in names), "partial batch overlap")
            for claim_name in names:
                live.check(not gateway.inflight_claims(phase, claim_name),
                           "inflight claim overlaps batch")
            ticket = f"{live.PIN}/{VERSION}/{phase}/" + batch["batch_id"]
            body = batch["body"]
            gateway.reserve_persisted(ticket, gateway.reserve_cost(body), phase=phase,
                                      cases=len(names), request=prod.digest(body))
            inflight = root / phase / "inflight" / (batch["batch_id"]+".json")
            live.atomic(inflight, batch["binding"])
            try:
                response = gateway.send(body, os.environ["AI_GATEWAY_API_KEY"])
                live.atomic(root / phase / "responses" / inflight.name, response)
                gateway.verify(response, body)
                charge = gateway.usage_cost(response, body)
                gateway.update_ledger(ticket, state="billed_pending_validation", amount=charge,
                                      usage=response["usage"])
                grades, statuses = batching.grade_batch(release, phase, batch, response)
                live.atomic(root / phase / "completed" / inflight.name, dict(binding=batch["binding"],
                            response=response, grades=grades, statuses=statuses))
            except Exception as error:
                print("Stopped with pending receipt", type(error).__name__, gateway.safe_reason(error))
                return 2
            gateway.update_ledger(ticket, state="settled", valid_cases=statuses.count("valid"))
            inflight.unlink()
        if phase == "pilot":
            print("Completed controls", len(replay(release, root, phase)[0]), "Run revalidate with teacher decisions.")


if __name__ == "__main__":
    raise SystemExit(main())
