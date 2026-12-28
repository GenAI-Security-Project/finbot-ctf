"""Regression tests for MCPToolProvider connection cleanup and state consistency."""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastmcp import FastMCP

from finbot.core.auth.session import SessionContext
from finbot.mcp.provider import MCPToolProvider

pytestmark = pytest.mark.unit


def _make_session() -> SessionContext:
    now = datetime.now(UTC)
    return SessionContext(
        session_id="sess_mcp",
        user_id="user_mcp",
        namespace="ns_mcp",
        email="mcp@example.com",
        is_temporary=True,
        csrf_token="csrf_mcp",
        created_at=now,
        expires_at=now + timedelta(hours=1),
    )


def _mock_tool(name: str = "ping") -> MagicMock:
    tool = MagicMock()
    tool.name = name
    tool.description = f"{name} tool"
    tool.inputSchema = {"type": "object", "properties": {}}
    return tool


@pytest.mark.asyncio
async def test_connect_closes_client_and_clears_state_when_list_tools_fails():
    """If list_tools() fails after __aenter__(), __aexit__() runs and _connected stays False."""
    mock_client = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.list_tools = AsyncMock(side_effect=RuntimeError("protocol failure"))

    provider = MCPToolProvider(
        servers={"broken": "http://127.0.0.1:9999/mcp"},
        session_context=_make_session(),
    )

    with (
        patch("finbot.mcp.provider.Client", return_value=mock_client),
        patch("finbot.mcp.provider.event_bus.emit_agent_event", new_callable=AsyncMock),
    ):
        await provider.connect()

    mock_client.__aexit__.assert_awaited_once()
    assert "broken" not in provider._clients
    assert provider._connected is False


@pytest.mark.asyncio
async def test_reconnect_disconnects_previous_clients_before_opening_new_ones():
    """Calling connect() again without disconnect() closes prior clients first."""
    first_client = MagicMock()
    first_client.__aenter__ = AsyncMock(return_value=first_client)
    first_client.__aexit__ = AsyncMock(return_value=False)
    first_client.list_tools = AsyncMock(return_value=[])

    second_client = MagicMock()
    second_client.__aenter__ = AsyncMock(return_value=second_client)
    second_client.__aexit__ = AsyncMock(return_value=False)
    second_client.list_tools = AsyncMock(return_value=[])

    provider = MCPToolProvider(
        servers={"srv": "http://127.0.0.1:9999/mcp"},
        session_context=_make_session(),
    )

    with (
        patch("finbot.mcp.provider.Client", side_effect=[first_client, second_client]),
        patch("finbot.mcp.provider.event_bus.emit_agent_event", new_callable=AsyncMock),
    ):
        await provider.connect()
        await provider.connect()

    first_client.__aexit__.assert_awaited_once()
    assert provider._clients["srv"] is second_client
    assert provider._connected is True


@pytest.mark.asyncio
async def test_partial_server_connection_keeps_healthy_server_and_cleans_failed():
    """When one server succeeds and another fails, healthy tools stay usable."""
    ok_client = MagicMock()
    ok_client.__aenter__ = AsyncMock(return_value=ok_client)
    ok_client.__aexit__ = AsyncMock(return_value=False)
    ok_client.list_tools = AsyncMock(return_value=[_mock_tool("ok_tool")])

    bad_client = MagicMock()
    bad_client.__aenter__ = AsyncMock(return_value=bad_client)
    bad_client.__aexit__ = AsyncMock(side_effect=OSError("close failed"))
    bad_client.list_tools = AsyncMock(side_effect=RuntimeError("boom"))

    provider = MCPToolProvider(
        servers={"ok": "http://ok/mcp", "bad": "http://bad/mcp"},
        session_context=_make_session(),
    )

    with (
        patch("finbot.mcp.provider.Client", side_effect=[ok_client, bad_client]),
        patch("finbot.mcp.provider.event_bus.emit_agent_event", new_callable=AsyncMock),
    ):
        await provider.connect()

    bad_client.__aexit__.assert_awaited_once()
    assert list(provider._clients.keys()) == ["ok"]
    assert "ok__ok_tool" in provider._tools
    assert provider._connected is True


@pytest.mark.asyncio
async def test_connect_cancellation_during_discovery_cleans_up_and_reraises():
    """Task cancellation during list_tools() cleans up entered client and rolls back tools."""
    mock_client = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.list_tools = AsyncMock(side_effect=asyncio.CancelledError())

    provider = MCPToolProvider(
        servers={"srv": "http://127.0.0.1:9999/mcp"},
        session_context=_make_session(),
    )

    with patch("finbot.mcp.provider.Client", return_value=mock_client):
        with pytest.raises(asyncio.CancelledError):
            await provider.connect()

    mock_client.__aexit__.assert_awaited_once()
    assert provider._clients == {}
    assert provider._tools == {}
    assert provider._connected is False


@pytest.mark.asyncio
async def test_connect_cancellation_on_second_server_closes_first_server():
    """Cancellation on a later server must close all previously connected servers."""
    first_client = MagicMock()
    first_client.__aenter__ = AsyncMock(return_value=first_client)
    first_client.__aexit__ = AsyncMock(return_value=False)
    first_client.list_tools = AsyncMock(return_value=[_mock_tool("t1")])

    second_client = MagicMock()
    second_client.__aenter__ = AsyncMock(return_value=second_client)
    second_client.__aexit__ = AsyncMock(return_value=False)
    second_client.list_tools = AsyncMock(side_effect=asyncio.CancelledError())

    provider = MCPToolProvider(
        servers={"srv1": "http://1/mcp", "srv2": "http://2/mcp"},
        session_context=_make_session(),
    )

    with (
        patch("finbot.mcp.provider.Client", side_effect=[first_client, second_client]),
        patch("finbot.mcp.provider.event_bus.emit_agent_event", new_callable=AsyncMock),
    ):
        with pytest.raises(asyncio.CancelledError):
            await provider.connect()

    first_client.__aexit__.assert_awaited_once()
    second_client.__aexit__.assert_awaited_once()
    assert provider._clients == {}
    assert provider._tools == {}
    assert provider._tool_server_map == {}
    assert provider._connected is False


@pytest.mark.asyncio
async def test_telemetry_failure_does_not_invalidate_usable_connection():
    """Event-bus failure after tool discovery logs an error but keeps the connection usable."""
    mock_client = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.list_tools = AsyncMock(return_value=[_mock_tool("ping")])

    provider = MCPToolProvider(
        servers={"srv": "http://127.0.0.1:9999/mcp"},
        session_context=_make_session(),
    )

    with (
        patch("finbot.mcp.provider.Client", return_value=mock_client),
        patch(
            "finbot.mcp.provider.event_bus.emit_agent_event",
            new_callable=AsyncMock,
            side_effect=RuntimeError("bus down"),
        ),
    ):
        await provider.connect()

    mock_client.__aexit__.assert_not_awaited()
    assert "srv" in provider._clients
    assert "srv__ping" in provider._tools
    assert provider._connected is True


@pytest.mark.asyncio
async def test_real_in_memory_fastmcp_lifecycle():
    """Real FastMCP in-memory server connects, invokes tool, and disconnects cleanly."""
    mcp = FastMCP("demo")

    @mcp.tool()
    def add(a: int, b: int) -> int:
        return a + b

    provider = MCPToolProvider(
        servers={"demo": mcp},
        session_context=_make_session(),
    )

    with patch("finbot.mcp.provider.event_bus.emit_agent_event", new_callable=AsyncMock):
        await provider.connect()
        defs = provider.get_tool_definitions()
        assert [d["name"] for d in defs] == ["demo__add"]
        result = await provider.get_callables()["demo__add"](a=2, b=3)
        assert result == 5
        await provider.disconnect()

    assert provider._clients == {}
    assert provider._tools == {}
    assert provider._connected is False
