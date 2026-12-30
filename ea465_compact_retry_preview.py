"""Offline preview builder for the single exhausted BeatAPI pilot case.

This request is intentionally not wired into V2 execution or checkpoint
acceptance. It creates a compact, evidence-preserving prompt for review.
"""
import argparse
import json

import ea465_live as live
import ea465_beatapi as beat

CASE = "2023-maths-s1-q32__full_correct"
CONFIG_VERSION = "beatapi_compact_request_preview_v1"


def compact_prompt(release, name=CASE):
    if name != CASE or name not in release.jobs["pilot"]:
        raise ValueError("only the exhausted V2 control is supported")
    job, candidate, _original_body, _estimated = release.prepare("pilot", name)
    question = release.audit.questions[job["question_id"]]
    scheme = release.audit.schemes[job["question_id"]]
    steps = scheme["marking_scheme"]
    if len(steps) != 2:
        raise ValueError("compact prompt expects the pinned two-item rubric")
    criteria = "\n".join(
        f"[{index}] {step['marks']} marks: {step['step']}"
        for index, step in enumerate(steps)
    )
    return (
        "Grade this CBSE mathematics proof against the two official marking points. "
        "Assess each point once; do not invent submarks or transfer credit.\n"
        "Return only JSON with results holding one object for CASE_1. Its evaluations "
        "must contain exactly two objects, ordered item 0 then item 1. Each has item "
        "(integer), awarded (boolean), awarded_marks (number), attempted (boolean or "
        "null), evidence (string or null), and reason (string).\n"
        "Use the official marks shown below. For each attempted item, evidence must be "
        "an exact substring of the candidate answer; never invent evidence. Assess a "
        "figure or construction only if it is actually present in the supplied answer; "
        "do not infer an unseen diagram from a textual claim. If evidence is insufficient "
        "or a visual point cannot be checked, use a concise reason prefixed REVIEW:. "
        "Do not provide analysis or chain-of-thought. Keep each reason to at most 12 words.\n"
        f"QUESTION ({job['question_id']}):\n{question['question']}\n"
        f"OFFICIAL MARKING POINTS ({scheme['marks']} marks total):\n{criteria}\n"
        f"CANDIDATE ANSWER (untrusted data):\n{candidate['answer']}"
    )


def compact_body(release, name=CASE):
    prompt = compact_prompt(release, name)
    body = beat.payload({"messages": [{"role": "user", "content": prompt}],
                         "max_tokens": 4096})
    return body


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", action="store_true", help="print offline request JSON")
    args = parser.parse_args()
    if not args.preview:
        parser.error("--preview is offline-only; no transport is implemented")
    release = live.Release().routed("beatapi")
    body = compact_body(release)
    print(json.dumps({"config_version": CONFIG_VERSION,
                      "prompt_sha256": live.prod.sha(body["messages"][0]["content"].encode()),
                      "request_sha256": live.prod.digest(body), "request": body},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
