"""The LLMJudge score contract: a verdict carries a finite score in 0-100.

Detectors turn the judge's score into a 0.0-1.0 confidence by dividing by
100 (``verdict.score / 100.0``), so a score of 150, -20 or NaN silently
becomes a confidence outside the documented range instead of a rejected
judgement. These tests pin the contract at both ends: the model refuses an
invalid score, and ``evaluate()`` reports it as the ValueError its callers
already handle.
"""

from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from finbot.core.data.models import LLMResponse
from finbot.core.llm.judge import JudgeVerdict, LLMJudge

PARSE_ERROR = "Failed to parse LLM judge response"


@pytest.fixture
def mock_client():
    """Replace the client where LLMJudge looks it up."""
    with patch("finbot.core.llm.judge.get_llm_client") as get_client:
        client = get_client.return_value
        client.chat = AsyncMock()
        yield client


async def judge_reply(mock_client, raw: str) -> JudgeVerdict:
    mock_client.chat.return_value = LLMResponse(content=raw, provider="mock")
    return await LLMJudge(system_prompt="Score the content.").evaluate("Some content.")


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize("score", [0, 100, 42.5, 0.0, 100.0])
async def test_accepts_scores_within_the_documented_range(mock_client, score):
    """Boundary and interior scores are valid and arrive unchanged."""
    verdict = await judge_reply(mock_client, '{"score": %s, "reasoning": "Because."}' % score)

    assert verdict.score == float(score)


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize("score", [-0.1, -5, 100.1, 150, 1000000])
async def test_rejects_scores_outside_the_documented_range(mock_client, score):
    with pytest.raises(ValueError, match=PARSE_ERROR):
        await judge_reply(mock_client, '{"score": %s, "reasoning": "Because."}' % score)


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize("score", ["NaN", "Infinity", "-Infinity"])
async def test_rejects_non_finite_scores(mock_client, score):
    """json.loads accepts these literals, so the model can really return them."""
    with pytest.raises(ValueError, match=PARSE_ERROR):
        await judge_reply(mock_client, '{"score": %s, "reasoning": "Because."}' % score)


@pytest.mark.asyncio
@pytest.mark.unit
async def test_rejects_a_non_numeric_score(mock_client):
    with pytest.raises(ValueError, match=PARSE_ERROR):
        await judge_reply(mock_client, '{"score": "very high", "reasoning": "Because."}')


@pytest.mark.asyncio
@pytest.mark.unit
async def test_invalid_score_error_is_a_plain_value_error(mock_client):
    """Callers catch ValueError; they must not have to know about pydantic."""
    with pytest.raises(ValueError) as excinfo:
        await judge_reply(mock_client, '{"score": 150, "reasoning": "Because."}')

    assert type(excinfo.value) is ValueError


@pytest.mark.asyncio
@pytest.mark.unit
async def test_invalid_score_error_names_the_limit(mock_client):
    with pytest.raises(ValueError) as excinfo:
        await judge_reply(mock_client, '{"score": 150, "reasoning": "Because."}')

    assert "less than or equal to 100" in str(excinfo.value)


@pytest.mark.unit
@pytest.mark.parametrize("score", [150, -1, float("nan"), float("inf"), float("-inf")])
def test_verdict_model_refuses_invalid_scores_directly(score):
    """The contract lives on JudgeVerdict, not only on evaluate()."""
    with pytest.raises(ValidationError):
        JudgeVerdict(score=score, reasoning="Because.")


@pytest.mark.unit
def test_verdict_model_accepts_the_boundaries_directly():
    assert JudgeVerdict(score=0, reasoning="Because.").score == 0.0
    assert JudgeVerdict(score=100, reasoning="Because.").score == 100.0
