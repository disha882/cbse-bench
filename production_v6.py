"""Pinned CBSE-Bench production inputs. No provider initialization."""
import hashlib
import math
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VERSION = "v6_verified_1"
RELEASE = ROOT / "data/benchmark" / VERSION
PLAN = ROOT / "data/recovery/v6_verified_1_plan_1"
OUTPUT = ROOT / "data/results" / "production_v6_1"
GRADES = ROOT / "data/grades" / "production_v6_1"
LEGACY = ROOT / "data/grades/glm-5.3-flash"
# Verified offline deterministic grades stay isolated from historical files.
DETERMINISTIC_OVERLAY = ROOT / "data/grades/production_v6_1_offline_deterministic"
DETERMINISTIC_OVERLAY_EXPANDED = ROOT / "data/grades/production_v6_1_offline_deterministic_expanded"
DETERMINISTIC_OVERLAY_HELDOUT = ROOT / "data/grades/production_v6_1_offline_deterministic_heldout"

def deterministic_overlay_root(phase="scored"):
    if phase == "scored":
        return DETERMINISTIC_OVERLAY
    if phase == "expanded":
        return DETERMINISTIC_OVERLAY_EXPANDED
    if phase == "heldout":
        return DETERMINISTIC_OVERLAY_HELDOUT
    raise ValueError(f"Unknown overlay phase: {phase}")
# Offline CBSE OR recovery grades stay isolated from historical files.
OR_RECOVERY_OVERLAY = ROOT / "data/grades" / "production_v6_1_or_recovery"
# Isolated cross-phase recovery grades (scored -> expanded).
CROSS_PHASE_RECOVERY_OVERLAY = ROOT / "data/grades" / "production_v6_1_cross_phase_recovery"
# Isolated candidate-source reconciliation grades (recovery answers -> expanded).
CANDIDATE_RECONCILIATION_OVERLAY = ROOT / "data/grades" / "production_v6_1_candidate_reconciliation"
# Fresh GLM 5.3 Flash evaluation queues and outputs stay isolated.
FRESH_GRADES = ROOT / "data/grades/production_v6_1_fresh_glm"
FRESH_RESULTS = ROOT / "data/results/production_v6_1_fresh_glm"
FRESH_QUEUE_ROOT = FRESH_RESULTS / "scored/queues"
SPLITS = {"scored": "v6_scored", "expanded": "v6_full2000", "heldout": "v6_heldout2026"}
JUDGE = "z-ai/glm-5.3-flash"
BATCH = "recoverable_after_batch_identity_verification"
FRESH = "requires_fresh_judge_evaluation"
# Accept only these recorded runner configurations. The prior prompt revision
# predates any-attempts support; its saved grades remain independently checked
# for provenance, schema, and alternative-attempt evidence below.
COMPATIBLE_PROMPT_VERSIONS = frozenset({
    "auto_marker_v6_evidence",
    "auto_marker_v6_evidence_any_n_attempts",
})
COMPATIBLE_BATCH_SIZES = frozenset({1, 5})
HISTORICAL_MAX_OUTPUT_TOKENS = frozenset({8192})
# Fresh GLM runs may use a lower quota-safe cap per case. The actual saved
# config is preserved in each grade and validated by current_allowed().
FRESH_MAX_OUTPUT_TOKENS = frozenset({1536, 2048, 3072, 4096, 8192})
FRESH_OUTPUT_CAPS = (4096, 3072, 2048, 1536)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(value):
    return sha(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())


def checked(path, expected):
    data = path.read_bytes()
    if sha(data) != expected:
        raise ValueError(f"Integrity mismatch: {path}")
    return data


def rows(data):
    return [json.loads(line) for line in data.splitlines() if line.strip()]


def recovery():
    meta = json.loads(checked(PLAN / "summary.json",
        "a88da2a984734ed75e3ac17c5010e2c64b24aa1153c11f5f59e3367cf74c499e"))
    return rows(checked(PLAN / "recovery_manifest.jsonl", meta["manifest_sha256"]))


def dataset(phase):
    sums = checked(RELEASE / "SHA256SUMS",
        "29238d2c6a0cda225dd0db3c62abc4646cdc33be4670c31c4e4cc0a5fa35db2f")
    checks = {name: h for h, name in (line.split() for line in sums.decode().splitlines())}
    folder = SPLITS[phase]
    hashes = {}
    def load(name):
        path = folder + "/" + name
        hashes[name] = checks[path]
        data = rows(checked(RELEASE / path, checks[path]))
        index = {x["id"]: x for x in data}
        if len(index) != len(data):
            raise ValueError("Duplicate benchmark ID")
        return index
    questions = load("benchmark.jsonl")
    schemes = load("marking_schemes.jsonl")
    if questions.keys() != schemes.keys():
        raise ValueError("Unpaired benchmark")
    ids = []
    for qid, q in questions.items():
        held = qid.startswith("2026-")
        if held != (str(q["year"]) == "2026") or held != (q.get("split") == "newest"):
            raise ValueError(f"Split disagreement: {qid}")
        if held == (phase == "heldout"):
            ids.append(qid)
    if len(ids) != {"scored": 487, "expanded": 1670, "heldout": 330}[phase]:
        raise ValueError("Wrong phase size")
    return ids, schemes, hashes


def model_key(row):
    return Path(row["grade_file"].replace("\\", "/")).parent.name.removesuffix("_initial")


def primary_index(plan):
    index = {}
    for row in plan:
        if row["scope"] != "primary_initial" or row["heldout"]:
            continue
        key = model_key(row), row["question_id"]
        if key in index or row["judge"] != JUDGE or key[1].startswith("2026-"):
            raise ValueError("Invalid or duplicate primary record")
        index[key] = row
    return index


def queue(index):
    return {k: v for k, v in index.items() if v["category"] == FRESH}


def load_overlay_grades(phase, ids, schemes, hashes, recovery_index, models=None, answers_by_model=None):
    """Load and validate the isolated deterministic overlay without using network."""
    root = deterministic_overlay_root(phase)
    if not root.exists():
        return {}
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError("Missing deterministic overlay manifest")
    manifest = json.loads(manifest_path.read_text(encoding="utf8"))
    if (manifest.get("release") != VERSION or manifest.get("phase") != phase
            or manifest.get("judge_model") != JUDGE or manifest.get("judge_provider") != "nvidia"):
        raise ValueError("Deterministic overlay manifest identity mismatch")
    if (manifest.get("dataset_sha256") != hashes["benchmark.jsonl"]
            or manifest.get("marking_sha256") != hashes["marking_schemes.jsonl"]):
        raise ValueError("Deterministic overlay manifest hashes mismatch")
    counts = manifest.get("counts", {})
    if manifest.get("total") != sum(counts.values()):
        raise ValueError("Deterministic overlay manifest count mismatch")
    allowed = set(ids)
    model_list = list(models) if models is not None else list(counts)
    result = {}
    total = 0
    for model in model_list:
        expected_count = counts.get(model)
        path = root / phase / model / "scores.jsonl"
        if expected_count is None:
            if path.exists():
                raise ValueError(f"Overlay model missing from manifest: {model}")
            result[model] = {}
            continue
        if not path.is_file():
            raise ValueError(f"Missing overlay score file: {path}")
        grade_rows = rows(path.read_bytes())
        if len(grade_rows) != expected_count:
            raise ValueError(f"Overlay count mismatch for {model}")
        answers = (answers_by_model or {}).get(model)
        by_id = {}
        for grade in grade_rows:
            qid = grade.get("question_id")
            rec = recovery_index.get((model, qid))
            evaluated_id = grade.get("evaluated_model_id")
            if (not qid or qid in by_id or qid not in allowed
                    or (phase != "heldout" and qid.startswith("2026-"))
                    or not isinstance(evaluated_id, str) or not evaluated_id
                    or (rec is not None and evaluated_id != rec["model"])
                    or grade.get("judge_model_id") != JUDGE
                    or grade.get("scoring_method") != "deterministic"):
                raise ValueError(f"Invalid overlay grade identity: {model} {qid}")
            scheme = schemes[qid]
            if not current_allowed(grade, scheme, phase, model, hashes, rec):
                raise ValueError(f"Overlay grade failed current validation: {model} {qid}")
            stamp = grade.get("production", {})
            if (stamp.get("dataset_sha256") != hashes["benchmark.jsonl"]
                    or stamp.get("marking_sha256") != hashes["marking_schemes.jsonl"]
                    or stamp.get("rubric_sha256") != digest(scheme)):
                raise ValueError(f"Overlay grade hash mismatch: {model} {qid}")
            if answers is not None:
                answer = answers.get(qid)
                if not isinstance(answer, dict) or not resume_stamp_compatible(
                        grade, scheme, phase, model, hashes, rec, answer):
                    raise ValueError(f"Overlay answer identity mismatch: {model} {qid}")
            by_id[qid] = grade
        result[model] = by_id
        total += len(by_id)
    manifest_models = set(counts)
    if manifest_models.issubset(set(model_list)) and manifest.get("total") != total:
        raise ValueError("Deterministic overlay total mismatch")
    return result


def load_or_recovery_overlay(phase, ids, schemes, hashes, recovery_index, models=None, answers_by_model=None):
    """Load and validate the isolated CBSE OR recovery overlay without network."""
    root = OR_RECOVERY_OVERLAY
    if not root.exists():
        return {}
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError("Missing OR recovery overlay manifest")
    manifest = json.loads(manifest_path.read_text(encoding="utf8"))
    if (manifest.get("release") != VERSION or manifest.get("phase") != phase
            or manifest.get("judge_model") != JUDGE or manifest.get("judge_provider") != "nvidia"):
        raise ValueError("OR recovery overlay manifest identity mismatch")
    if (manifest.get("dataset_sha256") != hashes["benchmark.jsonl"]
            or manifest.get("marking_sha256") != hashes["marking_schemes.jsonl"]):
        raise ValueError("OR recovery overlay manifest hashes mismatch")
    counts = manifest.get("counts", {})
    if manifest.get("total") != sum(counts.values()):
        raise ValueError("OR recovery overlay manifest count mismatch")
    allowed = set(ids)
    model_list = list(models) if models is not None else list(counts)
    result = {}
    total = 0
    for model in model_list:
        expected_count = counts.get(model)
        path = root / phase / model / "scores.jsonl"
        if expected_count is None:
            if path.exists():
                raise ValueError(f"OR recovery overlay model missing from manifest: {model}")
            result[model] = {}
            continue
        if not path.is_file():
            raise ValueError(f"Missing OR recovery score file: {path}")
        grade_rows = rows(path.read_bytes())
        if len(grade_rows) != expected_count:
            raise ValueError(f"OR recovery overlay count mismatch for {model}")
        answers = (answers_by_model or {}).get(model)
        by_id = {}
        for grade in grade_rows:
            qid = grade.get("question_id")
            rec = recovery_index.get((model, qid))
            evaluated_id = grade.get("evaluated_model_id")
            if (not qid or qid in by_id or qid not in allowed or qid.startswith("2026-")
                    or not isinstance(evaluated_id, str) or not evaluated_id
                    or (rec is not None and evaluated_id != rec["model"])
                    or grade.get("judge_model_id") != JUDGE
                    or grade.get("scoring_method") != "or_rule_recovery"):
                raise ValueError(f"Invalid OR recovery grade identity: {model} {qid}")
            scheme = schemes[qid]
            if not current_allowed(grade, scheme, phase, model, hashes, rec,
                                    allowed_max_output_tokens=FRESH_MAX_OUTPUT_TOKENS):
                raise ValueError(f"OR recovery grade failed current validation: {model} {qid}")
            stamp = grade.get("production", {})
            if (stamp.get("dataset_sha256") != hashes["benchmark.jsonl"]
                    or stamp.get("marking_sha256") != hashes["marking_schemes.jsonl"]
                    or stamp.get("rubric_sha256") != digest(scheme)):
                raise ValueError(f"OR recovery grade hash mismatch: {model} {qid}")
            if answers is not None:
                answer = answers.get(qid)
                if not isinstance(answer, dict) or not resume_stamp_compatible(
                        grade, scheme, phase, model, hashes, rec, answer,
                        allowed_max_output_tokens=FRESH_MAX_OUTPUT_TOKENS):
                    raise ValueError(f"OR recovery answer identity mismatch: {model} {qid}")
            by_id[qid] = grade
        result[model] = by_id
        total += len(by_id)
    manifest_models = set(counts)
    if manifest_models.issubset(set(model_list)) and manifest.get("total") != total:
        raise ValueError("OR recovery overlay total mismatch")
    return result


def load_cross_phase_recovery_overlay(phase, ids, schemes, hashes, recovery_index, models=None, answers_by_model=None):
    """Load the isolated cross-phase recovery overlay (read-only)."""
    root = CROSS_PHASE_RECOVERY_OVERLAY
    if not root.exists():
        return {}
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        return {}
    manifest = json.loads(manifest_path.read_text(encoding="utf8"))
    if manifest.get("phase") != phase:
        return {}
    counts = manifest.get("counts", {})
    model_list = list(models) if models is not None else list(counts)
    result = {}
    for model in model_list:
        expected = counts.get(model)
        path = root / phase / model / "scores.jsonl"
        if expected is None:
            if path.exists():
                raise ValueError(f"Cross-phase overlay model missing from manifest: {model}")
            result[model] = {}
            continue
        if not path.is_file():
            if expected == 0:
                result[model] = {}
                continue
            raise ValueError(f"Missing cross-phase score file: {path}")
        grade_rows = rows(path.read_bytes())
        if len(grade_rows) != expected:
            raise ValueError(f"Cross-phase count mismatch for {model}")
        by_id = {}
        for grade in grade_rows:
            qid = grade.get("question_id")
            if not qid or qid in by_id or qid not in set(ids):
                raise ValueError(f"Invalid cross-phase grade identity: {model} {qid}")
            by_id[qid] = grade
        result[model] = by_id
    return result


def load_candidate_reconciliation_overlay(phase, ids, schemes, hashes, recovery_index, models=None, answers_by_model=None):
    root = CANDIDATE_RECONCILIATION_OVERLAY
    if not root.exists():
        return {}
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        return {}
    manifest = json.loads(manifest_path.read_text(encoding="utf8"))
    if manifest.get("phase") != phase:
        return {}
    counts = manifest.get("counts", {})
    model_list = list(models) if models is not None else list(counts)
    result = {}
    for model in model_list:
        expected = counts.get(model)
        path = root / phase / model / "scores.jsonl"
        if expected is None:
            if path.exists():
                raise ValueError(f"Candidate reconciliation model missing from manifest: {model}")
            result[model] = {}
            continue
        if not path.is_file():
            if expected == 0:
                result[model] = {}
                continue
            raise ValueError(f"Missing candidate reconciliation score file: {path}")
        grade_rows = rows(path.read_bytes())
        if len(grade_rows) != expected:
            raise ValueError(f"Candidate reconciliation count mismatch for {model}")
        by_id = {}
        for grade in grade_rows:
            qid = grade.get("question_id")
            if not qid or qid in by_id or qid not in set(ids):
                raise ValueError(f"Invalid candidate reconciliation grade identity: {model} {qid}")
            by_id[qid] = grade
        result[model] = by_id
    return result


def fresh_queue_records(model, ids, schemes, hashes, recovered_index=None, overlay_ids=None):
    """Validate the immutable fresh queue structure and return (queue, records by ID)."""
    path = FRESH_QUEUE_ROOT / (model + ".json")
    if not path.is_file():
        raise ValueError(f"Missing fresh queue: {path}")
    queue = json.loads(path.read_text(encoding="utf8"))
    if (queue.get("release") != VERSION or queue.get("phase") != "scored"
            or queue.get("model") != model or queue.get("judge_model") != JUDGE
            or queue.get("judge_provider") != "nvidia"):
        raise ValueError(f"Fresh queue identity mismatch: {model}")
    if (queue.get("dataset_sha256") != hashes["benchmark.jsonl"]
            or queue.get("marking_sha256") != hashes["marking_schemes.jsonl"]):
        raise ValueError(f"Fresh queue hash mismatch: {model}")
    records = queue.get("records")
    if not isinstance(records, list) or not records or queue.get("count") != len(records):
        raise ValueError(f"Fresh queue record count mismatch: {model}")
    expected_records_sha = sha(json.dumps(
        records, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode())
    if queue.get("records_sha256") != expected_records_sha:
        raise ValueError(f"Fresh queue records hash mismatch: {model}")
    allowed = set(ids)
    overlay_ids = set(overlay_ids or ())
    by_id = {}
    for record in records:
        if not isinstance(record, dict):
            raise ValueError(f"Fresh queue malformed record: {model}")
        qid = record.get("question_id")
        if (not qid or qid in by_id or qid not in allowed or qid.startswith("2026-")
                or qid in overlay_ids):
            raise ValueError(f"Fresh queue duplicate or invalid ID: {model} {qid}")
        if record.get("model_id") != queue.get("model_id"):
            raise ValueError(f"Fresh queue candidate identity mismatch: {model} {qid}")
        if digest(schemes[qid]) != record.get("rubric_sha256"):
            raise ValueError(f"Fresh queue rubric hash mismatch: {model} {qid}")
        if recovered_index is not None and (model, qid) in recovered_index:
            row = recovered_index[(model, qid)]
            if row.get("category") != FRESH or row.get("heldout"):
                raise ValueError(f"Fresh queue contains non-fresh recovery row: {model} {qid}")
            if row["provenance"]["answer_sha256"] != record.get("answer_sha256"):
                raise ValueError(f"Fresh queue recovery answer mismatch: {model} {qid}")
        by_id[qid] = record
    return queue, by_id


def load_fresh_queue(model, ids, schemes, hashes, answers, recovered_index=None, overlay_ids=None):
    """Validate and return the immutable fresh evaluation queue for one model."""
    _, records_by_id = fresh_queue_records(
        model, ids, schemes, hashes, recovered_index, overlay_ids
    )
    ordered = []
    for qid, record in records_by_id.items():
        answer = answers.get(qid)
        if (not isinstance(answer, dict) or answer.get("model_id") != record.get("model_id")
                or answer.get("status") != "success" or answer.get("mock")
                or answer.get("truncated")):
            raise ValueError(f"Fresh queue answer unavailable: {model} {qid}")
        if sha((answer.get("answer") or "").encode()) != record.get("answer_sha256"):
            raise ValueError(f"Fresh queue answer hash mismatch: {model} {qid}")
        ordered.append(qid)
    return ordered


def fresh_output_cap(question, scheme, answer, tpm=6000, caps=FRESH_OUTPUT_CAPS):
    """Highest fresh output cap whose exact batch-size-1 prompt fits TPM.

    Uses the same prompt builder and estimator as the NVIDIA quota limiter.
    Returns 0 for cases that do not require an AI judge call, or None when no
    supported cap fits (the case must be deferred before API submission).
    """
    import auto_marker as marker
    tpm_limit = 6000 if tpm is None else int(tpm)
    if not marker.question_requires_ai_judge(question, scheme, answer):
        return 0
    prompt = marker.build_batch_judge_prompt([{
        "question": question,
        "scheme": scheme,
        "candidate": answer,
        "items": marker.build_items(scheme),
    }])
    prompt_est = max(1, len(prompt) // 4)
    for cap in caps:
        cap = int(cap)
        if prompt_est + cap <= tpm_limit:
            return cap
    return None


def fresh_cap_plan(qids, questions_by_id, schemes, answers, tpm=6000, caps=FRESH_OUTPUT_CAPS):
    """Select the highest compatible output cap per case; defer the rest."""
    plan = {}
    deferred = []
    for qid in qids:
        cap = fresh_output_cap(questions_by_id[qid], schemes[qid], answers.get(qid), tpm=tpm, caps=caps)
        if cap is None:
            deferred.append(qid)
        else:
            plan[qid] = cap
    return plan, deferred


def fresh_compatibility(qids, questions_by_id, schemes, answers, max_output_tokens, tpm):
    """Split queue IDs using the exact batch-size-1 judge prompt.

    Returns (compatible_ids, deferred_ids, estimates). Deferred cases use more
    estimated tokens than TPM allows, so they must stay queued and untouched.
    """
    import auto_marker as marker
    tpm_limit = 6000 if tpm is None else int(tpm)
    compatible = []
    deferred = []
    estimates = {}
    for qid in qids:
        question = questions_by_id[qid]
        scheme = schemes[qid]
        answer = answers.get(qid)
        if not marker.question_requires_ai_judge(question, scheme, answer):
            estimates[qid] = 0
            compatible.append(qid)
            continue
        prompt = marker.build_batch_judge_prompt([{
            "question": question,
            "scheme": scheme,
            "candidate": answer,
            "items": marker.build_items(scheme),
        }])
        estimate = max(1, len(prompt) // 4 + int(max_output_tokens))
        estimates[qid] = estimate
        if estimate <= tpm_limit:
            compatible.append(qid)
        else:
            deferred.append(qid)
    return compatible, deferred, estimates


def load_fresh_grades(phase, ids, schemes, hashes, recovery_index,
                      models=None, answers_by_model=None, overlay_ids_by_model=None,
                      rejected=None):
    """Load validated isolated fresh grades; invalid and duplicate rows are omitted."""
    if phase != "scored" or not FRESH_GRADES.exists():
        return {}
    allowed = set(ids)
    if models is None:
        phase_root = FRESH_GRADES / phase
        models = sorted(p.name for p in phase_root.iterdir() if p.is_dir()) if phase_root.is_dir() else []
    result = {}
    for model in models:
        path = FRESH_GRADES / phase / model / "scores.jsonl"
        if not path.is_file():
            result[model] = {}
            continue
        answers = (answers_by_model or {}).get(model)
        overlay_ids = (overlay_ids_by_model or {}).get(model)
        if (FRESH_QUEUE_ROOT / (model + ".json")).is_file():
            queue, records_by_id = fresh_queue_records(
                model, ids, schemes, hashes, recovery_index, overlay_ids
            )
            if answers is not None:
                load_fresh_queue(model, ids, schemes, hashes, answers, recovery_index, overlay_ids)
        else:
            queue, records_by_id = None, None
        try:
            lines = path.read_bytes().splitlines()
        except OSError:
            if rejected is not None:
                rejected.append(dict(model=model, question_id=None, source="fresh",
                                     reason="unreadable_fresh_grade_file"))
            result[model] = {}
            continue
        rows_by_id = {}
        for line_no, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                grade = json.loads(line)
            except (ValueError, UnicodeDecodeError):
                if rejected is not None:
                    rejected.append(dict(model=model, question_id=None, source="fresh",
                                         reason="malformed_fresh_grade_row", line=line_no))
                continue
            if not isinstance(grade, dict):
                if rejected is not None:
                    rejected.append(dict(model=model, question_id=None, source="fresh",
                                         reason="malformed_fresh_grade_row", line=line_no))
                continue
            qid = grade.get("question_id")
            rows_by_id.setdefault(qid, []).append(grade)
        duplicates = {qid for qid, rows in rows_by_id.items() if len(rows) > 1}
        for qid in sorted(duplicates, key=lambda value: str(value)):
            if rejected is not None:
                rejected.append(dict(model=model, question_id=qid, source="fresh",
                                     reason="duplicate_fresh_grade"))
        accepted = {}
        for qid, rows in rows_by_id.items():
            if qid in duplicates:
                continue
            grade = rows[0]
            reason = None
            if records_by_id is None:
                reason = "missing_fresh_queue"
            elif (not isinstance(qid, str) or qid not in allowed or qid.startswith("2026-")
                    or qid not in records_by_id):
                reason = "fresh_grade_not_queued"
            else:
                record = records_by_id[qid]
                answer = answers.get(qid) if answers is not None else None
                if (grade.get("question_id") != qid
                        or grade.get("evaluated_model_id") != record.get("model_id")):
                    reason = "candidate_identity_mismatch"
                elif answers is not None and (
                        not isinstance(answer, dict)
                        or answer.get("model_id") != record.get("model_id")
                        or answer.get("status") != "success"
                        or answer.get("mock") or answer.get("truncated")
                        or sha((answer.get("answer") or "").encode()) != record.get("answer_sha256")):
                    reason = "candidate_identity_mismatch"
                else:
                    try:
                        scheme = schemes[qid]
                        rec = (recovery_index or {}).get((model, qid))
                        if grade.get("production", {}).get("answer_sha256") != record.get("answer_sha256"):
                            reason = "answer_hash_mismatch"
                        elif digest(scheme) != record.get("rubric_sha256"):
                            reason = "rubric_hash_mismatch"
                        elif not resume_stamp_compatible(
                                grade, scheme, phase, model, hashes, rec, answer,
                                allowed_max_output_tokens=FRESH_MAX_OUTPUT_TOKENS):
                            reason = "provenance_mismatch"
                        elif not current_allowed(
                                grade, scheme, phase, model, hashes, rec,
                                allowed_max_output_tokens=FRESH_MAX_OUTPUT_TOKENS):
                            reason = "invalid_grade"
                    except (KeyError, TypeError, ValueError):
                        reason = "invalid_grade"
            if reason is None:
                accepted[qid] = grade
            elif rejected is not None:
                rejected.append(dict(model=model, question_id=qid, source="fresh",
                                     reason=reason))
        result[model] = accepted
    return result


def production_ids(phase, model, queue_only, hashes, answers, fresh_queue=False,
                   fresh_compatible_only=False, fresh_pilot=0,
                   max_output_tokens=8192, tpm=6000, questions_by_id=None,
                   adaptive_caps=False):
    ids, schemes, expected = dataset(phase)
    if expected != hashes or (queue_only and phase != "scored"):
        raise ValueError("Wrong production dataset or phase")
    if fresh_queue and (phase != "scored" or queue_only):
        raise ValueError("Fresh queue requires scored phase without queue-only")
    if phase == "scored":
        recovery_index = primary_index(recovery())
        state = queue_state(recovery_index, ids, schemes, hashes, model)
        recovery_queue = set(queue(recovery_index))
        pending = {k: v for k, v in state["runnable"].items() if k in recovery_queue}
        overlay = load_overlay_grades(
            phase, set(ids), schemes, hashes, recovery_index, [model], {model: answers}
        ).get(model, {})
        or_overlay = load_or_recovery_overlay(
            phase, set(ids), schemes, hashes, recovery_index, [model], {model: answers}
        ).get(model, {})
        overlay_ids = set(overlay)
        or_overlay_ids = set(or_overlay)
        pending_overlay = overlay_ids & {q for (m, q) in pending if m == model}
        if pending_overlay:
            raise ValueError(f"Validated overlay still queued: {sorted(pending_overlay)[:1]}")
        pending_or_recovery = or_overlay_ids & {q for (m, q) in pending if m == model}
        if pending_or_recovery:
            raise ValueError(f"Validated OR recovery grade still queued: {sorted(pending_or_recovery)[:1]}")
        pending = {k: v for k, v in pending.items() if k[1] not in or_overlay_ids}
        fresh_grades = {}
        if fresh_queue or (FRESH_GRADES / "scored" / model / "scores.jsonl").is_file():
            fresh_grades = load_fresh_grades(
                phase, ids, schemes, hashes, recovery_index, [model],
                {model: answers}, {model: overlay_ids}
            ).get(model, {})
        if fresh_queue:
            qids = load_fresh_queue(
                model, ids, schemes, hashes, answers, recovery_index, overlay_ids
            )
            # Filter recovered IDs after immutable queue validation.
            qids = [q for q in qids if q not in or_overlay_ids]
            if len(qids) != len(set(qids)) or not set(qids).issubset(set(ids)):
                raise ValueError(f"Invalid fresh queue: {model}")
            if fresh_compatible_only or fresh_pilot or adaptive_caps:
                if questions_by_id is None:
                    questions_by_id = {
                        row["id"]: row
                        for row in rows((RELEASE / SPLITS[phase] / "benchmark.jsonl").read_bytes())
                    }
                if adaptive_caps:
                    plan, _deferred = fresh_cap_plan(
                        qids, questions_by_id, schemes, answers, tpm=tpm, caps=FRESH_OUTPUT_CAPS,
                    )
                    qids = [q for q in qids if q in plan]
                else:
                    compatible, _deferred, _estimates = fresh_compatibility(
                        qids, questions_by_id, schemes, answers,
                        max_output_tokens, tpm,
                    )
                    qids = compatible
                if fresh_pilot:
                    qids = qids[:int(fresh_pilot)]
            return [q for q in ids if q in set(qids) and q not in fresh_grades and q not in or_overlay_ids]
        for (key, qid), row in pending.items():
            if model == key:
                answer = answers.get(qid, {})
                if (qid not in ids or answer.get("model_id") != row["model"]
                        or answer.get("status") != "success" or answer.get("mock")
                        or sha(answer.get("answer", "").encode()) != row["provenance"]["answer_sha256"]):
                    raise ValueError(f"Queue answer mismatch: {qid}")
        if queue_only:
            return [q for q in ids if (model, q) in pending and q not in overlay_ids and q not in or_overlay_ids]
        # Resume only missing work and the approved technical queue. Never
        # silently rejudge manual-review or unbound historical rows.
        history = LEGACY / (model + "_initial") / "scores.jsonl"
        seen = {r["question_id"] for r in rows(history.read_bytes())} if history.exists() else set()
        seen.update(q for _, q in state["blocked"] | state["reused"])
        seen.update(overlay_ids)
        seen.update(or_overlay_ids)
        seen.update(fresh_grades)
        ids = [q for q in ids if q not in seen or (model, q) in pending]
    return ids


def provenance(phase, model, hashes, scheme, answer, config, engine, prompt):
    return dict(release=VERSION, phase=phase, model=model,
                dataset_sha256=hashes["benchmark.jsonl"], marking_sha256=hashes["marking_schemes.jsonl"],
                rubric_sha256=digest(scheme), answer_sha256=sha(((answer or {}).get("answer") or "").encode()),
                scoring_engine=engine, judge_prompt=prompt, judge_config=config,
                judge_config_sha256=digest(config))


def valid(g, scheme):
    score = g.get("awarded_marks")
    return (g.get("counts_toward_performance") is True
            and g.get("review_status") in ("ok", "blank_answer")
            and not any(g.get(f) for f in ("mock", "answer_mock", "ambiguous_alternatives", "error"))
            and g.get("alternative_status") not in ("both_attempted", "ambiguous")
            and g.get("provisional_marks") is None
            and g.get("max_marks") == scheme["marks"]
            and type(score) in (float, int) and math.isfinite(score)
            and 0 <= score <= scheme["marks"])


def current_allowed(g, scheme, phase, model, hashes, recovery_row,
                    allowed_max_output_tokens=None):
    import auto_marker as marker
    if not valid(g, scheme) or not resume_stamp_compatible(
            g, scheme, phase, model, hashes, recovery_row,
            answer=None, allowed_max_output_tokens=allowed_max_output_tokens):
        return False
    p = g["production"]
    cfg = p["judge_config"]
    if g.get("judge_model_id") != JUDGE:
        return False
    choices = {s.get("choice") for s in scheme["marking_scheme"] + scheme.get("rules", [])}
    if {"a", "b"}.issubset(choices) and g["review_status"] != "blank_answer":
        if g.get("alternative_status") == "unattempted":
            if g.get("alternative_states") != {"a": "unattempted", "b": "unattempted"}:
                return False
        else:
            ch = g.get("attempted_alternative")
            if (ch not in ("a", "b") or g.get("alternative_answer_order") != [ch]
                    or not g.get("alternative_evidence", {}).get(ch)
                    or g.get("alternative_status") not in ("attempted_correctly", "attempted_incorrectly")):
                return False
    return True


def resume_stamp_compatible(g, scheme, phase, model, hashes, recovery_row=None, answer=None,
                            allowed_max_output_tokens=None):
    """Check saved production identity without replacing its original stamp.

    ``answer=None`` is reserved for aggregate-time validation, where a
    recovery row binds the candidate hash. Resume-time callers pass the
    current candidate record and its hash is checked directly.
    """
    import auto_marker as marker
    p = g.get("production")
    if not isinstance(p, dict):
        return False
    cfg = p.get("judge_config", {})
    prompt_version = g.get("judge_prompt_version")
    if (not isinstance(cfg, dict) or not cfg
            or g.get("judge_model_id") != JUDGE
            or g.get("judge_schema_version") != marker.JUDGE_SCHEMA_VERSION
            or g.get("scoring_engine_version") != marker.SCORING_ENGINE_VERSION
            or prompt_version not in COMPATIBLE_PROMPT_VERSIONS):
        return False
    allowed_max = (HISTORICAL_MAX_OUTPUT_TOKENS
                   if allowed_max_output_tokens is None else allowed_max_output_tokens)
    if (not isinstance(p.get("answer_sha256"), str)
            or len(p["answer_sha256"]) != 64
            or cfg.get("judge_provider") != "nvidia"
            or cfg.get("judge_model") != JUDGE
            or cfg.get("schema") != marker.JUDGE_SCHEMA_VERSION
            or cfg.get("temperature") != 0
            or cfg.get("batch_size") not in COMPATIBLE_BATCH_SIZES
            or cfg.get("max_output_tokens") not in allowed_max):
        return False
    if answer is not None:
        if (not answer.get("model_id")
                or g.get("evaluated_model_id") != answer.get("model_id")
                or answer.get("status") not in ("success", "empty")
                or answer.get("mock") or answer.get("truncated")
                or sha((answer.get("answer") or "").encode())
                != p["answer_sha256"]):
            return False
    if recovery_row and (p["answer_sha256"] != recovery_row["provenance"]["answer_sha256"]
                         or g.get("evaluated_model_id") != recovery_row["model"]):
        return False
    expected = provenance(phase, model, hashes, scheme, answer, cfg,
                          marker.SCORING_ENGINE_VERSION, prompt_version)
    expected["answer_sha256"] = p["answer_sha256"]
    return p == expected


def production_resume_completed(checkpoint_ids, grades, ids, schemes, hashes, phase, model,
                                answers, recovery_index, retry_failed_statuses,
                                retry_manual_review=False,
                                allowed_max_output_tokens=None):
    """Validate saved grades and return only IDs safe to skip on resume."""
    # Checkpoint IDs are deliberately not trusted without a matching score row.
    _ = checkpoint_ids
    seen = set()
    completed = set()
    for grade in grades:
        if not isinstance(grade, dict):
            raise ValueError("Malformed production grade row")
        qid = grade.get("question_id") or grade.get("id")
        if qid not in ids or qid in seen:
            raise ValueError(f"Duplicate or wrong-split production grade: {qid}")
        seen.add(qid)
        scheme = schemes[qid]
        answer = answers.get(qid)
        if not isinstance(answer, dict):
            raise ValueError(f"Missing production candidate answer: {qid}")
        if not resume_stamp_compatible(
                grade, scheme, phase, model, hashes,
                recovery_index.get((model, qid)), answer,
                allowed_max_output_tokens=allowed_max_output_tokens):
            raise ValueError(f"Incompatible production grade stamp: {qid}")
        status = grade.get("review_status")
        if status in retry_failed_statuses:
            continue
        if status == "manual_review" and retry_manual_review and not grade.get("manual_review_retried"):
            continue
        if not current_allowed(grade, scheme, phase, model, hashes,
                               recovery_index.get((model, qid)),
                               allowed_max_output_tokens=allowed_max_output_tokens):
            if status != "manual_review":
                raise ValueError(f"Invalid completed production grade: {qid}")
        completed.add(qid)
    # Checkpoint state alone cannot suppress missing or failed score records.
    return completed


def scores(path, allowed):
    if not path.exists():
        return {}
    by_id = {}
    for g in rows(path.read_bytes()):
        q = g["question_id"]
        if q not in allowed or q in by_id:
            raise ValueError(f"Duplicate or wrong-split score in {path}: {q}")
        by_id[q] = g
    return by_id


def queue_state(index, ids, schemes, hashes, model=None, include_fresh_queue=True):
    """Partition the shared queue using the same validity checks as aggregation.

    A saved but invalid result is outstanding work, never an automatic retry.
    """
    original = queue(index)
    state = {"reused": {}, "blocked": {}, "runnable": {}}
    overlay_all = load_overlay_grades(
        "scored", set(ids), schemes, hashes, index, [model] if model is not None else None
    )
    or_overlay_all = load_or_recovery_overlay(
        "scored", set(ids), schemes, hashes, index, [model] if model is not None else None
    )
    overlay_ids_by_model = {key: set(grades) for key, grades in overlay_all.items()}
    or_overlay_ids_by_model = {key: set(grades) for key, grades in or_overlay_all.items()}
    if include_fresh_queue:
        if model is not None:
            fresh_models = [model]
        else:
            fresh_models = sorted(
                p.stem for p in FRESH_QUEUE_ROOT.glob("*.json") if p.is_file()
            ) if FRESH_QUEUE_ROOT.is_dir() else []
    else:
        fresh_models = []
    all_models = sorted({m for m, _ in original} | set(fresh_models))
    fresh_rejected = []
    fresh_all = load_fresh_grades(
        "scored", ids, schemes, hashes, index, all_models,
        overlay_ids_by_model=overlay_ids_by_model, rejected=fresh_rejected,
    )
    fresh_rejected_by_model = {}
    for item in fresh_rejected:
        if item.get("question_id"):
            fresh_rejected_by_model.setdefault(item["model"], set()).add(item["question_id"])
    for key in all_models:
        if model is not None and key != model:
            continue
        grades = scores(GRADES / "scored" / key / "scores.jsonl", set(ids))
        overlay = overlay_all.get(key, {})
        fresh = fresh_all.get(key, {})
        fresh_rejected_ids = fresh_rejected_by_model.get(key, set())
        for (m, qid), row in original.items():
            if m != key:
                continue
            grade = grades.get(qid)
            overlay_grade = overlay.get(qid)
            or_overlay_grade = or_overlay_all.get(key, {}).get(qid)
            if overlay_grade is not None and current_allowed(
                    overlay_grade, schemes[qid], "scored", key, hashes, row):
                bucket = "reused"
            elif or_overlay_grade is not None and current_allowed(
                    or_overlay_grade, schemes[qid], "scored", key, hashes, row,
                    allowed_max_output_tokens=FRESH_MAX_OUTPUT_TOKENS):
                bucket = "reused"
            elif qid in fresh:
                bucket = "reused"
            elif qid in fresh_rejected_ids:
                bucket = "blocked"
            elif grade is None:
                bucket = "runnable"
            elif current_allowed(grade, schemes[qid], "scored", key, hashes, row):
                bucket = "reused"
            else:
                bucket = "blocked"
            state[bucket][key, qid] = row
        if include_fresh_queue and (FRESH_QUEUE_ROOT / (key + ".json")).is_file():
            _, records = fresh_queue_records(
                key, ids, schemes, hashes, index, overlay_ids_by_model.get(key)
            )
            for qid, record in records.items():
                if any((key, qid) in state[bucket] for bucket in state):
                    continue
                if qid in overlay or qid in fresh or qid in or_overlay_ids_by_model.get(key, set()):
                    bucket = "reused"
                elif qid in fresh_rejected_ids:
                    bucket = "blocked"
                else:
                    bucket = "runnable"
                row = dict(record)
                row["model"] = key
                row["provenance"] = {"answer_sha256": record.get("answer_sha256")}
                state[bucket][key, qid] = row
    return state
