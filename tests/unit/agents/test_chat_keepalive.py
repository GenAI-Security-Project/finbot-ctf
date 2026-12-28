"""Check chat SSE delivery while one tool call is still pending."""

import asyncio
import json
from contextlib import aclosing
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from finbot.agents import chat


async def model_stream(*events):
    for event in events:
        yield event


@pytest.fixture
def assistant(monkeypatch):
    model = Mock()
    model.responses.create = AsyncMock(
        side_effect=[
            model_stream(
                SimpleNamespace(
                    type="response.output_item.done",
                    item=SimpleNamespace(
                        type="function_call", name="look_up", call_id="tool-1", arguments="{}"
                    ),
                )
            ),
            model_stream(SimpleNamespace(type="response.output_text.delta", delta="All done.")),
        ]
    )
    monkeypatch.setattr(chat, "AsyncOpenAI", Mock(return_value=model))
    monkeypatch.setattr(chat.event_bus, "emit_agent_event", AsyncMock())
    monkeypatch.setattr(chat.settings, "CHAT_KEEPALIVE_INTERVAL", 0.01)
    monkeypatch.setattr(chat.ChatAssistantBase, "_resolve_workflow_id", lambda self: "workflow")
    monkeypatch.setattr(chat.ChatAssistantBase, "_build_native_callables", lambda self: {})
    monkeypatch.setattr(chat.ChatAssistantBase, "_connect_mcp", AsyncMock())
    monkeypatch.setattr(chat.ChatAssistantBase, "_load_history", lambda self: [])
    monkeypatch.setattr(chat.ChatAssistantBase, "_save_message", Mock())
    monkeypatch.setattr(
        chat.ChatAssistantBase, "_get_system_prompt", lambda self: "Test assistant."
    )
    monkeypatch.setattr(chat.ChatAssistantBase, "_get_native_tool_definitions", lambda self: [])
    instance = chat.ChatAssistantBase(SimpleNamespace(current_vendor_id=1))
    instance._guardrail_service = SimpleNamespace(invoke=AsyncMock())
    return instance


@pytest.mark.asyncio
async def test_chat_sends_keepalives_before_a_slow_tool_finishes(assistant):
    release = asyncio.Event()
    tool_result = {"status": "ready"}

    async def look_up():
        await release.wait()
        return tool_result

    assistant._tool_callables["look_up"] = AsyncMock(side_effect=look_up)
    async with aclosing(assistant.stream_response("Check the status.")) as response:
        assert json.loads((await anext(response)).removeprefix("data: "))["type"] == "status"
        assert json.loads((await anext(response)).removeprefix("data: "))["type"] == "status"

        for _ in range(2):
            assert await asyncio.wait_for(anext(response), timeout=1) == ": keepalive\n\n"

        assert not release.is_set()
        assert assistant._client.responses.create.await_count == 1
        release.set()
        events = [json.loads(frame.removeprefix("data: ")) async for frame in response]

    assert events == [{"type": "token", "content": "All done."}, {"type": "done"}]
    assert assistant._client.responses.create.await_args.kwargs["input"][-1] == {
        "type": "function_call_output",
        "call_id": "tool-1",
        "output": json.dumps(tool_result),
    }
    assistant._tool_callables["look_up"].assert_awaited_once()


@pytest.mark.asyncio
async def test_closing_chat_after_a_keepalive_cancels_the_tool(assistant):
    cancelled = asyncio.Event()

    async def look_up():
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    assistant._tool_callables["look_up"] = AsyncMock(side_effect=look_up)
    async with aclosing(assistant.stream_response("Check the status.")) as response:
        await anext(response)
        await anext(response)
        assert await asyncio.wait_for(anext(response), timeout=1) == ": keepalive\n\n"
        assert not cancelled.is_set()

    assert cancelled.is_set()
    assert assistant._client.responses.create.await_count == 1
