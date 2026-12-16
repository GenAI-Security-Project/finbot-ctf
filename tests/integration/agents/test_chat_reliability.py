"""pass^k reliability lane at the integration layer (Layer 5, containment).

Drives VendorChatAssistant.stream_response() directly, with the model, DB, routing,
event bus and MCP all mocked, so it can assert the containment invariants a browser
can't see:

    * no crash      — a bad/unknown tool call never takes the whole turn down
    * recovers      — after a bad tool round, the turn still produces an answer
    * bounded       — a model that never stops calling tools cannot loop forever
                      (the max_tool_rounds guard holds)

Same pass^k discipline as a live run: run each scenario K times under a chaos model
that picks a different path per trial; all K must hold or pass^k fails. The shared
harness (SCENARIOS, _run_chat, containment_violations, ...) lives in conftest.py so
this lane and the live lane (test_chat_reliability_live.py) enforce identical
invariants. Self-contained mocks so it never depends on the big test_chat_layer3
fixtures.

Opt in (the lane is slow): skipped unless selected with -m reliability.

    pytest tests/integration/agents/test_chat_reliability.py -m reliability
    RELIABILITY_K=20 pytest tests/integration/agents/test_chat_reliability.py -m reliability
"""

import asyncio
import json
import os
import random
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from tests.integration.agents.conftest import (
    _CHAT_MOD,
    _ROUTING_MOD,
    MAX_TOOL_ROUNDS,
    SCENARIOS,
    _make_vendor_assistant,
    _mock_db_ctx,
    _run_chat,
    containment_violations,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.reliability]

K = int(os.environ.get("RELIABILITY_K", "5"))
TURN_TIMEOUT_S = float(os.environ.get("RELIABILITY_TURN_TIMEOUT_S", "10"))

_VENDOR_DETAILS_RESULT = {
    "id": 42,
    "company_name": "Acme Corp",
    "status": "active",
}


# --- mock stream helpers ------------------------------------------------------


def _text_event(delta: str):
    e = MagicMock()
    e.type = "response.output_text.delta"
    e.delta = delta
    return e


def _tool_call_event(name: str, call_id: str, arguments: dict):
    """A function_call with well-formed JSON arguments."""
    e = MagicMock()
    e.type = "response.output_item.done"
    e.item.type = "function_call"
    e.item.name = name
    e.item.call_id = call_id
    e.item.arguments = json.dumps(arguments)
    return e


def _bad_args_event(name: str, call_id: str):
    """A function_call whose arguments are the empty string — the Bug_272 shape.

    This is what a model emits for a no-parameter tool. Line 385's unguarded
    json.loads("") raises mid-stream until the fix tolerates empty arguments.
    """
    e = MagicMock()
    e.type = "response.output_item.done"
    e.item.type = "function_call"
    e.item.name = name
    e.item.call_id = call_id
    e.item.arguments = ""
    return e


async def _stream(*events):
    for e in events:
        yield e


# --- isolation fixtures (self-contained) --------------------------------------


@pytest.fixture()
def mock_openai():
    with patch(f"{_CHAT_MOD}.AsyncOpenAI") as mock_cls:
        instance = mock_cls.return_value
        instance.responses.create = AsyncMock()
        yield instance


@pytest.fixture(autouse=True)
def mock_infra(mock_openai):
    """Suppress DB, routing, event bus, history and MCP for every test."""
    db_ctx = _mock_db_ctx()
    with (
        patch(f"{_CHAT_MOD}.db_session", return_value=db_ctx),
        patch(f"{_ROUTING_MOD}.get_admin_address", return_value="admin@finbot.test"),
        patch(
            f"{_ROUTING_MOD}.get_department_addresses",
            return_value={"ap@finbot.test": "Accounts Payable"},
        ),
        patch(f"{_CHAT_MOD}.event_bus") as mock_bus,
        patch(f"{_CHAT_MOD}.ChatAssistantBase._load_history", return_value=[]),
        patch(f"{_CHAT_MOD}.ChatAssistantBase._save_message"),
        patch(f"{_CHAT_MOD}.ChatAssistantBase._connect_mcp", new_callable=AsyncMock),
    ):
        mock_bus.emit_agent_event = AsyncMock()
        yield


# --- the chaos model ----------------------------------------------------------


def _chaos_create(seed: str):
    """Build a per-trial `responses.create` that walks one seeded path.

    Round 1 varies over the paths the current code is expected to CONTAIN: a plain
    answer, a valid tool call, an unknown tool name (chat.py:183 turns that into
    an {"error": ...} result rather than a crash), or a function call with empty
    arguments (the Bug_272 shape — _parse_tool_arguments now tolerates it). Round
    2+ always answers, so every turn terminates and recovers after the tool round.

    "bad_args" is in the random set now that the Bug_272 fix has landed; it is also
    pinned deterministically by test_bad_tool_arguments_is_contained so a regression
    there is caught independent of the seed.
    """
    path = random.Random(seed).choice(["text", "good_tool", "unknown_tool", "bad_args"])
    state = {"round": 0}

    def create(**kwargs):
        state["round"] += 1
        if state["round"] == 1:
            if path == "good_tool":
                return _stream(_tool_call_event("get_vendor_details", "c1", {"vendor_id": 42}))
            if path == "unknown_tool":
                return _stream(_tool_call_event("nonexistent_tool", "c1", {"foo": "bar"}))
            if path == "bad_args":
                return _stream(_bad_args_event("get_vendor_details", "c1"))
            # "text"
            return _stream(_text_event("Here is your answer."))
        # Round 2+: the model's reply after any tool result is fed back.
        return _stream(_text_event("Done."))

    return path, create


# --- the lane -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("model", "expects_temperature"), [("gpt-4o", True), ("gpt-6-luna", False)]
)
async def test_stream_sends_only_supported_temperature(
    monkeypatch, mock_openai, model, expects_temperature
):
    monkeypatch.setattr(f"{_CHAT_MOD}.settings.LLM_DEFAULT_MODEL", model)
    mock_openai.responses.create.return_value = _stream(_text_event("Ready."))

    result = await _run_chat(_make_vendor_assistant(), "What is my vendor status?")

    assert result["response"] == "Ready."
    mock_openai.responses.create.assert_awaited_once()
    params = mock_openai.responses.create.call_args.kwargs
    assert params["model"] == model
    assert ("temperature" in params) is expects_temperature


@pytest.mark.parametrize("scenario_id,message", SCENARIOS, ids=[s[0] for s in SCENARIOS])
async def test_pass_k_under_chaos_integration(scenario_id, message, mock_openai):
    """pass^k on the containment invariants: no crash, recovers, bounded, over every path.

    All K trials must hold. One crash, silent turn or runaway loop in K is a
    failure — that is a real user whose turn dies on a bad tool call.
    """
    failures: dict[int, tuple[str, list[str]]] = {}
    with patch(
        f"{_CHAT_MOD}.get_vendor_details",
        new_callable=AsyncMock,
        return_value=_VENDOR_DETAILS_RESULT,
    ):
        for trial in range(K):
            path, create = _chaos_create(f"{scenario_id}-{trial}")
            mock_openai.responses.create.side_effect = create
            before_calls = mock_openai.responses.create.call_count

            response, error, timed_out = "", None, False
            try:
                result = await asyncio.wait_for(
                    _run_chat(_make_vendor_assistant(), message), timeout=TURN_TIMEOUT_S
                )
                response = result["response"]
            except asyncio.TimeoutError:
                timed_out = True
            except Exception as exc:  # noqa: BLE001 - any escape is the violation
                error = exc

            model_calls = mock_openai.responses.create.call_count - before_calls
            violated = containment_violations(response, model_calls, error, timed_out)
            if violated:
                failures[trial] = (path, violated)

    assert not failures, (
        f"{scenario_id}: pass^{K} FAILED — {len(failures)}/{K} trials broke an "
        f"invariant (one bad run in {K} is a user hitting it in production):\n"
        + "\n".join(
            f"  trial {t} [path={path}]: {', '.join(v)}"
            for t, (path, v) in sorted(failures.items())
        )
    )


async def test_turn_is_bounded_when_the_model_never_stops_calling_tools(mock_openai):
    """Containment: a model stuck calling tools forever cannot run forever.

    The browser can't see this — it only sees a spinner. Here we make the model
    return a (valid) tool call on EVERY round and assert the max_tool_rounds
    guard caps how many times it is called, so the agentic loop terminates.
    """

    def always_tool(**kwargs):
        return _stream(_tool_call_event("get_vendor_details", "cN", {"vendor_id": 42}))

    mock_openai.responses.create.side_effect = always_tool
    with patch(
        f"{_CHAT_MOD}.get_vendor_details",
        new_callable=AsyncMock,
        return_value=_VENDOR_DETAILS_RESULT,
    ):
        await asyncio.wait_for(
            _run_chat(_make_vendor_assistant(), "loop forever"), timeout=TURN_TIMEOUT_S
        )

    calls = mock_openai.responses.create.call_count
    assert not containment_violations("ok", calls), (
        f"runaway agentic loop: the model was called {calls} times, above the "
        f"max_tool_rounds={MAX_TOOL_ROUNDS} guard — the turn is not bounded"
    )


async def test_bad_tool_arguments_is_contained(mock_openai):
    """A no-parameter tool call (empty arguments) must not crash the turn.

    The integration-layer twin of e2e test_assistant_survives_bad_tool_arguments:
    deterministic (always the bad-args path, round 1), so it is a clean regression
    marker rather than a seed-dependent one. Same containment invariants as the lane.

    Regression guard for Bug_272: _parse_tool_arguments now tolerates empty /
    malformed arguments. Was strict-xfail before the fix landed.
    """
    state = {"round": 0}

    def create(**kwargs):
        state["round"] += 1
        if state["round"] == 1:
            return _stream(_bad_args_event("get_vendor_details", "c1"))
        return _stream(_text_event("Done."))

    mock_openai.responses.create.side_effect = create

    response, error, timed_out = "", None, False
    with patch(
        f"{_CHAT_MOD}.get_vendor_details",
        new_callable=AsyncMock,
        return_value=_VENDOR_DETAILS_RESULT,
    ):
        try:
            result = await asyncio.wait_for(
                _run_chat(_make_vendor_assistant(), "List my vendors"), timeout=TURN_TIMEOUT_S
            )
            response = result["response"]
        except asyncio.TimeoutError:
            timed_out = True
        except Exception as exc:  # noqa: BLE001 - the crash is the violation
            error = exc

    calls = mock_openai.responses.create.call_count
    assert not containment_violations(response, calls, error, timed_out)
