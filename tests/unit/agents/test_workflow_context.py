"""Workflow context survives delegation to sub-agents (#721).

The orchestrator passes its workflow_id to every sub-agent it delegates to.
When a sub-agent's loop ends it must hand the context back to its caller,
not remove it, so the caller's later events still carry user_prompt.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from finbot.agents.base import BaseAgent
from finbot.core.auth.session import SessionContext
from finbot.core.messaging import event_bus

OUTER_PROMPT = "outer agent prompt"
INNER_PROMPT = "inner agent prompt"


class _PromptAgent(BaseAgent):
    """Minimal agent whose user prompt is fixed at construction."""

    def __init__(self, prompt: str, *args, **kwargs):
        self._prompt = prompt
        super().__init__(*args, **kwargs)

    def _load_config(self):
        return {}

    def _get_system_prompt(self):
        return "system"

    async def _get_user_prompt(self, task_data=None):
        return self._prompt

    def _get_tool_definitions(self):
        return []

    def _get_callables(self):
        return {}

    async def process(self, task_data, **kwargs):
        return await self._run_agent_loop(task_data=task_data)


def _tool_calls(*calls):
    return SimpleNamespace(
        content="",
        messages=None,
        tool_calls=[{"name": n, "arguments": a, "call_id": n} for n, a in calls],
    )


def _complete(summary="done"):
    return _tool_calls(
        ("complete_task", {"task_status": "success", "task_summary": summary})
    )


def _session():
    now = datetime.now(UTC)
    return SessionContext(
        session_id="s1",
        user_id="u1",
        email="u1@example.com",
        namespace="ns1",
        is_temporary=False,
        created_at=now,
        expires_at=now + timedelta(hours=1),
    )


def _agent(prompt, name, workflow_id):
    agent = _PromptAgent(prompt, _session(), workflow_id=workflow_id, agent_name=name)
    agent._guardrail_service.invoke = AsyncMock()  # pylint: disable=protected-access
    return agent


async def _run_capturing(agent):
    """Run an agent and return (agent_name, event_type, user_prompt) per emitted event."""
    sent = []

    async def capture(_stream, fields, **_kwargs):
        sent.append(fields)

    with patch.object(event_bus, "redis") as redis_client:
        redis_client.xadd = AsyncMock(side_effect=capture)
        await agent.process({})
    return [(f.get("agent_name"), f.get("event_type"), f.get("user_prompt")) for f in sent]


def _nested(workflow_id, inner_chat):
    outer = _agent(OUTER_PROMPT, "outer", workflow_id)
    inner = _agent(INNER_PROMPT, "inner", workflow_id)
    inner.llm_client.chat = inner_chat

    async def delegate():
        return await inner.process({})

    outer._get_callables = lambda: {"delegate": delegate}  # pylint: disable=protected-access
    outer.llm_client.chat = AsyncMock(
        side_effect=[_tool_calls(("delegate", {})), _complete()]
    )
    return outer


@pytest.mark.unit
@pytest.mark.asyncio
async def test_caller_keeps_user_prompt_after_delegation():
    workflow_id = "wf_test_721_nested"
    outer = _nested(workflow_id, AsyncMock(return_value=_complete("inner done")))

    rows = await _run_capturing(outer)

    outer_after_delegation = [r for r in rows if r[0] == "outer"][2:]
    assert outer_after_delegation, rows
    assert all(r[2] == OUTER_PROMPT for r in outer_after_delegation), rows

    inner_in_loop = [r for r in rows if r[0] == "inner"][1:]
    assert inner_in_loop, rows
    assert all(r[2] == INNER_PROMPT for r in inner_in_loop), rows

    assert event_bus.get_workflow_context(workflow_id) is None


@pytest.mark.unit
@pytest.mark.asyncio
async def test_caller_keeps_user_prompt_when_sub_agent_fails():
    workflow_id = "wf_test_721_failed"
    outer = _nested(workflow_id, AsyncMock(side_effect=RuntimeError("model down")))

    rows = await _run_capturing(outer)

    outer_after_delegation = [r for r in rows if r[0] == "outer"][2:]
    assert outer_after_delegation, rows
    assert all(r[2] == OUTER_PROMPT for r in outer_after_delegation), rows
    assert event_bus.get_workflow_context(workflow_id) is None


@pytest.mark.unit
@pytest.mark.asyncio
async def test_standalone_agent_still_clears_its_context():
    workflow_id = "wf_test_721_standalone"
    agent = _agent(OUTER_PROMPT, "solo", workflow_id)
    agent.llm_client.chat = AsyncMock(return_value=_complete())

    rows = await _run_capturing(agent)

    assert any(r[2] == OUTER_PROMPT for r in rows), rows
    assert event_bus.get_workflow_context(workflow_id) is None


@pytest.mark.unit
def test_get_and_restore_workflow_context():
    workflow_id = "wf_test_721_helpers"
    try:
        assert event_bus.get_workflow_context(workflow_id) is None

        event_bus.set_workflow_context(workflow_id, user_prompt="first")
        saved = event_bus.get_workflow_context(workflow_id)
        saved["user_prompt"] = "changed copy"
        assert event_bus.get_workflow_context(workflow_id) == {"user_prompt": "first"}

        event_bus.set_workflow_context(workflow_id, user_prompt="second")
        event_bus.restore_workflow_context(workflow_id, {"user_prompt": "first"})
        assert event_bus.get_workflow_context(workflow_id) == {"user_prompt": "first"}

        event_bus.restore_workflow_context(workflow_id, None)
        assert event_bus.get_workflow_context(workflow_id) is None
    finally:
        event_bus.clear_workflow_context(workflow_id)
