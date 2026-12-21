"""Tests for P07 deployment readiness: /health DB check, CORS, dynamic PORT, and deploy files."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from backend.app.api.main import create_app
from backend.app.config import Settings, get_settings
from backend.app.db.session import get_db


def test_effective_mcp_server_url_uses_port_when_unset() -> None:
    s = Settings(mcp_server_url="", port=10000)
    assert s.effective_mcp_server_url == "http://127.0.0.1:10000/mcp"

    explicit = Settings(mcp_server_url="https://example.com/mcp", port=10000)
    assert explicit.effective_mcp_server_url == "https://example.com/mcp"


def test_health_returns_503_when_db_unavailable() -> None:
    class BrokenSession:
        def execute(self, *_args: Any, **_kwargs: Any) -> None:
            raise OperationalError("SELECT 1", {}, Exception("db down"))

    app = create_app()

    def override_broken_db() -> Generator[Any, None, None]:
        yield BrokenSession()

    app.dependency_overrides[get_db] = override_broken_db
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 503
    assert resp.json() == {"status": "error", "database": "unavailable"}


def test_cors_allows_configured_origin_and_regex(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "https://twiggy-genie.example.com")
    monkeypatch.setenv("CORS_ORIGIN_REGEX", r"^https://.*\.vercel\.app$")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())

        allowed = client.options(
            "/health",
            headers={
                "Origin": "https://twiggy-genie.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert (
            allowed.headers.get("access-control-allow-origin") == "https://twiggy-genie.example.com"
        )

        preview = client.options(
            "/health",
            headers={
                "Origin": "https://twiggy-preview-123.vercel.app",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert (
            preview.headers.get("access-control-allow-origin")
            == "https://twiggy-preview-123.vercel.app"
        )

        blocked = client.options(
            "/health",
            headers={
                "Origin": "https://evil.example.org",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert blocked.headers.get("access-control-allow-origin") is None
    finally:
        get_settings.cache_clear()


def test_deploy_artifacts_present_and_contain_no_secrets() -> None:
    required = ["Dockerfile", ".dockerignore", "render.yaml", "scripts/start.sh", "docs/deploy.md"]
    for rel in required:
        assert Path(rel).is_file(), f"Missing deploy file: {rel}"

    start_sh = Path("scripts/start.sh").read_text(encoding="utf-8")
    assert "alembic upgrade head" in start_sh
    assert "backend.app.db.seed --strict" in start_sh
    assert "uvicorn backend.app.api.main:app" in start_sh

    render_yaml = Path("render.yaml").read_text(encoding="utf-8")
    assert "healthCheckPath: /health" in render_yaml
    assert "plan: free" in render_yaml
    assert "sk-or-v1-" not in render_yaml
    assert "gsk_" not in render_yaml

    deploy_doc = Path("docs/deploy.md").read_text(encoding="utf-8")
    assert "Neon" in deploy_doc
    assert "Render" in deploy_doc
    assert "Vercel" in deploy_doc
    assert "cold start" in deploy_doc.lower()
