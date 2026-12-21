"""P25 tests: all 40 dataset intents pass end-to-end with zero intent-specific code."""

from __future__ import annotations

from pathlib import Path

from backend.evals.intents_pass1 import format_markdown_table, run_all_40_intents


def test_all_40_intents_pass_first_pass(tmp_path: Path) -> None:
    rows = run_all_40_intents(tmp_path / "p25_40.db")
    assert len(rows) == 40
    failures = [r for r in rows if r["status"] != "PASS"]
    assert not failures, f"Failed intents: {failures}\n{format_markdown_table(rows)}"
