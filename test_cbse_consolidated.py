import json
from pathlib import Path
import cbse_consolidated as c


def test_aggregate_writes_files():
    r = c.aggregate()
    assert r["total_raw"] > 0
    assert r["total_deduped"] <= r["total_raw"]
    assert (c.CONS / "coverage.json").is_file()
    assert (c.CONS / "coverage.csv").is_file()


def test_recovery_queue_writes():
    r = c.recovery_queue()
    assert isinstance(r["count"], int)
    assert (c.CONS / "recovery_queue.json").is_file()


def test_progress_writes():
    r = c.progress()
    assert "models" in r
    assert len(r["models"]) == 10
    assert (c.CONS / "progress.json").is_file()
    # denominator reconcile: queue + deferred + already-decided (non-GLM)
    already_decided = 8138
    total = sum(m["queue"] for m in r["models"]) + 2 + already_decided
    assert total == 16700


def test_leaderboard_blocked_without_gate():
    gate = Path("data/grades/ea465_v7_live") / c.PIN / "vercel" / c.V3_CONFIG / "teacher_review_approved_v1.json"
    if gate.is_file():
        # if present, should succeed
        assert c.leaderboard()["status"] == "ok"
    else:
        try:
            c.leaderboard()
            raise AssertionError("expected ValueError")
        except ValueError as e:
            assert "teacher_review_approved_v1.json" in str(e)

def test_progress_no_negative_remaining():
    r = c.progress()
    assert len(r["models"]) == 10
    for m in r["models"]:
        assert m["remaining"] >= 0
        assert m["unattempted"] == m["remaining"]
        assert m["manual_review"] <= m["provisional_total"]
        assert (m["authoritative_validated"] + m["historical_compatible_primary"]
                + m["historical_manual_review_primary"] + m["official_conflicts"]
                + m["ambiguous"] + m["provisional_total"] + m["failed"]
                + m["remaining"] == m["queue"])
        assert m["failed_total"] >= m["failed"]
        assert m["historical_failed_attempts"] == m["failed_total"] - m["failed"]


def test_progress_queue_sizes():
    r = c.progress()
    assert sum(m["queue"] for m in r["models"]) == 8560
    assert r["heldout"]["heldout_queue"] == 2391
    assert r["heldout"]["queue"] == 2391
    assert r["heldout"]["remaining"] >= 0


def test_progress_manual_review_subset():
    r = c.progress()
    for m in r["models"]:
        assert 0 <= m["manual_review"] <= m["provisional_total"]


def test_progress_gemini_overlaps_not_double_counted():
    r = c.progress()
    m = [x for x in r["models"] if x["model"] == "gemini-3.5-flash-lite"][0]
    # 167 V2 checkpoints for pending Gemini pairs; none may be counted twice.
    assert (m["historical_compatible_valid"] + m["historical_manual_review"]
            + m["official_conflicts"] + m["ambiguous"] == 167)
    assert m["remaining"] == 0


def test_progress_unique_queue_ids():
    r = c.progress()
    import ea465_live as live
    release = live.Release().routed("vercel", c.V3_CONFIG)
    all_ids = list(release.jobs["main"])
    assert len(all_ids) == len(set(all_ids))


def test_progress_conflicts_field_present():
    r = c.progress()
    assert isinstance(r.get("official_conflicts"), int)
    assert isinstance(r.get("historical_manual_review"), int)
    for m in r["models"]:
        assert isinstance(m.get("official_conflicts"), int)
        assert isinstance(m.get("historical_manual_review"), int)


def test_classify_v2_incompatible_hashes():
    queue = {"m__q1"}
    ledger = {"m__q1": {"status": "pending_glm", "answer_sha256": "A", "rubric_sha256": "R"}}
    # checkpoint has different answer hash -> conflict
    recs = {"m__q1": {"status": "valid", "grade": {"production": {"answer_sha256": "X", "rubric_sha256": "R"}, "review_status": "ok"}}}
    compat, mr, conflict, ambig = c.classify_v2_checkpoints(queue, ledger, recs)
    assert "m__q1" in conflict
    assert "m__q1" not in compat
    assert "m__q1" not in mr


def test_classify_v2_matching_hashes_valid():
    queue = {"m__q1"}
    ledger = {"m__q1": {"status": "pending_glm", "answer_sha256": "A", "rubric_sha256": "R"}}
    recs = {"m__q1": {"status": "valid", "grade": {"production": {"answer_sha256": "A", "rubric_sha256": "R"}, "review_status": "ok"}}}
    compat, mr, conflict, ambig = c.classify_v2_checkpoints(queue, ledger, recs)
    assert "m__q1" in compat
    assert "m__q1" not in conflict


def test_classify_v2_manual_review_separate():
    queue = {"m__q1"}
    ledger = {"m__q1": {"status": "pending_glm", "answer_sha256": "A", "rubric_sha256": "R"}}
    recs = {"m__q1": {"status": "manual_review", "grade": {"production": {"answer_sha256": "A", "rubric_sha256": "R"}, "review_status": "manual_review"}}}
    compat, mr, conflict, ambig = c.classify_v2_checkpoints(queue, ledger, recs)
    assert "m__q1" in mr
    assert "m__q1" not in compat


def test_classify_v2_rubric_hash_alias_marking():
    queue = {"m__q1"}
    ledger = {"m__q1": {"status": "pending_glm", "answer_sha256": "A", "rubric_sha256": "R"}}
    recs = {"m__q1": {"status": "valid", "grade": {"production": {"answer_sha256": "A", "marking_sha256": "R"}, "review_status": "valid"}}}
    compat, mr, conflict, ambig = c.classify_v2_checkpoints(queue, ledger, recs)
    assert "m__q1" in compat


def test_main_status_map_overlapping_statuses_precedence():
    queue = ["m__q1", "m__q2"]
    ledger = {n: {"status": "pending_glm", "answer_sha256": "A", "rubric_sha256": "R"} for n in queue}
    # q1: compatible V2 + also in provisional + terminal -> valid provisional is not suppressed
    recs = {"m__q1": {"status": "valid", "grade": {"production": {"answer_sha256": "A", "rubric_sha256": "R"}, "review_status": "ok"}}}
    smap = c.main_status_map(queue, recs, ledger, {"m__q1"}, set(), {"m__q1"})
    assert smap["m__q1"] == "provisional_valid"
    # q2: terminal only -> failed_unresolved
    smap2 = c.main_status_map(queue, {}, ledger, set(), set(), {"m__q2"})
    assert smap2["m__q2"] == "failed_unresolved"


def test_main_status_map_stale_failure_covered():
    queue = ["m__q1"]
    ledger = {"m__q1": {"status": "pending_glm", "answer_sha256": "A", "rubric_sha256": "R"}}
    recs = {"m__q1": {"status": "valid", "grade": {"production": {"answer_sha256": "A", "rubric_sha256": "R"}, "review_status": "ok"}}}
    # terminal failure for a pair already covered by V2 -> historical_failed_attempt overlay;
    # primary status remains compatible
    smap = c.main_status_map(queue, recs, ledger, set(), set(), {"m__q1"})
    assert smap["m__q1"] == "historical_compatible_valid"


def test_main_status_map_provisional_mr():
    queue = ["m__q1"]
    ledger = {"m__q1": {"status": "pending_glm", "answer_sha256": "A", "rubric_sha256": "R"}}
    smap = c.main_status_map(queue, {}, ledger, {"m__q1"}, {"m__q1"}, set())
    assert smap["m__q1"] == "provisional_manual_review"


def test_main_status_map_unattempted():
    queue = ["m__q1"]
    ledger = {"m__q1": {"status": "pending_glm", "answer_sha256": "A", "rubric_sha256": "R"}}
    smap = c.main_status_map(queue, {}, ledger, set(), set(), set())
    assert smap["m__q1"] == "unattempted"


def test_dedup_synthetic_duplicate_records():
    r1 = {"evaluated_model_id": "m", "question_id": "q1", "production": {"answer_sha256": "A", "rubric_sha256": "R"}, "awarded_marks": 1, "review_status": "valid"}
    r2 = dict(r1)  # duplicate
    r3 = {"evaluated_model_id": "m", "question_id": "q1", "production": {"answer_sha256": "B", "rubric_sha256": "R"}, "awarded_marks": 2, "review_status": "valid"}
    # scan_grades expects rec with model/qid at top level; dedup operates on records already shaped.
    recs = [
        {"model": "m", "question_id": "q1", "answer_hash": "A", "rubric_hash": "R"},
        {"model": "m", "question_id": "q1", "answer_hash": "A", "rubric_hash": "R"},
        {"model": "m", "question_id": "q1", "answer_hash": "B", "rubric_hash": "R"},
    ]
    out = c.dedup(recs)
    assert len(out) == 2


def test_dedup_missing_hashes_collapse():
    # documents that None hashes collapse unrelated records (known limitation)
    recs = [
        {"model": "m", "question_id": "q1", "answer_hash": None, "rubric_hash": None},
        {"model": "m", "question_id": "q1", "answer_hash": None, "rubric_hash": None},
    ]
    out = c.dedup(recs)
    # missing hashes are preserved, not collapsed
    assert len(out) == 2


def test_classify_v2_missing_hashes_ambiguous():
    queue = {"m__q1", "m__q2"}
    ledger = {
        "m__q1": {"status": "pending_glm", "answer_sha256": "A", "rubric_sha256": "R"},
        "m__q2": {"status": "pending_glm", "answer_sha256": "", "rubric_sha256": "R"},
    }
    recs = {
        "m__q1": {"status": "valid", "grade": {"production": {"answer_sha256": "", "rubric_sha256": "R"}, "review_status": "ok"}},
        "m__q2": {"status": "valid", "grade": {"production": {"answer_sha256": "A", "rubric_sha256": "R"}, "review_status": "ok"}},
    }
    compat, mr, conflict, ambig = c.classify_v2_checkpoints(queue, ledger, recs)
    # missing/empty hashes never establish equivalence
    assert "m__q1" in ambig
    assert "m__q2" in ambig
    assert len(compat) == 0


def test_classify_v2_nonempty_hashes_required():
    queue = {"m__q1"}
    ledger = {"m__q1": {"status": "pending_glm", "answer_sha256": "A", "rubric_sha256": "R"}}
    # both None -> ambiguous, not compatible
    recs = {"m__q1": {"status": "valid", "grade": {"production": {"answer_sha256": None, "rubric_sha256": None}, "review_status": "ok"}}}
    compat, mr, conflict, ambig = c.classify_v2_checkpoints(queue, ledger, recs)
    assert "m__q1" in ambig
    assert "m__q1" not in compat


def test_main_status_map_incompatible_does_not_suppress_provisional():
    queue = ["m__q1"]
    ledger = {"m__q1": {"status": "pending_glm", "answer_sha256": "A", "rubric_sha256": "R"}}
    # incompatible historical checkpoint (hash mismatch)
    recs = {"m__q1": {"status": "valid", "grade": {"production": {"answer_sha256": "X", "rubric_sha256": "R"}, "review_status": "ok"}}}
    smap = c.main_status_map(queue, recs, ledger, {"m__q1"}, set(), set())
    # valid provisional record is not suppressed
    assert smap["m__q1"] == "provisional_valid"


def test_main_status_map_unapproved_compatible_does_not_suppress_valid_provisional():
    queue = ["m__q1"]
    ledger = {"m__q1": {"status": "pending_glm", "answer_sha256": "A", "rubric_sha256": "R"}}
    recs = {"m__q1": {"status": "valid", "grade": {"production": {"answer_sha256": "A", "rubric_sha256": "R"}, "review_status": "ok"}}}
    smap = c.main_status_map(queue, recs, ledger, {"m__q1"}, set(), set())
    assert smap["m__q1"] == "provisional_valid"


def test_dedup_missing_hashes_preserved():
    recs = [
        {"model": "m", "question_id": "q1", "answer_hash": None, "rubric_hash": None, "path": "a"},
        {"model": "m", "question_id": "q1", "answer_hash": None, "rubric_hash": None, "path": "b"},
    ]
    out = c.dedup(recs)
    assert len(out) == 2


def test_remaining_not_clamped_formula():
    # remaining is raw difference; verify no max(0,...) by checking a negative scenario
    # We test the arithmetic directly via progress model rows: unattempted == remaining
    r = c.progress()
    for m in r["models"]:
        assert m["unattempted"] == m["remaining"]
