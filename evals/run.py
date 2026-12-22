"""Root entrypoint for `uv run python -m evals.run`."""

from __future__ import annotations

from backend.evals.run import main

if __name__ == "__main__":
    raise SystemExit(main())
