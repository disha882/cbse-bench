"""Read-only verification of a complete content-addressed EA-465 snapshot."""
import json
import sys
from collections import Counter
from pathlib import Path

import production_v6 as p
from ea465_candidates import IDENTITIES, ROOT, failure, resolve
from ea465_replay import Audit, check, checked_summary, recompute


def validate(path):
    summary = checked_summary(path)
    for group in ("inputs", "implementation"):
        for name, expected in summary[group].items():
            p.checked(p.ROOT / name, expected)
    manifest = ROOT / summary["manifest"]
    digest = manifest.stem.split("-")[1]
    candidates = {}
    sources = {}
    for row in p.rows(p.checked(manifest, digest)):
        key = row["model"], row["question_id"]
        check(key not in candidates, "duplicate candidate")
        check(resolve(row["attempts"]) == (row["selected"], row["resolution"]), "selection")
        candidates[key] = row
    check(len(candidates) == 20000, "manifest size")
    audit = Audit()
    totals = Counter()
    grades = {}
    for split, phase in (("main", "expanded"), ("heldout", "heldout")):
        folder = path.parent / split
        entries = p.rows((folder / "ledger.jsonl").read_bytes())
        for name, ready in [("glm_queue", True), ("deferred", False)]:
            check(p.rows((folder / (name + ".jsonl")).read_bytes()) ==
                  [x for x in entries if x["status"] == "pending_glm" and bool(x["output_cap"]) == ready],
                  "queue mismatch")
        seen = set()
        for x in entries:
            m, i = key = x["model"], x["question_id"]
            check(key not in seen and m in IDENTITIES and i in audit.ids[phase], "duplicate or split")
            seen.add(key)
            s = audit.schemes[i]
            row = candidates[key]
            check(x["split"] == row["split"] == split and x["manifest_sha256"] == digest and
                  x["rubric_sha256"] == p.digest(s) and x["max_marks"] == s["marks"], "pair identity")
            totals[x["status"]] += 1
            selected = row["selected"]
            if not selected:
                check(x["status"] == "missing_candidate" and "marks" not in x, "missing graded")
                continue
            source = p.ROOT / selected["source"]
            if source not in sources:
                p.checked(source.with_name("run_manifest.json"), selected["run_sha256"])
                sources[source] = source.read_bytes().splitlines()
            answer = json.loads(sources[source][selected["line"]-1])
            check(not failure(answer) and answer["question_id"] == i and
                  answer["model_id"] == x["model_id"] == IDENTITIES[m][x["provider"]] and
                  p.digest(answer) == selected["row_sha256"] and p.digest(selected) == x["candidate_sha256"]
                  and p.sha(answer["answer"].encode()) == x["answer_sha256"] == selected["answer_sha256"],
                  "answer mismatch")
            result = recompute(answer, s)
            if result:
                check(x["status"] == "valid" and x["method"] == "deterministic"
                      and result == (x["marks"], x["evidence"]), "scoring mismatch")
            elif x["status"] == "valid":
                proof = x["evidence"]
                file = p.ROOT / proof["source"]
                if file not in grades:
                    grades[file] = p.rows(file.read_bytes())
                grade = grades[file][proof["line"]-1]
                check(p.digest(grade) == proof["grade_sha256"] and grade["awarded_marks"] == x["marks"]
                      and x["judge"] == p.JUDGE and x["raw_sha256"] == p.sha(grade["raw_judge_response"].encode()),
                      "evidence mismatch")
                origin = "scored" if file.is_relative_to(p.LEGACY) else file.parent.parent.name
                audit.validate(key, answer, grade, origin, file)
            else:
                check(x["status"] in {"pending_glm", "manual_review"} and "marks" not in x, "invalid status")
                if x["status"] == "pending_glm":
                    check(x["judge"] == p.JUDGE and x["output_cap"] == p.fresh_output_cap(
                        audit.questions[i], s, answer), "unsafe cap")
        check(len(seen) == len(IDENTITIES) * len(audit.ids[phase]), "coverage")
        for model in IDENTITIES:
            rows = [x for x in entries if x["model"] == model]
            report = summary["splits"][split][model]
            check(report["counts"] == Counter(x["status"] for x in rows) and
                  report["earned"] == sum(x.get("marks", 0) for x in rows) and
                  report["covered_marks"] == sum(x["max_marks"] for x in rows if x["status"] == "valid") and
                  report["available_marks"] == sum(x["max_marks"] for x in rows), "denominator")
    print("PASS", path.parent.name, totals)


if __name__ == "__main__":
    validate(Path(sys.argv[1]) if len(sys.argv) > 1 else
             max(ROOT.glob("*/summary.json"), key=lambda f: f.stat().st_mtime_ns))
