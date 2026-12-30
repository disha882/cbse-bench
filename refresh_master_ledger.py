"""Refresh the master ledger from source data.

Single refresh command:
    python refresh_master_ledger.py

This delegates to cbse_consolidated.master_ledger(), which reconciles the
authoritative V7 ledger, V2 checkpoints, V3 provisional checkpoints, and the
budget ledger. Outputs:
  data/consolidated/verified_phase2/master_ledger.json
  data/consolidated/verified_phase2/model_summary.json
  data/consolidated/verified_phase2/subject_summary.json
"""
import cbse_consolidated as c


def build_master_ledger():
    return c.master_ledger()


def main():
    result = build_master_ledger()
    print("Master ledger refreshed:", result["total_pairs"], "pairs")
    print("Status counts:", result["status_counts"])


if __name__ == "__main__":
    main()
