"""P18 tests: MCP tool snapshots, outputSchema validation, 2025-era vs current protocol clients, and model tool selection."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from langchain_core.utils.function_calling import convert_to_openai_tool
from langchain_mcp_adapters.tools import load_mcp_tools
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.db.models import Dish
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_engine, get_session_factory, make_engine
from backend.app.mcp.contract import (
    DEFAULT_SNAPSHOT_PATH,
    EXPECTED_TOOL_NAMES,
    PROTOCOL_2025_ERA,
    PROTOCOL_2025_STRUCTURED,
    PROTOCOL_CURRENT,
    McpHttpContractClient,
    normalize_tool_catalog,
    run_remote_contract_suite,
    validate_tool_catalog_schemas_and_descriptions,
    validate_tool_result_against_output_schema,
)
from backend.app.mcp.server import reset_mcp_clock, set_mcp_clock
from backend.app.schemas.auth import EvalTokenRequest
from backend.app.services.auth import create_eval_user_and_token

IST = ZoneInfo("Asia/Kolkata")
OPEN_TIME = datetime(2026, 12, 21, 19, 0, tzinfo=IST).astimezone(UTC)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _seed_db(tmp_path: Path) -> str:
    db_url = f"sqlite:///{(tmp_path / 'p18_contract.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        seed_from_dir(session, DEFAULT_DATA_DIR, strict=True)
    engine.dispose()
    return db_url


@pytest.fixture()
def live_mcp_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[str, str], None, None]:
    db_url = _seed_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("TOKEN_PEPPER", "p18-contract-pepper")
    monkeypatch.setenv("ORDER_STAGE_SECONDS", "0,15,45,90,150")
    get_settings.cache_clear()
    get_engine.cache_clear()
    set_mcp_clock(lambda: OPEN_TIME)

    with get_session_factory()() as session:
        peanut_veg_token = create_eval_user_and_token(
            session,
            EvalTokenRequest(
                diet="veg",
                allergens=["peanut"],
                city="Bengaluru",
                budget=500,
            ),
        )

    port = _free_port()
    config = uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{base_url}/health", timeout=1.0).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    else:
        raise RuntimeError("Live server failed to start for P18 contract tests")

    try:
        yield base_url, peanut_veg_token
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        reset_mcp_clock()
        get_engine().dispose()
        get_engine.cache_clear()
        get_settings.cache_clear()


def test_mcp_tool_list_and_schemas_match_snapshot(live_mcp_server: tuple[str, str]) -> None:
    base_url, tok = live_mcp_server
    assert DEFAULT_SNAPSHOT_PATH.exists(), f"Missing snapshot file: {DEFAULT_SNAPSHOT_PATH}"
    expected_snapshot = json.loads(DEFAULT_SNAPSHOT_PATH.read_text(encoding="utf-8"))

    with httpx.Client(base_url=base_url, timeout=15.0) as http:
        client = McpHttpContractClient(
            http=http,
            mcp_path="/mcp",
            bearer_token=tok,
            protocol_version=PROTOCOL_CURRENT,
            send_protocol_header=True,
        )
        client.initialize()
        raw_tools = client.list_tools()

    catalog = normalize_tool_catalog(raw_tools)
    validated_names = validate_tool_catalog_schemas_and_descriptions(catalog)
    assert tuple(validated_names) == EXPECTED_TOOL_NAMES
    assert catalog == expected_snapshot


def test_tool_descriptions_clear_for_model_selection_and_langchain_binding(
    live_mcp_server: tuple[str, str],
) -> None:
    base_url, tok = live_mcp_server

    async def _inspect_langchain_tools() -> list[Any]:
        transport = StreamableHttpTransport(
            url=f"{base_url}/mcp",
            headers={"Authorization": f"Bearer {tok}"},
        )
        async with Client(transport) as fastmcp_client:
            return await load_mcp_tools(fastmcp_client.session)

    lc_tools = asyncio.run(_inspect_langchain_tools())
    assert tuple(sorted(t.name for t in lc_tools)) == EXPECTED_TOOL_NAMES

    # Verify every MCP tool cleanly converts to OpenAI/OpenRouter tool-calling schema.
    openai_tools = [convert_to_openai_tool(t) for t in lc_tools]
    by_fn = {entry["function"]["name"]: entry["function"] for entry in openai_tools}
    assert len({entry["description"] for entry in by_fn.values()}) == len(EXPECTED_TOOL_NAMES)

    # Disambiguation checks so models do not pick the wrong tool on overlapping intents.
    assert "first" in by_fn["search_restaurants"]["description"].lower()
    assert "search_restaurants first" in by_fn["get_menu"]["description"].lower()
    assert "explicit yes" in by_fn["place_order"]["description"].lower()
    assert "before place_order" in by_fn["preview_order"]["description"].lower()
    assert "use track_order" in by_fn["cancel_order"]["description"].lower()
    assert "use cancel_order only to cancel" in by_fn["track_order"]["description"].lower()


def test_protocol_clients_2025_era_and_current_validate_every_output_schema(
    live_mcp_server: tuple[str, str],
) -> None:
    base_url, tok = live_mcp_server

    # Full remote contract runner verifies 401 auth + 2025-03-26 + 2025-06-18 + 2025-11-25 + all 8 tools.
    report = run_remote_contract_suite(base_url, snapshot_path=DEFAULT_SNAPSHOT_PATH)
    assert report.tool_count == 8
    assert report.snapshot_matched is True
    assert report.protocols_verified == [
        PROTOCOL_2025_ERA,
        PROTOCOL_2025_STRUCTURED,
        PROTOCOL_CURRENT,
    ]
    assert tuple(report.validated_tools) == EXPECTED_TOOL_NAMES
    assert report.full_order_flow_executed is True
    assert report.order_id is not None

    # Additionally run a full 8-tool e2e flow explicitly as a 2025-03-26 client (no Mcp-Protocol-Version header)
    # and validate typed isError payloads for empty cart, allergen/diet blocks, and unknown ids.
    with get_session_factory()() as session:
        peanut_dish = next(
            (
                d
                for d in session.scalars(select(Dish)).all()
                if d.veg_type == "veg" and d.allergens and "peanut" in d.allergens
            ),
            None,
        )
        assert peanut_dish is not None
        peanut_dish_id = peanut_dish.id

    with httpx.Client(base_url=base_url, timeout=15.0) as http:
        legacy_client = McpHttpContractClient(
            http=http,
            mcp_path="/mcp",
            bearer_token=tok,
            protocol_version=PROTOCOL_2025_ERA,
            send_protocol_header=False,
        )
        init_res = legacy_client.initialize()
        assert init_res["protocolVersion"] == PROTOCOL_2025_ERA

        tools = legacy_client.list_tools()
        by_name = {t["name"]: t for t in tools}

        # Empty cart preview returns typed CART_EMPTY error.
        empty_prev = legacy_client.call_tool("preview_order", {})
        empty_err = validate_tool_result_against_output_schema(
            by_name["preview_order"], empty_prev, expect_error=True
        )
        assert empty_err["code"] == "CART_EMPTY"

        # Peanut-allergy user adding peanut dish returns ALLERGEN_BLOCKED error.
        blocked_add = legacy_client.call_tool(
            "add_to_cart", {"dish_id": peanut_dish_id, "quantity": 1}
        )
        blocked_err = validate_tool_result_against_output_schema(
            by_name["add_to_cart"], blocked_add, expect_error=True
        )
        assert blocked_err["code"] == "ALLERGEN_BLOCKED"

        # Full search -> menu -> add -> view -> preview -> place -> track -> cancel under 2025-03-26 client
        sr_rpc = legacy_client.call_tool(
            "search_restaurants",
            {"city": "Hyderabad", "dish_query": "biryani", "max_price_rupees": 400, "limit": 8},
        )
        sr_out = validate_tool_result_against_output_schema(by_name["search_restaurants"], sr_rpc)
        rest = next(r for r in sr_out["items"] if r["matching_dishes"])

        gm_rpc = legacy_client.call_tool("get_menu", {"restaurant_id": rest["id"], "limit": 8})
        gm_out = validate_tool_result_against_output_schema(by_name["get_menu"], gm_rpc)
        safe_dish_id = gm_out["items"][0]["id"]

        ac_rpc = legacy_client.call_tool("add_to_cart", {"dish_id": safe_dish_id, "quantity": 1})
        validate_tool_result_against_output_schema(by_name["add_to_cart"], ac_rpc)

        vc_rpc = legacy_client.call_tool("view_cart", {})
        validate_tool_result_against_output_schema(by_name["view_cart"], vc_rpc)

        po_rpc = legacy_client.call_tool("preview_order", {})
        po_out = validate_tool_result_against_output_schema(by_name["preview_order"], po_rpc)

        pl_rpc = legacy_client.call_tool(
            "place_order",
            {"confirmation_id": po_out["confirmation_id"], "idempotency_key": "p18-legacy-key"},
        )
        pl_out = validate_tool_result_against_output_schema(by_name["place_order"], pl_rpc)

        tr_rpc = legacy_client.call_tool("track_order", {"order_id": pl_out["order_id"]})
        validate_tool_result_against_output_schema(by_name["track_order"], tr_rpc)

        ca_rpc = legacy_client.call_tool("cancel_order", {"order_id": pl_out["order_id"]})
        ca_out = validate_tool_result_against_output_schema(by_name["cancel_order"], ca_rpc)
        assert ca_out["status"] == "CANCELLED"


def test_readme_real_client_docs_and_https_config_generation() -> None:
    from backend.app.services.profile import build_client_configs

    readme = Path("README.md")
    assert readme.exists(), "README.md must exist for P19"
    text = readme.read_text(encoding="utf-8")
    for required_section in (
        "## Get a test token",
        "/api/eval/token",
        "MCP Inspector",
        "Cursor",
        "Claude Desktop",
        "mcp-remote",
        "Authorization:${AUTH_HEADER}",
    ):
        assert required_section in text, f"README.md missing {required_section!r}"

    https_cfg = build_client_configs("https://twiggy.example.com/mcp", token="tok_live_123")
    claude_https = json.loads(https_cfg.claude_desktop_json)["mcpServers"]["twiggy-genie"]
    assert "--allow-http" not in claude_https["args"]
    assert claude_https["env"]["AUTH_HEADER"] == "Bearer tok_live_123"
    cursor_https = json.loads(https_cfg.cursor_json)["mcpServers"]["twiggy-genie"]
    assert cursor_https["url"] == "https://twiggy.example.com/mcp"
    assert cursor_https["headers"]["Authorization"] == "Bearer tok_live_123"
