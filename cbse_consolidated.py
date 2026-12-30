"""Offline consolidated CBSE-Bench evaluation preparation.

Reads existing grade files and Vercel checkpoints. Never modifies grades,
never calls live APIs. Outputs reports under data/consolidated.
"""
import argparse, json, os, glob, hashlib
from collections import defaultdict, Counter
from pathlib import Path

ROOT = Path(".")
CONS = ROOT / "data" / "consolidated"
PIN = "92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22"
V3_CONFIG = "boundless_reasoning_low_v3_spans_v1"

def _ensure():
    CONS.mkdir(parents=True, exist_ok=True)

def _sha(x):
    return hashlib.sha256(x.encode()).hexdigest() if isinstance(x, str) else None

def scan_grades():
    """Yield canonical grade records from all jsonl grade files + Vercel completed checkpoints."""
    records = []
    # jsonl grade files
    for path in glob.glob("data/grades/**/*.jsonl", recursive=True):
        if "ea465_v7_live" in path:
            continue
        try:
            for line in open(path, encoding="utf-8"):
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                prod = rec.get("production") or {}
                model = rec.get("evaluated_model_id") or prod.get("model")
                qid = rec.get("question_id")
                if not (model and qid):
                    continue
                ans_hash = prod.get("answer_sha256")
                rubric_hash = prod.get("marking_sha256") or prod.get("rubric_sha256")
                awarded = rec.get("awarded_marks")
                status = rec.get("review_status") or ("valid" if awarded is not None else "unknown")
                records.append(dict(
                    source="jsonl", path=path, model=model, question_id=qid,
                    answer_hash=ans_hash, rubric_hash=rubric_hash,
                    awarded_marks=awarded, review_status=status,
                    judge=rec.get("judge_model_id"), provider=rec.get("judge_provider"),
                ))
        except Exception:
            pass
    # Vercel completed checkpoints (official + provisional)
    v3_base = Path("data/grades/ea465_v7_live") / PIN / "vercel" / V3_CONFIG
    for kind in ("main/completed", "provisional/main/completed"):
        d = v3_base / kind
        if not d.is_dir():
            continue
        for fp in d.glob("*.json"):
            try:
                rec = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                continue
            # name: model__qid
            name = fp.stem
            if "__" not in name:
                continue
            model, qid = name.split("__", 1)
            # grade status from checkpoint
            grade = rec.get("grade") if isinstance(rec, dict) else None
            awarded = None
            if isinstance(grade, dict):
                awarded = grade.get("awarded_marks") or grade.get("score")
            status = rec.get("status") or "valid"
            if status not in ("valid", "manual_review"):
                status = "valid"
            if isinstance(rec, dict) and rec.get("manual_review"):
                status = "manual_review"
            records.append(dict(
                source="vercel_v3", path=str(fp), model=model, question_id=qid,
                answer_hash=None, rubric_hash=None,
                awarded_marks=awarded, review_status=status,
                judge="zai/glm-5.3-flash", provider="vercel",
                provisional=("provisional" in kind),
            ))
    return records

def dedup(records):
    """Dedup by (model, question_id, answer_hash, rubric_hash). Keep first.

    Records with missing (None or empty) candidate/rubric hashes are never
    collapsed with one another: their provenance is preserved and they are
    reported as ambiguous.
    """
    seen = set()
    out = []
    for idx, r in enumerate(records):
        ah = r.get("answer_hash")
        rh = r.get("rubric_hash")
        if not ah or not rh:
            # Preserve provenance; do not collapse hashless records.
            key = (r.get("model"), r.get("question_id"), ah, rh, idx, id(r))
        else:
            key = (r.get("model"), r.get("question_id"), ah, rh)
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out

def aggregate():
    _ensure()
    recs = scan_grades()
    deduped = dedup(recs)
    # coverage by model
    by_model = defaultdict(lambda: Counter())
    for r in deduped:
        by_model[r["model"]][r.get("review_status", "unknown")] += 1
    report = dict(
        total_raw=len(recs),
        total_deduped=len(deduped),
        by_model={m: dict(c) for m, c in by_model.items()},
    )
    (CONS / "coverage.json").write_text(json.dumps(report, indent=2, sort_keys=True))
    # csv
    lines = ["model,status,count"]
    for m in sorted(by_model):
        for s in sorted(by_model[m]):
            lines.append(f"{m},{s},{by_model[m][s]}")
    (CONS / "coverage.csv").write_text("\n".join(lines) + "\n")
    return report

def recovery_queue():
    _ensure()
    import ea465_live as live
    import ea465_vercel as v
    items = []
    # V3 provisional terminal failures
    ledger = v.load_budget()
    term = v.terminal_failed_names("provisional_main", ledger, V3_CONFIG)
    for name in term:
        items.append(dict(source="vercel_v3_provisional", case=name, config=V3_CONFIG, phase="provisional_main"))
    # recovery_queue dirs
    base = Path("data/grades/ea465_v7_live") / PIN / "vercel"
    for rq in base.rglob("recovery_queue/*.json"):
        try:
            rec = json.loads(rq.read_text())
            items.append(dict(source="recovery_queue_file", path=str(rq), **rec))
        except Exception:
            pass
    # billed_pending ledger entries (unresolved)
    for ticket, entry in ledger.items():
        if entry.get("state") == "billed_pending_validation":
            items.append(dict(source="ledger_billed_pending", ticket=ticket, amount=entry.get("amount")))
    report = dict(count=len(items), items=items)
    (CONS / "recovery_queue.json").write_text(json.dumps(report, indent=2))
    return report

def classify_v2_checkpoints(queue_set, v7_ledger, checkpoint_records):
    """Classify V2 checkpoints for queue pairs.

    Returns (compatible, historical_manual_review, conflict, ambiguous) sets.
    A checkpoint is compatible only when both answer and rubric hashes are
    non-empty and agree with the V7 ledger. Manual-review checkpoints are kept
    separate. Records with missing or empty hashes are reported as ambiguous
    and never establish equivalence. Configuration compatibility is NOT
    established here; callers must treat these as historical, not authoritative.
    """
    compatible = set()
    historical_mr = set()
    conflict = set()
    ambiguous = set()
    for name, rec in (checkpoint_records or {}).items():
        if name not in queue_set:
            continue
        lr = (v7_ledger or {}).get(name)
        if not isinstance(lr, dict) or lr.get("status") != "pending_glm":
            continue
        lr_ans = lr.get("answer_sha256")
        lr_rub = lr.get("rubric_sha256")
        if not lr_ans or not lr_rub:
            ambiguous.add(name)
            continue
        if not isinstance(rec, dict):
            conflict.add(name)
            continue
        grade = rec.get("grade") if isinstance(rec.get("grade"), dict) else {}
        prod = grade.get("production") if isinstance(grade.get("production"), dict) else {}
        ans_hash = prod.get("answer_sha256")
        rub_hash = prod.get("rubric_sha256") or prod.get("marking_sha256")
        if not ans_hash or not rub_hash:
            ambiguous.add(name)
            continue
        ans_ok = ans_hash == lr_ans
        rub_ok = rub_hash == lr_rub
        manual = (rec.get("status") == "manual_review"
                  or grade.get("review_status") == "manual_review")
        valid = (rec.get("status") == "valid"
                 and grade.get("review_status") in ("ok", "valid"))
        if not (ans_ok and rub_ok):
            conflict.add(name)
        elif valid:
            compatible.add(name)
        elif manual:
            historical_mr.add(name)
        else:
            conflict.add(name)
    return compatible, historical_mr, conflict, ambiguous


def main_status_map(queue_ids, v2_records, v7_ledger, provisional_set,
                    provisional_mr_set, terminal_set):
    """Return a dict mapping each queue pair name to a single primary status.

    A valid newer provisional record is never suppressed by an incompatible
    or unapproved historical checkpoint. Precedence: valid provisional >
    compatible V2 > historical manual-review V2 > ambiguous > conflict >
    provisional manual review > terminal failure > unattempted.
    Terminal failures already covered by V2 or provisional checkpoints are
    reported as historical_failed_attempt overlays, not primary statuses.
    """
    compatible, hist_mr, conflict, ambiguous = classify_v2_checkpoints(
        set(queue_ids), v7_ledger, v2_records)
    v2_names = compatible | hist_mr | conflict | ambiguous
    out = {}
    for name in queue_ids:
        valid_provisional = (name in provisional_set
                             and name not in provisional_mr_set)
        if valid_provisional:
            out[name] = "provisional_valid"
        elif name in compatible:
            out[name] = "historical_compatible_valid"
        elif name in hist_mr:
            out[name] = "historical_manual_review"
        elif name in ambiguous:
            out[name] = "ambiguous"
        elif name in conflict:
            out[name] = "official_conflict"
        elif name in provisional_mr_set:
            out[name] = "provisional_manual_review"
        elif name in provisional_set:
            out[name] = "provisional_valid"
        elif (name in terminal_set and name not in v2_names
              and name not in provisional_set):
            out[name] = "failed_unresolved"
        elif name in terminal_set:
            out[name] = "historical_failed_attempt"
        else:
            out[name] = "unattempted"
    return out


def _read_checkpoint(fp):
    try:
        return json.loads(fp.read_bytes())
    except Exception:
        return None


def progress():
    _ensure()
    import ea465_live as live
    import ea465_vercel as v
    release = live.Release().routed("vercel", V3_CONFIG)
    ledger = v.load_budget()
    # Independent V7 ledger used for scope comparison and hash verification.
    v7_main_ledger_path = Path("data/results/ea465_v7") / PIN / "main" / "ledger.jsonl"
    v7_heldout_ledger_path = Path("data/results/ea465_v7") / PIN / "heldout" / "ledger.jsonl"
    v7_main_ledger = {}
    v7_heldout_ledger = {}
    for path, target in ((v7_main_ledger_path, v7_main_ledger),
                         (v7_heldout_ledger_path, v7_heldout_ledger)):
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                name = str(rec.get("model")) + "__" + str(rec.get("question_id"))
                target[name] = rec

    queue_set = set(release.jobs["main"])
    heldout_queue_set = set(release.jobs["heldout"])
    vroot = Path("data/grades/ea465_v7_live") / PIN / "vercel"

    # Read V2 checkpoints once into memory for a consistent snapshot.
    main_v2_records = {}
    heldout_v2_records = {}
    v2_main_checkpoint_names = set()
    v2_heldout_checkpoint_names = set()
    if vroot.is_dir():
        for cfgdir in vroot.iterdir():
            if not cfgdir.is_dir():
                continue
            for split, recs, nameset in (("main", main_v2_records, v2_main_checkpoint_names),
                                         ("heldout", heldout_v2_records, v2_heldout_checkpoint_names)):
                cdir = cfgdir / split / "completed"
                if not cdir.is_dir():
                    continue
                qset = queue_set if split == "main" else heldout_queue_set
                for fp in cdir.glob("*.json"):
                    name = fp.stem
                    if name not in qset:
                        continue
                    if name in recs:
                        continue
                    recs[name] = _read_checkpoint(fp)
                    nameset.add(name)

    main_compat, main_hist_mr, main_conflict, main_ambiguous = classify_v2_checkpoints(
        queue_set, v7_main_ledger, main_v2_records)
    heldout_compat, heldout_hist_mr, heldout_conflict, heldout_ambiguous = classify_v2_checkpoints(
        heldout_queue_set, v7_heldout_ledger, heldout_v2_records)
    official = main_compat
    historical_manual_review = main_hist_mr
    official_conflicts = main_conflict
    ambiguous_provenance = main_ambiguous
    heldout_official = heldout_compat
    heldout_historical_mr = heldout_hist_mr
    heldout_conflicts = heldout_conflict
    heldout_ambiguous = heldout_ambiguous
    v2_checkpoint_pairs = v2_main_checkpoint_names
    heldout_v2_checkpoint_pairs = v2_heldout_checkpoint_names

    # Provisional checkpoints (V3).
    prov_dir = Path("data/grades/ea465_v7_live") / PIN / "vercel" / V3_CONFIG / "provisional" / "main" / "completed"
    prov_files = {f.stem: f for f in prov_dir.glob("*.json")} if prov_dir.is_dir() else {}
    prov = set(prov_files)
    prov_mr = set()
    prov_records = {}
    for name, f in prov_files.items():
        r = _read_checkpoint(f)
        prov_records[name] = r
        st = r.get("status") if isinstance(r, dict) else None
        if isinstance(r, dict) and r.get("manual_review"):
            st = "manual_review"
        if st == "manual_review":
            prov_mr.add(name)
    term = set(v.terminal_failed_names("provisional_main", ledger, V3_CONFIG))

    heldout_prov_dir = Path("data/grades/ea465_v7_live") / PIN / "vercel" / V3_CONFIG / "provisional" / "heldout" / "completed"
    heldout_prov_files = {f.stem: f for f in heldout_prov_dir.glob("*.json")} if heldout_prov_dir.is_dir() else {}
    heldout_prov = set(heldout_prov_files)
    heldout_prov_mr = set()
    for name, f in heldout_prov_files.items():
        r = _read_checkpoint(f)
        st = r.get("status") if isinstance(r, dict) else None
        if isinstance(r, dict) and r.get("manual_review"):
            st = "manual_review"
        if st == "manual_review":
            heldout_prov_mr.add(name)
    heldout_term = set(v.terminal_failed_names("heldout", ledger, V3_CONFIG))

    main_status = main_status_map(
        list(release.jobs["main"]), main_v2_records, v7_main_ledger,
        prov, prov_mr, term)
    heldout_status = main_status_map(
        list(release.jobs["heldout"]), heldout_v2_records, v7_heldout_ledger,
        heldout_prov, heldout_prov_mr, heldout_term)
    models = sorted({n.split("__", 1)[0] for n in release.jobs["main"]})
    rows = []
    for m in models:
        qids = [n for n in release.jobs["main"] if n.split("__", 1)[0] == m]
        qset_m = set(qids)
        statuses = [main_status.get(n) for n in qids]
        sc = Counter(statuses)
        provisional_valid_ids = [n for n in qids if main_status.get(n) == "provisional_valid"]
        provisional_mr_ids = [n for n in qids if main_status.get(n) == "provisional_manual_review"]
        provisional_ids = provisional_valid_ids + provisional_mr_ids
        failed_unresolved_ids = [n for n in qids if main_status.get(n) == "failed_unresolved"]
        historical_failed_ids = [n for n in qids if main_status.get(n) == "historical_failed_attempt"]
        failed_all_ids = [n for n in qids if n in term]
        official_conflicts_model = [n for n in official_conflicts
                                   if n.split("__", 1)[0] == m]
        historical_mr_model = [n for n in historical_manual_review
                               if n.split("__", 1)[0] == m]
        ambiguous_model = [n for n in ambiguous_provenance
                           if n.split("__", 1)[0] == m]
        remaining = sc.get("unattempted", 0)
        auth_validated = sum(1 for n in qids
                             if isinstance(v7_main_ledger.get(n), dict)
                             and v7_main_ledger[n].get("status") == "valid")
        historical_compat = len([n for n in qids if n in official])
        historical_compat_primary = sum(1 for n in qids if main_status.get(n) == "historical_compatible_valid")
        historical_mr_primary = sum(1 for n in qids if main_status.get(n) == "historical_manual_review")
        # Outstanding validation workload includes historical-compatible grades
        # that still require replay/configuration verification. Distinct from
        # the outstanding API request workload (remaining/unattempted).
        outstanding_validation = len(qids) - auth_validated
        outstanding_api_requests = remaining
        rows.append(dict(
            model=m,
            queue=len(qids),
            validated=auth_validated,
            valid=auth_validated,
            authoritative_validated=auth_validated,
            historical_compatible_valid=historical_compat,
            historical_compatible_primary=historical_compat_primary,
            historical_manual_review_primary=historical_mr_primary,
            provisional=len(provisional_valid_ids),
            provisional_valid=len(provisional_valid_ids),
            provisional_total=len(provisional_ids),
            manual_review=len(provisional_mr_ids),
            failed=len(failed_unresolved_ids),
            failed_unresolved=len(failed_unresolved_ids),
            failed_total=len(failed_all_ids),
            historical_failed_attempts=len(failed_all_ids) - len(failed_unresolved_ids),
            unresolved_failures=len(failed_unresolved_ids),
            official_conflicts=len(official_conflicts_model),
            historical_manual_review=len(historical_mr_model),
            ambiguous=len(ambiguous_model),
            ambiguous_provenance=len(ambiguous_model),
            unattempted=remaining,
            remaining=remaining,
            outstanding_work=outstanding_validation,
            outstanding_validation_workload=outstanding_validation,
            outstanding_api_request_workload=outstanding_api_requests,
        ))

    heldout_models = []
    for m in models:
        hqids = [n for n in release.jobs["heldout"] if n.split("__", 1)[0] == m]
        hstatuses = [heldout_status.get(n) for n in hqids]
        hsc = Counter(hstatuses)
        h_provisional_valid = [n for n in hqids if heldout_status.get(n) == "provisional_valid"]
        h_provisional_mr = [n for n in hqids if heldout_status.get(n) == "provisional_manual_review"]
        h_provisional = h_provisional_valid + h_provisional_mr
        h_failed_unresolved = [n for n in hqids if heldout_status.get(n) == "failed_unresolved"]
        h_failed_all = [n for n in hqids if n in heldout_term]
        h_conflicts_model = [n for n in heldout_conflicts
                             if n.split("__", 1)[0] == m]
        h_historical_mr_model = [n for n in heldout_historical_mr
                                 if n.split("__", 1)[0] == m]
        h_ambiguous_model = [n for n in heldout_ambiguous
                             if n.split("__", 1)[0] == m]
        h_remaining = hsc.get("unattempted", 0)
        h_auth_validated = sum(1 for n in hqids
                               if isinstance(v7_heldout_ledger.get(n), dict)
                               and v7_heldout_ledger[n].get("status") == "valid")
        h_historical_compat = len([n for n in hqids if n in heldout_official])
        h_hist_compat_primary = sum(1 for n in hqids if heldout_status.get(n) == "historical_compatible_valid")
        h_hist_mr_primary = sum(1 for n in hqids if heldout_status.get(n) == "historical_manual_review")
        heldout_models.append(dict(
            model=m,
            queue=len(hqids),
            validated=h_auth_validated,
            valid=h_auth_validated,
            authoritative_validated=h_auth_validated,
            historical_compatible_valid=h_historical_compat,
            historical_compatible_primary=h_hist_compat_primary,
            historical_manual_review_primary=h_hist_mr_primary,
            provisional=len(h_provisional_valid),
            provisional_valid=len(h_provisional_valid),
            provisional_total=len(h_provisional),
            manual_review=len(h_provisional_mr),
            failed=len(h_failed_unresolved),
            failed_unresolved=len(h_failed_unresolved),
            failed_total=len(h_failed_all),
            historical_failed_attempts=len(h_failed_all) - len(h_failed_unresolved),
            unresolved_failures=len(h_failed_unresolved),
            official_conflicts=len(h_conflicts_model),
            historical_manual_review=len(h_historical_mr_model),
            ambiguous=len(h_ambiguous_model),
            ambiguous_provenance=len(h_ambiguous_model),
            unattempted=h_remaining,
            remaining=h_remaining,
            outstanding_work=len(hqids) - h_auth_validated,
            outstanding_validation_workload=len(hqids) - h_auth_validated,
            outstanding_api_request_workload=h_remaining,
        ))

    hq = list(release.jobs["heldout"])
    h_auth_all = sum(1 for n in hq
                     if isinstance(v7_heldout_ledger.get(n), dict)
                     and v7_heldout_ledger[n].get("status") == "valid")
    h_remaining_all = sum(1 for n in hq if heldout_status.get(n) == "unattempted")
    h_provisional_valid_all = [n for n in hq if heldout_status.get(n) == "provisional_valid"]
    h_provisional_mr_all = [n for n in hq if heldout_status.get(n) == "provisional_manual_review"]
    h_failed_unresolved_all = [n for n in hq if heldout_status.get(n) == "failed_unresolved"]
    h_failed_all_all = [n for n in hq if n in heldout_term]
    held = dict(
        main_queue=len(release.jobs["main"]),
        heldout_queue=len(release.jobs["heldout"]),
        queue=len(release.jobs["heldout"]),
        validated=h_auth_all,
        valid=h_auth_all,
        authoritative_validated=h_auth_all,
        historical_compatible_valid=len([n for n in hq if n in heldout_official]),
        provisional=len(h_provisional_valid_all),
        provisional_valid=len(h_provisional_valid_all),
        provisional_total=len(h_provisional_valid_all) + len(h_provisional_mr_all),
        manual_review=len(h_provisional_mr_all),
        failed=len(h_failed_unresolved_all),
        failed_unresolved=len(h_failed_unresolved_all),
        failed_total=len(h_failed_all_all),
        historical_failed_attempts=len(h_failed_all_all) - len(h_failed_unresolved_all),
        unresolved_failures=len(h_failed_unresolved_all),
        ambiguous=sum(1 for n in hq if heldout_status.get(n) == "ambiguous"),
        ambiguous_provenance=sum(1 for n in hq if heldout_status.get(n) == "ambiguous"),
        unattempted=h_remaining_all,
        remaining=h_remaining_all,
        outstanding_work=len(hq) - h_auth_all,
        outstanding_validation_workload=len(hq) - h_auth_all,
        outstanding_api_request_workload=h_remaining_all,
    )

    # Audit-ledger scope comparison (independent V7 ledger).
    def _ledger_counts(path):
        out = {"total": 0, "valid": 0, "manual_review": 0, "pending_glm": 0,
               "missing_candidate": 0}
        if not path.is_file():
            return out
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            out["total"] += 1
            st = rec.get("status")
            if st in out:
                out[st] += 1
            elif st == "missing_candidate":
                out["missing_candidate"] += 1
        return out

    audit_ledger = dict(
        main=_ledger_counts(Path("data/results/ea465_v7") / PIN / "main" / "ledger.jsonl"),
        heldout=_ledger_counts(Path("data/results/ea465_v7") / PIN / "heldout" / "ledger.jsonl"),
        scope_note=("V7 ledger counts all model-question pairs; progress tracks only "
                    "the dispatchable V3 pending pairs."),
    )

    report = dict(
        models=rows,
        heldout=held,
        heldout_models=heldout_models,
        deferred_pairs=2,
        official_conflicts=len(official_conflicts),
        heldout_conflicts=len(heldout_conflicts),
        historical_manual_review=len(historical_manual_review),
        heldout_historical_manual_review=len(heldout_historical_mr),
        ambiguous=len(ambiguous_provenance),
        heldout_ambiguous=len(heldout_ambiguous),
        ambiguous_provenance=len(ambiguous_provenance),
        heldout_ambiguous_provenance=len(heldout_ambiguous),
        snapshot_consistency_note=("Progress reads each checkpoint file once into memory, "
            "but reads are individual and not globally atomic; concurrent V3 writes "
            "can make the snapshot internally inconsistent. Recompute after the "
            "worker stops."),
        snapshot_read_mode="individual_atomic_checkpoint_reads_no_global_lock",
        evaluator_config_compatibility_established=False,
        config_compatibility_note=("V2 checkpoints are counted as historical compatible "
            "based on answer and rubric hash agreement only; full evaluator "
            "configuration compatibility or approved replay is not yet established."),
        audit_ledger=audit_ledger,
        totals=dict(
            queue=sum(r["queue"] for r in rows),
            validated=sum(r["validated"] for r in rows),
            authoritative_validated=sum(r["authoritative_validated"] for r in rows),
            historical_compatible_valid=sum(r["historical_compatible_valid"] for r in rows),
            provisional=sum(r["provisional"] for r in rows),
            provisional_total=sum(r["provisional_total"] for r in rows),
            manual_review=sum(r["manual_review"] for r in rows),
            failed=sum(r["failed"] for r in rows),
            failed_total=sum(r["failed_total"] for r in rows),
            historical_failed_attempts=sum(r["historical_failed_attempts"] for r in rows),
            unattempted=sum(r["unattempted"] for r in rows),
            outstanding_work=sum(r["outstanding_work"] for r in rows),
            outstanding_validation_workload=sum(r["outstanding_validation_workload"] for r in rows),
            outstanding_api_request_workload=sum(r["outstanding_api_request_workload"] for r in rows),
            official_conflicts=sum(r["official_conflicts"] for r in rows),
            historical_manual_review=sum(r["historical_manual_review"] for r in rows),
            ambiguous=sum(r["ambiguous"] for r in rows),
            ambiguous_provenance=sum(r["ambiguous_provenance"] for r in rows),
        ),
    )
    (CONS / "progress.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    return report



def leaderboard():
    _ensure()
    gate = Path("data/grades/ea465_v7_live") / PIN / "vercel" / V3_CONFIG / "teacher_review_approved_v1.json"
    if not gate.is_file():
        raise ValueError("teacher_review_approved_v1.json is missing; leaderboard blocked")
    # minimal: write placeholder requiring full aggregation after approval
    (CONS / "leaderboard.json").write_text(json.dumps({"status": "approved_gate_present", "note": "run aggregation + scoring to populate"}, indent=2))
    return dict(status="ok")

def _subject_of(qid):
    """Derive a subject label from a question id."""
    parts = str(qid).split("-")
    return parts[1] if len(parts) > 1 else "unknown"


def _read_v2_checkpoints(vroot, split, qset):
    """Read V2 (and other historical) checkpoints across all config dirs."""
    recs = {}
    if not vroot.is_dir():
        return recs
    for cfgdir in vroot.iterdir():
        if not cfgdir.is_dir():
            continue
        cdir = cfgdir / split / "completed"
        if not cdir.is_dir():
            continue
        for fp in cdir.glob("*.json"):
            name = fp.stem
            if name not in qset:
                continue
            if name in recs:
                continue
            rec = _read_checkpoint(fp)
            if rec is not None:
                recs[name] = rec
    return recs


def master_ledger():
    """Build the complete master ledger for all 20,000 unique pairs.

    Reuses the existing V7 ledger, V2 checkpoint reconciliation, V3
    provisional checkpoint accounting, and terminal-failure classification.
    Writes record-level ledger plus model-wise and subject-wise summaries.
    Returns the in-memory result dict.
    """
    _ensure()
    import ea465_live as live
    import ea465_vercel as v
    import shutil

    v3_base = Path("data/grades/ea465_v7_live") / PIN / "vercel" / V3_CONFIG
    vroot = Path("data/grades/ea465_v7_live") / PIN / "vercel"
    release = live.Release().routed("vercel", V3_CONFIG)
    queue_main = set(release.jobs["main"])
    queue_held = set(release.jobs["heldout"])

    # Load V7 ledgers (authoritative).
    v7_main = {}
    v7_held = {}
    for split, target in (("main", v7_main), ("heldout", v7_held)):
        path = Path("data/results/ea465_v7") / PIN / split / "ledger.jsonl"
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                name = str(rec.get("model")) + "__" + str(rec.get("question_id"))
                target[name] = rec

    # V2 / historical checkpoints across all configs.
    main_v2 = _read_v2_checkpoints(vroot, "main", queue_main)
    held_v2 = _read_v2_checkpoints(vroot, "heldout", queue_held)

    # V3 provisional checkpoints.
    prov_dir = v3_base / "provisional" / "main" / "completed"
    prov_files = {f.stem: f for f in prov_dir.glob("*.json")} if prov_dir.is_dir() else {}
    prov_set = set(prov_files)
    prov_mr = set()
    for name, f in prov_files.items():
        r = _read_checkpoint(f)
        st = r.get("status") if isinstance(r, dict) else None
        if isinstance(r, dict) and r.get("manual_review"):
            st = "manual_review"
        if st == "manual_review":
            prov_mr.add(name)
    held_prov_set = set()
    held_prov_mr = set()

    # Classify V2 checkpoints.
    main_compat, main_hist_mr, main_conflict, main_ambiguous = classify_v2_checkpoints(
        queue_main, v7_main, main_v2)
    held_compat, held_hist_mr, held_conflict, held_ambiguous = classify_v2_checkpoints(
        queue_held, v7_held, held_v2)

    # Terminal failures.
    ledger = v.load_budget()
    term_main_phase = v.terminal_failed_names("main", ledger, None)
    term_v3 = v.terminal_failed_names("provisional_main", ledger, V3_CONFIG)
    term_main_set = ((term_main_phase | term_v3) & queue_main)
    term_held_set = set()
    for ts in (term_main_phase, term_v3):
        term_held_set |= (ts & queue_held)

    main_status = main_status_map(
        list(queue_main), main_v2, v7_main, prov_set, prov_mr, term_main_set)
    held_status = main_status_map(
        list(queue_held), held_v2, v7_held, held_prov_set, held_prov_mr, term_held_set)

    # Covered-name sets for historical-failed-attempt overlay.
    def _covered_names(compat, hist_mr, conflict, ambiguous, prov):
        return set(compat) | set(hist_mr) | set(conflict) | set(ambiguous) | set(prov)
    main_covered = _covered_names(main_compat, main_hist_mr, main_conflict, main_ambiguous, prov_set)
    held_covered = _covered_names(held_compat, held_hist_mr, held_conflict, held_ambiguous, held_prov_set)

    all_ledger = {}
    # Main pairs.
    for name, rec in v7_main.items():
        v7_status = rec.get("status")
        model = str(rec.get("model"))
        qid = str(rec.get("question_id"))
        if v7_status == "valid":
            primary = "authoritative_validated"
        elif v7_status == "manual_review":
            primary = "manual_review"
        elif v7_status == "missing_candidate":
            primary = "missing_candidate"
        elif v7_status == "pending_glm":
            if name not in queue_main:
                primary = "deferred"
            else:
                primary = main_status.get(name, "unattempted")
        else:
            primary = "unattempted"
        all_ledger[name] = {
            "model": model,
            "question_id": qid,
            "split": "main",
            "subject": _subject_of(qid),
            "v7_status": v7_status,
            "primary_status": primary,
            "authoritative_validated": v7_status == "valid",
            "manual_review": v7_status == "manual_review",
            "missing_candidate": v7_status == "missing_candidate",
            "deferred": primary == "deferred",
            "failed_unresolved": primary == "failed_unresolved",
            "historical_failed_attempt": (name in term_main_set and name in main_covered),
            "terminal_failure": name in term_main_set,
            "v2_checkpoint": name in main_v2,
            "historical_compatible_valid": name in main_compat,
            "historical_manual_review": name in main_hist_mr,
            "official_conflict": name in main_conflict,
            "ambiguous": name in main_ambiguous,
            "v3_checkpoint": name in prov_set,
            "provisional_valid": primary == "provisional_valid",
            "provisional_manual_review": primary == "provisional_manual_review",
            "provisional": primary in ("provisional_valid", "provisional_manual_review"),
            "unattempted": primary == "unattempted",
        }
    # Heldout pairs.
    for name, rec in v7_held.items():
        v7_status = rec.get("status")
        model = str(rec.get("model"))
        qid = str(rec.get("question_id"))
        if v7_status == "valid":
            primary = "authoritative_validated"
        elif v7_status == "manual_review":
            primary = "manual_review"
        elif v7_status == "missing_candidate":
            primary = "missing_candidate"
        elif v7_status == "pending_glm":
            if name not in queue_held:
                primary = "deferred"
            else:
                primary = held_status.get(name, "unattempted")
        else:
            primary = "unattempted"
        all_ledger[name] = {
            "model": model,
            "question_id": qid,
            "split": "heldout",
            "subject": _subject_of(qid),
            "v7_status": v7_status,
            "primary_status": primary,
            "authoritative_validated": v7_status == "valid",
            "manual_review": v7_status == "manual_review",
            "missing_candidate": v7_status == "missing_candidate",
            "deferred": primary == "deferred",
            "failed_unresolved": primary == "failed_unresolved",
            "historical_failed_attempt": (name in term_held_set and name in held_covered),
            "terminal_failure": name in term_held_set,
            "v2_checkpoint": name in held_v2,
            "historical_compatible_valid": name in held_compat,
            "historical_manual_review": name in held_hist_mr,
            "official_conflict": name in held_conflict,
            "ambiguous": name in held_ambiguous,
            "v3_checkpoint": name in held_prov_set,
            "provisional_valid": primary == "provisional_valid",
            "provisional_manual_review": primary == "provisional_manual_review",
            "provisional": primary in ("provisional_valid", "provisional_manual_review"),
            "unattempted": primary == "unattempted",
        }

    # Status counts.
    status_counts = Counter(r["primary_status"] for r in all_ledger.values())

    # Model-wise summary.
    models = sorted({r["model"] for r in all_ledger.values()})
    model_summary = {}
    for m in models:
        recs_m = [r for r in all_ledger.values() if r["model"] == m]
        sc = Counter(r["primary_status"] for r in recs_m)
        model_summary[m] = {
            "total": len(recs_m),
            "status_counts": dict(sorted(sc.items())),
            "authoritative_validated": sum(1 for r in recs_m if r["authoritative_validated"]),
            "historical_compatible_valid": sum(1 for r in recs_m if r["historical_compatible_valid"]),
            "provisional_valid": sum(1 for r in recs_m if r["provisional_valid"]),
            "provisional_manual_review": sum(1 for r in recs_m if r["provisional_manual_review"]),
            "manual_review": sum(1 for r in recs_m if r["manual_review"]),
            "missing_candidate": sum(1 for r in recs_m if r["missing_candidate"]),
            "failed_unresolved": sum(1 for r in recs_m if r["failed_unresolved"]),
            "deferred": sum(1 for r in recs_m if r["deferred"]),
            "unattempted": sum(1 for r in recs_m if r["unattempted"]),
            "main": sum(1 for r in recs_m if r["split"] == "main"),
            "heldout": sum(1 for r in recs_m if r["split"] == "heldout"),
            "subjects": dict(sorted(Counter(r["subject"] for r in recs_m).items())),
        }

    # Subject-wise summary.
    subjects = sorted({r["subject"] for r in all_ledger.values()})
    subject_summary = {}
    for s in subjects:
        recs_s = [r for r in all_ledger.values() if r["subject"] == s]
        sc = Counter(r["primary_status"] for r in recs_s)
        subject_summary[s] = {
            "total": len(recs_s),
            "status_counts": dict(sorted(sc.items())),
            "authoritative_validated": sum(1 for r in recs_s if r["authoritative_validated"]),
            "historical_compatible_valid": sum(1 for r in recs_s if r["historical_compatible_valid"]),
            "provisional_valid": sum(1 for r in recs_s if r["provisional_valid"]),
            "provisional_manual_review": sum(1 for r in recs_s if r["provisional_manual_review"]),
            "manual_review": sum(1 for r in recs_s if r["manual_review"]),
            "missing_candidate": sum(1 for r in recs_s if r["missing_candidate"]),
            "failed_unresolved": sum(1 for r in recs_s if r["failed_unresolved"]),
            "deferred": sum(1 for r in recs_s if r["deferred"]),
            "unattempted": sum(1 for r in recs_s if r["unattempted"]),
            "models": dict(sorted(Counter(r["model"] for r in recs_s).items())),
        }

    deferred_names = sorted(n for n, r in all_ledger.items() if r["deferred"])

    result = dict(
        master_ledger=all_ledger,
        total_pairs=len(all_ledger),
        status_counts=dict(sorted(status_counts.items())),
        model_summary=model_summary,
        subject_summary=subject_summary,
        deferred_pairs=deferred_names,
        deferred_count=len(deferred_names),
        historical_failed_attempts=sum(1 for r in all_ledger.values() if r["historical_failed_attempt"]),
        failed_total=sum(1 for r in all_ledger.values() if r["terminal_failure"]),
    )

    # Preserve Claude's prior artifact separately (one-time backup).
    out_path = CONS / "verified_phase2" / "master_ledger.json"
    backup = CONS / "verified_phase2" / "master_ledger_claude.json"
    if out_path.is_file() and not backup.is_file():
        try:
            shutil.copyfile(out_path, backup)
        except Exception:
            pass
    (CONS / "verified_phase2").mkdir(parents=True, exist_ok=True)
    live.atomic(out_path, result)
    live.atomic(CONS / "verified_phase2" / "model_summary.json",
                {"model_summary": model_summary, "total_pairs": len(all_ledger)})
    live.atomic(CONS / "verified_phase2" / "subject_summary.json",
                {"subject_summary": subject_summary, "total_pairs": len(all_ledger)})
    print(json.dumps({"total_pairs": result["total_pairs"],
                      "status_counts": result["status_counts"]}, indent=2))
    return result


# Aliases for compatibility with prior callers.
build_master_ledger = master_ledger
refresh_master_ledger = master_ledger
master_ledger_refresh = master_ledger
generate_master_ledger = master_ledger


def manual_review_analysis():
    """Analyze and deduplicate manual-review records across V7, V2, and V3.

    Does not modify grades or promote anything. Writes recovery and teacher-review
    queues under data/consolidated/verified_phase2.
    """
    _ensure()
    import ea465_live as live
    import ea465_vercel as v
    from pathlib import Path

    v3_base = Path("data/grades/ea465_v7_live") / PIN / "vercel" / V3_CONFIG
    vroot = Path("data/grades/ea465_v7_live") / PIN / "vercel"
    release = live.Release().routed("vercel", V3_CONFIG)
    queue_main = set(release.jobs["main"])
    queue_held = set(release.jobs["heldout"])

    # V7 ledgers.
    v7_main = {}
    v7_held = {}
    for split, target in (("main", v7_main), ("heldout", v7_held)):
        path = Path("data/results/ea465_v7") / PIN / split / "ledger.jsonl"
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                name = str(rec.get("model")) + "__" + str(rec.get("question_id"))
                target[name] = rec

    # V2 checkpoints + classification.
    main_v2 = _read_v2_checkpoints(vroot, "main", queue_main)
    held_v2 = _read_v2_checkpoints(vroot, "heldout", queue_held)
    main_compat, main_hist_mr, main_conflict, main_ambiguous = classify_v2_checkpoints(
        queue_main, v7_main, main_v2)
    held_compat, held_hist_mr, held_conflict, held_ambiguous = classify_v2_checkpoints(
        queue_held, v7_held, held_v2)

    # V3 provisional checkpoints.
    prov_dir = v3_base / "provisional" / "main" / "completed"
    prov_files = {f.stem: f for f in prov_dir.glob("*.json")} if prov_dir.is_dir() else {}

    records = []
    seen = set()

    def _add(rec):
        key = (rec["split"], rec["pair_name"])
        if key in seen:
            return False
        seen.add(key)
        records.append(rec)
        return True

    # V3 provisional manual reviews.
    for name, f in prov_files.items():
        r = _read_checkpoint(f)
        if not isinstance(r, dict):
            continue
        if not (r.get("status") == "manual_review" or r.get("manual_review")):
            continue
        g = r.get("grade") if isinstance(r.get("grade"), dict) else {}
        split = "main"
        # determine V7 status if available
        v7rec = v7_main.get(name) or v7_held.get(name)
        v7_status = v7rec.get("status") if isinstance(v7rec, dict) else None
        model = name.split("__", 1)[0]
        qid = name.split("__", 1)[1] if "__" in name else ""
        alt_reason = g.get("alternative_review_reason")
        awarded = g.get("awarded_marks")
        steps = g.get("per_step_evaluation") or []
        mm = sum(1 for s in steps if s.get("evaluated_awarded") != s.get("awarded"))
        if awarded is not None and alt_reason is None and mm == 0:
            recoverability = "deterministic_offline"
            root_cause = "consistent_awarded_marks"
        elif alt_reason in ("internal_or_rule_unverified",):
            recoverability = "teacher_adjudication"
            root_cause = "internal_or_rule_unverified"
        elif alt_reason in ("insufficient_attempt_evidence", "overlapping_evidence"):
            recoverability = "teacher_adjudication"
            root_cause = str(alt_reason)
        elif awarded is not None and alt_reason is None:
            recoverability = "revalidate_offline"
            root_cause = "step_mismatch"
        else:
            recoverability = "revalidate_offline"
            root_cause = "saved_judge_response"
        _add(dict(
            pair_name=name, model=model, question_id=qid, split=split,
            subject=_subject_of(qid), stage="v3_provisional",
            root_cause=root_cause, recoverability=recoverability,
            awarded_marks=awarded, max_marks=g.get("max_marks"),
            alternative_status=g.get("alternative_status"),
            alternative_review_reason=alt_reason,
            step_mismatch_count=mm,
            has_saved_response=bool(g.get("raw_judge_response") or r.get("response")),
            v7_status=v7_status,
            counts_toward_performance=g.get("counts_toward_performance"),
        ))

    # V2 historical manual reviews (pending pairs).
    for split, hist_set, v7_ledger in (("main", main_hist_mr, v7_main), ("heldout", held_hist_mr, v7_held)):
        for name in sorted(hist_set):
            v7rec = v7_ledger.get(name)
            v7_status = v7rec.get("status") if isinstance(v7rec, dict) else None
            model = name.split("__", 1)[0]
            qid = name.split("__", 1)[1] if "__" in name else ""
            # If this pair also has a V3 provisional manual review, skip (V3 record takes precedence).
            if name in prov_files:
                continue
            _add(dict(
                pair_name=name, model=model, question_id=qid, split=split,
                subject=_subject_of(qid), stage="v2_historical",
                root_cause="historical_manual_review", recoverability="teacher_adjudication",
                awarded_marks=None, max_marks=None,
                alternative_status=None, alternative_review_reason=None,
                step_mismatch_count=0, has_saved_response=False,
                v7_status=v7_status, counts_toward_performance=None,
            ))

    # V7 manual reviews (authoritative ledger manual_review).
    for split, v7_ledger in (("main", v7_main), ("heldout", v7_held)):
        for name, rec in v7_ledger.items():
            if rec.get("status") != "manual_review":
                continue
            model = str(rec.get("model"))
            qid = str(rec.get("question_id"))
            _add(dict(
                pair_name=name, model=model, question_id=qid, split=split,
                subject=_subject_of(qid), stage="v7_ledger",
                root_cause="v7_manual_review", recoverability="teacher_adjudication",
                awarded_marks=None, max_marks=rec.get("max_marks"),
                alternative_status=None, alternative_review_reason=None,
                step_mismatch_count=0, has_saved_response=False,
                v7_status="manual_review", counts_toward_performance=None,
            ))

    from collections import Counter
    by_recoverability = Counter(r["recoverability"] for r in records)
    by_root = Counter(r["root_cause"] for r in records)
    by_stage = Counter(r["stage"] for r in records)

    recovery_queue = [r for r in records if r["recoverability"] in ("deterministic_offline", "revalidate_offline")]
    teacher_queue = [r for r in records if r["recoverability"] == "teacher_adjudication"]

    out_dir = CONS / "verified_phase2"
    out_dir.mkdir(parents=True, exist_ok=True)
    live.atomic(out_dir / "manual_review_analysis.json", dict(
        total=len(records),
        by_stage=dict(sorted(by_stage.items())),
        by_root_cause=dict(sorted(by_root.items())),
        by_recoverability=dict(sorted(by_recoverability.items())),
        records=records,
    ))
    live.atomic(out_dir / "manual_review_recovery_queue.json", dict(
        count=len(recovery_queue), by_recoverability=dict(sorted(Counter(r["recoverability"] for r in recovery_queue).items())),
        records=recovery_queue,
    ))
    live.atomic(out_dir / "teacher_review_queue.json", dict(
        count=len(teacher_queue), records=teacher_queue,
    ))
    print(json.dumps(dict(
        total=len(records),
        by_recoverability=dict(sorted(by_recoverability.items())),
        recovery_queue=len(recovery_queue),
        teacher_queue=len(teacher_queue),
    ), indent=2))
    return dict(total=len(records), by_recoverability=dict(by_recoverability),
                recovery_queue=len(recovery_queue), teacher_queue=len(teacher_queue))


def offline_recovery():
    """Run actual offline validation on manual-review candidates.

    Does not modify grades or promote anything. Writes recovered, failed,
    judge-request, and genuine-teacher queues under verified_phase2.
    """
    _ensure()
    import ea465_live as live
    import auto_marker as marker
    try:
        import or_rule_recovery as orr
    except Exception:
        orr = None
    from pathlib import Path as _P

    out_dir = CONS / "verified_phase2"
    out_dir.mkdir(parents=True, exist_ok=True)
    analysis_path = out_dir / "manual_review_analysis.json"
    if not analysis_path.is_file():
        manual_review_analysis()
    analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
    records = analysis.get("records", [])

    # Schemes.
    schemes = {}
    sp = ROOT / "data" / "benchmark" / "v7_full2000" / "marking_schemes.jsonl"
    if sp.is_file():
        for line in sp.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                s = json.loads(line)
            except Exception:
                continue
            if s.get("id"):
                schemes[s["id"]] = s

    v3_base = _P("data/grades/ea465_v7_live") / PIN / "vercel" / V3_CONFIG

    def load_v3(name):
        fp = v3_base / "provisional" / "main" / "completed" / (name + ".json")
        if not fp.is_file():
            return None
        try:
            return json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            return None

    recovered = []
    failed = []
    judge_req = []
    teacher = []

    for rec in records:
        pair = rec.get("pair_name")
        model = rec.get("model")
        qid = rec.get("question_id")
        stage = rec.get("stage")
        root_cause = rec.get("root_cause")
        recov = rec.get("recoverability")
        orig_reason = root_cause
        scheme = schemes.get(qid)

        base_rec = dict(
            pair_name=pair, model=model, question_id=qid,
            split=rec.get("split"), subject=rec.get("subject"),
            stage=stage, root_cause=root_cause,
            recoverability=recov,
            original_review_reason=orig_reason,
        )

        if stage == "v3_provisional":
            ckpt = load_v3(pair)
            grade = ckpt.get("grade") if isinstance(ckpt, dict) and isinstance(ckpt.get("grade"), dict) else None
            raw = grade.get("raw_judge_response") if isinstance(grade, dict) else None
            if not (scheme and grade and raw):
                if recov == "teacher_adjudication":
                    teacher.append(dict(base_rec, validation_outcome="missing_scheme_or_raw",
                                       exact_source_evidence="none", proposed_grade=None,
                                       teacher_adjudication_required=True))
                else:
                    failed.append(dict(base_rec, validation_outcome="missing_scheme_or_raw",
                                       exact_source_evidence="none", proposed_grade=None,
                                       teacher_adjudication_required=False))
                continue
            # extract evals
            parsed_evals = None
            if orr is not None:
                try:
                    parsed_evals = orr._extract_evaluations(raw, qid, grade.get("batch_case_id"))
                except Exception:
                    parsed_evals = None
            if not parsed_evals:
                try:
                    obj = json.loads(raw) if isinstance(raw, str) else raw
                    if isinstance(obj, dict) and isinstance(obj.get("evaluations"), list):
                        parsed_evals = obj["evaluations"]
                    elif isinstance(obj, dict) and isinstance(obj.get("results"), list):
                        for r in obj["results"]:
                            if isinstance(r, dict) and r.get("question_id") == (grade.get("batch_case_id") or "CASE_1"):
                                parsed_evals = r.get("evaluations")
                                break
                except Exception:
                    parsed_evals = None
            if not parsed_evals:
                failed.append(dict(base_rec, validation_outcome="no_evaluations_extractable",
                                   exact_source_evidence="raw_judge_response present but no evaluations",
                                   proposed_grade=None, teacher_adjudication_required=False))
                continue
            items = marker.build_items(scheme)
            # Determine if this is an OR (internal choice) scheme.
            _choices = {st.get("choice") for st in (scheme.get("marking_scheme") or [])}
            _choices |= {rr.get("choice") for rr in (scheme.get("rules") or [])}
            is_or = {"a", "b"} <= _choices

            # deterministic / revalidate path
            if recov in ("deterministic_offline", "revalidate_offline"):
                # OR schemes need verified rule or candidate answer; try OR recovery first.
                if is_or:
                    rule = orr.verified_rule_for(qid) if orr is not None else None
                    if rule is not None:
                        try:
                            new_grade = orr.replay_or_grade(grade, scheme, None, rule)
                        except Exception:
                            new_grade = None
                        if new_grade is not None:
                            recovered.append(dict(base_rec, validation_outcome="valid_or_recovery",
                                                 exact_source_evidence=(f"verified OR rule {rule.get('rule_id')} "
                                                                        f"source {rule.get('source_pdf')} page {rule.get('page')}"),
                                                 proposed_grade=new_grade.get("awarded_marks"),
                                                 teacher_adjudication_required=False))
                            continue
                    # No verified rule: not recoverable offline; genuine teacher review.
                    teacher.append(dict(base_rec, validation_outcome="unverified_or_rule",
                                       exact_source_evidence="OR scheme without verified offline rule",
                                       proposed_grade=grade.get("awarded_marks"),
                                       teacher_adjudication_required=True))
                    continue
                # Non-OR: strict validation + apply_rules.
                try:
                    marker.validate_judge_evaluations(parsed_evals, items)
                    total, per_step, rubric, status = marker.apply_rules(scheme, items, parsed_evals, None)
                    if status == "ok" and total is not None:
                        recovered.append(dict(base_rec, validation_outcome="valid",
                                             exact_source_evidence="raw_judge_response evaluations validated by auto_marker",
                                             proposed_grade=round(float(total), 4),
                                             teacher_adjudication_required=False))
                    elif status == "manual_review":
                        teacher.append(dict(base_rec, validation_outcome="validator_returned_manual_review",
                                            exact_source_evidence="strict validator requires teacher review",
                                            proposed_grade=total if total is not None else None,
                                            teacher_adjudication_required=True))
                    else:
                        failed.append(dict(base_rec, validation_outcome=f"apply_rules_status_{status}",
                                           exact_source_evidence="raw_judge_response evaluations validated but rule application failed",
                                           proposed_grade=None, teacher_adjudication_required=False))
                except Exception as e:
                    failed.append(dict(base_rec, validation_outcome=f"validation_failed: {str(e)[:120]}",
                                       exact_source_evidence="raw_judge_response present",
                                       proposed_grade=None, teacher_adjudication_required=False))
                continue
            # teacher_adjudication path: try verified OR rule
            if recov == "teacher_adjudication":
                rule = orr.verified_rule_for(qid) if orr is not None else None
                if rule is not None:
                    try:
                        new_grade = orr.replay_or_grade(grade, scheme, None, rule)
                    except Exception:
                        new_grade = None
                    if new_grade is not None:
                        recovered.append(dict(base_rec, validation_outcome="valid_or_recovery",
                                             exact_source_evidence=(f"verified OR rule {rule.get('rule_id')} "
                                                                    f"source {rule.get('source_pdf')} page {rule.get('page')}"),
                                             proposed_grade=new_grade.get("awarded_marks"),
                                             teacher_adjudication_required=False))
                        continue
                # fallback: basic validation of saved response
                try:
                    marker.validate_judge_evaluations(parsed_evals, items)
                    total, per_step, rubric, status = marker.apply_rules(scheme, items, parsed_evals, None)
                    if status == "ok" and total is not None:
                        # Only treat as recovered if root cause not internal_or unverified? 
                        # Keep teacher-required for internal OR unverified even if numeric.
                        if root_cause in ("internal_or_rule_unverified",):
                            teacher.append(dict(base_rec, validation_outcome="numeric_but_unverified_or_rule",
                                               exact_source_evidence="raw_judge_response evaluates but OR rule unverified",
                                               proposed_grade=round(float(total), 4),
                                               teacher_adjudication_required=True))
                        else:
                            recovered.append(dict(base_rec, validation_outcome="valid",
                                                 exact_source_evidence="raw_judge_response evaluations validated",
                                                 proposed_grade=round(float(total), 4),
                                                 teacher_adjudication_required=False))
                        continue
                except Exception as e:
                    pass
                teacher.append(dict(base_rec, validation_outcome="requires_teacher_adjudication",
                                   exact_source_evidence="no verified offline rule or validation failed",
                                   proposed_grade=None, teacher_adjudication_required=True))
                continue
            # unknown recoverability
            teacher.append(dict(base_rec, validation_outcome="unknown_recoverability",
                               exact_source_evidence="none", proposed_grade=None,
                               teacher_adjudication_required=True))
            continue

        # Non-V3 stages.
        if stage == "v2_historical":
            judge_req.append(dict(base_rec, validation_outcome="requires_judge_request",
                                 exact_source_evidence="historical V2 manual-review checkpoint only",
                                 proposed_grade=None, teacher_adjudication_required=False))
            continue
        if stage == "v7_ledger":
            teacher.append(dict(base_rec, validation_outcome="genuine_teacher_review",
                               exact_source_evidence="V7 ledger manual_review entry",
                               proposed_grade=None, teacher_adjudication_required=True))
            continue
        teacher.append(dict(base_rec, validation_outcome="unhandled_stage",
                           exact_source_evidence="none", proposed_grade=None,
                           teacher_adjudication_required=True))

    # Write outputs.
    live.atomic(out_dir / "manual_review_offline_recovery.json", dict(
        total=len(records),
        recovered=len(recovered),
        validation_failed=len(failed),
        requires_judge_request=len(judge_req),
        genuine_teacher=len(teacher),
        records=recovered + failed + judge_req + teacher,
    ))
    live.atomic(out_dir / "manual_review_recovered_offline_queue.json", dict(
        count=len(recovered), records=recovered))
    live.atomic(out_dir / "manual_review_validation_failed_queue.json", dict(
        count=len(failed), records=failed))
    live.atomic(out_dir / "manual_review_requires_judge_request_queue.json", dict(
        count=len(judge_req), records=judge_req))
    live.atomic(out_dir / "manual_review_genuine_teacher_queue.json", dict(
        count=len(teacher), records=teacher))

    summary = dict(
        total=len(records),
        recovered_offline=len(recovered),
        validation_failed=len(failed),
        requires_judge_request=len(judge_req),
        genuine_teacher_adjudication=len(teacher),
        recovery_success_rate=round(len(recovered) / max(1, len(recovered)+len(failed)), 4),
    )
    print(json.dumps(summary, indent=2))
    return summary


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("aggregate")
    sub.add_parser("recovery")
    sub.add_parser("progress")
    sub.add_parser("leaderboard")
    sub.add_parser("manual_review")
    sub.add_parser("offline_recovery")
    ml = sub.add_parser("master_ledger")
    sub.add_parser("build_master_ledger")
    sub.add_parser("refresh_master_ledger")
    sub.add_parser("refresh")
    args = ap.parse_args()
    if args.cmd == "aggregate":
        r = aggregate(); print(json.dumps({"total_raw": r["total_raw"], "total_deduped": r["total_deduped"]}, indent=2))
    elif args.cmd == "recovery":
        r = recovery_queue(); print(json.dumps({"count": r["count"]}, indent=2))
    elif args.cmd == "progress":
        progress()
    elif args.cmd == "leaderboard":
        print(json.dumps(leaderboard(), indent=2))
    elif args.cmd in ("master_ledger", "build_master_ledger", "refresh_master_ledger", "refresh"):
        master_ledger()
    elif args.cmd == "manual_review":
        manual_review_analysis()
    elif args.cmd == "offline_recovery":
        offline_recovery()

if __name__ == "__main__":
    main()