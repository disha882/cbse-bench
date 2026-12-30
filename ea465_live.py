"""Pinned V7 queue consumer. Default actions are read-only. One request per job."""
import argparse
import copy
import json
import os
from collections import Counter
from pathlib import Path
import time
import urllib.error
import urllib.request
import uuid

import auto_marker as marker
import ea465_source_spans as source_spans
import ea465_candidate_overlay as candidate_overlay
import ea465_vercel as gateway
import ea465_sarvam as sarvam
import ea465_beatapi as beat
import ea465_groq_qwen as groq_qwen
import ea465_transport_probe as diagnostic
import production_v6 as prod
from ea465_candidates import ROOT, IDENTITIES, failure, freeze
from ea465_replay import Audit, check, checked_summary, verify_response
from ea465_objective import objective
from quota_limiter import DailyQuotaExhausted, ProviderQuotaExhausted, QuotaLimiter, _FileLock

PIN = "92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22"
BASE = ROOT / PIN
LIVE = prod.ROOT / "data/grades/ea465_v7_live" / PIN
CONTROL_SHA = "2b367d74e15eee00f2feaa6876a403f58a5de7d95a4d21ebf8cf837318d65ee3"
PILOT_SHA = "d328c0ca514fd7f5fe28b00be6bf9f0eea693e1a88911e515b5e0c4b28a75e04"
URL = "https://integrate.api.nvidia.com/v1/chat/completions"
LIMITS = {"rpm": 30, "tpm": 6000, "rpd": 1000}
MODES = ("diagnostic", "pilot", "main", "heldout")


_ORIG_CHECKED = prod.checked
# Two v6_verified_1 files were originally hashed with mixed CRLF/LF endings on Windows;
# Git normalizes them to LF on checkout, so accept their exact LF-normalized SHA-256 too.
_MIXED_EOL_LF_SHA256 = {
    "44d989397d57acd46d674f141ebda1cf628548d9ed10265ae9b69163ff69ab6f":
        "81fb8df8e11292f819a306545d6432a68e168614943d78df4fdca87a698ffc48",
    "de8f525d439a0870818e7fd5cb6bc6ae712ed63c1d69cea8396dca930db7d189":
        "4b33f9dd8d4e11c47c9382209f7fbd97ecc1c1a9994a4101129e87d0e2b9d5fb",
}


def _checked_text(path, expected):
    """Verify file integrity, tolerating LF/CRLF-only line-ending differences across OS checkouts."""
    try:
        return _ORIG_CHECKED(path, expected)
    except ValueError:
        data = path.read_bytes()
        lf = data.replace(b"\r\n", b"\n")
        lf_sha = prod.sha(lf)
        if (lf_sha == expected
                or prod.sha(lf.replace(b"\n", b"\r\n")) == expected
                or lf_sha == _MIXED_EOL_LF_SHA256.get(expected)):
            return data
        raise


def controls(audit):
    data = json.loads(_checked_text(prod.ROOT / "data/controlled_answers_v5_verified.json", CONTROL_SHA))
    cases = []
    for n in (24, 3, 4, 7, 10, 14, 17, 18, 21, 25, 27, 33, 34, 37, 44):
        x = data[n]
        i = x["question_id"]
        check(x["label_status"] == "verified" and not x["ambiguous_ground_truth"]
              and not x["human_review_required"] and x["max_marks"] == audit.schemes[i]["marks"],
              "unverified control")
        cases.append(dict(case=x["case_id"], question_id=i, answer=x["model_answer"],
                          expected=x["expected_marks"], basis="controlled_v5_verified", review=False))
    # Separate, independently capped steps. The ambiguous cases have two
    # incorrect branches, so their shared credit is independent of OR policy.
    for n, tag, text, indexes, marks, review in [
        (24, "one_formula", "(a)(i) CH4", [0], 0.5, False),
        (44, "two_edits", "(a) among - around; (b) Much - Most", [0, 1], 2, False),
        (14, "branch_b", "(ii)(b) 250 + 200 = 450. Probability = 450/1000 = 0.45.", [3, 4], 2, False),
        (14, "both_wrong", "(i) 80/1000 = 0.08. (ii)(a) 2 computers, P=2. (ii)(b) 3 computers, P=3.",
         [0], 1, True),
        (27, "both_wrong", "(a) Leishmania - binary fission; Plasmodium - multiple fission. "
         "(c) Option A: (i) sound (ii) gravity. Option B: (i) rose (ii) pollination.", [0], 1, True),
    ]:
        i = data[n]["question_id"]
        steps = audit.schemes[i]["marking_scheme"]
        check(sum(steps[j]["marks"] for j in indexes) == marks, "partial control changed")
        cases.append(dict(case=i+"__"+tag, question_id=i, answer=text, expected=marks,
                          basis={"rubric_steps": indexes}, review=review))
    check(len({c["case"] for c in cases}) == 20, "pilot size")
    for c in cases:
        check(c["question_id"] in audit.ids["expanded"], "pilot leakage")
        c["rubric_sha256"] = prod.digest(audit.schemes[c["question_id"]])
    return cases


def payload(audit, i, candidate, revised=False):
    s = audit.schemes[i]
    prompt = marker.build_batch_judge_prompt([dict(question=audit.questions[i], scheme=s,
        candidate=candidate, items=marker.build_items(s))], revised=revised)
    estimate = max(1, len(prompt) // 4)
    cap = next((c for c in prod.FRESH_OUTPUT_CAPS if estimate + c <= LIMITS["tpm"]), None)
    if cap is None:
        return None, None
    body = dict(model=prod.JUDGE, messages=[dict(role="user", content=prompt)], temperature=0,
                max_tokens=cap, response_format={"type": "json_object"}, reasoning_effort="low",
                chat_template_kwargs={"clear_thinking": True})
    return body, estimate + cap


class Release:
    provider = "nvidia"

    def routed(self, provider, config=None):
        check(provider in ("nvidia", "beatapi", "groq", "vercel", "sarvam"), "unsupported provider")
        other = copy.copy(self)
        other.provider = provider
        if provider == "vercel":
            import ea465_vercel as _gateway
            other.vercel_config = _gateway.resolve_config(config) if config else _gateway.VERSION
        else:
            other.vercel_config = None
        if provider == "groq":
            pilot = groq_qwen.pilot_cases(other.audit)
            other.jobs = dict(self.jobs)
            other.jobs["pilot"] = {c["case"]: c for c in pilot}
            other.jobs["diagnostic"] = {pilot[0]["case"]: pilot[0]}
        return other

    def __init__(self):
        self.summary = checked_summary(BASE / "summary.json")
        for name, digest in self.summary["implementation"].items():
            if name == "auto_marker.py":
                continue  # V2 explicitly versions the evidence-prompt change below.
            _checked_text(prod.ROOT / name, digest)
        prod.checked = _checked_text
        self.audit = Audit()
        self.manifest = ROOT / self.summary["manifest"]
        self.sha = self.manifest.stem.split("-")[1]
        rows = prod.rows(prod.checked(self.manifest, self.sha))
        self.selected = {(r["model"], r["question_id"]): r for r in rows}
        check(len(rows) == len(self.selected) == 20000, "manifest size")
        self.cache = {}
        self.jobs = {}
        self.vercel_config = None
        self.deferred = {}
        for split, phase in (("main", "expanded"), ("heldout", "heldout")):
            ledger = prod.rows((BASE / split / "ledger.jsonl").read_bytes())
            keys = {(x["model"], x["question_id"]) for x in ledger}
            check(len(keys) == len(ledger) and keys == {(m, i) for m in IDENTITIES
                  for i in self.audit.ids[phase]}, "ledger identity")
            pending = [x for x in ledger if x["status"] == "pending_glm"]
            for name, ready in [("glm_queue", True), ("deferred", False)]:
                queue = prod.rows((BASE / split / (name+".jsonl")).read_bytes())
                check(queue == [x for x in pending if bool(x["output_cap"]) == ready], "queue mismatch")
                if ready:
                    self.jobs[split] = {x["model"]+"__"+x["question_id"]: x for x in queue}
                else:
                    self.deferred[split] = queue
        pilot = controls(self.audit)
        check(prod.digest(pilot) == PILOT_SHA, "pilot labels changed")
        self.jobs["pilot"] = {c["case"]: c for c in pilot}
        self.jobs["diagnostic"] = {pilot[0]["case"]: pilot[0]}

    def candidate(self, x, split):
        i, m = x["question_id"], x["model"]
        row = self.selected[m, i]
        a = row["selected"]
        check(row["split"] == x["split"] == split and x["manifest_sha256"] == self.sha
              and x["judge"] == prod.JUDGE and x["status"] == "pending_glm"
              and prod.digest(a) == x["candidate_sha256"], "candidate binding")
        f = prod.ROOT / a["source"]
        if f not in self.cache:
            manifest_path = f.with_name("run_manifest.json")
            try:
                prod.checked(manifest_path, a["run_sha256"])
            except ValueError:
                # A versioned, content-addressed overlay proves that every
                # pinned MiniMax selected answer row is unchanged. No other
                # source or manifest drift is accepted here.
                if m != "minimax-m3.1-flash":
                    raise
                proof = candidate_overlay.load_pinned_overlay()
                name = m + "__" + i
                if not candidate_overlay.permits_minimax_manifest(
                        proof, name, a, manifest_path.read_bytes()):
                    raise ValueError("unverified MiniMax manifest drift")
            self.cache[f] = f.read_bytes().splitlines()
        candidate = json.loads(self.cache[f][a["line"]-1])
        check(not failure(candidate) and prod.digest(candidate) == a["row_sha256"]
              and candidate["model_id"] == x["model_id"] == IDENTITIES[m][x["provider"]]
              and candidate["question_id"] == i and prod.sha(candidate["answer"].encode()) == x["answer_sha256"],
              "candidate changed")
        return candidate

    def prepare(self, mode, name):
        x = self.jobs[mode][name]
        i = x["question_id"]
        s = self.audit.schemes[i]
        check(prod.digest(s) == x["rubric_sha256"], "changed rubric")
        if mode in ("main", "heldout"):
            a = self.candidate(x, mode)
        else:
            a = dict(question_id=i, model_id="controlled", answer=x["answer"], status="success")
        vercel_config = getattr(self, "vercel_config", None)
        revised = (
            (self.provider == "vercel" and vercel_config in gateway.PROMPT_VERSION_BY_CONFIG)
            or self.provider == "sarvam"
        )
        if ((self.provider == "vercel" and vercel_config in gateway.SPAN_CONFIGS)
                or self.provider == "sarvam"):
            # Fit the final source-span prompt, not the longer raw-answer prompt.
            prompt = source_spans.prompt(marker.build_batch_judge_prompt([dict(
                question=self.audit.questions[i], scheme=s, candidate=a,
                items=marker.build_items(s))], revised=revised), a["answer"])
            estimate = max(1, len(prompt) // 4)
            cap = next((c for c in prod.FRESH_OUTPUT_CAPS
                        if estimate + c <= LIMITS["tpm"]), None)
            check(cap is not None, "source-span prompt exceeds the safe token budget")
            body = dict(model=prod.JUDGE, messages=[dict(role="user", content=prompt)],
                        temperature=0, max_tokens=cap,
                        response_format={"type": "json_object"}, reasoning_effort="low",
                        chat_template_kwargs={"clear_thinking": True})
            estimated = estimate + cap
        else:
            body, estimated = payload(self.audit, i, a, revised=revised)
            check(body, "question exceeds the safe token budget")
        if mode in ("main", "heldout"):
            # The V2 prompt may need a smaller output cap than the frozen V7
            # queue allocated. Never exceed that queue's pinned cap.
            ceiling = x.get("output_cap")
            check(isinstance(ceiling, int) and ceiling > 0, "missing pinned cap")
            body["max_tokens"] = min(body["max_tokens"], ceiling)
            estimated = max(1, len(body["messages"][0]["content"]) // 4) + body["max_tokens"]
        if self.provider == "vercel":
            body = gateway.payload_for(body, getattr(self, "vercel_config", gateway.VERSION))
        elif self.provider == "sarvam":
            body = sarvam.payload(body)
        elif self.provider == "beatapi":
            body = beat.payload(body)
        elif self.provider == "groq":
            ceiling = x.get("output_cap") if mode in ("main", "heldout") else None
            cap, estimated = groq_qwen.adaptive_cap(
                body["messages"][0]["content"], ceiling, len(marker.build_items(s)))
            check(cap is not None, "case exceeds Groq free-tier token budget")
            body = groq_qwen.request_body(body["messages"][0]["content"], cap)
        return x, a, body, estimated


def validate_live(release, phase, model, candidate, grade, body, cfg, config=None):
    """Common strict V7 rules plus provider-specific transport provenance.

    The frozen V6/NVIDIA stamp verifier remains unchanged for historical rows.
    `config` only widens validation for an explicitly versioned Vercel retry;
    the original production config keeps the frozen output caps.
    """
    audit = release.audit
    i = grade["question_id"]
    scheme = audit.schemes[i]
    check(i in audit.ids[phase] and audit.datasets[phase][1][i] == scheme, "split or rubric")
    check(not failure(candidate) and candidate["question_id"] == i and
          candidate["model_id"] == grade["evaluated_model_id"], "candidate identity")
    check(prod.valid(grade, scheme) and grade["finish_reason"] == "stop" and
          not grade.get("truncated") and not grade.get("error_status"), "invalid grade")
    config = gateway.resolve_config(config) if release.provider == "vercel" and config else gateway.VERSION
    retry_spec = gateway.RETRY_CONFIGS.get(config)
    allowed_caps = prod.FRESH_OUTPUT_CAPS
    if retry_spec and "max_tokens" in retry_spec:
        allowed_caps = (*prod.FRESH_OUTPUT_CAPS, retry_spec["max_tokens"])
    judge_id = (
        groq_qwen.MODEL if release.provider == "groq"
        else sarvam.MODEL if release.provider == "sarvam"
        else prod.JUDGE
    )
    check(grade["judge_provider"] == release.provider and grade["judge_model_id"] == judge_id
          and grade["judge_schema_version"] == marker.JUDGE_SCHEMA_VERSION
          and grade["judge_prompt_version"] in (prod.COMPATIBLE_PROMPT_VERSIONS
              | getattr(gateway, "COMPATIBLE_PROMPT_VERSIONS", set()))
          and grade["scoring_engine_version"] == marker.SCORING_ENGINE_VERSION
          and body.get("max_completion_tokens", body.get("max_tokens")) in allowed_caps
          and body["temperature"] == 0
          and cfg["request_sha256"] == prod.digest(body), "judge config")
    if release.provider == "vercel" and config in gateway.PROMPT_VERSION_BY_CONFIG:
        _prompt_version = gateway.PROMPT_VERSION_BY_CONFIG[config]
    elif release.provider == "sarvam":
        _prompt_version = sarvam.PROMPT_VERSION
    else:
        _prompt_version = marker.PROMPT_VERSION
    check(grade["production"] == prod.provenance(phase, model, audit.datasets[phase][2],
          scheme, candidate, cfg, marker.SCORING_ENGINE_VERSION, _prompt_version), "stamp")
    check(grade["scoring_method"] == "ai_judge" and grade["review_status"] == "ok"
          and not grade.get("or_recovery") and len(grade.get("attempted_alternatives") or []) < 2
          and not objective({}, scheme) and not marker.is_blank_answer(candidate["answer"]), "method")
    if release.provider == "nvidia":
        audit.validate((model, i), candidate, grade, phase, LIVE / phase)
    elif release.provider == "vercel":
        check(body == gateway.payload_for(body, config) and cfg["upstream"] == "boundless"
              and cfg["endpoint"] == gateway.URL, "gateway binding")
        if config in gateway.RETRY_CONFIGS:
            check(cfg.get("config_version") == config
                  and cfg.get("retry_config_sha256") == gateway.CONFIG_SHA[config],
                  "versioned retry binding")
        if config in gateway.GROUPED_CREDIT_CONFIGS:
            verify_grouped_credit_response(grade, scheme, candidate["answer"])
        else:
            verify_response(grade, scheme, candidate["answer"])
    elif release.provider == "sarvam":
        check(body == sarvam.payload(body)
              and cfg["endpoint"] == sarvam.URL
              and cfg["provider_model"] == sarvam.MODEL
              and cfg.get("config_version") == sarvam.CONFIG_VERSION
              and cfg.get("config_sha256") == sarvam.CONFIG_SHA,
              "Sarvam provider binding")
        verify_grouped_credit_response(grade, scheme, candidate["answer"])
    elif release.provider == "beatapi":
        check(body == beat.payload(body)
              and cfg["endpoint"] == beat.ENDPOINT and cfg["provider_model"] == beat.MODEL
              and grade["returned_model_id"] == beat.MODEL, "free provider binding")
        verify_response(grade, scheme, candidate["answer"])
    else:
        check(release.provider == "groq" and body["model"] == groq_qwen.MODEL
              and body["max_completion_tokens"] in groq_qwen.OUTPUT_CAPS
              and cfg["endpoint"] == groq_qwen.ENDPOINT
              and cfg["provider_model"] == groq_qwen.MODEL
              and cfg["request_sha256"] == prod.digest(body), "Groq provider binding")
        check(all(not ev.get("evidence") or ev["evidence"] in candidate["answer"]
                  for ev in grade.get("per_step_evaluation", [])), "Groq evidence binding")


def verify_grouped_credit_response(grade, scheme, answer):
    """V7 replay checks with only the V2.1 grouped-step unit enabled."""
    raw = json.loads(grade["raw_judge_response"])
    if "results" in raw:
        cases = raw["results"]
        ids = grade["batch_question_ids"]
        check(len(ids) == len(set(ids)) and len(ids) == len(cases), "batch_size")
        label = "CASE_" + str(ids.index(scheme["id"]) + 1)
        check(grade["batch_case_id"] == label, "batch_order")
        check(sorted(x["question_id"] for x in cases) ==
              sorted(f"CASE_{n + 1}" for n in range(len(cases))), "batch_identity")
        raw = next(x for x in cases if x["question_id"] == label)
    else:
        check(not grade.get("batch_case_id"), "missing_batch")
    items = marker.build_items(scheme)
    evaluations = marker.validate_judge_evaluations(
        raw["evaluations"], items, grouped_credit=True)
    check(bool(evaluations) and all(str(x.get("reason") or "").strip()
                                    for x in evaluations), "missing_reason")
    for item in evaluations:
        quote = item.get("evidence")
        if quote:
            check(isinstance(quote, str) and quote.strip() and quote in answer,
                  "unmatched_evidence")
        if item.get("attempted") is True:
            check(bool(quote), "missing_attempt_evidence")
    report = {}
    marks, steps, rubrics, status = marker.apply_rules(
        scheme, items, evaluations, answer, attempt_report=report,
        grouped_credit=True)
    check(status == "ok" and marks == grade["awarded_marks"], "replay_score")
    check(not report.get("ambiguous_alternatives") and
          not report.get("ambiguous_selection"), "ambiguous")
    for rows, field, index in ((steps, "per_step_evaluation", "step_index"),
                               (rubrics, "rubric_evaluation", "rubric_index")):
        actual = [(row[index], row["awarded_marks"], row.get("reason")) for row in rows]
        saved = [(row[index], row["awarded_marks"], row.get("reason"))
                 for row in grade.get(field, [])]
        check(actual == saved, "step_evidence")


def evaluate(release, mode, prepared, response, config=None):
    x, a, body, _ = prepared
    i = x["question_id"]
    s = release.audit.schemes[i]
    _cfg = (
        (gateway.resolve_config(config) if config else getattr(release, "vercel_config", gateway.VERSION))
        if release.provider == "vercel" else None
    )
    source_span_raw = None
    if ((release.provider == "vercel" and _cfg in gateway.SPAN_CONFIGS)
            or release.provider == "sarvam"):
        source_span_raw = response["choices"][0]["message"]["content"]
        response = source_spans.resolve(response, a["answer"], marker.build_items(s))
    if release.provider == "vercel":
        gateway.verify(response, body, config=config)
    elif release.provider == "sarvam":
        sarvam.verify(response, body)
    expected = (gateway.MODEL if release.provider == "vercel" else
                sarvam.MODEL if release.provider == "sarvam" else
                beat.MODEL if release.provider == "beatapi" else
                groq_qwen.MODEL if release.provider == "groq" else prod.JUDGE)
    check(response["model"] == body["model"] == expected and len(response["choices"]) == 1, "judge identity")
    choice = response["choices"][0]
    check(choice["finish_reason"] == "stop" and not response.get("error"), "incomplete response")
    raw = choice["message"]["content"]
    check(isinstance(raw, str) and isinstance(json.loads(raw), dict), "invalid content")
    items = marker.build_items(s)
    if release.provider == "groq":
        ev = groq_qwen.validate_response(response, "CASE_1", items, a["answer"])
    else:
        _cfg = (
        (gateway.resolve_config(config) if config else getattr(release, "vercel_config", gateway.VERSION))
        if release.provider == "vercel" else None
    )
        _grouped = (release.provider == "sarvam") or (_cfg in gateway.GROUPED_CREDIT_CONFIGS)
        ev = marker.parse_batch_judge_response(
            raw, ["CASE_1"], {"CASE_1": items},
            grouped_credit=_grouped)["CASE_1"]
    for item in ev:
        quote = item.get("evidence")
        check(not quote or (isinstance(quote, str) and quote.strip() and quote in a["answer"]),
              "unmatched evidence")
    grade_judge_id = prod.JUDGE if release.provider in ("beatapi", "vercel") else expected
    g = marker._ai_base_result(release.audit.questions[i], s, a, grade_judge_id, False, release.provider)
    if release.provider == "vercel":
        _cfg = (
        (gateway.resolve_config(config) if config else getattr(release, "vercel_config", gateway.VERSION))
        if release.provider == "vercel" else None
    )
        if _cfg in gateway.PROMPT_VERSION_BY_CONFIG:
            g["judge_prompt_version"] = gateway.PROMPT_VERSION_BY_CONFIG[_cfg]
    elif release.provider == "sarvam":
        g["judge_prompt_version"] = sarvam.PROMPT_VERSION
    g = marker._apply_ai_evaluation(
        g, s, ev, response.get("usage", {}),
                        grouped_credit=((release.provider == "sarvam") or
                                        (release.provider == "vercel" and
                                         _cfg in gateway.GROUPED_CREDIT_CONFIGS)))
    g.update(batch_case_id="CASE_1", batch_question_ids=[i], raw_judge_response=raw,
             request_attempts=1, finish_reason="stop")
    if source_span_raw is not None:
        g.update(source_span_version=source_spans.VERSION,
                 source_span_raw_sha256=prod.sha(source_span_raw.encode()))
    phase = "heldout" if mode == "heldout" else "expanded"
    model = x.get("model", "controlled")
    cfg = dict(judge_provider=("nvidia" if release.provider in ("nvidia", "beatapi") else release.provider),
               judge_model=expected, schema=marker.JUDGE_SCHEMA_VERSION,
               temperature=0, batch_size=1,
               max_output_tokens=body.get("max_completion_tokens", body.get("max_tokens")),
               request_timeout=diagnostic.TIMEOUT if mode == "diagnostic" else 180,
               max_retries=0, reasoning_effort="low", clear_thinking=True, request_sha256=prod.digest(body))
    if x.get("model") == "minimax-m3.1-flash":
        cfg["candidate_provenance_overlay_sha256"] = candidate_overlay.PINNED_OVERLAY_SHA256
        g["candidate_provenance_overlay_sha256"] = candidate_overlay.PINNED_OVERLAY_SHA256
    if release.provider == "vercel":
        g["returned_model_id"] = expected
        cfg.update(endpoint=gateway.URL, upstream="boundless", provider_model=expected,
                   reasoning_effort=None, clear_thinking=None)
        if config:
            name = gateway.resolve_config(config)
            if name in gateway.RETRY_CONFIGS:
                cfg.update(config_version=name,
                           retry_config_sha256=gateway.CONFIG_SHA[name],
                           reasoning_effort=gateway.RETRY_CONFIGS[name].get("reasoning_effort"),
                           clear_thinking=None)
    elif release.provider == "sarvam":
        g["returned_model_id"] = expected
        cfg.update(judge_provider="sarvam", provider_model=expected, endpoint=sarvam.URL,
                   config_version=sarvam.CONFIG_VERSION, config_sha256=sarvam.CONFIG_SHA,
                   reasoning_effort=sarvam.CONFIG_SPEC["reasoning_effort"],
                   clear_thinking=None, request_timeout=sarvam.DEFAULT_TIMEOUT_S)
    elif release.provider == "beatapi":
        g["returned_model_id"] = expected
        cfg.update(judge_provider="beatapi", provider_model=expected, endpoint=beat.ENDPOINT,
                   request_timeout=180, reasoning_effort=None, clear_thinking=None)
    elif release.provider == "groq":
        g["returned_model_id"] = expected
        cfg.update(provider_model=expected, endpoint=groq_qwen.ENDPOINT,
                   request_timeout=180, reasoning_effort="none", reasoning_format="hidden",
                   batch_size=1, max_output_tokens=body["max_completion_tokens"])
    if release.provider == "vercel":
        _vercel_cfg = gateway.resolve_config(config) if config else getattr(release, "vercel_config", gateway.VERSION)
        _prompt_version = gateway.PROMPT_VERSION_BY_CONFIG.get(_vercel_cfg, marker.PROMPT_VERSION)
    elif release.provider == "sarvam":
        _prompt_version = sarvam.PROMPT_VERSION
    else:
        _prompt_version = marker.PROMPT_VERSION
    g["production"] = prod.provenance(phase, model, release.audit.datasets[phase][2], s, a,
                                      cfg, marker.SCORING_ENGINE_VERSION, _prompt_version)
    if g["review_status"] == "manual_review":
        check(not g["counts_toward_performance"], "unsafe review")
        return "manual_review", g
    validate_live(release, phase, model, a, g, body, cfg, config=config)
    return "valid", g


def transmit(body, key):
    return transmit_url(body, key, URL)


def transmit_url(body, key, url):
    request = urllib.request.Request(url, data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=180) as response:
        return json.load(response)


def receipt(mode, name, prepared, release=None, config=None):
    x, a, body, estimated = prepared
    judge = body["model"]
    if judge == gateway.MODEL:
        if config is not None:
            version = gateway.resolve_config(config)
        else:
            version = getattr(release, "vercel_config", None) if release is not None else None
            version = version or gateway.VERSION
    else:
        version = (sarvam.CONFIG_VERSION if judge == sarvam.MODEL else
                   groq_qwen.CONFIG_VERSION if judge == groq_qwen.MODEL else
                   beat.CONFIG_VERSION if judge == beat.MODEL else prod.JUDGE)
    return dict(config_version=version, snapshot=PIN, mode=mode, name=name,
                job=prod.digest(x), candidate=prod.digest(a),
                prompt_sha256=prod.sha(body["messages"][0]["content"].encode()),
                request=prod.digest(body), reserved=estimated, judge=judge)


ATOMIC_REPLACE_RETRIES = 20
ATOMIC_REPLACE_DELAY_SECONDS = 0.05


def _transient_windows_replace_error(exc):
    """Return True only for transient Windows file-lock/permission errors."""
    if not isinstance(exc, OSError):
        return False
    winerror = getattr(exc, "winerror", None)
    if winerror in (5, 32):
        return True
    # Fall back to errno for environments that do not populate winerror.
    errno = getattr(exc, "errno", None)
    if isinstance(exc, PermissionError) and errno in (None, 5, 13, 32):
        return True
    return False


def atomic(path, record):
    """Atomically write *record* to *path*.

    The filesystem replacement is retried only for transient Windows
    file-lock/permission errors. The temporary file is intentionally kept
    as evidence when replacement cannot be completed.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("xb") as out:
            out.write(json.dumps(record, ensure_ascii=False, allow_nan=False).encode())
            out.flush()
            os.fsync(out.fileno())
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    last_exc = None
    for _ in range(ATOMIC_REPLACE_RETRIES):
        try:
            os.replace(tmp, path)
            last_exc = None
            break
        except OSError as exc:
            if not _transient_windows_replace_error(exc):
                last_exc = exc
                break
            last_exc = exc
            time.sleep(ATOMIC_REPLACE_DELAY_SECONDS)
    if last_exc is not None:
        # Preserve the temporary file as evidence; do not unlink it.
        raise last_exc


def completed(release, mode, root, names=None):
    # Successful receipts are the checkpoints. No unverified skip list.
    # Display callers may pass names to exclude checkpoints bound to another
    # configuration; live calls use the default and stay strict over every file.
    done = {}
    for f in (root / mode / "completed").glob("*.json"):
        name = f.stem
        if names is not None and name not in names:
            continue
        check(name in release.jobs[mode] and name not in done, "foreign or duplicate checkpoint")
        row = json.loads(f.read_bytes())
        prepared = release.prepare(mode, name)
        check(row["binding"] == receipt(mode, name, prepared, release=release,
                                       config=getattr(release, "vercel_config", None)), "stale checkpoint")
        status, grade = evaluate(release, mode, prepared, row["response"],
                               config=getattr(release, "vercel_config", None))
        grade["timestamp"] = row["grade"]["timestamp"]
        check(status == row["status"] and prod.digest(grade) == prod.digest(row["grade"]),
              "checkpoint replay mismatch")
        done[name] = row
    return done


def matched(x, row):
    g = row["grade"]
    if x["review"]:
        return (row["status"] == "manual_review" and
                g.get("alternative_status") in {"ambiguous", "both_attempted"} and
                sum(v["awarded_marks"] for v in g["per_step_evaluation"] if not v.get("choice")) == x["expected"])
    return row["status"] == "valid" and g["awarded_marks"] == x["expected"]


def pilot_report(release, mode, done):
    mismatches = [name for name, row in done.items() if not matched(release.jobs[mode][name], row)]
    return dict(completed=len(done), expected=len(release.jobs[mode]), mismatches=mismatches,
                passed=len(done) == len(release.jobs[mode]) and not mismatches)


def route_root(release, root):
    if release.provider == "vercel":
        return root / "vercel" / getattr(release, "vercel_config", gateway.VERSION)
    if release.provider == "sarvam":
        return root / "sarvam" / sarvam.CONFIG_VERSION
    if release.provider == "beatapi":
        return root / "beatapi" / beat.CONFIG_VERSION
    if release.provider == "groq":
        return root / "groq" / groq_qwen.CONFIG_VERSION / groq_qwen.CONFIG_SHA256
    return root


def require_pilot(release, root, pilot_adjudication_file=None):
    if pilot_adjudication_file:
        check(release.provider == "nvidia", "teacher adjudication applies only to the pinned NVIDIA V7 pilot")
        import ea465_pilot_adjudication as adjudication
        result = adjudication.revalidate(release, Path(pilot_adjudication_file), root)
        check(result["passed"], "teacher-adjudicated NVIDIA V7 pilot incomplete or mismatched")
        return result
    pilot_sha = prod.digest(list(release.jobs["pilot"].values()))
    manifest = route_root(release, root) / ("pilot20-"+pilot_sha+".json")
    check(manifest.exists() and json.loads(manifest.read_bytes()) ==
          list(release.jobs["pilot"].values()), "V2 pilot incomplete: manifest missing or changed")
    pilot = completed(release, "pilot", route_root(release, root))
    report = (gateway.adjudicated_report(release, route_root(release, root), pilot)
              if release.provider == "vercel" else pilot_report(release, "pilot", pilot))
    check(report["passed"],
          release.provider + " controlled pilot incomplete or mismatched")


def merged(release, mode, root):
    check(mode in ("main", "heldout"), "controls cannot be merged")
    nvidia = release.routed("nvidia")
    alternative = release.routed(release.provider if release.provider in ("beatapi", "groq") else "beatapi")
    done = completed(nvidia, mode, root)
    extra = completed(alternative, mode, route_root(alternative, root))
    if extra:
        require_pilot(alternative, root)
    check(not done.keys() & extra.keys(), "duplicate across providers")
    combined = done | extra
    vercel = release.routed("vercel", getattr(release, "vercel_config", None))
    vercel_root = root / "vercel"
    if vercel_root.exists():
        for config_dir in sorted(vercel_root.iterdir()):
            if not config_dir.is_dir() or not (config_dir / mode / "completed").exists():
                continue
            try:
                config = gateway.resolve_config(config_dir.name)
            except Exception:
                continue
            route_release = release.routed("vercel", config)
            if not (config_dir / mode / "completed").exists():
                continue
            # Fail closed: a route with production records must have a valid
            # pilot approval. Do not silently skip invalid production records.
            require_pilot(route_release, root)
            records = completed(route_release, mode, config_dir)
            check(not records.keys() & combined.keys(), "duplicate gateway grades")
            combined.update(records)
    from ea465_vercel_batch import production_rows
    batches = production_rows(vercel, root, mode)
    check(not batches.keys() & combined.keys(), "duplicate adaptive gateway grades")
    combined.update(batches)
    if mode == "main":
        from ea465_vercel_concurrent import production_rows as concurrent_rows, JUDGE_CONFIG
        concurrent = concurrent_rows(release.routed("vercel", JUDGE_CONFIG), root)
        check(not concurrent.keys() & combined.keys(), "duplicate concurrent gateway grades")
        combined.update(concurrent)
    return combined


def execute(release, mode, limiter, send, root, retry_interrupted=False,
            pilot_adjudication_file=None):
    local = route_root(release, root)
    folder = local / mode
    alternate = release.provider in ("beatapi", "groq")
    limits = (beat.LIMITS if release.provider == "beatapi" else
              groq_qwen.LIMITS if release.provider == "groq" else LIMITS)
    model = (beat.MODEL if release.provider == "beatapi" else
             groq_qwen.MODEL if release.provider == "groq" else prod.JUDGE)
    streak = 0
    with _FileLock(root / "writer.lock", timeout=0):
        if mode in ("main", "heldout"):
            check(not any((root / "vercel").glob(f"*/{mode}/inflight/*.json")), "unresolved Vercel send")
            if alternate:
                require_pilot(release, root)
            elif pilot_adjudication_file:
                require_pilot(release, root, pilot_adjudication_file)
            done = merged(release, mode, root)
            peer = root if alternate else root / "beatapi"
            check(not any((peer / mode / "inflight").glob("*.json")), "unresolved other-provider send")
        else:
            done = completed(release, mode, local)
        for name in release.jobs[mode]:
            if name in done:
                continue
            prepared = release.prepare(mode, name)
            _, _, body, tokens = prepared
            binding = receipt(mode, name, prepared, release=release,
                             config=getattr(release, "vercel_config", None))
            pending = folder / "inflight" / (name + ".json")
            if pending.exists():
                check(retry_interrupted and json.loads(pending.read_bytes()) == binding,
                      "uncertain previous send; inspect inflight and use --retry-interrupted to retry")
            # Reservation failures stop before the HTTP request. A timeout
            # after dispatch retains its entire reservation.
            try:
                limiter.acquire(model, tokens, limits)
            except (DailyQuotaExhausted, ProviderQuotaExhausted, TimeoutError) as error:
                print("Stopped before dispatch", type(error).__name__, flush=True)
                return 2
            atomic(pending, binding)
            response = None
            try:
                response = send(body)
            except urllib.error.HTTPError as e:
                reason = "rate_limit" if e.code == 429 else "provider_" + str(e.code)
                if e.code == 429 and marker.is_daily_quota_error(e.read(4096).decode(errors="replace")):
                    limiter.mark_provider_daily_exhausted(model)
            except (TimeoutError, urllib.error.URLError, OSError) as e:
                reason = "timeout" if marker.is_timeout_error(e) else "provider_network"
            except (ValueError, UnicodeError):
                reason = "invalid_response"
            else:
                usage = (response.get("usage") or {}) if isinstance(response, dict) else {}
                actual = usage.get("total_tokens") if isinstance(usage, dict) else None
                if not actual and isinstance(usage, dict) and all(
                        type(usage.get(k)) is int for k in ("prompt_tokens", "completion_tokens")):
                    actual = usage["prompt_tokens"] + usage["completion_tokens"]
                if type(actual) is int and actual > 0:
                    limiter.reconcile(model, estimated_tokens=tokens, actual_tokens=actual, limits=limits)
                try:
                    status, grade = evaluate(release, mode, prepared, response)
                except (ValueError, KeyError, IndexError, TypeError, AttributeError, StopIteration) as e:
                    reason = "invalid_response"
                    print("Rejected", name, type(e).__name__, str(e)[:120], flush=True)
                else:
                    record = dict(binding=binding, status=status, grade=grade, response=response)
                    atomic(folder / "completed" / (name + ".json"), record)
                    pending.unlink()
                    done[name] = record
                    streak = 0
                    print(mode, len(done), "/", len(release.jobs[mode]), name, status, flush=True)
                    continue
            streak += 1
            atomic(folder / "failures" / (name+"."+uuid.uuid4().hex+".json"),
                   dict(binding=binding, reason=reason, response=response))
            if release.provider == "groq" and reason in {"timeout", "provider_network"}:
                # A dispatched request may have consumed quota. Keep the exact
                # binding so resume cannot silently duplicate an uncertain send.
                print("Stopped safely; inspect in-flight receipt before any retry", name, reason, flush=True)
                return 2
            pending.unlink()
            print("Failure", name, reason, flush=True)
            if reason == "rate_limit" or reason.startswith("provider_4") or streak >= 2:
                print("Stopped safely", reason)
                return 2
        if mode in ("diagnostic", "pilot"):
            report = pilot_report(release, mode, done)
            print(report)
            return 0 if report["passed"] else 2
        return 0 if len(done) == len(release.jobs[mode]) else 2


def coverage(release, root=LIVE):
    import copy
    summary = copy.deepcopy(release.summary)
    for split in ("main", "heldout"):
        for name, row in merged(release, split, root).items():
            x = release.jobs[split][name]
            model = summary["splits"][split][x["model"]]
            counts = model["counts"]
            counts["pending_glm"] -= 1
            status = row["status"]
            counts[status] = counts.get(status, 0) + 1
            if status == "valid":
                model["earned"] += row["grade"]["awarded_marks"]
                model["covered_marks"] += x["max_marks"]
                model["methods"]["ai_judge"] = model["methods"].get("ai_judge", 0) + 1
    return summary


def report(release):
    root = route_root(release, LIVE)
    print("Control provider", release.provider, "· combined validated production coverage")
    for mode in ("diagnostic", "pilot"):
        print(mode, pilot_report(release, mode, completed(release, mode, root)))
    for split, models in coverage(release)["splits"].items():
        counts = Counter()
        for row in models.values():
            counts.update(row["counts"])
        print(split, dict(counts), "deferred", len(release.deferred[split]),
              "inflight", len(list((root / split / "inflight").glob("*.json"))),
              "failed attempts", len(list((root / split / "failures").glob("*.json"))), flush=True)


def preflight(release):
    for mode, jobs in release.jobs.items():
        counts = Counter()
        for name in jobs:
            body = release.prepare(mode, name)[2]
            counts[body.get("max_completion_tokens", body.get("max_tokens"))] += 1
        print(mode, len(jobs), "caps", dict(counts))
    for split, rows in release.deferred.items():
        for x in rows:
            a = release.candidate(x, split)
            check(payload(release.audit, x["question_id"], a) == (None, None), "defer mismatch")
            print("Deferred", x["model"], x["question_id"])
    pilot = list(release.jobs["pilot"].values())
    local = route_root(release, LIVE)
    freeze(local / ("pilot20-"+prod.digest(pilot)+".json"), json.dumps(pilot, indent=2).encode())
    if release.provider == "groq":
        cfg_path, controls_path, runbook_path = groq_qwen.prepare_artifacts(release.audit)
        print("Isolated judge config", cfg_path, "teacher-verified controls", controls_path,
              "PowerShell runbook", runbook_path)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=MODES + ("prepare", "progress", "pilot-revalidate"))
    parser.add_argument("--provider", choices=("nvidia", "beatapi", "groq"), default="nvidia")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--confirm-free-tier", action="store_true")
    parser.add_argument("--approval-file")
    parser.add_argument("--pilot-adjudication-file",
                        help="teacher-approved versioned decision; used only for offline pilot replay and the NVIDIA gate")
    parser.add_argument("--retry-interrupted", action="store_true")
    parser.add_argument("--watch", type=int, default=0)
    args = parser.parse_args(argv)
    mode = args.action
    release = Release().routed(args.provider)
    if mode == "prepare":
        preflight(release)
        return 0
    if mode == "progress":
        while True:
            report(release)
            if not args.watch:
                return 0
            time.sleep(max(5, args.watch))
    if mode == "pilot-revalidate":
        if release.provider != "nvidia":
            parser.error("offline teacher adjudication is defined only for NVIDIA V7")
        if not args.pilot_adjudication_file:
            parser.error("pilot-revalidate requires --pilot-adjudication-file")
        import ea465_pilot_adjudication as adjudication
        result = adjudication.revalidate(release, Path(args.pilot_adjudication_file), LIVE)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0 if result["passed"] else 2
    provider_model = groq_qwen.MODEL if release.provider == "groq" else prod.JUDGE
    if not (args.live and args.confirm_free_tier):
        parser.error("Live requests require --live --confirm-free-tier")
    if release.provider == "groq":
        if not args.approval_file:
            parser.error("Qwen route requires a supervisor approval file; no judge switch is implicit")
        approval = json.loads(Path(args.approval_file).read_text(encoding="utf-8"))
        needed_scope = "pilot" if mode in ("diagnostic", "pilot") else "production"
        account = os.environ.get("GROQ_ORG") or os.environ.get("GROQ_ACCOUNT_ID")
        if not account:
            parser.error("GROQ_ORG or GROQ_ACCOUNT_ID is required for shared account-level quota enforcement")
        account_fingerprint = prod.sha(account.encode())
        check(approval.get("approved") is True and approval.get("config_sha256") == groq_qwen.CONFIG_SHA256
              and approval.get("scope") == needed_scope
              and approval.get("account_tier") == "free"
              and approval.get("paid_fallback_disabled") is True
              and approval.get("org_fingerprint_sha256") == account_fingerprint
              and approval.get("limits") == groq_qwen.LIMITS,
              "missing/mismatched supervisor or free-tier quota approval")
        if needed_scope == "production":
            check("partial_credit" in approval.get("accepted_coverage_gaps", []),
                  "production approval must explicitly accept the pilot's missing partial-credit gold controls")
    elif provider_model not in marker.FREE_TIER_MODELS:
        parser.error("judge model is not on the configured free-tier allowlist")
    if mode in ("main", "heldout"):
        require_pilot(release, LIVE, args.pilot_adjudication_file)
    else:
        pilot_manifest = route_root(release, LIVE) / ("pilot20-"+PILOT_SHA+".json")
        check(pilot_manifest.exists() and json.loads(pilot_manifest.read_bytes()) ==
              list(release.jobs["pilot"].values()), "pilot manifest missing or changed")
    if release.provider == "beatapi":
        key = os.environ.get("BEATAPI_API_KEY")
        if not key:
            parser.error("BEATAPI_API_KEY is required")
        adapter = beat.FreeTransport(key, route_root(release, LIVE))
        return execute(release, mode, adapter, adapter.send, LIVE, args.retry_interrupted,
                       args.pilot_adjudication_file)
    if release.provider == "groq":
        key = os.environ.get("GROQ_API_KEY")
        account = os.environ.get("GROQ_ORG") or os.environ.get("GROQ_ACCOUNT_ID")
        if not key or not account:
            parser.error("GROQ_API_KEY and GROQ_ORG (or GROQ_ACCOUNT_ID) are required for shared quota accounting")
        limiter = QuotaLimiter(str(prod.ROOT / groq_qwen.config()["quota_state"]),
                               provider="groq", project="default", api_key=key,
                               account=account, model=groq_qwen.MODEL)
        transport = lambda body: transmit_url(body, key, groq_qwen.ENDPOINT)
        return execute(release, mode, limiter, transport, LIVE, args.retry_interrupted,
                       args.pilot_adjudication_file)
    key = os.environ.get("NVIDIA_API_KEY")
    if not key:
        parser.error("NVIDIA_API_KEY is required")
    limiter = QuotaLimiter(str(prod.ROOT / "data/quota_state_nvidia.json"), provider="nvidia",
                           project="default", api_key=key)
    transport = diagnostic.probe if mode == "diagnostic" else transmit
    return execute(release, mode, limiter, lambda body: transport(body, key), LIVE,
                   args.retry_interrupted, args.pilot_adjudication_file)


if __name__ == "__main__":
    raise SystemExit(main())

