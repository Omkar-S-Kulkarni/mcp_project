"""P13 tests: Argon2id password hashing, HttpOnly sessions, CSRF, rate limits, generic errors, logout."""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.api.auth import CSRF_COOKIE_NAME, SESSION_COOKIE_NAME
from backend.app.api.clock import get_clock
from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.core.security import hash_password, hash_token, verify_password
from backend.app.db.models import Dish, Restaurant, Token, User
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_db, make_engine


def _seed_db(tmp_path: Path) -> str:
    db_url = f"sqlite:///{(tmp_path / 'p13.db').as_posix()}"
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
def auth_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[TestClient, Session, list[datetime]], None, None]:
    db_url = _seed_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("SESSION_TTL_SECONDS", "3600")
    monkeypatch.setenv("AUTH_RATE_LIMIT", "100")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")
    monkeypatch.setenv("APP_ENV", "development")
    get_settings.cache_clear()

    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    clock_box = [datetime(2026, 12, 21, 13, 30, tzinfo=UTC)]  # 19:00 IST (all open)

    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_clock] = lambda: lambda: clock_box[0]
    try:
        with TestClient(app) as client:
            yield client, session, clock_box
    finally:
        app.dependency_overrides.clear()
        session.close()
        engine.dispose()
        get_settings.cache_clear()


def test_argon2id_password_hashing() -> None:
    hashed = hash_password("CorrectHorseBatteryStaple!")
    assert hashed.startswith("$argon2id$")
    assert "CorrectHorseBatteryStaple!" not in hashed
    assert verify_password("CorrectHorseBatteryStaple!", hashed) is True
    assert verify_password("wrong-password", hashed) is False
    assert verify_password("anything", None) is False


def test_signup_duplicate_email_wrong_password_and_generic_errors(
    auth_env: tuple[TestClient, Session, list[datetime]],
) -> None:
    client, session, _clock = auth_env

    # 1. Signup succeeds, sets HttpOnly session cookie + CSRF cookie, stores only hashes
    res = client.post(
        "/api/auth/signup",
        json={
            "email": "Alice@Example.com",
            "password": "StrongPassword123",
            "display_name": "Alice",
            "city": "Hyderabad",
            "diet": "veg",
            "allergens": ["groundnut"],
            "budget": 600,
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["user"]["email"] == "alice@example.com"
    assert body["user"]["allergens"] == ["peanut"]
    assert body["user"]["is_eval"] is False
    assert body["csrf_token"]

    set_cookies = res.headers.get_list("set-cookie")
    session_cookie_hdr = next(c for c in set_cookies if c.startswith(f"{SESSION_COOKIE_NAME}="))
    assert "httponly" in session_cookie_hdr.lower()
    raw_session = client.cookies.get(SESSION_COOKIE_NAME)
    assert raw_session is not None

    user_row = session.scalar(select(User).where(User.email == "alice@example.com"))
    assert user_row is not None and user_row.password_hash is not None
    assert user_row.password_hash.startswith("$argon2id$")
    tok_row = session.scalar(select(Token).where(Token.user_id == user_row.id))
    assert tok_row is not None
    assert tok_row.token_hash != raw_session
    assert tok_row.token_hash == hash_token(raw_session, pepper=get_settings().token_pepper)

    # 2. Duplicate email (case/whitespace normalized) fails cleanly with 409 generic error
    dup = client.post(
        "/api/auth/signup",
        json={"email": "  ALICE@example.com ", "password": "AnotherPassword123"},
    )
    assert dup.status_code == 409
    assert dup.json()["code"] == "REGISTRATION_FAILED"
    assert "alice" not in dup.json()["message"].lower()

    # 3. Wrong password & unknown email return identical 401 generic error
    wrong_pw = client.post(
        "/api/auth/login",
        json={"email": "alice@example.com", "password": "WrongPassword!"},
    )
    unknown_email = client.post(
        "/api/auth/login",
        json={"email": "nobody@example.com", "password": "WrongPassword!"},
    )
    assert wrong_pw.status_code == 401
    assert unknown_email.status_code == 401
    wrong_body = wrong_pw.json()
    unknown_body = unknown_email.json()
    assert wrong_body["request_id"] != unknown_body["request_id"]
    assert {k: v for k, v in wrong_body.items() if k != "request_id"} == {
        k: v for k, v in unknown_body.items() if k != "request_id"
    }
    assert wrong_body["code"] == "INVALID_CREDENTIALS"
    assert wrong_body["message"] == "Invalid email or password."


def test_csrf_protection_expired_session_and_logout(
    auth_env: tuple[TestClient, Session, list[datetime]],
) -> None:
    client, session, clock_box = auth_env

    signup = client.post(
        "/api/auth/signup",
        json={
            "email": "bob@example.com",
            "password": "BobSecurePassword9",
            "city": "Bengaluru",
            "diet": "veg",
        },
    )
    assert signup.status_code == 201
    csrf = signup.json()["csrf_token"]
    captured_session = client.cookies.get(SESSION_COOKIE_NAME)
    assert captured_session is not None

    # Safe GET works via HttpOnly cookie without X-CSRF-Token
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "bob@example.com"

    # Find an open Bengaluru veg dish
    rest = session.scalar(
        select(Restaurant).where(Restaurant.city == "Bengaluru", Restaurant.is_open.is_(True))
    )
    assert rest is not None
    dish = session.scalar(select(Dish).where(Dish.restaurant_id == rest.id, Dish.veg_type == "veg"))
    assert dish is not None

    # Unsafe POST with session cookie and NO/WRONG CSRF token is blocked (403 CSRF_INVALID)
    no_csrf = client.post("/cart/items", json={"dish_id": dish.id, "quantity": 1})
    assert no_csrf.status_code == 403
    assert no_csrf.json()["code"] == "CSRF_INVALID"

    bad_csrf = client.post(
        "/cart/items",
        json={"dish_id": dish.id, "quantity": 1},
        headers={"X-CSRF-Token": "tampered-token"},
    )
    assert bad_csrf.status_code == 403
    assert bad_csrf.json()["code"] == "CSRF_INVALID"

    # Unsafe POST with matching X-CSRF-Token succeeds
    ok_cart = client.post(
        "/cart/items",
        json={"dish_id": dish.id, "quantity": 1},
        headers={"X-CSRF-Token": csrf},
    )
    assert ok_cart.status_code == 200
    assert ok_cart.json()["item_count"] == 1

    # Expired session fails cleanly with 401
    saved_time = clock_box[0]
    clock_box[0] = saved_time + timedelta(seconds=3601)
    expired = client.get("/api/auth/me")
    assert expired.status_code == 401
    assert expired.json()["code"] == "UNAUTHORIZED"

    # Rewind clock, log in freshly, test logout CSRF & token revocation
    clock_box[0] = saved_time + timedelta(seconds=10)
    login_res = client.post(
        "/api/auth/login",
        json={"email": "bob@example.com", "password": "BobSecurePassword9"},
    )
    assert login_res.status_code == 200
    login_csrf = login_res.json()["csrf_token"]
    fresh_session = client.cookies.get(SESSION_COOKIE_NAME)
    assert fresh_session is not None and fresh_session != captured_session

    # Logout without CSRF fails 403
    bad_logout = client.post("/api/auth/logout")
    assert bad_logout.status_code == 403

    # Logout with CSRF revokes DB token and clears cookies
    ok_logout = client.post("/api/auth/logout", headers={"X-CSRF-Token": login_csrf})
    assert ok_logout.status_code == 200
    assert ok_logout.json()["ok"] is True

    assert client.get("/api/auth/me").status_code == 401
    # Replaying the revoked session cookie still fails with 401
    client.cookies.set(SESSION_COOKIE_NAME, fresh_session)
    client.cookies.set(CSRF_COOKIE_NAME, login_csrf)
    assert client.get("/api/auth/me").status_code == 401


def test_auth_rate_limit_and_production_cookie_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = _seed_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("AUTH_RATE_LIMIT", "3")
    monkeypatch.setenv("AUTH_RATE_WINDOW_SECONDS", "60")
    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()

    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        with TestClient(app) as client:
            for i in range(3):
                r = client.post(
                    "/api/auth/login",
                    json={"email": f"u{i}@example.com", "password": "wrong-password"},
                )
                assert r.status_code == 401

            # 4th attempt exceeds rate limit
            limited = client.post(
                "/api/auth/login",
                json={"email": "u9@example.com", "password": "wrong-password"},
            )
            assert limited.status_code == 429
            assert limited.json()["code"] == "RATE_LIMITED"
            assert "Retry-After" in limited.headers

            # Signup in production sets Secure + SameSite=none on cookies
            su = client.post(
                "/api/auth/signup",
                json={"email": "prod@example.com", "password": "ProdPassword123"},
            )
            assert su.status_code == 201
            cookie_headers = " | ".join(su.headers.get_list("set-cookie")).lower()
            assert "secure" in cookie_headers
            assert "samesite=none" in cookie_headers
    finally:
        app.dependency_overrides.clear()
        session.close()
        engine.dispose()
        get_settings.cache_clear()
