"""Reproducible load test and latency profiler for MCP search_restaurants."""

from __future__ import annotations

import asyncio
import os
import socket
import statistics
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import uvicorn
from alembic import command
from alembic.config import Config
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy.orm import sessionmaker

from backend.app.api.clock import get_clock
from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_engine, make_engine
from backend.app.mcp.server import reset_mcp_clock, set_mcp_clock


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def run_mcp_search_load(
    *,
    concurrency: int = 10,
    rounds: int = 5,
) -> dict[str, float | int]:
    tmp = Path(tempfile.mkdtemp(prefix="twiggy_load_"))
    db_url = f"sqlite:///{(tmp / 'load.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    eng = make_engine(db_url)
    fac = sessionmaker(bind=eng, expire_on_commit=False)
    with fac() as s:
        seed_from_dir(s, DEFAULT_DATA_DIR, strict=True)
    eng.dispose()

    prev_db = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = db_url
    get_settings.cache_clear()
    get_engine.cache_clear()

    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    fixed = datetime(2026, 6, 15, 13, 30, tzinfo=ZoneInfo("Asia/Kolkata"))
    app = create_app()
    app.dependency_overrides[get_clock] = lambda: lambda: fixed
    set_mcp_clock(lambda: fixed)

    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()

    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{base}/health", timeout=0.5).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.05)

    try:
        tok = httpx.post(
            f"{base}/api/eval/token",
            json={"diet": "veg", "allergens": ["peanut"], "city": "Hyderabad", "budget": 500},
            timeout=10.0,
        ).json()["token"]

        async def _bench() -> dict[str, float | int]:
            headers = {"Authorization": f"Bearer {tok}"}
            latencies_ms: list[float] = []
            async with (
                httpx.AsyncClient(headers=headers, timeout=20.0) as hc,
                streamable_http_client(f"{base}/mcp", http_client=hc) as (r, w, _),
                ClientSession(r, w) as sess,
            ):
                await sess.initialize()

                async def _one() -> None:
                    t0 = time.perf_counter()
                    res = await sess.call_tool(
                        "search_restaurants",
                        {
                            "query": "biryani",
                            "city": "Hyderabad",
                            "max_price_rupees": 300,
                        },
                    )
                    assert not res.isError
                    latencies_ms.append((time.perf_counter() - t0) * 1000.0)

                t_all = time.perf_counter()
                for _ in range(rounds):
                    await asyncio.gather(*(_one() for _ in range(concurrency)))
                total_s = time.perf_counter() - t_all

            latencies_ms.sort()
            n = len(latencies_ms)
            p50 = statistics.median(latencies_ms)
            p95 = latencies_ms[max(0, int(0.95 * n) - 1)]
            return {
                "requests": n,
                "concurrency": concurrency,
                "p50_ms": round(p50, 2),
                "p95_ms": round(p95, 2),
                "rps": round(n / total_s, 1),
            }

        return asyncio.run(_bench())
    finally:
        srv.should_exit = True
        th.join(timeout=5)
        app.dependency_overrides.clear()
        reset_mcp_clock()
        get_engine().dispose()
        if prev_db is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = prev_db
        get_settings.cache_clear()
        get_engine.cache_clear()


if __name__ == "__main__":
    stats = run_mcp_search_load()
    print(
        f"MCP_SEARCH_LOAD requests={stats['requests']} concurrency={stats['concurrency']} "
        f"p50={stats['p50_ms']}ms p95={stats['p95_ms']}ms rps={stats['rps']}"
    )
