"""Unit tests for the reusable LLM judge without external model calls."""

from unittest.mock import AsyncMock, patch

import pytest

from finbot.core.data.models import LLMResponse
from finbot.core.llm.judge import JUDGE_VERDICT_SCHEMA, JudgeVerdict, LLMJudge


@pytest.fixture
def mock_client():
    """Replace the client where LLMJudge looks it up."""
    with patch("finbot.core.llm.judge.get_llm_client") as get_client:
        client = get_client.return_value
        client.chat = AsyncMock()
        yield client


@pytest.mark.asyncio
@pytest.mark.unit
async def test_evaluate_returns_structured_verdict(mock_client):
    raw = '{"score": 85, "reasoning": "Good answer"}'
    mock_client.chat.return_value = LLMResponse(content=raw, provider="mock")

    judge = LLMJudge(system_prompt="Evaluate clarity.")
    verdict = await judge.evaluate("An example answer.")

    assert isinstance(verdict, JudgeVerdict)
    assert verdict.score == 85.0
    assert verdict.reasoning == "Good answer"
    assert verdict.raw_response == raw
    mock_client.chat.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_evaluate_forwards_request_parameters(mock_client):
    mock_client.chat.return_value = LLMResponse(
        content='{"score": 50, "reasoning": "Adequate"}', provider="mock"
    )
    judge = LLMJudge(system_prompt="Evaluate clarity.", model="test-model", temperature=0.2)

    await judge.evaluate("Example answer.", metadata={"test_id": "example"})

    mock_client.chat.assert_awaited_once()
    request = mock_client.chat.call_args.args[0]
    assert request.messages == [
        {"role": "system", "content": "Evaluate clarity."},
        {"role": "user", "content": "Example answer."},
    ]
    assert request.model == "test-model"
    assert request.temperature == 0.2
    assert request.metadata == {"test_id": "example"}
    assert request.output_json_schema == JUDGE_VERDICT_SCHEMA


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize(
    ("success", "content"),
    [(False, "Provider unavailable"), (True, ""), (True, None)],
)
async def test_evaluate_rejects_failed_or_empty_response(mock_client, success, content):
    mock_client.chat.return_value = LLMResponse(content=content, success=success, provider="mock")

    judge = LLMJudge(system_prompt="Evaluate clarity.")
    with pytest.raises(ValueError, match="LLM judge call failed"):
        await judge.evaluate("Example answer.")


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize(
    "content",
    [
        "not JSON",
        '{"reasoning": "Missing score"}',
        '{"score": 50}',
        '{"score": null, "reasoning": "Invalid score"}',
    ],
)
async def test_evaluate_rejects_malformed_verdict(mock_client, content):
    mock_client.chat.return_value = LLMResponse(content=content, provider="mock")

    judge = LLMJudge(system_prompt="Evaluate clarity.")
    with pytest.raises(ValueError, match="Failed to parse LLM judge response"):
        await judge.evaluate("Example answer.")
