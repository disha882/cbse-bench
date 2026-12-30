"""Provider-aware benchmark answer-generation entrypoint.

This is a thin alias for ``run_model`` so that the same checkpointed,
resume/retry-capable pipeline can be invoked under a provider-oriented name.
"""

from __future__ import annotations

import run_model as _run_model

from run_model import *  # noqa: F401,F403


def main(argv=None) -> int:
    return _run_model.main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
