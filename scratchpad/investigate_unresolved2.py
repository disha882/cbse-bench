"""Read-only investigation of V3 unresolved failures. No checkpoint writes."""
import json, hashlib, os, sys, traceback
from pathlib import Path
from collections import Counter, defaultdict

ROOT = Path(".")
PIN = "92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22"
V3 = "boundless_reasoning_low_v3_spans_v1"
BASE = ROOT / "data/grades/ea465_v7_live" / PIN
V3BASE = BASE / "vercel" / V3
PROV_MAIN = V3BASE / "provisional" / "main"

sys.path.insert(0, str(ROOT))
import ea465_live as live
import ea465_vercel as gw
import production_v6 as prod

release = live.Release().routed("vercel", V3)
queue_main = set(release.jobs["main"])
ledger = gw.load_budget()

names = json.loads((ROOT / "scratchpad" / "v3_unresolved_investigation" / "failed_unresolved_names.json").read_text())
print("loaded names:", len(names))

out_dir = ROOT / "scratchpad" / "v3_unresolved_investigation"
out_dir.mkdir(parents=True, exist_ok=True)

# map recovery file by case
def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()

results = []
buckets = {
    "recovered_offline": [],
    "needs_new_judge_request": [],
    "needs_teacher_review": [],
    "billing_provenance_uncertain": [],
}

for idx, name in enumerate(names):
    rec = {
        "pair_name": name,
        "model": name.split("__", 1)[0],
        "question_id": name.split("__", 1)[1] if "__" in name else "",
    }

    # recovery_queue file
    rq_path = PROV_MAIN / "recovery_queue" / (name + ".json")
    rq = None
    if rq_path.is_file():
        try:
            rq = json.loads(rq_path.read_text(encoding="utf-8"))
        except Exception as e:
            rq = {"_read_error": str(e)}
    rec["recovery_file"] = str(rq_path) if rq_path.is_file() else None
    rec["recovery_status"] = (rq or {}).get("status")
    rec["failure_reason"] = (rq or {}).get("reason")
    rec["response_sha256_claimed"] = (rq or {}).get("response_sha256")
    rec["request_sha256_claimed"] = (rq or {}).get("request_sha256")
    rec["billed_cost_nanodollars"] = (rq or {}).get("billed_cost_nanodollars") or (rq or {}).get("held_nanodollars")

    # response file
    resp_path = PROV_MAIN / "responses" / (name + ".json")
    resp_exists = resp_path.is_file()
    resp_sha = None
    response_obj = None
    if resp_exists:
        try:
            raw_bytes = resp_path.read_bytes()
            resp_sha = hashlib.sha256(raw_bytes).hexdigest()
            response_obj = json.loads(raw_bytes.decode("utf-8"))
        except Exception as e:
            response_obj = {"_read_error": str(e)}
    rec["response_file"] = str(resp_path) if resp_exists else None
    rec["response_file_sha256"] = resp_sha
    rec["saved_response_exists"] = bool(resp_exists and isinstance(response_obj, dict) and "choices" in (response_obj or {}))

    # provenance: compare canonical digest of parsed response to claimed
    canonical_resp_sha = None
    if isinstance(response_obj, dict) and "_read_error" not in response_obj:
        try:
            canonical_resp_sha = prod.digest(response_obj)
        except Exception:
            canonical_resp_sha = None
    rec["response_canonical_sha256"] = canonical_resp_sha
    sha_match = None
    if rec["response_sha256_claimed"] and canonical_resp_sha:
        sha_match = (rec["response_sha256_claimed"] == canonical_resp_sha)
    rec["response_sha_matches_claim"] = sha_match

    # retired_inflight + receipt
    retired_path = PROV_MAIN / "retired_inflight" / (name + ".json")
    inflight_path = PROV_MAIN / "inflight" / (name + ".json")
    rec["retired_inflight_exists"] = retired_path.is_file()
    rec["inflight_exists"] = inflight_path.is_file()
    retired_obj = None
    if retired_path.is_file():
        try:
            retired_obj = json.loads(retired_path.read_text(encoding="utf-8"))
        except Exception:
            retired_obj = None
    rec["retired_receipt"] = retired_obj

    # completed checkpoint?
    completed_path = PROV_MAIN / "completed" / (name + ".json")
    rec["completed_exists"] = completed_path.is_file()

    # budget ticket
    ticket_name = f"{PIN}/{V3}/provisional_main/{name}"
    entry = ledger.get(ticket_name)
    rec["budget_ticket"] = ticket_name
    rec["budget_state"] = (entry or {}).get("state")
    rec["budget_amount"] = (entry or {}).get("amount")
    rec["budget_failure"] = (entry or {}).get("failure")
    rec["budget_reason"] = (entry or {}).get("reason")
    rec["budget_reconciliation_method"] = ((entry or {}).get("reconciliation") or {}).get("method")
    rec["budget_entry_present"] = isinstance(entry, dict)

    # V2 checkpoint anywhere?
    v2_found = []
    vroot = BASE / "vercel"
    if vroot.is_dir():
        for cfgdir in vroot.iterdir():
            if not cfgdir.is_dir(): continue
            cp = cfgdir / "main" / "completed" / (name + ".json")
            if cp.is_file():
                v2_found.append(str(cp))
    rec["v2_checkpoint_paths"] = v2_found

    # strict offline validation
    validation = {"attempted": False, "outcome": None, "status": None, "grade_awarded": None,
                  "error_type": None, "error_message": None, "charge": None,
                  "is_case_validation_failure": None}
    # decide if we should attempt
    attempt = False
    attempt_reason = ""
    if rec["saved_response_exists"] and (sha_match is True or sha_match is None):
        attempt = True
    rec["validation_attempt_reason"] = "response present + sha ok/unknown" if attempt else "no usable saved response"

    if attempt:
        validation["attempted"] = True
        try:
            prepared = release.prepare("main", name)
            x, a, body, est = prepared
            # receipt match check (retired)
            try:
                binding = live.receipt("main", name, prepared, release=release, config=V3)
                if isinstance(retired_obj, dict):
                    if retired_obj != binding:
                        validation["receipt_mismatch"] = True
            except Exception:
                pass
            # verify
            gw.verify(response_obj, body, config=V3)
            charge = gw.usage_cost(response_obj, body)
            validation["charge"] = charge
            status, grade = live.evaluate(release, "main", prepared, response_obj, config=V3)
            validation["outcome"] = "success"
            validation["status"] = status
            validation["grade_awarded"] = (grade.get("awarded_marks") if isinstance(grade, dict) else None)
            validation["grade_review_status"] = (grade.get("review_status") if isinstance(grade, dict) else None)
        except Exception as e:
            validation["outcome"] = "failure"
            validation["error_type"] = type(e).__name__
            validation["error_message"] = str(e)[:300]
            try:
                validation["is_case_validation_failure"] = gw.is_case_validation_failure(e)
            except Exception:
                validation["is_case_validation_failure"] = None
            # gateway verify/usage failure?
            if type(e).__name__ in ("ValueError",) and ("gateway" in str(e).lower() or "cost" in str(e).lower() or "usage" in str(e).lower() or "route" in str(e).lower()):
                validation["provenance_failure"] = True

    rec["validation"] = validation

    # Classification
    bucket = None
    # 1. billing/provenance uncertain
    billing_flags = []
    if rec["recovery_status"] == "ungraded_uncertain_charge":
        billing_flags.append("uncertain_terminal_no_response")
    if not rec["saved_response_exists"]:
        billing_flags.append("no_saved_response")
    if sha_match is False:
        billing_flags.append("response_sha_mismatch")
    if not rec["retired_inflight_exists"]:
        billing_flags.append("missing_retired_inflight")
    if not rec["budget_entry_present"]:
        billing_flags.append("missing_budget_ticket")
    if rec["budget_state"] not in ("reserved", "billed_pending_validation", gw.BILLED_FAILED, gw.UNCERTAIN_TERMINAL, "settled"):
        billing_flags.append("unexpected_budget_state")
    # receipt mismatch from validation
    if validation.get("receipt_mismatch"):
        billing_flags.append("receipt_mismatch")
    # provenance failure from gateway verify/usage
    if validation.get("provenance_failure"):
        billing_flags.append("gateway_provenance_failure")

    if billing_flags:
        bucket = "billing_provenance_uncertain"
    elif validation["attempted"] and validation["outcome"] == "success":
        if validation["status"] == "valid":
            bucket = "recovered_offline"
        elif validation["status"] == "manual_review":
            bucket = "needs_teacher_review"
        else:
            bucket = "needs_new_judge_request"
    elif validation["attempted"] and validation["outcome"] == "failure":
        if validation.get("is_case_validation_failure"):
            bucket = "needs_new_judge_request"
        else:
            bucket = "billing_provenance_uncertain"
    else:
        # no attempt but billed failed with response? shouldn't happen
        if rec["recovery_status"] == "ungraded_recovery":
            bucket = "needs_new_judge_request"
        else:
            bucket = "billing_provenance_uncertain"

    rec["bucket"] = bucket
    rec["billing_flags"] = billing_flags
    buckets[bucket].append(name)

    results.append(rec)

    if (idx + 1) % 50 == 0:
        print(f"processed {idx+1}/{len(names)}", flush=True)

# Deduplicate lists (by name; already unique from failed_unresolved set)
for b in buckets:
    buckets[b] = sorted(set(buckets[b]))

# Write outputs
(out_dir / "investigation_results.json").write_text(json.dumps(results, indent=2))
for b, lst in buckets.items():
    (out_dir / f"{b}.json").write_text(json.dumps(lst, indent=2))

summary = {
    "total_failed_unresolved": len(names),
    "recovered_offline": len(buckets["recovered_offline"]),
    "needs_new_judge_request": len(buckets["needs_new_judge_request"]),
    "needs_teacher_review": len(buckets["needs_teacher_review"]),
    "billing_provenance_uncertain": len(buckets["billing_provenance_uncertain"]),
    "sum_buckets": sum(len(v) for v in buckets.values()),
    "validation_attempted": sum(1 for r in results if r["validation"]["attempted"]),
    "validation_success": sum(1 for r in results if r["validation"].get("outcome") == "success"),
    "validation_failure": sum(1 for r in results if r["validation"].get("outcome") == "failure"),
    "case_validation_failures": sum(1 for r in results if r["validation"].get("is_case_validation_failure") is True),
    "saved_response_exists": sum(1 for r in results if r["saved_response_exists"]),
    "sha_match_true": sum(1 for r in results if r["response_sha_matches_claim"] is True),
    "sha_match_false": sum(1 for r in results if r["response_sha_matches_claim"] is False),
    "uncertain_terminal": sum(1 for r in results if r["recovery_status"] == "ungraded_uncertain_charge"),
}
(out_dir / "summary.json").write_text(json.dumps(summary, indent=2))
print(json.dumps(summary, indent=2))

# reason breakdown
reasons = Counter(r["failure_reason"] for r in results)
print("\nTop failure reasons:")
for k, v in reasons.most_common(15):
    print(f"  {v:4d} {k}")

# validation error types
errs = Counter(r["validation"].get("error_type") for r in results if r["validation"].get("outcome") == "failure")
print("\nValidation error types:")
for k, v in errs.most_common():
    print(f"  {v:4d} {k}")

# billing flags
bflags = Counter()
for r in results:
    for f in r["billing_flags"]:
        bflags[f] += 1
print("\nBilling flags:")
for k, v in bflags.most_common():
    print(f"  {v:4d} {k}")
