"""MCP contract snapshot exporter, schema validator, and multi-protocol HTTP verifier."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from jsonschema import Draft202012Validator

EXPECTED_TOOL_NAMES: tuple[str, ...] = (
    "add_to_cart",
    "cancel_order",
    "get_menu",
    "place_order",
    "preview_order",
    "search_restaurants",
    "track_order",
    "view_cart",
)

PROTOCOL_2025_ERA = "2025-03-26"
PROTOCOL_2025_STRUCTURED = "2025-06-18"
PROTOCOL_CURRENT = "2025-11-25"

DEFAULT_SNAPSHOT_PATH = Path("backend/tests/snapshots/mcp_contract_snapshot.json")

_DISAMBIGUATION_RULES: dict[str, tuple[str, ...]] = {
    "search_restaurants": ("first", "get_menu", "eta", "price"),
    "get_menu": ("restaurant_id", "search_restaurants"),
    "add_to_cart": ("dish_id", "one-restaurant", "cart_restaurant_conflict"),
    "view_cart": ("read-only", "preview_order"),
    "preview_order": ("confirmation_id", "place_order", "yes"),
    "place_order": ("confirmation_id", "preview_order", "2,000"),
    "track_order": ("order_id", "cancel_order"),
    "cancel_order": ("placed", "accepted", "track_order"),
}


def _parse_mcp_rpc_response(resp: httpx.Response) -> dict[str, Any]:
    """Extract JSON-RPC payload from either application/json or text/event-stream responses."""
    raw = resp.text.strip()
    if raw.startswith("{"):
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    for line in resp.text.splitlines():
        stripped = line.strip()
        if stripped.startswith("data:"):
            candidate = stripped.removeprefix("data:").strip()
            if candidate.startswith("{"):
                parsed = json.loads(candidate)
                if isinstance(parsed, dict):
                    return parsed
    raise AssertionError(
        f"Unable to parse MCP JSON-RPC payload (status={resp.status_code}): {raw[:300]}"
    )


def normalize_tool_definition(tool: dict[str, Any]) -> dict[str, Any]:
    """Normalize a tools/list entry for deterministic contract snapshotting."""
    raw_ann = tool.get("annotations")
    annotations: dict[str, Any] = {}
    if isinstance(raw_ann, dict):
        for key in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"):
            if key in raw_ann and raw_ann[key] is not None:
                annotations[key] = bool(raw_ann[key])

    return {
        "name": str(tool["name"]),
        "description": str(tool.get("description") or ""),
        "annotations": annotations,
        "inputSchema": tool.get("inputSchema") or {},
        "outputSchema": tool.get("outputSchema") or {},
    }


def normalize_tool_catalog(tools: list[dict[str, Any]]) -> dict[str, Any]:
    """Build deterministic snapshot object sorted by tool name."""
    normalized = sorted(
        (normalize_tool_definition(t) for t in tools),
        key=lambda item: item["name"],
    )
    return {
        "schema_version": 1,
        "tool_count": len(normalized),
        "tools": normalized,
    }


def validate_tool_catalog_schemas_and_descriptions(catalog: dict[str, Any]) -> list[str]:
    """Assert valid JSON Schemas, annotations, parameter docs, and model-disambiguation guidance."""
    tools_list = catalog.get("tools")
    if not isinstance(tools_list, list):
        raise AssertionError("Catalog 'tools' must be a list")

    by_name = {t["name"]: t for t in tools_list}
    if tuple(sorted(by_name.keys())) != EXPECTED_TOOL_NAMES:
        raise AssertionError(
            f"Expected exact tools {EXPECTED_TOOL_NAMES}, got {tuple(sorted(by_name.keys()))}"
        )

    validated_names: list[str] = []
    for name in EXPECTED_TOOL_NAMES:
        tool = by_name[name]
        desc = tool["description"]
        if len(desc.strip()) < 40:
            raise AssertionError(
                f"Tool '{name}' description is too short to guide a model: {desc!r}"
            )

        lowered_desc = desc.lower()
        for required_kw in _DISAMBIGUATION_RULES[name]:
            if required_kw not in lowered_desc:
                raise AssertionError(
                    f"Tool '{name}' description missing disambiguation term {required_kw!r}: {desc!r}"
                )

        input_schema = tool["inputSchema"]
        output_schema = tool["outputSchema"]
        if not isinstance(input_schema, dict) or input_schema.get("type") != "object":
            raise AssertionError(f"Tool '{name}' inputSchema must be JSON Schema object")
        if not isinstance(output_schema, dict) or output_schema.get("type") != "object":
            raise AssertionError(f"Tool '{name}' outputSchema must be JSON Schema object")

        Draft202012Validator.check_schema(input_schema)
        Draft202012Validator.check_schema(output_schema)

        props = input_schema.get("properties")
        if isinstance(props, dict):
            for prop_name, prop_schema in props.items():
                if (
                    not isinstance(prop_schema, dict)
                    or not str(prop_schema.get("description") or "").strip()
                ):
                    raise AssertionError(
                        f"Tool '{name}' parameter '{prop_name}' must carry a clear schema description"
                    )

        ann = tool.get("annotations") or {}
        for hint in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"):
            if hint not in ann or not isinstance(ann[hint], bool):
                raise AssertionError(f"Tool '{name}' missing boolean annotation '{hint}'")

        if (
            name in ("search_restaurants", "get_menu", "view_cart")
            and ann["readOnlyHint"] is not True
        ):
            raise AssertionError(f"Read-only tool '{name}' must have readOnlyHint=True")
        if name in ("place_order", "cancel_order") and ann["destructiveHint"] is not True:
            raise AssertionError(f"Mutating tool '{name}' must have destructiveHint=True")

        validated_names.append(name)

    return validated_names


def validate_tool_result_against_output_schema(
    tool_def: dict[str, Any],
    rpc_response: dict[str, Any],
    *,
    expect_error: bool = False,
) -> dict[str, Any]:
    """Validate a JSON-RPC tools/call response against the tool's live outputSchema."""
    if "error" in rpc_response and rpc_response["error"] is not None:
        raise AssertionError(
            f"Expected tool result, got JSON-RPC protocol error: {rpc_response['error']}"
        )

    result = rpc_response.get("result")
    if not isinstance(result, dict):
        raise AssertionError(f"Missing 'result' in MCP response: {rpc_response}")

    is_error = bool(result.get("isError", False))
    content = result.get("content")
    if not isinstance(content, list) or not content:
        raise AssertionError(f"Tool '{tool_def['name']}' missing non-empty content list: {result}")
    first_block = content[0]
    if not isinstance(first_block, dict) or first_block.get("type") != "text":
        raise AssertionError(f"Expected text content block, got {first_block!r}")
    text_body = first_block.get("text")
    if not isinstance(text_body, str) or not text_body.strip():
        raise AssertionError(f"Expected non-empty text payload in content[0]: {first_block!r}")

    if expect_error:
        if not is_error:
            raise AssertionError(
                f"Expected isError=True for '{tool_def['name']}', got success: {result}"
            )
        err_obj = json.loads(text_body)
        if not isinstance(err_obj, dict) or not err_obj.get("code") or not err_obj.get("message"):
            raise AssertionError(f"Typed error payload missing code/message: {err_obj!r}")
        return err_obj

    if is_error:
        raise AssertionError(f"Tool '{tool_def['name']}' unexpectedly returned error: {text_body}")

    structured = result.get("structuredContent")
    if not isinstance(structured, dict):
        raise AssertionError(
            f"Tool '{tool_def['name']}' missing structuredContent dict for outputSchema check: {result}"
        )

    validator = Draft202012Validator(tool_def["outputSchema"])
    errors = sorted(validator.iter_errors(structured), key=lambda e: list(e.path))
    if errors:
        formatted = "; ".join(f"{list(err.path)}: {err.message}" for err in errors[:5])
        raise AssertionError(
            f"structuredContent for '{tool_def['name']}' failed outputSchema validation: {formatted}"
        )

    # Ensure 2024/2025-03-26 text-only clients receive matching JSON in content[0].text too.
    text_parsed = json.loads(text_body)
    if text_parsed != structured:
        raise AssertionError(
            f"content[0].text JSON does not match structuredContent for '{tool_def['name']}'"
        )
    return structured


class McpHttpContractClient:
    """Minimal Streamable HTTP JSON-RPC 2.0 client supporting 2025-era and current versions."""

    def __init__(
        self,
        *,
        http: httpx.Client,
        mcp_path: str,
        bearer_token: str,
        protocol_version: str,
        send_protocol_header: bool,
    ) -> None:
        self._http = http
        self._mcp_path = mcp_path
        self._bearer_token = bearer_token
        self.protocol_version = protocol_version
        self._send_protocol_header = send_protocol_header
        self._session_id: str | None = None
        self._rpc_id = 0
        self.negotiated_version: str | None = None

    def _headers(self, *, include_protocol_header: bool) -> dict[str, str]:
        hdrs = {
            "Authorization": f"Bearer {self._bearer_token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if self._session_id:
            hdrs["Mcp-Session-Id"] = self._session_id
        if include_protocol_header and self._send_protocol_header:
            hdrs["Mcp-Protocol-Version"] = self.negotiated_version or self.protocol_version
        return hdrs

    def initialize(self) -> dict[str, Any]:
        self._rpc_id += 1
        resp = self._http.post(
            self._mcp_path,
            headers=self._headers(include_protocol_header=False),
            json={
                "jsonrpc": "2.0",
                "id": self._rpc_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": self.protocol_version,
                    "capabilities": {},
                    "clientInfo": {"name": f"contract-{self.protocol_version}", "version": "1.0"},
                },
            },
        )
        if resp.status_code != 200:
            raise AssertionError(
                f"initialize ({self.protocol_version}) failed with {resp.status_code}: {resp.text[:300]}"
            )
        sid = resp.headers.get("Mcp-Session-Id")
        if sid:
            self._session_id = sid
        rpc = _parse_mcp_rpc_response(resp)
        result = rpc.get("result")
        if not isinstance(result, dict):
            raise AssertionError(f"Invalid initialize result: {rpc}")
        self.negotiated_version = str(result.get("protocolVersion") or "")
        if self.negotiated_version != self.protocol_version:
            raise AssertionError(
                f"Requested protocolVersion={self.protocol_version}, server negotiated={self.negotiated_version}"
            )
        # Send notifications/initialized per MCP handshake lifecycle
        notif_resp = self._http.post(
            self._mcp_path,
            headers=self._headers(include_protocol_header=True),
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
        if notif_resp.status_code not in (200, 202, 204):
            raise AssertionError(
                f"notifications/initialized unexpected HTTP {notif_resp.status_code}: {notif_resp.text[:200]}"
            )
        return result

    def list_tools(self) -> list[dict[str, Any]]:
        self._rpc_id += 1
        resp = self._http.post(
            self._mcp_path,
            headers=self._headers(include_protocol_header=True),
            json={"jsonrpc": "2.0", "id": self._rpc_id, "method": "tools/list", "params": {}},
        )
        if resp.status_code != 200:
            raise AssertionError(f"tools/list failed with {resp.status_code}: {resp.text[:300]}")
        rpc = _parse_mcp_rpc_response(resp)
        tools = rpc.get("result", {}).get("tools")
        if not isinstance(tools, list):
            raise AssertionError(f"Invalid tools/list response: {rpc}")
        return tools

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self._rpc_id += 1
        resp = self._http.post(
            self._mcp_path,
            headers=self._headers(include_protocol_header=True),
            json={
                "jsonrpc": "2.0",
                "id": self._rpc_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
        )
        if resp.status_code != 200:
            raise AssertionError(
                f"tools/call {name} returned HTTP {resp.status_code}: {resp.text[:300]}"
            )
        return _parse_mcp_rpc_response(resp)


@dataclass
class ContractSuiteReport:
    target: str
    tool_count: int
    snapshot_matched: bool
    protocols_verified: list[str] = field(default_factory=list)
    validated_tools: list[str] = field(default_factory=list)
    error_tools_verified: list[str] = field(default_factory=list)
    full_order_flow_executed: bool = False
    order_id: str | None = None
    notes: list[str] = field(default_factory=list)


def _find_open_dish_via_mcp(
    client: McpHttpContractClient,
    tools_by_name: dict[str, dict[str, Any]],
) -> tuple[str, str] | None:
    for city in ("Bengaluru", "Hyderabad", "Mumbai", "Delhi", "Chennai", "Pune"):
        sr_rpc = client.call_tool(
            "search_restaurants",
            {"city": city, "max_price_rupees": 500, "limit": 8, "offset": 0},
        )
        sr_out = validate_tool_result_against_output_schema(
            tools_by_name["search_restaurants"], sr_rpc
        )
        for rest in sr_out.get("items", []):
            if rest.get("is_open_now") and rest.get("matching_dishes"):
                return str(rest["id"]), str(rest["matching_dishes"][0]["id"])
    return None


def run_contract_suite_with_http(
    http: httpx.Client,
    *,
    target_label: str,
    snapshot_path: Path = DEFAULT_SNAPSHOT_PATH,
    require_open_order_flow: bool = True,
) -> ContractSuiteReport:
    """Execute full MCP contract verification over an httpx.Client targeting /api/eval/token & /mcp."""
    if not snapshot_path.exists():
        raise AssertionError(
            f"Missing MCP contract snapshot at {snapshot_path}. Run "
            "'uv run python -m backend.app.mcp.contract --write-snapshot' first."
        )
    expected_snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))

    # 1. Missing/invalid bearer token must fail with 401 directly (no redirect).
    unauth = http.post(
        "/mcp",
        headers={
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )
    if unauth.status_code != 401:
        raise AssertionError(
            f"Expected 401 for missing bearer token on /mcp, got {unauth.status_code}"
        )

    bad_auth = http.post(
        "/mcp",
        headers={
            "Authorization": "Bearer invalid-contract-token",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )
    if bad_auth.status_code != 401:
        raise AssertionError(
            f"Expected 401 for invalid bearer token on /mcp, got {bad_auth.status_code}"
        )

    # 2. Mint an isolated eval user token via the public eval contract endpoint.
    tok_resp = http.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
    )
    if tok_resp.status_code != 200:
        raise AssertionError(
            f"POST /api/eval/token failed ({tok_resp.status_code}): {tok_resp.text}"
        )
    token = str(tok_resp.json()["token"])

    report = ContractSuiteReport(
        target=target_label,
        tool_count=0,
        snapshot_matched=False,
    )

    # 3. Verify 2025-era (without Mcp-Protocol-Version header), 2025-06-18, and 2025-11-25 clients.
    protocol_configs = (
        (PROTOCOL_2025_ERA, False),
        (PROTOCOL_2025_STRUCTURED, True),
        (PROTOCOL_CURRENT, True),
    )

    tools_by_name: dict[str, dict[str, Any]] = {}
    for proto_ver, send_hdr in protocol_configs:
        client = McpHttpContractClient(
            http=http,
            mcp_path="/mcp",
            bearer_token=token,
            protocol_version=proto_ver,
            send_protocol_header=send_hdr,
        )
        client.initialize()
        raw_tools = client.list_tools()
        catalog = normalize_tool_catalog(raw_tools)
        validate_tool_catalog_schemas_and_descriptions(catalog)
        if catalog != expected_snapshot:
            raise AssertionError(
                f"Live tools/list schema snapshot mismatch under protocol {proto_ver}! "
                f"Re-verify intentional changes or update {snapshot_path}."
            )
        report.tool_count = catalog["tool_count"]
        report.snapshot_matched = True
        report.protocols_verified.append(proto_ver)

        # Call read-only search + view_cart under EACH protocol version and validate outputSchema.
        tools_by_name = {t["name"]: t for t in raw_tools}
        sr_rpc = client.call_tool(
            "search_restaurants", {"city": "Bengaluru", "limit": 5, "offset": 0}
        )
        validate_tool_result_against_output_schema(tools_by_name["search_restaurants"], sr_rpc)

        vc_rpc = client.call_tool("view_cart", {})
        validate_tool_result_against_output_schema(tools_by_name["view_cart"], vc_rpc)

    # 4. Run complete 8-tool lifecycle + typed errors using the current protocol client.
    current_client = McpHttpContractClient(
        http=http,
        mcp_path="/mcp",
        bearer_token=token,
        protocol_version=PROTOCOL_CURRENT,
        send_protocol_header=True,
    )
    current_client.initialize()

    validated_tools: set[str] = {"search_restaurants", "view_cart"}
    error_tools: set[str] = set()

    # Fake confirmation_id always exercises place_order typed error even outside opening hours.
    fake_place = current_client.call_tool("place_order", {"confirmation_id": "fake-contract-id"})
    err_place = validate_tool_result_against_output_schema(
        tools_by_name["place_order"], fake_place, expect_error=True
    )
    if err_place["code"] != "CONFIRMATION_INVALID":
        raise AssertionError(f"Expected CONFIRMATION_INVALID, got {err_place}")
    error_tools.add("place_order")

    # Fake restaurant id on get_menu exercises NOT_FOUND typed error.
    fake_menu = current_client.call_tool("get_menu", {"restaurant_id": "R999999"})
    err_menu = validate_tool_result_against_output_schema(
        tools_by_name["get_menu"], fake_menu, expect_error=True
    )
    if err_menu["code"] != "NOT_FOUND":
        raise AssertionError(f"Expected NOT_FOUND, got {err_menu}")
    error_tools.add("get_menu")

    picked = _find_open_dish_via_mcp(current_client, tools_by_name)
    if picked is None:
        if require_open_order_flow:
            raise AssertionError("No open restaurants found during contract order flow")
        # Outside IST open hours (02:00-10:00 IST), still exercise typed errors on remaining tools.
        for tool_name, args in (
            ("add_to_cart", {"dish_id": "D999999", "quantity": 1}),
            ("preview_order", {}),
            ("track_order", {"order_id": "missing-order"}),
            ("cancel_order", {"order_id": "missing-order"}),
        ):
            err_rpc = current_client.call_tool(tool_name, args)
            validate_tool_result_against_output_schema(
                tools_by_name[tool_name], err_rpc, expect_error=True
            )
            error_tools.add(tool_name)
        report.notes.append(
            "All seeded restaurants currently closed in IST; validated schema + typed errors."
        )
    else:
        rest_id, dish_id = picked

        gm_rpc = current_client.call_tool(
            "get_menu", {"restaurant_id": rest_id, "limit": 8, "offset": 0}
        )
        gm_out = validate_tool_result_against_output_schema(tools_by_name["get_menu"], gm_rpc)
        if gm_out["items"]:
            dish_id = str(gm_out["items"][0]["id"])
        validated_tools.add("get_menu")

        ac_rpc = current_client.call_tool("add_to_cart", {"dish_id": dish_id, "quantity": 1})
        validate_tool_result_against_output_schema(tools_by_name["add_to_cart"], ac_rpc)
        validated_tools.add("add_to_cart")

        vc2_rpc = current_client.call_tool("view_cart", {})
        validate_tool_result_against_output_schema(tools_by_name["view_cart"], vc2_rpc)

        po_rpc = current_client.call_tool("preview_order", {})
        po_out = validate_tool_result_against_output_schema(tools_by_name["preview_order"], po_rpc)
        validated_tools.add("preview_order")
        confirmation_id = str(po_out["confirmation_id"])

        place_rpc = current_client.call_tool(
            "place_order",
            {
                "confirmation_id": confirmation_id,
                "confirm_high_value": bool(po_out.get("requires_high_value_confirm", False)),
            },
        )
        place_out = validate_tool_result_against_output_schema(
            tools_by_name["place_order"], place_rpc
        )
        validated_tools.add("place_order")
        order_id = str(place_out["order_id"])
        report.order_id = order_id

        tr_rpc = current_client.call_tool("track_order", {"order_id": order_id})
        validate_tool_result_against_output_schema(tools_by_name["track_order"], tr_rpc)
        validated_tools.add("track_order")

        ca_rpc = current_client.call_tool(
            "cancel_order", {"order_id": order_id, "reason": "MCP contract check"}
        )
        validate_tool_result_against_output_schema(tools_by_name["cancel_order"], ca_rpc)
        validated_tools.add("cancel_order")

        ca_repeat = current_client.call_tool("cancel_order", {"order_id": order_id})
        ca_repeat_out = validate_tool_result_against_output_schema(
            tools_by_name["cancel_order"], ca_repeat
        )
        if ca_repeat_out["status"] != "CANCELLED":
            raise AssertionError("Idempotent repeat cancel_order did not preserve CANCELLED")

        report.full_order_flow_executed = True

    report.validated_tools = sorted(validated_tools)
    report.error_tools_verified = sorted(error_tools)
    return report


def run_remote_contract_suite(
    base_url: str,
    *,
    snapshot_path: Path = DEFAULT_SNAPSHOT_PATH,
    timeout_seconds: float = 60.0,
) -> ContractSuiteReport:
    """Run the full MCP contract suite against a live HTTP/HTTPS base URL (local or deployed)."""
    normalized_url = base_url.strip().rstrip("/")
    with httpx.Client(base_url=normalized_url, timeout=timeout_seconds) as http:
        health = http.get("/health")
        if health.status_code != 200:
            raise AssertionError(
                f"Target {normalized_url}/health returned {health.status_code}: {health.text}"
            )
        return run_contract_suite_with_http(
            http,
            target_label=normalized_url,
            snapshot_path=snapshot_path,
            require_open_order_flow=False,
        )


def fetch_local_tool_catalog() -> dict[str, Any]:
    """Introspect the in-process FastMCP server directly over HTTP TestClient to build snapshot."""
    from fastapi.testclient import TestClient

    from backend.app.api.main import create_app

    app = create_app()
    with TestClient(app) as client:
        tok_resp = client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
        )
        tok_resp.raise_for_status()
        tok = tok_resp.json()["token"]
        mcp_client = McpHttpContractClient(
            http=client,  # type: ignore[arg-type]
            mcp_path="/mcp",
            bearer_token=tok,
            protocol_version=PROTOCOL_CURRENT,
            send_protocol_header=True,
        )
        mcp_client.initialize()
        raw_tools = mcp_client.list_tools()
        return normalize_tool_catalog(raw_tools)


def main() -> int:
    parser = argparse.ArgumentParser(description="Export, verify, or run MCP contract tests.")
    parser.add_argument(
        "--snapshot",
        type=Path,
        default=DEFAULT_SNAPSHOT_PATH,
        help="Path to the checked-in tool snapshot JSON.",
    )
    parser.add_argument(
        "--write-snapshot",
        action="store_true",
        help="Write/refresh the MCP tool snapshot from the live FastMCP schema.",
    )
    parser.add_argument(
        "--check-snapshot",
        action="store_true",
        help="Check that the checked-in snapshot matches the live FastMCP server.",
    )
    parser.add_argument(
        "--base-url",
        type=str,
        default="",
        help="Run the full remote HTTP MCP contract suite against this base URL (e.g. https://...).",
    )
    args = parser.parse_args()

    if args.write_snapshot:
        catalog = fetch_local_tool_catalog()
        validate_tool_catalog_schemas_and_descriptions(catalog)
        args.snapshot.parent.mkdir(parents=True, exist_ok=True)
        args.snapshot.write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote MCP tool snapshot ({catalog['tool_count']} tools) to {args.snapshot}")
        return 0

    if args.check_snapshot:
        catalog = fetch_local_tool_catalog()
        validate_tool_catalog_schemas_and_descriptions(catalog)
        existing = json.loads(args.snapshot.read_text(encoding="utf-8"))
        if catalog != existing:
            print(f"MCP tool snapshot out of date: {args.snapshot}")
            return 1
        print(f"MCP tool snapshot is up to date ({catalog['tool_count']} tools): {args.snapshot}")
        return 0

    if args.base_url.strip():
        report = run_remote_contract_suite(args.base_url, snapshot_path=args.snapshot)
        print(json.dumps(report.__dict__, indent=2))
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
