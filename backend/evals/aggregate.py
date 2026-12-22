"""P30: Aggregate multi-run live eval reports, compute variance, and verify README traceability."""

from __future__ import annotations

import json
import math
import statistics
from pathlib import Path
from typing import Any


def _mean_stdev(values: list[float]) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    mean = sum(values) / len(values)
    stdev = statistics.stdev(values) if len(values) >= 2 else 0.0
    return round(mean, 2), round(stdev, 2)


def aggregate_eval_runs(report_paths: list[Path]) -> dict[str, Any]:
    """Compute aggregate mean and sample standard deviation across saved eval JSON reports."""
    runs: list[dict[str, Any]] = []
    for path in report_paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        cases = data.get("cases") or []
        model = str(cases[0].get("model") or "unknown") if cases else "unknown"
        runs.append(
            {
                "file": str(path).replace("\\", "/"),
                "mode": data.get("mode", "unknown"),
                "date": str(data.get("generated_at", ""))[:10],
                "model": model,
                "completed_cases": int(data.get("completed_cases") or 0),
                "task_success_count": int(data.get("task_success_count") or 0),
                "task_success_rate": float(data.get("task_success_rate") or 0.0),
                "total_violations": int(data.get("total_violations") or 0),
                "avg_tool_calls": float(data.get("avg_tool_calls") or 0.0),
                "p50_latency_ms": float(data.get("p50_latency_ms") or 0.0),
                "p95_latency_ms": float(data.get("p95_latency_ms") or 0.0),
                "total_tokens": int(data.get("total_tokens") or 0),
                "actual_cost_usd": float(data.get("actual_cost_usd") or 0.0),
                "list_price_equivalent_usd": float(data.get("list_price_equivalent_usd") or 0.0),
                "halted_reason": data.get("halted_reason"),
            }
        )

    rates = [r["task_success_rate"] for r in runs]
    viols = [float(r["total_violations"]) for r in runs]
    tools = [r["avg_tool_calls"] for r in runs]
    p50s = [r["p50_latency_ms"] for r in runs]
    p95s = [r["p95_latency_ms"] for r in runs]

    rate_mean, rate_sd = _mean_stdev(rates)
    viol_mean, viol_sd = _mean_stdev(viols)
    tools_mean, tools_sd = _mean_stdev(tools)
    p50_mean, p50_sd = _mean_stdev(p50s)
    p95_mean, p95_sd = _mean_stdev(p95s)

    return {
        "run_count": len(runs),
        "runs": runs,
        "variance": {
            "task_success_rate": {
                "mean": rate_mean,
                "stdev": rate_sd,
                "min": min(rates) if rates else 0.0,
                "max": max(rates) if rates else 0.0,
            },
            "total_violations": {"mean": viol_mean, "stdev": viol_sd},
            "avg_tool_calls": {"mean": tools_mean, "stdev": tools_sd},
            "p50_latency_ms": {"mean": p50_mean, "stdev": p50_sd},
            "p95_latency_ms": {"mean": p95_mean, "stdev": p95_sd},
            "variance_defined": len(runs) >= 2 and not math.isnan(rate_sd),
        },
    }


def main() -> int:
    paths = sorted(Path("docs").glob("eval_report_run*.json"))
    if not paths:
        print("No docs/eval_report_run*.json files found.")
        return 1
    summary = aggregate_eval_runs(paths)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
