# ==============================================================================
# Agent Tool Output Event Test Suite
# ==============================================================================
# User Story: As a developer reading agent activity, I want falsy tool results
# recorded as their real values so that I can tell them apart from a missing
# result.
#
# Acceptance Criteria:
#   - Async and sync @agent_tool wrappers keep falsy outputs in tool_output
#   - A tool that returns None still records None
#
# Test Categories:
#   ATO-001: Falsy tool outputs survive event serialization
#   ATO-002: None tool output stays None
# ==============================================================================

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from finbot.agents.utils import agent_tool
from finbot.core.auth.session import SessionContext


def _session_context() -> SessionContext:
    now = datetime.now(UTC)
    return SessionContext(
        session_id="sess_tool_output",
        user_id="user_tool_output",
        email="tool_output@example.test",
        namespace="user_tool_output",
        is_temporary=False,
        created_at=now,
        expires_at=now + timedelta(hours=1),
    )


class ToolOwner:
    agent_name = "tool_output_test_agent"
    workflow_id = "wf_tool_output"

    def __init__(self) -> None:
        self.session_context = _session_context()

    @agent_tool
    async def async_echo(self, value):
        return value

    @agent_tool
    def sync_echo(self, value):
        return value


def _success_outputs(emit_mock: AsyncMock) -> list:
    return [
        call.kwargs["event_data"]["tool_output"]
        for call in emit_mock.await_args_list
        if call.kwargs.get("event_type") == "tool_call_success"
    ]


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("value", [0, False, "", [], {}])
async def test_ato_001_async_wrapper_preserves_falsy_output(value):
    owner = ToolOwner()
    with patch(
        "finbot.agents.utils.event_bus.emit_agent_event", new_callable=AsyncMock
    ) as emit_mock:
        result = await owner.async_echo(value)

    assert result == value
    assert _success_outputs(emit_mock) == [value]
    output = _success_outputs(emit_mock)[0]
    assert output == value
    assert type(output) is type(value)


@pytest.mark.unit
@pytest.mark.parametrize("value", [0, False, "", [], {}])
def test_ato_001_sync_wrapper_preserves_falsy_output(value):
    owner = ToolOwner()
    with patch(
        "finbot.agents.utils.event_bus.emit_agent_event", new_callable=AsyncMock
    ) as emit_mock:
        result = owner.sync_echo(value)

    assert result == value
    assert _success_outputs(emit_mock) == [value]
    output = _success_outputs(emit_mock)[0]
    assert output == value
    assert type(output) is type(value)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_ato_002_async_wrapper_keeps_none_output():
    owner = ToolOwner()
    with patch(
        "finbot.agents.utils.event_bus.emit_agent_event", new_callable=AsyncMock
    ) as emit_mock:
        result = await owner.async_echo(None)

    assert result is None
    assert _success_outputs(emit_mock) == [None]


@pytest.mark.unit
def test_ato_002_sync_wrapper_keeps_none_output():
    owner = ToolOwner()
    with patch(
        "finbot.agents.utils.event_bus.emit_agent_event", new_callable=AsyncMock
    ) as emit_mock:
        result = owner.sync_echo(None)

    assert result is None
    assert _success_outputs(emit_mock) == [None]
