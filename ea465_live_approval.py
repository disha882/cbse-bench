"""Isolated approval check for V2→V3 dispatch suppression.

This module should NOT be imported by ea465_live.py or ea465_vercel.py
until explicit approval. It provides a gate that can be enabled when the
user approves V3 promotion over V2 checkpoints.

IMPORTANT: Do not activate this module until explicitly approved.
It is provided for review and future activation only.
"""

import json
from pathlib import Path

# State file to track approved V2→V3 promotions
# Stored in the session's local claude directory, not in the repo
APPROVAL_FILE = Path(".claude/ea465_v2_v3_approval.json")


def load_approvals():
    """Load approved V2 checkpoints that may suppress V3 dispatch."""
    if APPROVAL_FILE.is_file():
        with open(APPROVAL_FILE, encoding='utf-8') as f:
            return json.load(f)
    return {"approved_v2_pairs": []}


def is_v2_approved_for_v3(model_question_name, approvals):
    """Check if a V2 checkpoint is approved to suppress V3 dispatch."""
    return model_question_name in approvals.get("approved_v2_pairs", [])


def approve_v2_for_v3(model_question_name, approval_data=None):
    """Explicitly approve a V2 checkpoint for V3 dispatch suppression.

    Args:
        model_question_name: The pair name in "model__qid" format
        approval_data: Optional dict of approvals; if None, loads from file

    Returns:
        True if approval was added/updated
    """
    if approval_data is None:
        approvals = load_approvals()
    else:
        approvals = approval_data

    if model_question_name not in approvals.get("approved_v2_pairs", []):
        approvals.setdefault("approved_v2_pairs", []).append(model_question_name)
        APPROVAL_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(APPROVAL_FILE, 'w', encoding='utf-8') as f:
            json.dump(approvals, f, indent=2)
        return True
    return False


def revoke_v2_approval(model_question_name):
    """Revoke V2 approval for V3 dispatch suppression."""
    approvals = load_approvals()
    approvals["approved_v2_pairs"] = [
        n for n in approvals.get("approved_v2_pairs", [])
        if n != model_question_name
    ]
    APPROVAL_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(APPROVAL_FILE, 'w', encoding='utf-8') as f:
        json.dump(approvals, f, indent=2)
    return True


def get_approved_v2_pairs():
    """Get the list of approved V2 checkpoint names."""
    return load_approvals().get("approved_v2_pairs", [])


def check_v2_suppression_gate(release, mode, vercel_root, approvals=None):
    """Check which V2 checkpoints should suppress V3 dispatch.

    This is the core logic that would integrate with live.merged().

    Args:
        release: The release object
        mode: "main" or "heldout"
        vercel_root: Path to vercel config directories
        approvals: Optional approval dict; loads from file if None

    Returns:
        Set of V2 checkpoint names that are approved to suppress V3 dispatch
    """
    if approvals is None:
        approvals = load_approvals()

    approved_suppression = set()

    if approvals.get("approved_v2_pairs"):
        # Only approved V2 checkpoints suppress V3 dispatch
        for v2_name in approvals["approved_v2_pairs"]:
            # Check if this pair is in the queue for the given mode
            if v2_name in release.jobs.get(mode, set()):
                approved_suppression.add(v2_name)

    return approved_suppression


# --- Regression tests (run with: python -m pytest test_ea465_approval.py -q) ---

def test_unapproved_v2_suppression():
    """Test that unapproved V2 checkpoints do not suppress V3 dispatch."""
    from ea465_live_approval import is_v2_approved_for_v3, load_approvals

    # Set up: no approvals loaded
    approvals = load_approvals()
    assert len(approvals.get("approved_v2_pairs", [])) == 0

    # V2 checkpoint should NOT suppress V3 dispatch (not approved)
    result = is_v2_approved_for_v3(
        "gemini-3.5-flash-lite__2022-english-s1-q1", approvals)
    assert result == False, "Unapproved V2 should not suppress V3"

    # After approval
    approve_v2_for_v3("gemini-3.5-flash-lite__2022-english-s1-q1", approvals)
    result = is_v2_approved_for_v3(
        "gemini-3.5-flash-lite__2022-english-s1-q1", approvals)
    assert result == True, "Approved V2 should suppress V3"

    # Revoke approval
    revoke_v2_approval("gemini-3.5-flash-lite__2022-english-s1-q1")
    result = is_v2_approved_for_v3(
        "gemini-3.5-flash-lite__2022-english-s1-q1", approvals)
    assert result == False, "Revoked V2 should not suppress V3"

    print("PASS: unapproved_v2_suppression tests")


def test_approval_list_management():
    """Test approval list add/remove functionality."""
    from ea465_live_approval import approve_v2_for_v3, revoke_v2_approval

    approvals = {"approved_v2_pairs": []}

    # Add 3 approvals
    for pair in [
        "gemini-3.5-flash-lite__2022-english-s1-q1",
        "gemini-3.5-flash-lite__2022-maths-s1-q1",
        "gemini-3.5-flash-lite__2022-science-s1-q1",
    ]:
        approve_v2_for_v3(pair, approvals)

    assert len(approvals["approved_v2_pairs"]) == 3

    # Revoke one
    revoke_v2_approval("gemini-3.5-flash-lite__2022-maths-s1-q1")

    assert len(approvals["approved_v2_pairs"]) == 2
    assert "gemini-3.5-flash-lite__2022-maths-s1-q1" not in approvals["approved_v2_pairs"]
    assert "gemini-3.5-flash-lite__2022-english-s1-q1" in approvals["approved_v2_pairs"]
    assert "gemini-3.5-flash-lite__2022-science-s1-q1" in approvals["approved_v2_pairs"]

    print("PASS: approval_list_management tests")


def test_get_approved_v2_pairs():
    """Test get_approved_v2_pairs returns correct list."""
    from ea465_live_approval import get_approved_v2_pairs

    # No approvals file
    pairs = get_approved_v2_pairs()
    assert pairs == []

    # Create approvals file
    APPROVAL_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(APPROVAL_FILE, 'w', encoding='utf-8') as f:
        json.dump({"approved_v2_pairs": ["test_pair_1", "test_pair_2"]}, f, indent=2)

    pairs = get_approved_v2_pairs()
    assert pairs == ["test_pair_1", "test_pair_2"]

    # Clean up
    APPROVAL_FILE.unlink(missing_ok=True)

    print("PASS: get_approved_v2_pairs tests")


if __name__ == "__main__":
    test_unapproved_v2_suppression()
    test_approval_list_management()
    test_get_approved_v2_pairs()
    print("\nAll isolated regression tests PASSED")