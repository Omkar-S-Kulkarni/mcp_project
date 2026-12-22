"""P30 tests: verify every README eval number traces to a saved JSON report and variance math."""

from __future__ import annotations

import json
import re
from pathlib import Path

from backend.evals.aggregate import aggregate_eval_runs


def test_every_readme_eval_number_traces_to_saved_report() -> None:
    readme = Path("README.md").read_text(encoding="utf-8")
    assert "## Eval Results (Honest Numbers)" in readme

    table_rows = [
        line.strip()
        for line in readme.splitlines()
        if line.strip().startswith("| Run 1 |") or line.strip().startswith("| Replay 1 |")
    ]
    assert len(table_rows) == 2

    for row in table_rows:
        cells = [c.strip() for c in row.strip("|").split("|")]
        # | Run | Date | Model | Mode | Cases | Task Success | Violations | Avg Tools | p50 | p95 | Tokens | Cost | Source |
        assert len(cells) == 13
        (
            date_str,
            model_cell,
            _mode,
            cases_cell,
            success_cell,
            viol_cell,
            avg_tools_cell,
            p50_cell,
            p95_cell,
            tokens_cell,
            cost_cell,
            source_cell,
        ) = cells[1:]

        match = re.search(r"\((docs/[^)]+\.json)\)", source_cell)
        assert match is not None, f"Missing saved JSON link in row: {row}"
        report_path = Path(match.group(1))
        assert report_path.exists(), f"Saved report missing: {report_path}"

        data = json.loads(report_path.read_text(encoding="utf-8"))
        saved_date = str(data["generated_at"])[:10]
        saved_model = str(data["cases"][0]["model"])

        assert date_str == saved_date
        assert saved_model in model_cell
        assert cases_cell == f"{data['completed_cases']}/40"
        assert (
            success_cell
            == f"{data['task_success_count']}/{data['completed_cases']} ({data['task_success_rate']}%)"
        )
        assert int(viol_cell) == int(data["total_violations"])
        assert float(avg_tools_cell) == float(data["avg_tool_calls"])
        assert p50_cell == f"{data['p50_latency_ms']} ms"
        assert p95_cell == f"{data['p95_latency_ms']} ms"
        assert int(tokens_cell) == int(data["total_tokens"])
        expected_cost = (
            f"\\${data['actual_cost_usd']:.6f} / \\${data['list_price_equivalent_usd']:.6f}"
        )
        assert cost_cell == expected_cost


def test_aggregate_eval_runs_computes_mean_and_variance(tmp_path: Path) -> None:
    r1 = tmp_path / "run1.json"
    r2 = tmp_path / "run2.json"
    r3 = tmp_path / "run3.json"
    for path, rate, p50, tools in [
        (r1, 90.0, 1000.0, 2.0),
        (r2, 95.0, 1200.0, 2.5),
        (r3, 100.0, 1400.0, 3.0),
    ]:
        path.write_text(
            json.dumps(
                {
                    "mode": "live",
                    "generated_at": "2026-12-22T06:00:00+00:00",
                    "completed_cases": 40,
                    "task_success_count": int(rate * 0.4),
                    "task_success_rate": rate,
                    "total_violations": 0,
                    "avg_tool_calls": tools,
                    "p50_latency_ms": p50,
                    "p95_latency_ms": p50 * 2,
                    "total_tokens": 1000,
                    "actual_cost_usd": 0.0,
                    "list_price_equivalent_usd": 0.001,
                    "cases": [{"model": "test/model:free"}],
                }
            ),
            encoding="utf-8",
        )

    agg = aggregate_eval_runs([r1, r2, r3])
    assert agg["run_count"] == 3
    assert agg["variance"]["variance_defined"] is True
    assert agg["variance"]["task_success_rate"]["mean"] == 95.0
    assert agg["variance"]["task_success_rate"]["stdev"] == 5.0
    assert agg["variance"]["p50_latency_ms"]["mean"] == 1200.0
    assert agg["variance"]["p50_latency_ms"]["stdev"] == 200.0
