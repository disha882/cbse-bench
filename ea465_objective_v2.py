"""Experimental, versioned MCQ extraction; frozen V7 objective scoring is unchanged."""
import re
import json
from pathlib import Path

from ea465_objective import decision as frozen_decision, option as frozen_option, reference

VERSION = "ea465_objective_explicit_final_v2"
_FINAL = re.compile(r"(?im)^\s*(?:\*\*|__)?(?:final\s+)?answer\s*(?:\*\*|__)?\s*:\s*\(?([A-D])\)?(?=$|[.\s*_)])")
_CONTRADICTION = re.compile(
    r"(?i)\b(?:actually|corrected\s+to|instead|neither|also\s+option|"
    r"not\s+the\s+answer|but\s+the\s+answer|answer\s+is\s+also)\b")


def explicit_final_option(answer):
    if not isinstance(answer, str) or _CONTRADICTION.search(answer):
        return None
    hits = list(_FINAL.finditer(answer))
    if not hits or len({m.group(1).upper() for m in hits}) != 1:
        return None
    selected = hits[0].group(1).upper()
    for m in re.finditer(
        r"(?i)\b(?:however|therefore|hence|thus)\s+(?:option\s+)?\(?([A-D])\)?\s+(?:is\s+)?(?:correct|the\s+answer)\b",
        answer):
        if m.group(1).upper() != selected:
            return None
    for match in hits:
        # Reject multiple selected options or qualification on the answer line.
        tail = answer[match.end():answer.find("\n", match.end()) if "\n" in answer[match.end():] else len(answer)]
        if re.match(r"\s*(?:[,;/]|\b(?:and|or|but)\b)\s*\(?[A-D]\b", tail, re.I):
            return None
        if re.search(r"(?i)\b(?:wrong|incorrect|not\s+correct)\b", tail):
            return None
    return selected


def decision(answer, scheme):
    old = frozen_decision(answer, scheme)
    if old is not None:
        return old
    if scheme.get("type") != "mcq" or len(scheme.get("marking_scheme", [])) != 1:
        return None
    key = reference(scheme)
    chosen = explicit_final_option(answer)
    if key is None or chosen is None:
        return None
    return (scheme["marks"] if key == chosen else 0,
            f"versioned explicit final {chosen}, key {key}")


def replay_selected(write=False):
    """Read-only V7 replay; optional immutable report is never a grade source."""
    from ea465_live import Release, BASE
    from ea465_objective import objective
    import production_v6 as prod

    release = Release()
    status = {}
    for split in ("main", "heldout"):
        for line in (BASE / split / "ledger.jsonl").read_bytes().splitlines():
            item = json.loads(line)
            status[item["model"], item["question_id"]] = item["status"]
    cache, changed = {}, []
    counts = {"main": 0, "heldout": 0}
    for (model, qid), binding in release.selected.items():
        scheme = release.audit.schemes[qid]
        selected = binding["selected"]
        if selected is None or not objective(release.audit.questions[qid], scheme):
            continue
        path = prod.ROOT / selected["source"]
        if path not in cache:
            cache[path] = path.read_bytes().splitlines()
        row = json.loads(cache[path][selected["line"] - 1])
        if prod.digest(row) != selected["row_sha256"]:
            raise ValueError("pinned objective candidate changed")
        counts[binding["split"]] += 1
        before, after = frozen_decision(row["answer"], scheme), decision(row["answer"], scheme)
        if before != after:
            changed.append(dict(model=model, question_id=qid, split=binding["split"],
                                prior_status=status[model, qid],
                                candidate_sha256=selected["row_sha256"],
                                rubric_sha256=prod.digest(scheme),
                                old_marks=None if before is None else before[0],
                                proposed_marks=None if after is None else after[0],
                                selected_option=explicit_final_option(row["answer"]),
                                official_option=reference(scheme)))
    changed.sort(key=lambda x: (x["split"], x["model"], x["question_id"]))
    report = dict(version=VERSION, v7_pin=release.summary["policy"] + ":" + BASE.name,
                  policy="offline_extractor_comparison_only_no_grade_promotion",
                  objective_pairs=counts, changed=changed)
    if write:
        target = prod.ROOT / "data/results/ea465_objective_v2" / prod.digest(report) / "replay.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2).encode()
        if target.exists():
            if target.read_bytes() != raw:
                raise ValueError("objective replay immutable conflict")
        else:
            with target.open("xb") as out:
                out.write(raw)
        return report, target
    return report, None


if __name__ == "__main__":
    report, path = replay_selected(write=True)
    print(path, "objective pairs", report["objective_pairs"], "changes", len(report["changed"]))
