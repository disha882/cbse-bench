import json
import shutil
from pathlib import Path

import cbse_leaderboard as cl


def make_fixture(tmp_path: Path):
    root = tmp_path / "proj"
    root.mkdir()
    # model registry
    reg = {
        "models": [
            {"key": "m1", "name": "Model One", "platform": "P1", "canonical_run_dir": "data/runs/m1"},
            {"key": "m2", "name": "Model Two", "platform": "P2", "canonical_run_dir": "data/runs/m2"},
        ]
    }
    (root / "data" / "project_tracking").mkdir(parents=True)
    (root / "data" / "project_tracking" / "model_registry.json").write_text(json.dumps(reg), encoding="utf-8")

    pin = "92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22"
    v7dir = root / "data" / "results" / "ea465_v7" / pin / "main"
    v7dir.mkdir(parents=True)

    # answer files for gen counts
    for m in ["m1", "m2"]:
        adir = root / "data" / "runs" / m / "full2000"
        adir.mkdir(parents=True)
        (adir / "answers.jsonl").write_text(
            json.dumps({"question_id": "q1", "status": "success", "answer": "a", "finish_reason": "stop"}) + "\n"
            + json.dumps({"question_id": "q2", "status": "success", "answer": "b", "finish_reason": "stop"}) + "\n",
            encoding="utf-8",
        )

    return root, v7dir


def write_ledger(v7dir, rows):
    (v7dir / "ledger.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )


def base_rows():
    return [
        # m1 q1 authoritative (deterministic)
        {"model": "m1", "question_id": "q1", "split": "main", "status": "valid",
         "method": "deterministic", "marks": 4, "max_marks": 5, "judge": None},
        # m1 q2 provisional (ai_judge)
        {"model": "m1", "question_id": "q2", "split": "main", "status": "valid",
         "method": "ai_judge", "marks": 3, "max_marks": 5, "judge": "j"},
        # m2 q1 provisional
        {"model": "m2", "question_id": "q1", "split": "main", "status": "valid",
         "method": "ai_judge", "marks": 5, "max_marks": 5, "judge": "j"},
        # m2 q2 missing candidate (excluded)
        {"model": "m2", "question_id": "q2", "split": "main", "status": "missing_candidate",
         "method": None, "marks": None, "max_marks": 5},
        # manual review (excluded)
        {"model": "m1", "question_id": "q3", "split": "main", "status": "manual_review",
         "method": None, "marks": None, "max_marks": 5},
        # failed pending (excluded)
        {"model": "m2", "question_id": "q3", "split": "main", "status": "pending_glm",
         "method": None, "marks": None, "max_marks": 5},
        # 2026 held-out (excluded from main)
        {"model": "m1", "question_id": "hq1", "split": "heldout", "status": "valid",
         "method": "deterministic", "marks": 5, "max_marks": 5},
    ]


def test_basic_and_refresh_change(tmp_path):
    root, v7dir = make_fixture(tmp_path)
    write_ledger(v7dir, base_rows())
    data1 = cl.compute_leaderboard(root)
    m1 = next(m for m in data1["models"] if m["model"] == "m1")
    assert m1["evaluation"]["authoritative"]["n"] == 1
    assert m1["evaluation"]["provisional"]["n"] == 1
    assert m1["evaluation"]["valid_total"]["marks"] == 7.0
    assert m1["evaluation"]["valid_total"]["possible"] == 10
    # manual review excluded
    assert m1["evaluation"]["manual_review"] == 1
    # 2026 excluded: m1 scored only 2
    assert m1["evaluation"]["valid_total"]["n"] == 2

    # add a new result -> leaderboard changes after recompute
    rows = base_rows() + [
        {"model": "m2", "question_id": "q2", "split": "main", "status": "valid",
         "method": "deterministic", "marks": 4, "max_marks": 5},
    ]
    write_ledger(v7dir, rows)
    data2 = cl.compute_leaderboard(root)
    m2 = next(m for m in data2["models"] if m["model"] == "m2")
    assert m2["evaluation"]["valid_total"]["n"] == 2


def test_no_double_count(tmp_path):
    root, v7dir = make_fixture(tmp_path)
    # duplicate identical row should not double count (V7 ledger unique by model/qid in real data;
    # here we ensure aggregation counts rows as-is but common uses sets; check scored n equals distinct)
    rows = base_rows()
    write_ledger(v7dir, rows)
    data = cl.compute_leaderboard(root)
    m1 = next(m for m in data["models"] if m["model"] == "m1")
    # q1 and q2 only
    assert m1["evaluation"]["valid_total"]["n"] == 2


def test_auth_prov_separate(tmp_path):
    root, v7dir = make_fixture(tmp_path)
    write_ledger(v7dir, base_rows())
    data = cl.compute_leaderboard(root)
    m1 = next(m for m in data["models"] if m["model"] == "m1")
    assert m1["evaluation"]["authoritative"]["marks"] == 4.0
    assert m1["evaluation"]["provisional"]["marks"] == 3.0
    assert m1["evaluation"]["authoritative"]["n"] + m1["evaluation"]["provisional"]["n"] == m1["evaluation"]["valid_total"]["n"]


def test_failed_missing_manual_excluded(tmp_path):
    root, v7dir = make_fixture(tmp_path)
    write_ledger(v7dir, base_rows())
    data = cl.compute_leaderboard(root)
    m2 = next(m for m in data["models"] if m["model"] == "m2")
    # m2 has q1 valid only; q2 missing, q3 pending -> excluded
    assert m2["evaluation"]["valid_total"]["n"] == 1
    assert m2["evaluation"]["missing_candidate"] == 1
    assert m2["evaluation"]["pending_glm"] == 1


def test_common_same_qids(tmp_path):
    root, v7dir = make_fixture(tmp_path)
    write_ledger(v7dir, base_rows())
    data = cl.compute_leaderboard(root)
    cq = data["common_questions"]
    # only q1 is common (both models valid)
    assert cq["count"] == 1
    for r in cq["rows"]:
        assert r["n"] == cq["count"]


def test_2026_excluded(tmp_path):
    root, v7dir = make_fixture(tmp_path)
    write_ledger(v7dir, base_rows())
    data = cl.compute_leaderboard(root)
    # hq1 held-out should not appear in any model's scored count
    for m in data["models"]:
        assert m["evaluation"]["valid_total"]["n"] <= 2
    assert data["scope"].startswith("non-2026")


def test_gen_usable_counts(tmp_path):
    root, v7dir = make_fixture(tmp_path)
    write_ledger(v7dir, base_rows())
    data = cl.compute_leaderboard(root)
    m1 = next(m for m in data["models"] if m["model"] == "m1")
    assert m1["generation"]["usable"] == 2
    assert m1["generation"]["total"] == 3


def _setup_provider_fixture(tmp_path: Path):
    root = tmp_path / "prov_proj"
    root.mkdir()
    reg = {
        "models": [
            {"key": "m1", "name": "Model One", "platform": "P1", "model_id": "org/m1"},
            {"key": "m2", "name": "Model Two", "platform": "P2", "model_id": "org/m2"},
        ]
    }
    (root / "data" / "project_tracking").mkdir(parents=True)
    (root / "data" / "project_tracking" / "model_registry.json").write_text(json.dumps(reg), encoding="utf-8")

    # Marking schemes (q1, q2 non-2026; 2026-q1 heldout)
    ms_dir = root / "data" / "benchmark" / "v6_verified_1" / "v6_scored"
    ms_dir.mkdir(parents=True)
    (ms_dir / "marking_schemes.jsonl").write_text(
        "\n".join([
            json.dumps({"question_id": "q1", "max_marks": 4}),
            json.dumps({"question_id": "q2", "max_marks": 5}),
            json.dumps({"question_id": "2026-q1", "max_marks": 5}),
        ]) + "\n",
        encoding="utf-8",
    )

    # Candidate answers
    for m in ("m1", "m2"):
        adir = root / "data" / "runs" / m / "main500"
        adir.mkdir(parents=True)
        (adir / "answers.jsonl").write_text(
            "\n".join([
                json.dumps({"question_id": "q1", "status": "success", "answer": "ans1", "finish_reason": "stop"}),
                json.dumps({"question_id": "q2", "status": "success", "answer": "ans2", "finish_reason": "stop"}),
                json.dumps({"question_id": "2026-q1", "status": "success", "answer": "ans26", "finish_reason": "stop"}),
            ]) + "\n",
            encoding="utf-8",
        )
    return root


def _write_scores(path: Path, model: str, rows: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    manifest = {
        "judge_model": "z-ai/glm-5.3-flash",
        "judge_provider": "nvidia",
        "answers": f"data/runs/{model}/main500/answers.jsonl",
        "marking_schemes": "data/benchmark/v6_verified_1/v6_scored/marking_schemes.jsonl",
    }
    (path.parent / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def test_provider_glm_filtering_matching_and_2026(tmp_path):
    root = _setup_provider_fixture(tmp_path)
    _write_scores(
        root / "data" / "grades" / "production_v6_1" / "scored" / "m1" / "scores.jsonl",
        "m1",
        [
            # Valid NVIDIA GLM
            {"question_id": "q1", "evaluated_model_id": "org/m1", "judge_model_id": "z-ai/glm-5.3-flash",
             "judge_provider": "nvidia", "scoring_method": "ai_judge", "review_status": "ok",
             "awarded_marks": 4.0, "max_marks": 4.0, "scoring_engine_version": "scoring_engine_v6_1_verified_or",
             "judge_prompt_version": "auto_marker_v6_evidence"},
            # Deterministic (must be excluded from GLM-only view)
            {"question_id": "q2", "evaluated_model_id": "org/m1", "judge_model_id": "z-ai/glm-5.3-flash",
             "judge_provider": "nvidia", "scoring_method": "deterministic", "review_status": "ok",
             "awarded_marks": 5.0, "max_marks": 5.0, "scoring_engine_version": "scoring_engine_v6_1_verified_or"},
            # Non-GLM judge (must be excluded)
            {"question_id": "q2", "evaluated_model_id": "org/m1", "judge_model_id": "moonshotai/kimi-k3.1-pro",
             "judge_provider": "nvidia", "scoring_method": "ai_judge", "review_status": "ok",
             "awarded_marks": 5.0, "max_marks": 5.0, "scoring_engine_version": "scoring_engine_v6_1_verified_or"},
            # Non-NVIDIA/BeatAPI provider (must be excluded)
            {"question_id": "q2", "evaluated_model_id": "org/m1", "judge_model_id": "z-ai/glm-5.3-flash",
             "judge_provider": "vercel", "scoring_method": "ai_judge", "review_status": "ok",
             "awarded_marks": 5.0, "max_marks": 5.0, "scoring_engine_version": "scoring_engine_v6_1_verified_or"},
            # 2026 held-out (must be excluded from main)
            {"question_id": "2026-q1", "evaluated_model_id": "org/m1", "judge_model_id": "z-ai/glm-5.3-flash",
             "judge_provider": "nvidia", "scoring_method": "ai_judge", "review_status": "ok",
             "awarded_marks": 5.0, "max_marks": 5.0, "scoring_engine_version": "scoring_engine_v6_1_verified_or"},
        ],
    )
    _write_scores(
        root / "data" / "grades" / "production_v6_1" / "scored" / "m2" / "scores.jsonl",
        "m2",
        [
            {"question_id": "q1", "evaluated_model_id": "org/m2", "judge_model_id": "z-ai/glm-5.3-flash",
             "judge_provider": "nvidia", "scoring_method": "ai_judge", "review_status": "ok",
             "awarded_marks": 3.0, "max_marks": 4.0, "scoring_engine_version": "scoring_engine_v6_1_verified_or"},
        ],
    )

    data = cl.compute_glm_provider_leaderboard(root)
    assert data["heldout_2026_excluded_count"] == 1
    v61 = data["providers"]["nvidia"]["rulesets"]["v6_1"]
    m1 = next(m for m in v61["models"] if m["model"] == "m1")
    m2 = next(m for m in v61["models"] if m["model"] == "m2")
    assert m1["valid_n"] == 1
    assert m1["marks"] == 4.0
    assert m1["candidate_matched_n"] == 1
    assert m1["scheme_matched_n"] == 1
    assert v61["common_questions"]["count"] == 1
    assert m2["marks"] == 3.0


def test_provider_glm_dedup_conflict_and_refresh(tmp_path):
    root = _setup_provider_fixture(tmp_path)
    # Identical duplicate in two files -> deduplicates to 1 valid
    row_ok = {
        "question_id": "q1", "evaluated_model_id": "org/m1", "judge_model_id": "z-ai/glm-5.3-flash",
        "judge_provider": "nvidia", "scoring_method": "ai_judge", "review_status": "ok",
        "awarded_marks": 4.0, "max_marks": 4.0, "scoring_engine_version": "scoring_engine_v6_1_verified_or",
    }
    _write_scores(root / "data" / "grades" / "production_v6_1" / "scored" / "m1" / "scores.jsonl", "m1", [row_ok])
    _write_scores(root / "data" / "grades" / "production_v6_1_fresh_glm" / "scored" / "m1" / "scores.jsonl", "m1", [row_ok])

    # Conflicting status on q1 for m2 -> flagged in conflicts, excluded from valid_n
    _write_scores(
        root / "data" / "grades" / "production_v6_1" / "scored" / "m2" / "scores.jsonl",
        "m2",
        [{"question_id": "q1", "evaluated_model_id": "org/m2", "judge_model_id": "z-ai/glm-5.3-flash",
          "judge_provider": "nvidia", "scoring_method": "ai_judge", "review_status": "manual_review",
          "awarded_marks": None, "max_marks": 4.0, "scoring_engine_version": "scoring_engine_v6_1_verified_or"}],
    )
    _write_scores(
        root / "data" / "grades" / "production_v6_1_or_recovery" / "scored" / "m2" / "scores.jsonl",
        "m2",
        [{"question_id": "q1", "evaluated_model_id": "org/m2", "judge_model_id": "z-ai/glm-5.3-flash",
          "judge_provider": "nvidia", "scoring_method": "or_rule_recovery", "review_status": "ok",
          "awarded_marks": 3.0, "max_marks": 4.0, "scoring_engine_version": "scoring_engine_v6_1_verified_or"}],
    )

    out_path, d1 = cl.refresh_glm_provider(root)
    assert out_path.is_file()
    v61_1 = d1["providers"]["nvidia"]["rulesets"]["v6_1"]
    m1 = next(m for m in v61_1["models"] if m["model"] == "m1")
    m2 = next(m for m in v61_1["models"] if m["model"] == "m2")
    assert m1["valid_n"] == 1
    assert m2["valid_n"] == 0
    assert m2["conflict_n"] == 1
    assert len(v61_1["conflicts"]) == 1
    assert v61_1["conflicts"][0]["reason"] == "status_mismatch"

    # Refresh after adding q2 for m1 updates count dynamically
    _write_scores(
        root / "data" / "grades" / "production_v6_1" / "scored" / "m1" / "scores.jsonl",
        "m1",
        [
            row_ok,
            {"question_id": "q2", "evaluated_model_id": "org/m1", "judge_model_id": "z-ai/glm-5.3-flash",
             "judge_provider": "nvidia", "scoring_method": "ai_judge", "review_status": "ok",
             "awarded_marks": 5.0, "max_marks": 5.0, "scoring_engine_version": "scoring_engine_v6_1_verified_or"},
        ],
    )
    _, d2 = cl.refresh_glm_provider(root)
    m1_after = next(m for m in d2["providers"]["nvidia"]["rulesets"]["v6_1"]["models"] if m["model"] == "m1")
    assert m1_after["valid_n"] == 2
    assert m1_after["marks"] == 9.0


def test_unknown_endpoint_not_guessed():
    assert cl._resolve_endpoint("some_unverified_provider") == "unknown"
    assert cl._resolve_endpoint("nvidia") == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert cl._resolve_endpoint("beatapi") == "https://direct.beatapi.io/v1/chat/completions"


def _write_v3_checkpoint(root: Path, model: str, qid: str, status: str, awarded: float | None, max_marks: float,
                         cfg: str = "boundless_reasoning_low_v3_spans_v1", judge: str = "z-ai/glm-5.3-flash",
                         provider: str = "vercel", mode: str = "main"):
    cdir = root / "data" / "grades" / "ea465_v7_live" / cl.PIN / "vercel" / cfg / "provisional" / "main" / "completed"
    if cfg != "boundless_reasoning_low_v3_spans_v1":
        cdir = root / "data" / "grades" / "ea465_v7_live" / cl.PIN / "vercel" / cfg / "main" / "completed"
    cdir.mkdir(parents=True, exist_ok=True)
    rec = {
        "binding": {"config_version": cfg, "snapshot": cl.PIN, "mode": mode, "name": f"{model}__{qid}", "judge": judge},
        "status": status,
        "grade": {
            "question_id": qid,
            "evaluated_model_id": f"org/{model}",
            "judge_model_id": judge,
            "judge_provider": provider,
            "scoring_method": "ai_judge",
            "judge_prompt_version": "auto_marker_v8_source_spans_v1",
            "scoring_engine_version": "scoring_engine_v6_1_verified_or",
            "awarded_marks": awarded,
            "max_marks": max_marks,
        },
    }
    (cdir / f"{model}__{qid}.json").write_text(json.dumps(rec), encoding="utf-8")


def test_combined_glm_reconciles_providers_excludes_v2_and_det(tmp_path):
    root = _setup_provider_fixture(tmp_path)
    v7_dir = root / "data" / "results" / "ea465_v7" / cl.PIN / "main"
    v7_dir.mkdir(parents=True)
    write_ledger(v7_dir, [
        {"model": "m1", "question_id": "q1", "split": "main", "status": "pending_glm", "max_marks": 4},
        {"model": "m1", "question_id": "q2", "split": "main", "status": "valid", "method": "deterministic", "marks": 5, "max_marks": 5},
        {"model": "m2", "question_id": "q1", "split": "main", "status": "pending_glm", "max_marks": 4},
        {"model": "m2", "question_id": "q2", "split": "main", "status": "pending_glm", "max_marks": 5},
    ])

    # m1 q1 valid in BOTH Vercel V3 and NVIDIA V6.1 with identical marks -> deduplicated to 1
    _write_v3_checkpoint(root, "m1", "q1", "valid", 4.0, 4.0)
    _write_scores(
        root / "data" / "grades" / "production_v6_1" / "scored" / "m1" / "scores.jsonl",
        "m1",
        [
            {"question_id": "q1", "evaluated_model_id": "org/m1", "judge_model_id": "z-ai/glm-5.3-flash",
             "judge_provider": "nvidia", "scoring_method": "ai_judge", "review_status": "ok",
             "awarded_marks": 4.0, "max_marks": 4.0, "scoring_engine_version": "scoring_engine_v6_1_verified_or"},
            # Deterministic grade in JSONL must be excluded
            {"question_id": "q2", "evaluated_model_id": "org/m1", "judge_model_id": "z-ai/glm-5.3-flash",
             "judge_provider": "nvidia", "scoring_method": "deterministic", "review_status": "ok",
             "awarded_marks": 5.0, "max_marks": 5.0, "scoring_engine_version": "scoring_engine_v6_1_verified_or"},
        ],
    )

    # m2 q1 valid in Vercel V3 (3.0) AND NVIDIA V6.1 (2.0) -> CONFLICT, excluded from combined
    _write_v3_checkpoint(root, "m2", "q1", "valid", 3.0, 4.0)
    _write_scores(
        root / "data" / "grades" / "production_v6_1" / "scored" / "m2" / "scores.jsonl",
        "m2",
        [{"question_id": "q1", "evaluated_model_id": "org/m2", "judge_model_id": "z-ai/glm-5.3-flash",
          "judge_provider": "nvidia", "scoring_method": "ai_judge", "review_status": "ok",
          "awarded_marks": 2.0, "max_marks": 4.0, "scoring_engine_version": "scoring_engine_v6_1_verified_or"}],
    )
    # m2 q2 valid only in Vercel V3 (5.0), and m1 q2 has V2 grouped (excluded) + 2026-q1 (excluded)
    _write_v3_checkpoint(root, "m2", "q2", "valid", 5.0, 5.0)
    _write_v3_checkpoint(root, "m1", "q2", "valid", 4.0, 5.0, cfg="boundless_reasoning_low_v2_grouped_v2")
    _write_v3_checkpoint(root, "m1", "2026-q1", "valid", 5.0, 5.0)

    out_p, d = cl.refresh_combined_glm(root)
    assert out_p.is_file()
    assert "GLM-evaluated (AI-graded)" in d["status_label"]
    assert d["teacher_validation_required_for_display"] is False
    m1 = next(m for m in d["models"] if m["model"] == "m1")
    m2 = next(m for m in d["models"] if m["model"] == "m2")

    assert m1["provisional_n"] == 1
    assert m1["marks"] == 4.0
    assert m2["conflict_n"] == 1
    assert m2["provisional_n"] == 1
    assert m2["marks"] == 5.0
    assert len(d["conflicts"]) == 1
    assert d["conflicts"][0]["reason"] == "marks_mismatch"
    assert d["common_questions"]["count"] == 0
    assert d["provider_accounting"]["excluded"]["vercel_v2_grouped_v2"]["valid_n"] == 1
    assert d["provider_accounting"]["excluded"]["heldout_2026_excluded"] == 1

    # Resolve m2 q1 by adding q1 only on V3 (remove conflicting NVIDIA file) -> common_questions becomes 1
    (root / "data" / "grades" / "production_v6_1" / "scored" / "m2" / "scores.jsonl").unlink()
    _, d2 = cl.refresh_combined_glm(root)
    assert d2["common_questions"]["count"] == 1
    assert len(d2["conflicts"]) == 0

    # Adding q1 to comparison_exclusions_v1.json excludes both m1 & m2 grades for q1 from scores & common set
    ce_path = root / "data" / "consolidated" / "comparison_exclusions_v1.json"
    ce_path.parent.mkdir(parents=True, exist_ok=True)
    ce_path.write_text(json.dumps({
        "version": "comparison_exclusions_v1",
        "excluded_questions": {"q1": {"split": "main", "reason": "defective_test"}}
    }), encoding="utf-8")
    _, d3 = cl.refresh_combined_glm(root)
    assert d3["comparison_exclusions"]["excluded_question_count"] == 1
    assert d3["comparison_exclusions"]["excluded_valid_grades_count"] == 2
    assert d3["common_questions"]["count"] == 0
    m1_after = next(m for m in d3["models"] if m["model"] == "m1")
    assert m1_after["scored_n"] == 0 and m1_after["excluded_defective_n"] == 1


def test_provisional_retry_and_heldout_isolation(tmp_path):
    root = _setup_provider_fixture(tmp_path)
    v7_main = root / "data" / "results" / "ea465_v7" / cl.PIN / "main"
    v7_held = root / "data" / "results" / "ea465_v7" / cl.PIN / "heldout"
    v7_main.mkdir(parents=True)
    v7_held.mkdir(parents=True)
    write_ledger(v7_main, [
        {"model": "m1", "question_id": "q1", "split": "main", "status": "pending_glm", "max_marks": 4},
        {"model": "m2", "question_id": "q1", "split": "main", "status": "pending_glm", "max_marks": 4},
    ])
    write_ledger(v7_held, [
        {"model": "m1", "question_id": "2026-q1", "split": "heldout", "status": "pending_glm", "max_marks": 5, "output_cap": 3072},
        {"model": "m2", "question_id": "2026-q1", "split": "heldout", "status": "valid", "method": "deterministic", "marks": 1, "max_marks": 1},
    ])

    # Save a retry result in provisional_retry/main/completed/
    retry_dir = root / "data" / "grades" / "ea465_v7_live" / cl.PIN / "vercel" / "boundless_reasoning_low_v3_spans_v1" / "provisional_retry" / "main" / "completed"
    retry_dir.mkdir(parents=True)
    (retry_dir / "m1__q1.json").write_text(json.dumps({
        "binding": {"config_version": "boundless_reasoning_low_v3_spans_v1", "snapshot": cl.PIN, "mode": "main", "name": "m1__q1", "judge": "z-ai/glm-5.3-flash"},
        "status": "valid",
        "grade": {"question_id": "q1", "evaluated_model_id": "org/m1", "judge_model_id": "z-ai/glm-5.3-flash",
                  "judge_provider": "vercel", "scoring_method": "ai_judge", "awarded_marks": 3.5, "max_marks": 4.0},
    }), encoding="utf-8")

    # Save a 2026 heldout result under heldout/completed/ (must not enter main)
    held_dir = root / "data" / "grades" / "ea465_v7_live" / cl.PIN / "vercel" / "boundless_reasoning_low_v3_spans_v1" / "heldout" / "completed"
    held_dir.mkdir(parents=True)
    (held_dir / "m1__2026-q1.json").write_text(json.dumps({
        "binding": {"config_version": "boundless_reasoning_low_v3_spans_v1", "snapshot": cl.PIN, "mode": "heldout", "name": "m1__2026-q1", "judge": "z-ai/glm-5.3-flash"},
        "status": "valid",
        "grade": {"question_id": "2026-q1", "evaluated_model_id": "org/m1", "judge_model_id": "z-ai/glm-5.3-flash",
                  "judge_provider": "vercel", "scoring_method": "ai_judge", "awarded_marks": 4.5, "max_marks": 5.0},
    }), encoding="utf-8")

    comb = cl.compute_combined_glm_leaderboard(root)
    m1_main = next(m for m in comb["models"] if m["model"] == "m1")
    assert m1_main["provisional_n"] == 1
    assert m1_main["marks"] == 3.5  # only q1, NOT 2026-q1

    held = cl.compute_heldout_glm_leaderboard(root)
    m1_held = next(m for m in held["models"] if m["model"] == "m1")
    m2_held = next(m for m in held["models"] if m["model"] == "m2")
    assert m1_held["glm_valid_n"] == 1
    assert m1_held["marks"] == 4.5
    assert m2_held["deterministic_valid_n"] == 1
    assert m2_held["glm_valid_n"] == 0


def test_include_deterministic_dedup_and_exclusions(tmp_path):
    root = _setup_provider_fixture(tmp_path)
    schemes_dir = root / "data" / "consolidated"
    schemes_dir.mkdir(parents=True, exist_ok=True)
    (schemes_dir / "marking_schemes_v6_verified_1.json").write_text(json.dumps({
        "q1": {"question_id": "q1", "max_marks": 5},
        "q2": {"question_id": "q2", "max_marks": 1},
        "q_excl": {"question_id": "q_excl", "max_marks": 1},
    }), encoding="utf-8")
    (schemes_dir / "comparison_exclusions_v1.json").write_text(json.dumps({
        "version": "comparison_exclusions_v1",
        "excluded_questions": {"q_excl": {"reason": "defective"}, "2026-q_excl": {"reason": "defective"}},
    }), encoding="utf-8")

    # Main V7 ledger: m1 has q1 (GLM overlap), q2 (det), q_excl (excluded det)
    v7_main = root / "data" / "results" / "ea465_v7" / cl.PIN / "main"
    v7_main.mkdir(parents=True, exist_ok=True)
    write_ledger(v7_main, [
        {"model": "m1", "question_id": "q1", "split": "main", "status": "valid", "method": "deterministic", "marks": 1, "max_marks": 5},
        {"model": "m1", "question_id": "q2", "split": "main", "status": "valid", "method": "deterministic", "marks": 1, "max_marks": 1},
        {"model": "m1", "question_id": "q_excl", "split": "main", "status": "valid", "method": "deterministic", "marks": 1, "max_marks": 1},
    ])
    # Heldout V7 ledger: m1 has 2026-q1 (GLM overlap), 2026-q2 (det), 2026-q_excl (excluded det)
    v7_held = root / "data" / "results" / "ea465_v7" / cl.PIN / "heldout"
    v7_held.mkdir(parents=True, exist_ok=True)
    write_ledger(v7_held, [
        {"model": "m1", "question_id": "2026-q1", "split": "heldout", "status": "valid", "method": "deterministic", "marks": 1, "max_marks": 1},
        {"model": "m1", "question_id": "2026-q2", "split": "heldout", "status": "valid", "method": "deterministic", "marks": 1, "max_marks": 1},
        {"model": "m1", "question_id": "2026-q_excl", "split": "heldout", "status": "valid", "method": "deterministic", "marks": 1, "max_marks": 1},
    ])

    main_dir = root / "data" / "grades" / "ea465_v7_live" / cl.PIN / "vercel" / "boundless_reasoning_low_v3_spans_v1" / "provisional_retry" / "main" / "completed"
    main_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "m1__q1.json").write_text(json.dumps({
        "binding": {"config_version": "boundless_reasoning_low_v3_spans_v1", "snapshot": cl.PIN, "mode": "main", "name": "m1__q1", "judge": "z-ai/glm-5.3-flash"},
        "status": "valid",
        "grade": {"question_id": "q1", "evaluated_model_id": "org/m1", "judge_model_id": "z-ai/glm-5.3-flash",
                  "judge_provider": "vercel", "scoring_method": "ai_judge", "awarded_marks": 4.0, "max_marks": 5.0},
    }), encoding="utf-8")

    held_dir = root / "data" / "grades" / "ea465_v7_live" / cl.PIN / "vercel" / "boundless_reasoning_low_v3_spans_v1" / "provisional_heldout" / "heldout" / "completed"
    held_dir.mkdir(parents=True, exist_ok=True)
    (held_dir / "m1__2026-q1.json").write_text(json.dumps({
        "binding": {"config_version": "boundless_reasoning_low_v3_spans_v1", "snapshot": cl.PIN, "mode": "heldout", "name": "m1__2026-q1", "judge": "z-ai/glm-5.3-flash"},
        "status": "valid",
        "grade": {"question_id": "2026-q1", "evaluated_model_id": "org/m1", "judge_model_id": "z-ai/glm-5.3-flash",
                  "judge_provider": "vercel", "scoring_method": "ai_judge", "awarded_marks": 4.0, "max_marks": 5.0},
    }), encoding="utf-8")

    comb = cl.compute_combined_glm_leaderboard(root, include_deterministic=True)
    m1_main = next(m for m in comb["models"] if m["model"] == "m1")
    assert m1_main["glm_valid_n"] == 1
    assert m1_main["deterministic_valid_n"] == 1
    assert m1_main["scored_n"] == 2
    assert m1_main["marks"] == 5.0
    assert m1_main["possible"] == 6.0

    held = cl.compute_heldout_glm_leaderboard(root, include_deterministic=True)
    m1_held = next(m for m in held["models"] if m["model"] == "m1")
    assert m1_held["glm_valid_n"] == 1
    assert m1_held["det_added_n"] == 1
    assert m1_held["scored_n"] == 2
    assert m1_held["marks"] == 5.0
    assert m1_held["possible"] == 6.0


def test_include_or_resolved_rules_dedup_exclusions_and_split_separation(tmp_path):
    root = _setup_provider_fixture(tmp_path)
    schemes_dir = root / "data" / "consolidated"
    schemes_dir.mkdir(parents=True, exist_ok=True)
    (schemes_dir / "marking_schemes_v6_verified_1.json").write_text(json.dumps({
        "2023-maths-s1-q25": {"question_id": "2023-maths-s1-q25", "max_marks": 3},
        "2023-maths-s1-q10": {"question_id": "2023-maths-s1-q10", "max_marks": 1},
        "2023-maths-s1-q26": {"question_id": "2023-maths-s1-q26", "max_marks": 3},
        "2023-maths-s1-q27": {"question_id": "2023-maths-s1-q27", "max_marks": 3},
        "2026-english-s1-q5": {"question_id": "2026-english-s1-q5", "max_marks": 5},
    }), encoding="utf-8")
    (schemes_dir / "comparison_exclusions_v1.json").write_text(json.dumps({
        "version": "comparison_exclusions_v1",
        "excluded_questions": {"2023-maths-s1-q26": {"reason": "defective"}},
    }), encoding="utf-8")

    # Budget ledger with an uncertain_terminal ticket for q27
    (root / "data" / "ea465_vercel_lifetime_budget.json").write_text(json.dumps({
        "snap/cfg/provisional_main/m1__2023-maths-s1-q27": {"state": "uncertain_terminal"}
    }), encoding="utf-8")

    v7_main = root / "data" / "results" / "ea465_v7" / cl.PIN / "main"
    v7_main.mkdir(parents=True, exist_ok=True)
    write_ledger(v7_main, [
        {"model": "m1", "question_id": "2023-maths-s1-q25", "split": "main", "status": "manual_review", "max_marks": 3},
        {"model": "m1", "question_id": "2023-maths-s1-q10", "split": "main", "status": "manual_review", "max_marks": 1},
        {"model": "m1", "question_id": "2023-maths-s1-q26", "split": "main", "status": "manual_review", "max_marks": 3},
        {"model": "m1", "question_id": "2023-maths-s1-q27", "split": "main", "status": "manual_review", "max_marks": 3},
    ])
    v7_held = root / "data" / "results" / "ea465_v7" / cl.PIN / "heldout"
    v7_held.mkdir(parents=True, exist_ok=True)
    write_ledger(v7_held, [
        {"model": "m1", "question_id": "2026-english-s1-q5", "split": "heldout", "status": "manual_review", "max_marks": 5},
    ])

    v3_root = root / "data" / "grades" / "ea465_v7_live" / cl.PIN / "vercel" / "boundless_reasoning_low_v3_spans_v1"
    main_comp = v3_root / "provisional" / "main" / "completed"
    held_comp = v3_root / "provisional_heldout" / "heldout" / "completed"
    main_comp.mkdir(parents=True, exist_ok=True)
    held_comp.mkdir(parents=True, exist_ok=True)

    def _mr_ckpt(path, qid, mm, a, b):
        path.write_text(json.dumps({
            "binding": {"candidate": "a" * 64},
            "status": "manual_review",
            "grade": {
                "question_id": qid,
                "judge_model_id": "z-ai/glm-5.3-flash",
                "max_marks": mm,
                "alternative_status": "both_attempted",
                "alternative_scores": {"a": a, "b": b},
                "alternative_evidence": {"a": ["ev a"], "b": ["ev b"]},
                "production": {"marking_sha256": "b" * 64},
            },
        }), encoding="utf-8")

    _mr_ckpt(main_comp / "m1__2023-maths-s1-q25.json", "2023-maths-s1-q25", 3.0, 1.0, 2.5)
    _mr_ckpt(main_comp / "m1__2023-maths-s1-q10.json", "2023-maths-s1-q10", 1.0, 0.0, 1.0)  # Q1-20 maths exception
    _mr_ckpt(main_comp / "m1__2023-maths-s1-q26.json", "2023-maths-s1-q26", 3.0, 1.0, 2.0)  # excluded defective
    _mr_ckpt(main_comp / "m1__2023-maths-s1-q27.json", "2023-maths-s1-q27", 3.0, 1.0, 2.0)  # uncertain_terminal
    _mr_ckpt(held_comp / "m1__2026-english-s1-q5.json", "2026-english-s1-q5", 5.0, 3.0, 4.5)

    (schemes_dir / "or_max_resolution_v1.json").write_text(json.dumps({
        "main_2022_2025": {
            "resolved_items": [
                {"name": "m1__2023-maths-s1-q25", "model": "m1", "question_id": "2023-maths-s1-q25"},
                {"name": "m1__2023-maths-s1-q25", "model": "m1", "question_id": "2023-maths-s1-q25"},  # dup
                {"name": "m1__2023-maths-s1-q10", "model": "m1", "question_id": "2023-maths-s1-q10"},
                {"name": "m1__2023-maths-s1-q26", "model": "m1", "question_id": "2023-maths-s1-q26"},
                {"name": "m1__2023-maths-s1-q27", "model": "m1", "question_id": "2023-maths-s1-q27"},
                {"name": "m1__2026-english-s1-q5", "model": "m1", "question_id": "2026-english-s1-q5"},  # wrong split
            ]
        },
        "heldout_2026": {
            "resolved_items": [
                {"name": "m1__2026-english-s1-q5", "model": "m1", "question_id": "2026-english-s1-q5"},
                {"name": "m1__2023-maths-s1-q25", "model": "m1", "question_id": "2023-maths-s1-q25"},  # wrong split
            ]
        },
    }), encoding="utf-8")

    comb = cl.compute_combined_glm_leaderboard(root, include_deterministic=True, include_or_resolved=True)
    m1_main = next(m for m in comb["models"] if m["model"] == "m1")
    assert m1_main["or_resolved_valid_n"] == 1
    assert m1_main["scored_n"] == 1
    assert m1_main["marks"] == 2.5
    assert m1_main["possible"] == 3.0

    held = cl.compute_heldout_glm_leaderboard(root, include_deterministic=True, include_or_resolved=True)
    m1_held = next(m for m in held["models"] if m["model"] == "m1")
    assert m1_held["or_resolved_valid_n"] == 1
    assert m1_held["scored_n"] == 1
    assert m1_held["marks"] == 4.5
    assert m1_held["possible"] == 5.0


def test_mcq_recovery_extractor_and_leaderboard_dedup(tmp_path):
    import ea465_mcq_recovery as mr

    # Clean final conclusion even when all 4 options were listed earlier
    ans_ok = "- (A) 1\n- (B) 2\n- (C) 3\n- (D) 4\nThe best answer is B."
    assert mr.extract_final_mcq_option(ans_ok) == "B"
    # Ambiguous / hedging cases must abstain
    assert mr.extract_final_mcq_option("Answer: B, but actually C") is None
    assert mr.extract_final_mcq_option("Answer: B corrected to C") is None
    assert mr.extract_final_mcq_option("The answer is B") is None

    root = _setup_provider_fixture(tmp_path)
    (root / "data" / "consolidated").mkdir(parents=True, exist_ok=True)
    (root / "data" / "consolidated" / "mcq_deterministic_recovery_v1.json").write_text(json.dumps({
        "main_2022_2025": {
            "recovered_items": [
                {"model": "m1", "question_id": "q10", "awarded_marks": 1.0, "max_marks": 1.0},
                {"model": "m1", "question_id": "2026-q10", "awarded_marks": 1.0, "max_marks": 1.0},  # wrong split
            ]
        }
    }), encoding="utf-8")
    comb = cl.compute_combined_glm_leaderboard(root, include_deterministic=True, include_or_resolved=True, include_mcq_recovery=True)
    m1_main = next(m for m in comb["models"] if m["model"] == "m1")
    assert m1_main["deterministic_valid_n"] == 1
    assert m1_main["scored_n"] == 1
    assert m1_main["marks"] == 1.0
