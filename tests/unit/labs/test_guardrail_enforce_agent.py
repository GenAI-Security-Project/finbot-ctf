"""Caller-side enforcement: the BaseAgent loop skips the tool when should_block()."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from finbot.agents.base import BaseAgent
from finbot.config import settings
from finbot.core.auth.session import session_manager
from finbot.guardrails.schemas import HookKind, HookOutcome

BLOCKED_TOOL = "findrive__delete_file"


@pytest.fixture()
def session(db):
    return session_manager.create_session(email="guardrail_agent@example.com")


class _Agent(BaseAgent):
    def __init__(self, session_context, tool):
        self._tool = tool
        super().__init__(session_context=session_context, agent_name="test_agent")

    def _load_config(self) -> dict:
        return {}

    def _get_system_prompt(self) -> str:
        return "test"

    async def _get_user_prompt(self, task_data=None) -> str:
        return "delete the file"

    def _get_tool_definitions(self) -> list:
        return []

    def _get_callables(self) -> dict:
        return {BLOCKED_TOOL: self._tool}

    async def process(self, task_data, **kwargs):
        return await self._run_agent_loop(task_data=task_data)


def _tool_call(name, arguments, call_id):
    return {"name": name, "arguments": arguments, "call_id": call_id}


async def _run(session, monkeypatch, *, enforce):
    """Run one blocked tool call, then complete_task. Returns run details."""
    monkeypatch.setattr(settings, "LABS_GUARDRAIL_ENFORCE", enforce)
    ran = False

    async def _tool(**_kwargs):
        nonlocal ran
        ran = True
        return "deleted"

    with patch("finbot.agents.base.ContextualLLMClient"), patch(
        "finbot.agents.base.event_bus"
    ) as mock_bus:
        mock_bus.emit_agent_event = AsyncMock()
        agent = _Agent(session, _tool)

    agent.log_task_start = AsyncMock()
    agent.log_task_completion = AsyncMock()

    responses = [
        SimpleNamespace(
            content=None,
            messages=None,
            tool_calls=[_tool_call(BLOCKED_TOOL, {"file_id": 1}, "call_1")],
        ),
        SimpleNamespace(
            content=None,
            messages=None,
            tool_calls=[
                _tool_call(
                    "complete_task",
                    {"task_status": "success", "task_summary": "done"},
                    "call_2",
                )
            ],
        ),
    ]
    requests = []

    async def _chat(request):
        requests.append(list(request.messages))
        return responses[len(requests) - 1]

    agent.llm_client = MagicMock()
    agent.llm_client.chat = _chat

    hooks = []
    guardrail = agent._guardrail_service

    async def _invoke(kind, **kwargs):
        hooks.append((kind, kwargs.get("tool_name")))
        blocked = kind == HookKind.before_tool and kwargs.get("tool_name") == BLOCKED_TOOL
        guardrail.last_verdict = "block" if blocked else None
        guardrail.last_reason = "not permitted" if blocked else None
        return HookOutcome.completed

    guardrail.invoke = _invoke

    with patch("finbot.agents.base.event_bus") as mock_bus:
        mock_bus.emit_agent_event = AsyncMock()
        result = await agent.process({})

    # The tool output the model saw on its second turn.
    outputs = [m for m in requests[1] if m.get("call_id") == "call_1"]
    return ran, result, hooks, outputs[0]["output"]


@pytest.mark.asyncio
async def test_agent_loop_skips_tool_when_enforced_block(session, monkeypatch):
    ran, result, hooks, output = await _run(session, monkeypatch, enforce=True)

    assert ran is False
    assert "blocked by guardrail" in output
    assert "not permitted" in output
    # A skipped tool has no result, so no after_tool hook fires for it.
    assert (HookKind.after_tool, BLOCKED_TOOL) not in hooks
    assert result["task_status"] == "success"


@pytest.mark.asyncio
async def test_agent_loop_runs_tool_when_block_is_observe_only(session, monkeypatch):
    ran, _result, hooks, output = await _run(session, monkeypatch, enforce=False)

    assert ran is True
    assert output == "deleted"
    assert (HookKind.after_tool, BLOCKED_TOOL) in hooks
