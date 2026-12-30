"""One-command offline reproduction & verification runner for CBSE-Bench.

Rebuilds additive offline recovery artifacts, refreshes the Main & 2026 Held-out
leaderboards (zero API calls), runs pipeline validation, and optionally launches
the Streamlit dashboard.

Usage:
    python run_all.py           # Offline refresh + validation
    python run_all.py --launch  # Offline refresh + validation + launch dashboard
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import cbse_leaderboard as cl
import ea465_dashboard as dash
import ea465_mcq_recovery as mcq


def main() -> int:
    ap = argparse.ArgumentParser(description="CBSE-Bench one-command offline reproduction")
    ap.add_argument("--launch", action="store_true", help="Launch Streamlit dashboard after refresh")
    args = ap.parse_args()

    root = Path(__file__).resolve().parent
    print("[1/4] Refreshing deterministic MCQ recovery (offline)...")
    mcq_out = mcq.build_mcq_recovery(root)
    mcq_path = root / mcq.DEFAULT_OUT_PATH
    mcq_path.parent.mkdir(parents=True, exist_ok=True)
    mcq_path.write_text(__import__("json").dumps(mcq_out, indent=2), encoding="utf-8")
    print(f"      Main recovered: {mcq_out['main_2022_2025']['recovered_count']}")

    print("[2/4] Refreshing Main (2022-2025) leaderboard cache (GLM + Det + OR + MCQ)...")
    main_data = dash.load_or_compute_combined_glm(
        root, force_refresh=True, include_deterministic=True, include_or_resolved=True, include_mcq_recovery=True
    )
    print(f"      Main common set: {main_data['common_questions']['count']} questions")

    print("[3/4] Computing 2026 Held-out leaderboard (strictly separate)...")
    held_data = cl.compute_heldout_glm_leaderboard(
        root, include_deterministic=True, include_or_resolved=True, include_mcq_recovery=True
    )
    print(f"      2026 Held-out common set: {held_data['common_questions']['count']} questions")

    print("[4/4] Validating pipeline (offline)...")
    subprocess.run([sys.executable, str(root / "validate_production_evaluation_pipeline.py")], check=True, cwd=root)

    if args.launch:
        print("Launching Streamlit dashboard (cbse_bench_site.py)...")
        subprocess.run([sys.executable, "-m", "streamlit", "run", str(root / "cbse_bench_site.py")], check=True, cwd=root)
    else:
        print("\nDone! Launch the dashboard with:\n  streamlit run cbse_bench_site.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
