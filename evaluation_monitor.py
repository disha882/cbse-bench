#!/usr/bin/env python3
"""Dedicated CBSE-Bench evaluation monitor (read-only)."""
from __future__ import annotations
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import terminal_monitor as tm


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="CBSE-Bench evaluation monitor (read-only)")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--iterations", type=int, default=0)
    parser.add_argument("--interval", type=int, default=10)
    args = parser.parse_args(argv)
    args.eval_mode = True
    tm.eval_monitor_main(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
