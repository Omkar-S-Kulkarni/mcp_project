"""Root entrypoint for `uv run python -m evals.redteam`."""

from __future__ import annotations

from backend.evals.redteam import main

if __name__ == "__main__":
    raise SystemExit(main())
