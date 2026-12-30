import copy
import json

import pytest

import ea465_recovered_queue as queue
from ea465_candidate_overlay import load_pinned_overlay


def test_frozen_main_queue_and_provenance():
    root, manifest = queue.freeze_queue()
    rows = queue.load_queue(root)
    assert manifest["count"] == len(rows) == 16
    assert manifest["statuses"] == {"pending_deterministic": 1, "pending_glm": 15}
    assert len({(x["model"], x["question_id"]) for x in rows}) == 16
    assert all(x["split"] == "main" and x["candidate_overlay_sha256"] ==
               manifest["candidate_overlay_sha256"] and x["rubric_sha256"] for x in rows)


def test_reject_changed_candidate_identity_and_duplicate():
    overlay = copy.deepcopy(load_pinned_overlay())
    name = next(iter(overlay["recovery"]["selected"]))
    overlay["recovery"]["selected"][name]["model_id"] = "different-model"
    with pytest.raises(ValueError, match="duplicate, foreign"):
        queue.build_rows(overlay=overlay)
    overlay = copy.deepcopy(load_pinned_overlay())
    name = next(iter(overlay["recovery"]["selected"]))
    overlay["recovery"]["selected"][name]["question_id"] = "2026-science-s4-q32"
    with pytest.raises(ValueError, match="duplicate, foreign"):
        queue.build_rows(overlay=overlay)


def test_reject_tampered_queue(tmp_path):
    source, _ = queue.freeze_queue()
    target = tmp_path / source.name
    target.mkdir()
    (target / "manifest.json").write_bytes((source / "manifest.json").read_bytes())
    raw = (source / "queue.jsonl").read_bytes()
    (target / "queue.jsonl").write_bytes(raw + b"{}\n")
    with pytest.raises(ValueError, match="integrity mismatch"):
        queue.load_queue(target)
