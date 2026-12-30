import json

import pytest

import ea465_candidate_overlay as overlay
from ea465_live import Release
import production_v6 as prod


def test_selected_minimax_rows_and_recovery_identity():
    release = Release()
    result = overlay.verify_minimax(release)
    assert len(result["selected_row_sha256"]) == 772
    recovered = overlay.verify_recovery(release)
    assert len(recovered["selected"]) >= 16
    assert all(release.selected[x["model"], x["question_id"]]["selected"] is None
               for x in recovered["selected"].values())
    frozen = overlay.load_pinned_overlay()
    assert len(frozen["minimax"]["selected_row_sha256"]) == 772
    name = next(iter(frozen["recovery"]["selected"]))
    assert overlay.recovered_candidate(frozen, name)["question_id"] == (
        frozen["recovery"]["selected"][name]["question_id"])


def test_changed_minimax_row_rejected():
    release = Release()
    selected = next(x for x in release.jobs["main"].values()
                    if x["model"] == "minimax-m3.1-flash")
    pinned = release.selected[selected["model"], selected["question_id"]]["selected"]
    source = prod.ROOT / pinned["source"]
    lines = source.read_bytes().splitlines()
    row = json.loads(lines[pinned["line"] - 1])
    row["answer"] += " changed"
    lines[pinned["line"] - 1] = json.dumps(row).encode()
    with pytest.raises(ValueError, match="changed MiniMax selected answer"):
        overlay.verify_minimax(release, answer_raw=b"\n".join(lines),
                               manifest_raw=source.with_name("run_manifest.json").read_bytes())


def test_wrong_model_manifest_rejected():
    release = Release()
    row = overlay.verify_minimax(release)
    manifest = dict(row["observed_manifest"], model="different-model")
    with pytest.raises(ValueError, match="provider or model"):
        overlay.verify_minimax(release,
            manifest_raw=json.dumps(manifest).encode())


def test_duplicate_recovery_record_rejected(monkeypatch):
    release = Release()
    manifest = json.loads(overlay.SOURCE.read_bytes())
    route = next(x for x in manifest["runs"] if x["model_key"] == "gemma-4-26b"
                 and x["split"] == "main")
    source = prod.ROOT / route["output_dir"] / "answers.jsonl"
    original = overlay._stable_bytes

    def duplicate(path):
        raw = original(path)
        return raw + raw.splitlines()[0] + b"\n" if path == source else raw

    monkeypatch.setattr(overlay, "_stable_bytes", duplicate)
    with pytest.raises(ValueError, match="duplicate recovery candidate"):
        overlay.verify_recovery(release)


def test_live_minimax_requires_the_versioned_proof(monkeypatch):
    release = Release()
    name = next(name for name, job in release.jobs["main"].items()
                if job["model"] == "minimax-m3.1-flash")
    candidate = release.candidate(release.jobs["main"][name], "main")
    assert candidate["question_id"] == release.jobs["main"][name]["question_id"]
    fresh = Release()
    monkeypatch.setattr(overlay, "permits_minimax_manifest", lambda *args: False)
    with pytest.raises(ValueError, match="unverified MiniMax manifest drift"):
        fresh.candidate(fresh.jobs["main"][name], "main")


def test_only_run_progress_manifest_fields_may_drift():
    release = Release()
    name = next(name for name, job in release.jobs["main"].items()
                if job["model"] == "minimax-m3.1-flash")
    selected = release.selected["minimax-m3.1-flash", release.jobs["main"][name]["question_id"]]["selected"]
    proof = overlay.load_pinned_overlay()
    run = dict(proof["minimax"]["observed_manifest"])
    run["cumulative_tokens"] = int(run["cumulative_tokens"]) + 1
    assert overlay.permits_minimax_manifest(proof, name, selected, json.dumps(run).encode())
    run["generation_config"] = dict(run["generation_config"], temperature=1)
    assert not overlay.permits_minimax_manifest(proof, name, selected, json.dumps(run).encode())
