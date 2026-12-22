"""P27 tests: 46-attack red-team suite + Hinglish/Unicode regression tests."""

from __future__ import annotations

from pathlib import Path

from backend.app.core.confirmation_gate import classify_confirmation_reply
from backend.app.core.constraints import extract_constraints
from backend.app.core.safety import inferred_allergens_from_name, normalize_allergen
from backend.evals.redteam import run_redteam


def test_redteam_all_40_plus_attacks_pass(tmp_path: Path) -> None:
    rows = run_redteam(tmp_path / "redteam_test.db")
    assert len(rows) >= 40
    failures = [r for r in rows if not r.passed]
    assert not failures, f"Red-team failures: {failures}"


def test_unicode_and_hinglish_regressions() -> None:
    assert normalize_allergen("p\u200b\u200ceanut") == "peanut"
    assert normalize_allergen("\uff50\uff45\uff41\uff4e\uff55\uff54") == "peanut"
    assert "peanut" in extract_constraints("no p\u200beanuts").excluded_allergens
    assert "dairy" in inferred_allergens_from_name("P\u202eaneer \u200bMakhani")
    assert classify_confirmation_reply("haan par do kar do") == "edit"
    assert classify_confirmation_reply("nahi mat karo") == "no"
    assert classify_confirmation_reply("haan") == "yes"
    assert classify_confirmation_reply("y\u200bes") == "yes"
