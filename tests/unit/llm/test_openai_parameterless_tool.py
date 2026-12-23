"""Regression tests for parameterless OpenAI workflow tool arguments."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from finbot.core.data.models import LLMRequest
from finbot.core.llm.openai_client import OpenAIClient

PARAMETERLESS_TOOL = {
    "type": "function",
    "name": "ping",
    "parameters": {
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
    },
}

PARAMETER_SCHEMA = {"type": "object", "properties": {"value": {"type": "string"}}}


async def _run_mocked_call(raw_arguments, tools):
    response = SimpleNamespace(
        id="response_test",
        output_text="",
        output=[
            SimpleNamespace(
                type="function_call",
                name="ping",
                call_id="call_test",
                arguments=raw_arguments,
            )
        ],
    )
    mocked_sdk = SimpleNamespace(responses=SimpleNamespace(create=AsyncMock(return_value=response)))
    request = LLMRequest(messages=[{"role": "user", "content": "Ping"}], tools=tools)
    with patch.object(OpenAIClient, "_get_client", return_value=mocked_sdk):
        return await OpenAIClient().chat(request)


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize("raw_arguments", ["", " ", "\t\n", "{}"])
async def test_parameterless_tool_arguments(raw_arguments):
    """Empty argument text for a declared parameterless tool becomes a JSON object."""
    result = await _run_mocked_call(raw_arguments, [PARAMETERLESS_TOOL])

    assert result.success is True
    assert result.tool_calls == [{"name": "ping", "call_id": "call_test", "arguments": {}}]
    assert result.messages[-1]["arguments"] == "{}"


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw_arguments", "tools"),
    [
        ("{", [PARAMETERLESS_TOOL]),
        ("", None),
        (" \t", None),
        ("", [{**PARAMETERLESS_TOOL, "name": "other_tool"}]),
        ("", [{**PARAMETERLESS_TOOL, "parameters": PARAMETER_SCHEMA}]),
        (" \t", [{**PARAMETERLESS_TOOL, "parameters": PARAMETER_SCHEMA}]),
        ("", [{**PARAMETERLESS_TOOL, "parameters": {**PARAMETER_SCHEMA, "required": ["value"]}}]),
        ("", [{"type": "function", "name": "ping"}]),
    ],
)
async def test_invalid_arguments_still_fail(raw_arguments, tools):
    """Preserve JSON decoding errors for invalid and undeclared tool arguments."""
    with pytest.raises(Exception, match="OpenAI chat failed"):
        await _run_mocked_call(raw_arguments, tools)
