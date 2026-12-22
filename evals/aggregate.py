"""Root entrypoint for `uv run python -m evals.aggregate`."""

from __future__ import annotations

from backend.evals.aggregate import main

if __name__ == "__main__":
    raise SystemExit(main())
