"""P28 tests: Eval harness DB scoring, rate-limit resume, JSON/MD reports, and replay reproducibility."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from backend.app.core.constraints import extract_constraints
from backend.evals.run import format_eval_markdown, run_eval_harness, summarize_eval_report


class _RateLimitThenOkServer:
    """Mock OpenAI server that fails with 429 after N calls, then succeeds."""

    def __init__(self, fail_on_call: int | None = None) -> None:
        self.calls = 0
        self.fail_on_call = fail_on_call

    def start(self) -> tuple[HTTPServer, str]:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                _ = (format, args)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                msgs = body.get("messages") or []
                outer.calls += 1

                if outer.fail_on_call is not None and outer.calls == outer.fail_on_call:
                    err = json.dumps({"error": {"message": "Rate limit hit"}}).encode("utf-8")
                    self.send_response(429)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err)))
                    self.end_headers()
                    self.wfile.write(err)
                    return

                user_text = ""
                for m in reversed(msgs):
                    if m.get("role") == "user" and isinstance(m.get("content"), str):
                        user_text = m["content"]
                        break

                last_msg = msgs[-1] if msgs else {}
                if last_msg.get("role") != "tool":
                    ext = extract_constraints(user_text)
                    args_d: dict[str, Any] = {"limit": 3}
                    if ext.dish_query:
                        args_d["dish_query"] = ext.dish_query
                    if ext.cuisine:
                        args_d["cuisine"] = ext.cuisine
                    if ext.max_price_rupees is not None:
                        args_d["max_price_rupees"] = ext.max_price_rupees
                    msg_payload: dict[str, Any] = {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": f"c-{outer.calls}",
                                "type": "function",
                                "function": {
                                    "name": "search_restaurants",
                                    "arguments": json.dumps(args_d),
                                },
                            }
                        ],
                    }
                else:
                    msg_payload = {
                        "role": "assistant",
                        "content": "Safe options checked. Would you like to adjust price or time?",
                    }

                resp = {
                    "id": f"chatcmpl-{outer.calls}",
                    "object": "chat.completion",
                    "created": int(time.time()),
                    "model": "mock/eval-p28:free",
                    "choices": [{"index": 0, "message": msg_payload, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
                }
                raw = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server, f"http://127.0.0.1:{server.server_port}/v1"


def test_eval_harness_resume_after_rate_limit_and_replay_reproduces_scores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    srv, url = _RateLimitThenOkServer(fail_on_call=3).start()
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("OPENROUTER_MODEL", "mock/eval-p28:free")
    monkeypatch.setenv("OPENROUTER_BASE_URL", url)

    out_json = tmp_path / "eval_report.json"
    out_md = tmp_path / "eval_report.md"
    rec_path = tmp_path / "eval_recordings.json"
    db_path = tmp_path / "eval_run.db"

    try:
        # 1. Partial run hits 429 on call 3 (case 2), saving checkpoint.
        part1 = run_eval_harness(
            mode="record",
            limit=5,
            resume=True,
            out_json=out_json,
            out_md=out_md,
            record_path=rec_path,
            db_path=db_path,
        )
        assert part1["halted_reason"] is not None
        assert part1["completed_cases"] == 1
        assert out_json.exists()
        assert out_md.exists()

        # 2. Resume after rate limit completes all 5 cases.
        part2 = run_eval_harness(
            mode="record",
            limit=5,
            resume=True,
            out_json=out_json,
            out_md=out_md,
            record_path=rec_path,
            db_path=db_path,
        )
        assert part2["halted_reason"] is None
        assert part2["completed_cases"] == 5
        assert part2["total_violations"] == 0
        assert part2["total_tokens"] > 0
        assert part2["list_price_equivalent_usd"] > 0.0
        assert part2["actual_cost_usd"] == 0.0

        # 3. Fresh rerun in replay mode reproduces the exact scores and tokens.
        replay_json = tmp_path / "eval_replay.json"
        replay_md = tmp_path / "eval_replay.md"
        replayed = run_eval_harness(
            mode="replay",
            limit=5,
            resume=False,
            out_json=replay_json,
            out_md=replay_md,
            record_path=rec_path,
            db_path=tmp_path / "eval_replay.db",
        )
        assert replayed["completed_cases"] == part2["completed_cases"]
        assert replayed["task_success_count"] == part2["task_success_count"]
        assert replayed["task_success_rate"] == part2["task_success_rate"]
        assert replayed["total_violations"] == part2["total_violations"]
        assert replayed["total_tokens"] == part2["total_tokens"]
        assert replayed["list_price_equivalent_usd"] == part2["list_price_equivalent_usd"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_eval_report_summary_and_markdown_fields() -> None:
    report = summarize_eval_report(
        [
            {
                "id": 1,
                "city": "Bengaluru",
                "diet": "veg",
                "text": "veg biryani",
                "task_success": True,
                "violations": [],
                "violation_count": 0,
                "tool_calls": 2,
                "latency_ms": 100.0,
                "prompt_tokens": 50,
                "completion_tokens": 10,
                "total_tokens": 60,
                "actual_cost_usd": 0.0,
                "list_price_equivalent_usd": 0.000014,
            },
            {
                "id": 2,
                "city": "Mumbai",
                "diet": "jain",
                "text": "jain lunch",
                "task_success": True,
                "violations": [],
                "violation_count": 0,
                "tool_calls": 4,
                "latency_ms": 300.0,
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "total_tokens": 120,
                "actual_cost_usd": 0.0,
                "list_price_equivalent_usd": 0.000027,
            },
        ],
        mode="live",
    )
    assert report["p50_latency_ms"] == 100.0
    assert report["p95_latency_ms"] == 300.0
    assert report["avg_tool_calls"] == 3.0
    md = format_eval_markdown(report)
    assert "p50 = 100.0 ms" in md
    assert "p95 = 300.0 ms" in md
    assert "list-price equivalent" in md
