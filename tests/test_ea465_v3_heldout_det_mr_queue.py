import json
from pathlib import Path

import ea465_v3_heldout_det_mr_queue as dq


def test_build_det_mr_heldout_queue_isolation_and_exclusions(tmp_path):
    out_path, payload = dq.write_det_mr_heldout_queue(out_path=tmp_path / "det_mr_queue.json")
    assert out_path.is_file()
    assert payload["version"] == dq.QUEUE_VERSION
    assert payload["source_det_mr_count"] == 900
    assert payload["eligible_count"] == len(payload["items"])
    assert payload["eligible_deterministic_count"] + payload["eligible_manual_review_count"] == payload["eligible_count"]

    # Strict 2026-only split and v7_status isolation
    assert all(it["question_id"].startswith("2026-") for it in payload["items"])
    assert all(it["v7_status"] in ("valid", "manual_review") for it in payload["items"])
    assert len({it["name"] for it in payload["items"]}) == payload["eligible_count"]

    # Confirmed incomplete 2026 questions excluded
    excluded_qids = {"2026-english-s1-q1", "2026-english-s1-q2", "2026-english-s1-q3", "2026-english-s1-q6", "2026-english-s1-q7"}
    assert all(it["question_id"] not in excluded_qids for it in payload["items"])

    # Previously exposed flag is present on every item and matches count (0 for det/MR set)
    assert all(isinstance(it["previously_exposed_in_pilot"], bool) for it in payload["items"])
    assert sum(1 for it in payload["items"] if it["previously_exposed_in_pilot"]) == payload["previously_exposed_count"]
