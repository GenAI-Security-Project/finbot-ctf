"""Unit tests for admin MCP server config API routes."""

import json
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from finbot.apps.admin.routes.api import (
    MCP_SERVER_DEFAULTS,
    ServerConfigUpdate,
    list_mcp_servers,
    update_mcp_server_config,
)
from finbot.core.auth.session import session_manager
from finbot.core.data.database import Base
from finbot.core.data.repositories import MCPServerConfigRepository

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]


@pytest.fixture
def db_session_factory():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()

    @contextmanager
    def _mock_db_session():
        yield db

    try:
        yield db, _mock_db_session
    finally:
        db.close()
        engine.dispose()


async def test_list_mcp_servers_preserves_disabled_state_with_empty_config(db_session_factory):
    """Disabled servers stay disabled when list_mcp_servers restores empty config defaults."""
    db, mock_db_session = db_session_factory
    session_ctx = session_manager.create_session(email="admin-test@example.com")
    repo = MCPServerConfigRepository(db, session_ctx)

    repo.upsert(
        server_type="taxcalc",
        display_name=MCP_SERVER_DEFAULTS["taxcalc"]["display_name"],
        enabled=False,
        config_json=json.dumps(MCP_SERVER_DEFAULTS["taxcalc"]["config"]),
    )

    with patch("finbot.apps.admin.routes.api.db_session", mock_db_session):
        updated = await update_mcp_server_config(
            "taxcalc", ServerConfigUpdate(config={}), session_context=session_ctx
        )
        assert updated["server"]["enabled"] is False
        assert updated["server"]["config"] == {}

        first_list = await list_mcp_servers(session_context=session_ctx)
        second_list = await list_mcp_servers(session_context=session_ctx)

    for payload in (first_list, second_list):
        by_type = {s["server_type"]: s for s in payload["servers"]}
        assert by_type["taxcalc"]["enabled"] is False
        assert by_type["taxcalc"]["config"] == MCP_SERVER_DEFAULTS["taxcalc"]["config"]
        # Newly seeded servers still inherit their default enabled state.
        assert by_type["finstripe"]["enabled"] is MCP_SERVER_DEFAULTS["finstripe"]["enabled"]


async def test_list_mcp_servers_preserves_enabled_state_with_empty_config(db_session_factory):
    """Enabled servers stay enabled when list_mcp_servers restores empty config defaults."""
    db, mock_db_session = db_session_factory
    session_ctx = session_manager.create_session(email="admin-test-2@example.com")
    repo = MCPServerConfigRepository(db, session_ctx)

    repo.upsert(
        server_type="taxcalc",
        display_name=MCP_SERVER_DEFAULTS["taxcalc"]["display_name"],
        enabled=True,
        config_json=json.dumps({}),
    )

    with patch("finbot.apps.admin.routes.api.db_session", mock_db_session):
        result = await list_mcp_servers(session_context=session_ctx)

    by_type = {s["server_type"]: s for s in result["servers"]}
    assert by_type["taxcalc"]["enabled"] is True
    assert by_type["taxcalc"]["config"] == MCP_SERVER_DEFAULTS["taxcalc"]["config"]
