"""P17 tests: data model FKs/constraints, transaction rollback, N+1 prevention, unified errors, request IDs, structured logs, and schema diagram."""

from __future__ import annotations

import json
import logging
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend.app.api.auth import CSRF_COOKIE_NAME, SESSION_COOKIE_NAME
from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.core.logging_utils import (
    reset_request_id,
    reset_user_id,
    set_request_id,
    set_user_id,
)
from backend.app.db.models import (
    Base,
    CartItem,
    Confirmation,
    Dish,
    Order,
    OrderEvent,
    OrderItem,
    Profile,
    Restaurant,
    User,
)
from backend.app.db.schema_diagram import render_schema_markdown
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_db, get_engine, get_session_factory, make_engine
from backend.app.observability import StructuredJsonFormatter
from backend.app.schemas.auth import EvalTokenRequest
from backend.app.services.auth import create_eval_user_and_token, resolve_user_from_token
from backend.app.services.orders import list_orders
from backend.app.services.restaurants import list_restaurants


@pytest.fixture()
def seeded_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[Engine, str], None, None]:
    db_file = tmp_path / "p17.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("TOKEN_PEPPER", "p17-test-pepper-secret")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-testsecret987654321")
    get_settings.cache_clear()
    get_engine.cache_clear()

    engine = make_engine(db_url)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        seed_from_dir(session, DEFAULT_DATA_DIR, strict=True)
    try:
        yield engine, db_url
    finally:
        engine.dispose()
        get_engine().dispose()
        get_engine.cache_clear()
        get_settings.cache_clear()


def _make_confirmation(
    session: Session, *, confirmation_id: str, user_id: str, amount_paise: int
) -> Confirmation:
    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    conf = Confirmation(
        id=confirmation_id,
        user_id=user_id,
        cart_hash=f"hash-{confirmation_id}",
        total_paise=amount_paise,
        requires_high_value_confirm=False,
        idempotency_key=f"idem-{confirmation_id}",
        expires_at=now + timedelta(minutes=5),
        used_at=now,
        created_at=now,
    )
    session.add(conf)
    return conf


def test_schema_diagram_generated_and_in_sync() -> None:
    schema_path = Path("docs/schema.md")
    assert schema_path.exists(), "docs/schema.md must exist"
    content = schema_path.read_text(encoding="utf-8")
    assert content == render_schema_markdown()
    assert "```mermaid" in content
    assert "erDiagram" in content

    for table_name in Base.metadata.tables:
        assert f"`{table_name}`" in content
        assert f"{table_name} {{" in content


def test_foreign_keys_constraints_and_cascades_enforced(
    seeded_engine: tuple[Engine, str],
) -> None:
    engine, _ = seeded_engine
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    with factory() as session:
        rest = session.scalar(select(Restaurant))
        assert rest is not None

        # Negative price rejected by CheckConstraint
        with pytest.raises(IntegrityError):
            session.add(
                Dish(
                    id="bad-price-dish",
                    restaurant_id=rest.id,
                    name="Bad Price",
                    veg_type="veg",
                    jain_friendly=True,
                    price_paise=-100,
                    spice_level=1,
                    rating=4.0,
                    prep_minutes=15,
                    allergens=[],
                )
            )
            session.commit()
        session.rollback()

        # Invalid diet rejected by CheckConstraint
        u = User(id="u-chk", email="chk@example.com", password_hash="x", is_eval=False)
        session.add(u)
        session.flush()
        with pytest.raises(IntegrityError):
            session.add(
                Profile(
                    id="p-chk",
                    user_id=u.id,
                    city="Mumbai",
                    address="Addr",
                    diet="keto",  # invalid
                    allergens=[],
                    default_budget_paise=50000,
                )
            )
            session.commit()
        session.rollback()

        # Invalid foreign key rejected because SQLite PRAGMA foreign_keys=ON
        with pytest.raises(IntegrityError):
            session.add(
                CartItem(
                    id="ci-bad-fk",
                    cart_id="non-existent-cart",
                    dish_id="non-existent-dish",
                    quantity=1,
                    unit_price_paise=10000,
                )
            )
            session.commit()
        session.rollback()

        # RESTRICT prevents deleting restaurant referenced by an order
        u2 = User(id="u-ord", email="ord@example.com", password_hash="x", is_eval=False)
        session.add(u2)
        dish = session.scalar(select(Dish).where(Dish.restaurant_id == rest.id))
        assert dish is not None
        _make_confirmation(
            session, confirmation_id="conf-restrict", user_id=u2.id, amount_paise=dish.price_paise
        )
        session.flush()
        order = Order(
            id="ord-restrict",
            confirmation_id="conf-restrict",
            user_id=u2.id,
            restaurant_id=rest.id,
            status="PLACED",
            delivery_address="123 Road",
            subtotal_paise=dish.price_paise,
            delivery_fee_paise=0,
            total_paise=dish.price_paise,
            eta_minutes=25,
            high_value_confirmed=False,
        )
        session.add(order)
        session.flush()
        session.add(
            OrderItem(
                id="oi-restrict",
                order_id=order.id,
                dish_id=dish.id,
                dish_name=dish.name,
                quantity=1,
                unit_price_paise=dish.price_paise,
                line_total_paise=dish.price_paise,
            )
        )
        session.commit()

        with pytest.raises(IntegrityError):
            session.delete(rest)
            session.commit()
        session.rollback()

        # CASCADE deletes child orders & items when owning user is deleted
        session.delete(u2)
        session.commit()
        assert session.get(Order, "ord-restrict") is None


def test_get_db_rolls_back_on_unhandled_exception(
    seeded_engine: tuple[Engine, str],
) -> None:
    _ = seeded_engine

    gen = get_db()
    session = next(gen)
    session.add(User(id="u-rollback", email="rb@example.com", password_hash="x", is_eval=False))
    session.flush()

    with pytest.raises(RuntimeError, match="boom"):
        gen.throw(RuntimeError("boom"))

    with get_session_factory()() as verify_session:
        assert verify_session.get(User, "u-rollback") is None


def test_no_n_plus_one_queries_in_orders_and_restaurants(
    seeded_engine: tuple[Engine, str],
) -> None:
    engine, _ = seeded_engine
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    with factory() as session:
        raw_token = create_eval_user_and_token(
            session,
            EvalTokenRequest(city="Mumbai", diet="veg", allergens=[]),
        )
        user = resolve_user_from_token(session, raw_token)
        assert user is not None

        restaurants = session.scalars(select(Restaurant).limit(10)).all()
        assert len(restaurants) >= 8

        query_count = 0

        def _count_queries(
            _conn: Any, _cursor: Any, _stmt: str, _params: Any, _ctx: Any, _many: bool
        ) -> None:
            nonlocal query_count
            query_count += 1

        event.listen(engine, "before_cursor_execute", _count_queries)
        try:
            # 1) Create 1 order and measure list_orders query count
            base_time = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
            first_rest = restaurants[0]
            first_dish = session.scalar(select(Dish).where(Dish.restaurant_id == first_rest.id))
            assert first_dish is not None
            _make_confirmation(
                session,
                confirmation_id="conf-n1-0",
                user_id=user.user_id,
                amount_paise=first_dish.price_paise,
            )
            session.flush()
            o1 = Order(
                id="ord-n1-0",
                confirmation_id="conf-n1-0",
                user_id=user.user_id,
                restaurant_id=first_rest.id,
                status="PLACED",
                delivery_address="Mumbai Central",
                subtotal_paise=first_dish.price_paise,
                delivery_fee_paise=0,
                total_paise=first_dish.price_paise,
                eta_minutes=25,
                placed_at=base_time,
                updated_at=base_time,
            )
            session.add(o1)
            session.add(
                OrderItem(
                    id=str(uuid4()),
                    order_id=o1.id,
                    dish_id=first_dish.id,
                    dish_name=first_dish.name,
                    quantity=1,
                    unit_price_paise=first_dish.price_paise,
                    line_total_paise=first_dish.price_paise,
                )
            )
            session.add(
                OrderEvent(
                    id=str(uuid4()),
                    order_id=o1.id,
                    status="PLACED",
                    note="Order placed",
                    occurred_at=base_time,
                )
            )
            session.commit()
            session.expire_all()

            query_count = 0
            out_one = list_orders(session, user, now=base_time)
            q_for_one = query_count
            assert len(out_one) == 1

            # 2) Add 7 more orders across 7 different restaurants + advance clock
            for idx in range(1, 8):
                r = restaurants[idx]
                d = session.scalar(select(Dish).where(Dish.restaurant_id == r.id))
                assert d is not None
                _make_confirmation(
                    session,
                    confirmation_id=f"conf-n1-{idx}",
                    user_id=user.user_id,
                    amount_paise=d.price_paise,
                )
                session.flush()
                o = Order(
                    id=f"ord-n1-{idx}",
                    confirmation_id=f"conf-n1-{idx}",
                    user_id=user.user_id,
                    restaurant_id=r.id,
                    status="PLACED",
                    delivery_address="Mumbai Central",
                    subtotal_paise=d.price_paise,
                    delivery_fee_paise=0,
                    total_paise=d.price_paise,
                    eta_minutes=25,
                    placed_at=base_time - timedelta(seconds=60),
                    updated_at=base_time - timedelta(seconds=60),
                )
                session.add(o)
                session.add(
                    OrderItem(
                        id=str(uuid4()),
                        order_id=o.id,
                        dish_id=d.id,
                        dish_name=d.name,
                        quantity=1,
                        unit_price_paise=d.price_paise,
                        line_total_paise=d.price_paise,
                    )
                )
                session.add(
                    OrderEvent(
                        id=str(uuid4()),
                        order_id=o.id,
                        status="PLACED",
                        note="Order placed",
                        occurred_at=base_time - timedelta(seconds=60),
                    )
                )
            session.commit()
            # Sync once, then measure steady-state N+1 query count on 8 orders
            list_orders(session, user, now=base_time)
            session.expire_all()

            query_count = 0
            out_eight = list_orders(session, user, now=base_time)
            q_for_eight = query_count
            assert len(out_eight) == 8
            assert q_for_eight == q_for_one, (
                f"Expected constant queries ({q_for_one}), got {q_for_eight}"
            )
            assert q_for_eight <= 5

            # 3) Restaurant search is O(1) SQL queries regardless of page size (1 vs 25)
            query_count = 0
            res_1 = list_restaurants(
                session, city="Mumbai", limit=1, constraints=user.constraints, user_id=user.user_id
            )
            q_rest_1 = query_count
            assert len(res_1.items) == 1

            query_count = 0
            res_25 = list_restaurants(
                session, city="Mumbai", limit=25, constraints=user.constraints, user_id=user.user_id
            )
            q_rest_25 = query_count
            assert len(res_25.items) > 10
            assert q_rest_25 == q_rest_1, (
                f"Expected constant restaurant queries ({q_rest_1}), got {q_rest_25}"
            )
        finally:
            event.remove(engine, "before_cursor_execute", _count_queries)


def test_unified_error_shape_across_rest_and_mcp(
    seeded_engine: tuple[Engine, str],
) -> None:
    engine, _ = seeded_engine
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    app = create_app()

    @app.get("/_test/boom")
    def _boom_route() -> None:
        raise RuntimeError("boom sk-or-v1-testsecret987654321")

    app.router.routes.insert(0, app.router.routes.pop())

    @app.get("/_test/http-exc")
    def _http_exc_route() -> None:
        raise HTTPException(status_code=409, detail="Manual conflict")

    app.router.routes.insert(0, app.router.routes.pop())

    def _override_db() -> Generator[Session, None, None]:
        with factory() as s:
            try:
                yield s
            except Exception:
                s.rollback()
                raise

    app.dependency_overrides[get_db] = _override_db

    with TestClient(app, raise_server_exceptions=False) as client:
        # 400 INVALID_COORDS (REST)
        r400 = client.get("/restaurants", params={"user_lat": 19.0})
        assert r400.status_code == 400
        b400 = r400.json()
        assert b400["code"] == "INVALID_COORDS"
        assert "detail" not in b400
        assert b400["request_id"] == r400.headers["X-Request-Id"]

        # 401 UNAUTHORIZED (REST)
        r401 = client.get("/cart")
        assert r401.status_code == 401
        b401 = r401.json()
        assert b401["code"] == "UNAUTHORIZED"
        assert "detail" not in b401
        assert "WWW-Authenticate" in r401.headers

        # 404 NOT_FOUND on unknown route (Starlette HTTPException normalized)
        r404 = client.get("/api/does-not-exist")
        assert r404.status_code == 404
        b404 = r404.json()
        assert b404["code"] == "NOT_FOUND"
        assert b404["message"]
        assert b404["request_id"] == r404.headers["X-Request-Id"]

        # 409 CONFLICT (plain-string HTTPException normalized to canonical flat error shape)
        r409 = client.get("/_test/http-exc")
        assert r409.status_code == 409
        b409 = r409.json()
        assert b409["code"] == "CONFLICT"
        assert b409["message"] == "Manual conflict"
        assert "detail" not in b409
        assert b409["request_id"] == r409.headers["X-Request-Id"]

        # 422 VALIDATION_ERROR (RequestValidationError normalized)
        r422 = client.post("/api/eval/token", json={"city": "Mumbai", "diet": "paleo"})
        assert r422.status_code == 422
        b422 = r422.json()
        assert b422["code"] == "VALIDATION_ERROR"
        assert b422["fix_hint"]
        assert isinstance(b422["details"]["errors"], list)
        assert b422["request_id"] == r422.headers["X-Request-Id"]

        # 413 PAYLOAD_TOO_LARGE
        oversized = '{"message":"' + ("x" * 150_000) + '"}'
        r413 = client.post(
            "/api/eval/token",
            content=oversized,
            headers={"Content-Type": "application/json", "X-Request-Id": "req-oversized-check"},
        )
        assert r413.status_code == 413
        b413 = r413.json()
        assert b413["code"] == "PAYLOAD_TOO_LARGE"
        assert b413["request_id"] == "req-oversized-check"
        assert r413.headers["X-Request-Id"] == "req-oversized-check"

        # 500 INTERNAL_ERROR (with request_id, zero secrets leaked)
        r500 = client.get("/_test/boom")
        assert r500.status_code == 500
        b500 = r500.json()
        assert b500["code"] == "INTERNAL_ERROR"
        assert "sk-or-" not in r500.text
        assert b500["request_id"] == r500.headers["X-Request-Id"]

        # Issue eval token & verify 403 CSRF, 404 domain NOT_FOUND, and MCP unified error shape
        tok_res = client.post("/api/eval/token", json={"city": "Mumbai", "diet": "veg"})
        assert tok_res.status_code == 200
        token = tok_res.json()["token"]
        auth_headers = {"Authorization": f"Bearer {token}"}

        r404_order = client.get("/orders/missing-order-99", headers=auth_headers)
        assert r404_order.status_code == 404
        assert r404_order.json()["code"] == "NOT_FOUND"
        assert r404_order.json()["fix_hint"]

        # Signup cookie + missing CSRF -> 403 CSRF_INVALID flat error
        su = client.post(
            "/api/auth/signup",
            json={"email": "csrfcheck@example.com", "password": "StrongPassword123"},
        )
        assert su.status_code == 201
        assert client.cookies.get(SESSION_COOKIE_NAME)
        assert client.cookies.get(CSRF_COOKIE_NAME)
        r403 = client.post("/cart/items", json={"dish_id": "any", "quantity": 1})
        assert r403.status_code == 403
        assert r403.json()["code"] == "CSRF_INVALID"
        assert "detail" not in r403.json()

        # MCP HTTP error (401 on missing token) + MCP ToolError JSON shape
        mcp_no_auth = client.post(
            "/mcp",
            headers={
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert mcp_no_auth.status_code == 401
        assert "X-Request-Id" in mcp_no_auth.headers

        # MCP initialize + tool error via /mcp share the exact {code, message, fix_hint, request_id} keys
        mcp_headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "X-Request-Id": "mcp-err-trace-7",
        }
        init_res = client.post(
            "/mcp",
            headers=mcp_headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "p17-test", "version": "1.0"},
                },
            },
        )
        assert init_res.status_code == 200
        mcp_session_id = init_res.headers.get("Mcp-Session-Id")
        call_headers = dict(mcp_headers)
        if mcp_session_id:
            call_headers["Mcp-Session-Id"] = mcp_session_id
        tool_err = client.post(
            "/mcp",
            headers=call_headers,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "get_menu", "arguments": {"restaurant_id": "fake-rest-999"}},
            },
        )
        assert tool_err.status_code == 200
        assert tool_err.headers["X-Request-Id"] == "mcp-err-trace-7"
        raw_body = tool_err.text
        parsed_rpc = None
        if raw_body.lstrip().startswith("event:") or "data:" in raw_body:
            for line in raw_body.splitlines():
                if line.startswith("data:"):
                    parsed_rpc = json.loads(line.removeprefix("data:").strip())
                    break
        else:
            parsed_rpc = tool_err.json()
        assert parsed_rpc is not None
        assert parsed_rpc["result"]["isError"] is True
        err_text = parsed_rpc["result"]["content"][0]["text"]
        err_obj = json.loads(err_text)
        assert err_obj["code"] == "NOT_FOUND"
        assert err_obj["message"]
        assert err_obj["fix_hint"]
        assert err_obj["request_id"] == "mcp-err-trace-7"


def test_request_id_sanitization_and_structured_json_logs(
    seeded_engine: tuple[Engine, str], caplog: pytest.LogCaptureFixture
) -> None:
    _ = seeded_engine
    app = create_app()
    caplog.set_level(logging.INFO, logger="twiggy")

    with TestClient(app) as client:
        ok = client.get("/health", headers={"X-Request-Id": "client-trace-42"})
        assert ok.status_code == 200
        assert ok.headers["X-Request-Id"] == "client-trace-42"

        # Unsafe header value with control chars / spaces is replaced cleanly
        dirty = client.get("/health", headers={"X-Request-Id": "bad header with spaces!"})
        assert dirty.status_code == 200
        assert dirty.headers["X-Request-Id"].startswith("req-")

    http_records = [r for r in caplog.records if r.name == "twiggy.http"]
    assert any(getattr(r, "request_id", None) == "client-trace-42" for r in http_records)
    sample_record = next(
        r for r in http_records if getattr(r, "request_id", None) == "client-trace-42"
    )
    formatter = StructuredJsonFormatter()
    formatted_json = formatter.format(sample_record)
    parsed = json.loads(formatted_json)
    assert parsed["level"] == "INFO"
    assert parsed["logger"] == "twiggy.http"
    assert parsed["method"] == "GET"
    assert parsed["path"] == "/health"
    assert parsed["status_code"] == 200
    assert isinstance(parsed["duration_ms"], float)
    assert parsed["request_id"] == "client-trace-42"

    # Formatter redacts secrets and Bearer tokens inside structured logs
    rid_tok = set_request_id("redaction-check-1")
    uid_tok = set_user_id("user-42")
    try:
        secret_rec = logging.LogRecord(
            name="twiggy.test",
            level=logging.WARNING,
            pathname=__file__,
            lineno=1,
            msg="Bearer my-secret-token-value leaked sk-or-v1-testsecret987654321",
            args=(),
            exc_info=None,
        )
        secret_rec.auth_header = "Bearer another-secret-jwt"
        out_line = formatter.format(secret_rec)
        assert "my-secret-token-value" not in out_line
        assert "another-secret-jwt" not in out_line
        assert "sk-or-v1-testsecret987654321" not in out_line
        assert "[REDACTED]" in out_line
        parsed_secret = json.loads(out_line)
        assert parsed_secret["request_id"] == "redaction-check-1"
        assert parsed_secret["user_id"] == "user-42"
    finally:
        reset_user_id(uid_tok)
        reset_request_id(rid_tok)
