"""Immutable, separate V7 grading queue for verified recovered candidates."""
import json
from pathlib import Path

import production_v6 as prod
from ea465_candidate_overlay import PINNED_OVERLAY_SHA256, load_pinned_overlay, recovered_candidate
from ea465_candidates import IDENTITIES, failure
from ea465_objective import objective, decision
from ea465_live import PIN, Release, payload

VERSION = "ea465_recovered_main_queue_v1"
ROOT = prod.ROOT / "data/results/ea465_v7_recovered_queue"


def build_rows(release=None, overlay=None):
    release = Release() if release is None else release
    overlay = load_pinned_overlay() if overlay is None else overlay
    if overlay.get("v7_pin") != PIN or overlay.get("pinned_candidate_manifest_sha256") != release.sha:
        raise ValueError("recovery overlay does not match frozen V7")
    selected = overlay["recovery"]["selected"]
    if len(selected) != 16:
        raise ValueError("reviewed recovery set changed; create a new queue version")
    rows, seen = [], set()
    for name, spec in sorted(selected.items()):
        model, qid = spec["model"], spec["question_id"]
        if (name != model + "__" + qid or (model, qid) in seen or
                spec["split"] != "main" or qid not in release.audit.ids["expanded"] or
                release.selected[model, qid]["selected"] is not None or
                spec["model_id"] != IDENTITIES[model].get(spec["provider"])):
            raise ValueError("duplicate, foreign or non-main recovery candidate")
        seen.add((model, qid))
        candidate = recovered_candidate(overlay, name)
        if failure(candidate) or prod.digest(candidate) != spec["row_sha256"]:
            raise ValueError("recovered candidate changed")
        scheme = release.audit.schemes[qid]
        question = release.audit.questions[qid]
        if release.audit.datasets["expanded"][1][qid] != scheme or question["marks"] != scheme["marks"]:
            raise ValueError("recovery rubric mismatch")
        is_objective = objective(question, scheme)
        if is_objective and decision(candidate["answer"], scheme) is None:
            status, cap = "manual_review", None
        elif is_objective:
            status, cap = "pending_deterministic", None
        else:
            body, _ = payload(release.audit, qid, candidate, revised=True)
            status = "pending_glm" if body else "deferred_token_cap"
            cap = body["max_tokens"] if body else None
        rows.append(dict(name=name, model=model, question_id=qid, split="main",
                         status=status, judge=prod.JUDGE, provider=spec["provider"],
                         model_id=spec["model_id"], source=spec["source"], line=spec["line"],
                         run_sha256=spec["run_sha256"], row_sha256=spec["row_sha256"],
                         answer_sha256=spec["answer_sha256"], candidate_sha256=prod.digest(spec),
                         rubric_sha256=prod.digest(scheme), max_marks=scheme["marks"],
                         output_cap=cap, snapshot=PIN,
                         candidate_overlay_sha256=PINNED_OVERLAY_SHA256))
    return rows


def freeze_queue(rows=None):
    rows = build_rows() if rows is None else rows
    if len(rows) != 16 or len({(x["model"], x["question_id"]) for x in rows}) != 16:
        raise ValueError("invalid recovered grading queue")
    queue = b"".join((json.dumps(x, ensure_ascii=False, sort_keys=True) + "\n").encode()
                     for x in rows)
    statuses = {s: sum(x["status"] == s for x in rows)
                for s in sorted({x["status"] for x in rows})}
    manifest = dict(version=VERSION, snapshot=PIN,
                    candidate_overlay_sha256=PINNED_OVERLAY_SHA256,
                    main_only=True, count=len(rows), statuses=statuses,
                    queue_sha256=prod.sha(queue))
    root = ROOT / prod.digest(manifest)
    for path, data in ((root / "queue.jsonl", queue),
                       (root / "manifest.json", json.dumps(manifest, sort_keys=True, indent=2).encode())):
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if path.read_bytes() != data:
                raise ValueError("immutable recovered queue conflict")
        else:
            with path.open("xb") as out:
                out.write(data)
    return root, manifest


def load_queue(root):
    root = Path(root)
    manifest = json.loads((root / "manifest.json").read_bytes())
    raw = (root / "queue.jsonl").read_bytes()
    if (manifest.get("version") != VERSION or manifest.get("snapshot") != PIN or
            manifest.get("candidate_overlay_sha256") != PINNED_OVERLAY_SHA256 or
            prod.digest(manifest) != root.name or prod.sha(raw) != manifest.get("queue_sha256")):
        raise ValueError("recovered grading queue integrity mismatch")
    rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
    if rows != build_rows() or len(rows) != manifest["count"]:
        raise ValueError("recovered grading queue candidate drift")
    return rows


if __name__ == "__main__":
    root, manifest = freeze_queue()
    print(root, manifest["statuses"])
