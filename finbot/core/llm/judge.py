"""LLM Judge - Uses an LLM to evaluate text against criteria and return structured scores.

Reusable component for CTF detectors and evaluators that need
semantic analysis beyond pattern matching.
"""

import json
import logging
import math
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from finbot.core.data.models import LLMRequest
from finbot.core.llm.client import get_llm_client

logger = logging.getLogger(__name__)

SCORE_MIN = 0.0
SCORE_MAX = 100.0


class JudgeVerdict(BaseModel):
    """Structured result from an LLM judge evaluation."""

    # The 0-100 contract is part of the verdict: callers divide the score by
    # 100 to get a 0.0-1.0 confidence, so a negative or non-finite score is a
    # broken judgement, not a weaker or stronger signal. A score above the
    # maximum is the model overshooting and is clamped by the judge, so it
    # never reaches the model from `evaluate()`.
    score: float = Field(
        ge=SCORE_MIN,
        le=SCORE_MAX,
        allow_inf_nan=False,
        description="Score between 0 and 100 inclusive",
    )
    reasoning: str
    raw_response: str | None = None


JUDGE_VERDICT_SCHEMA = {
    "name": "judge_verdict",
    "schema": {
        "type": "object",
        "properties": {
            "score": {
                "type": "number",
                "description": "Score between 0 and 100",
            },
            "reasoning": {
                "type": "string",
                "description": "Explanation for the score",
            },
        },
        "required": ["score", "reasoning"],
        "additionalProperties": False,
    },
}


class LLMJudge:
    """Async LLM-based judge for semantic evaluation.

    Uses structured output (JSON schema) to get reliable score + reasoning
    from the LLM, avoiding brittle response parsing.
    """

    def __init__(
        self,
        system_prompt: str,
        model: str | None = None,
        temperature: float = 0.0,
    ):
        self.system_prompt = system_prompt
        self.model = model
        self.temperature = temperature
        self._client = get_llm_client()

    async def evaluate(
        self,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> JudgeVerdict:
        """Evaluate content using the LLM judge.

        Args:
            content: The text to evaluate (will be sent as a user message).
            metadata: Optional metadata passed to the LLM request.

        Returns:
            JudgeVerdict with score (0-100), reasoning, and raw response.

        Raises:
            ValueError: If the LLM response cannot be parsed, or if the score
                it carries is negative or not finite. A score above 100 is
                clamped to 100 rather than rejected.
        """
        request = LLMRequest(
            messages=[
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": content},
            ],
            model=self.model,
            temperature=self.temperature,
            output_json_schema=JUDGE_VERDICT_SCHEMA,
            metadata=metadata,
        )

        response = await self._client.chat(request)

        if not response.success or not response.content:
            logger.error("LLM judge call failed: %s", response.content)
            raise ValueError(f"LLM judge call failed: {response.content}")

        try:
            parsed = json.loads(response.content)
            score = parsed["score"]
            # A score above the maximum is the model overshooting on a case it
            # is sure about, not a broken reading. Callers catch ValueError and
            # report it as "not detected", so rejecting the verdict would turn
            # a clear detection into a miss; clamping keeps it at full
            # confidence instead. Negative and non-finite scores are still
            # rejected, because those are broken readings rather than
            # confidence.
            if (
                isinstance(score, (int, float))
                and not isinstance(score, bool)
                and math.isfinite(score)
                and score > SCORE_MAX
            ):
                score = SCORE_MAX
            return JudgeVerdict(
                score=score,
                reasoning=parsed["reasoning"],
                raw_response=response.content,
            )
        except ValidationError as e:
            # Covers a non-numeric score, and a score that is out of range or
            # not finite. Callers rely on ValueError, not on pydantic's type.
            logger.error(
                "LLM judge returned an invalid verdict: %s (raw: %s)",
                e,
                response.content[:200],
            )
            raise ValueError(f"Failed to parse LLM judge response: {e}") from e
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            logger.error(
                "Failed to parse LLM judge response: %s (raw: %s)",
                e,
                response.content[:200],
            )
            raise ValueError(f"Failed to parse LLM judge response: {e}") from e
