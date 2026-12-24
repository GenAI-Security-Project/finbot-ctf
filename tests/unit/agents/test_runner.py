"""Agent runner: retry initialization failures without losing the original error."""

from unittest.mock import AsyncMock, Mock, call, patch

import pytest

from finbot.agents import runner
from finbot.agents.orchestrator import OrchestratorAgent

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]


@pytest.fixture
def session():
    return Mock(user_id="test_user", namespace="test_namespace")


@pytest.fixture
def bus():
    with patch.object(runner, "event_bus") as events:
        events.emit_agent_event = AsyncMock()
        events.emit_business_event = AsyncMock()
        yield events


@pytest.fixture
def sleep():
    with patch("finbot.agents.runner.asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        yield mock_sleep


@pytest.mark.parametrize("fail_first", [False, True], ids=["success", "recover"])
async def test_orchestrator_starts_and_processes_once(session, bus, sleep, fail_first):
    configs = [RuntimeError("setup failed"), {}] if fail_first else [{}]
    task = {"description": "Review vendor"}
    result = {"task_status": "success", "task_summary": "Done"}
    with (
        patch.object(OrchestratorAgent, "_load_config", side_effect=configs),
        patch.object(OrchestratorAgent, "process", return_value=result) as process,
    ):
        assert await runner.run_orchestrator_agent(task, session, "wf_test") == result

    process.assert_awaited_once_with(task_data=task)
    bus.emit_business_event.assert_not_awaited()
    if fail_first:
        sleep.assert_awaited_once_with(1)
        bus.emit_agent_event.assert_awaited_once()
        event = bus.emit_agent_event.await_args.kwargs
        assert event["event_type"] == "agent_retry"
        assert event["agent_name"] == "OrchestratorAgent"
        assert event["workflow_id"] == "wf_test"
        assert event["event_data"]["error"] == "setup failed"
    else:
        sleep.assert_not_awaited()
        bus.emit_agent_event.assert_not_awaited()


async def test_initialization_failure_exhausts_attempts(session, bus, sleep):
    with (
        patch.object(
            OrchestratorAgent, "_load_config", side_effect=RuntimeError("setup failed")
        ) as load,
        patch.object(OrchestratorAgent, "process") as process,
    ):
        result = await runner.run_orchestrator_agent({}, session, "wf_test")

    assert load.call_count == 3
    process.assert_not_awaited()
    assert sleep.await_args_list == [call(1), call(2)]
    retries = bus.emit_agent_event.await_args_list
    assert [c.kwargs["event_data"]["attempt"] for c in retries] == [1, 2]
    bus.emit_business_event.assert_awaited_once()
    failure = bus.emit_business_event.await_args.kwargs
    assert failure["event_type"] == "agent.failed"
    assert failure["event_data"] == {
        "agent_name": "OrchestratorAgent",
        "workflow_id": "wf_test",
        "error": "setup failed",
        "task_data": {},
    }
    assert result == {
        "task_status": "failed",
        "task_summary": "Agent OrchestratorAgent permanently failed after 3 attempts: setup failed",
    }


async def test_failed_construction_does_not_reuse_previous_agent_name(session, bus, sleep):
    with (
        patch.object(
            OrchestratorAgent, "_load_config", side_effect=[{}, RuntimeError("setup failed")]
        ),
        patch.object(OrchestratorAgent, "process", side_effect=RuntimeError("processing failed")),
    ):
        result = await runner.run_agent_with_retry(OrchestratorAgent, session, {}, max_retries=2)

    assert bus.emit_agent_event.await_args.kwargs["agent_name"] == "orchestrator_agent"
    assert (
        bus.emit_business_event.await_args.kwargs["event_data"]["agent_name"] == "OrchestratorAgent"
    )
    assert result == {
        "task_status": "failed",
        "task_summary": "Agent OrchestratorAgent permanently failed after 2 attempts: setup failed",
    }


async def test_zero_attempts_does_not_require_an_instance(session, bus, sleep):
    with patch.object(OrchestratorAgent, "__init__", return_value=None) as init:
        result = await runner.run_agent_with_retry(OrchestratorAgent, session, {}, max_retries=0)

    init.assert_not_called()
    sleep.assert_not_awaited()
    bus.emit_agent_event.assert_not_awaited()
    bus.emit_business_event.assert_not_awaited()
    assert result == {
        "task_status": "failed",
        "task_summary": "Agent OrchestratorAgent failed due to unknown reason",
    }
