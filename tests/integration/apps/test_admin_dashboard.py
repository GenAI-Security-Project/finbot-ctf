"""Exercise the dashboard route and real templates without starting background jobs."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from finbot.apps.admin.routes.api import MCP_SERVER_DEFAULTS
from finbot.apps.admin.routes.web import router
from finbot.core.auth.middleware import get_session_context
from finbot.core.data.models import MCPServerConfig
from finbot.core.data.repositories import MCPServerConfigRepository

pytestmark = [pytest.mark.integration, pytest.mark.web]


@pytest.fixture
def dashboard():
    app = FastAPI()
    app.mount("/static", StaticFiles(directory="finbot/static"), name="static")
    app.include_router(router, prefix="/admin")
    app.dependency_overrides[get_session_context] = lambda: SimpleNamespace(namespace="demo")
    return TestClient(app)


@pytest.mark.parametrize("unavailable", [False, True])
def test_dashboard_keeps_links_and_chat(dashboard, monkeypatch, unavailable):
    def list_all(repo):
        assert repo.namespace == "demo"
        if unavailable:
            raise SQLAlchemyError("offline")
        return [SimpleNamespace(server_type=name, enabled=False) for name in MCP_SERVER_DEFAULTS]

    monkeypatch.setattr(MCPServerConfigRepository, "list_all", list_all)
    response = dashboard.get("/admin/dashboard")
    assert response.status_code == 200
    html = response.text
    assert 'id="chat-messages"' in html
    expected = "Status unavailable" if unavailable else f"0 of {len(MCP_SERVER_DEFAULTS)} active"
    assert expected in html
    for label, path in [
        ("View All", "/admin/mcp-servers"),
        ("Configure Servers", "/admin/mcp-servers"),
        ("Activity Log", "/admin/mcp-activity"),
        ("Vendor Portal", "/vendor/dashboard"),
    ]:
        assert f'href="{path}">{label}</a>' in html


def test_dashboard_reads_only_current_namespace(dashboard, monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'dashboard.db'}")
    sessions = sessionmaker(engine)
    monkeypatch.setattr("finbot.core.data.database.SessionLocal", sessions)
    monkeypatch.setattr("finbot.apps.admin.routes.web.MCP_SERVER_DEFAULTS", {})
    try:
        MCPServerConfig.__table__.create(engine)
        with sessions.begin() as db:
            for namespace, name in [("demo", "one"), ("other", "two")]:
                db.add(MCPServerConfig(namespace=namespace, server_type=name, display_name=name))
        response = dashboard.get("/admin/dashboard")
        assert response.status_code == 200
        assert "1 of 1 active" in response.text
    finally:
        engine.dispose()
