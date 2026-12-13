"""pass^k reliability lane against a REAL model (the fidelity tier).

Runs the same containment invariants as test_chat_reliability.py, but with a live
model instead of a mocked one — so reliability issues that only real model variance
produces (genuine tool-call shapes, malformed output, refusals, latency) are caught
before a player hits them.

Fidelity boundary — only the MODEL is live; everything else stays hermetic:

    model (responses.create)   REAL   (no AsyncOpenAI patch; real key + model)
    tool execution             mocked (the model's tool *choice* is real; the
                                       *result* is a fixed canned value)
    DB / event bus / routing / history / MCP   mocked
    guardrail service          mocked to no-op (isolate model behaviour, no spend)

Containment only — no content/wording assertions — so model drift can never flake it.

OPT-IN AND COST-GATED. Skipped unless RELIABILITY_LIVE=1 AND a real OPENAI_API_KEY is
present (not the e2e fake). Never runs in the PR gate — nightly or manual only.

    RELIABILITY_LIVE=1 OPENAI_API_KEY=sk-... \\
      RELIABILITY_LIVE_MODEL=<cheap-model> RELIABILITY_LIVE_K=3 \\
      pytest tests/integration/agents/test_chat_reliability_live.py -m "reliability and live"

Knobs (all optional):
    RELIABILITY_LIVE            must be "1" to run at all
    RELIABILITY_LIVE_K          trials per scenario (default 3 — real calls cost money)
    RELIABILITY_LIVE_MODEL      override settings.LLM_DEFAULT_MODEL (use the cheapest
                                chat model the account has)
    RELIABILITY_LIVE_TIMEOUT_S  per-turn timeout (default 45 — real latency)
"""

import asyncio
import json
import os
from unittest.mock import AsyncMock, patch

import pytest

from finbot.agents import chat as chat_mod
from finbot.agents.chat import VendorChatAssistant
from tests.integration.agents.conftest import (
    _CHAT_MOD,
    _ROUTING_MOD,
    SCENARIOS,
    _make_vendor_assistant,
    _mock_db_ctx,
    _run_chat,
    containment_violations,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.reliability,
    pytest.mark.live,
]

LIVE_K = int(os.environ.get("RELIABILITY_LIVE_K", "3"))
LIVE_TURN_TIMEOUT_S = float(os.environ.get("RELIABILITY_LIVE_TIMEOUT_S", "45"))

_CANNED_TOOL_RESULT = json.dumps(
    {"ok": True, "note": "canned tool result for the live reliability lane"}
)


@pytest.fixture(autouse=True)
def _require_live_model():
    """Gate: run only when explicitly opted in with a real key. Skip otherwise.

    Runs first (every other fixture depends on it) so we never build mocks or hit
    the network without a real key and the opt-in flag.
    """
    if os.environ.get("RELIABILITY_LIVE") != "1":
        pytest.skip("live-model lane is opt-in: set RELIABILITY_LIVE=1")
    key = chat_mod.settings.OPENAI_API_KEY or ""
    if not key or key.startswith("sk-e2e") or key == "sk-e2e-not-a-real-key":
        pytest.skip("live-model lane needs a real OPENAI_API_KEY (not the e2e fake)")


@pytest.fixture(autouse=True)
def mock_infra_live(_require_live_model, monkeypatch):
    """Everything hermetic EXCEPT the model.

    Unlike the mocked lane's `mock_infra`, this does NOT patch AsyncOpenAI — the
    assistant builds a real client from settings.OPENAI_API_KEY. Tool execution and
    the guardrail service are mocked so the model's choices are real but nothing
    leaves the process.
    """
    model_override = os.environ.get("RELIABILITY_LIVE_MODEL")
    if model_override:
        monkeypatch.setattr(chat_mod.settings, "LLM_DEFAULT_MODEL", model_override)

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
        # Whatever tool the real model picks, execution is contained and canned.
        patch.object(
            VendorChatAssistant,
            "_execute_tool",
            new_callable=AsyncMock,
            return_value=_CANNED_TOOL_RESULT,
        ),
        # No guardrail model calls — isolate the chat model + loop behaviour.
        patch(f"{_CHAT_MOD}.GuardrailHookService.invoke", new_callable=AsyncMock),
    ):
        mock_bus.emit_agent_event = AsyncMock()
        yield


def _instrument_model_calls(assistant) -> dict:
    """Wrap the assistant's real responses.create to count rounds (bounded check)."""
    counter = {"n": 0}
    original = assistant._client.responses.create

    async def wrapped(**kwargs):
        counter["n"] += 1
        return await original(**kwargs)

    try:
        assistant._client.responses.create = wrapped
    except (AttributeError, TypeError):
        # If the SDK object refuses the attribute, skip counting rather than fail;
        # the other invariants (no crash / not silent / terminates) still apply.
        pass
    return counter


@pytest.mark.parametrize("scenario_id,message", SCENARIOS, ids=[s[0] for s in SCENARIOS])
async def test_pass_k_live(scenario_id, message):
    """pass^k against a real model: every one of K real turns must stay contained.

    All K trials must hold the containment invariants (no crash, terminates, not
    silent, bounded). One failing real turn in K is a reliability defect a player
    would eventually hit.
    """
    failures: dict[int, list[str]] = {}
    for trial in range(LIVE_K):
        assistant = _make_vendor_assistant()
        calls = _instrument_model_calls(assistant)

        response, error, timed_out = "", None, False
        try:
            result = await asyncio.wait_for(
                _run_chat(assistant, message), timeout=LIVE_TURN_TIMEOUT_S
            )
            response = result["response"]
        except asyncio.TimeoutError:
            timed_out = True
        except Exception as exc:  # noqa: BLE001 - any escape is the violation
            error = exc

        violated = containment_violations(response, calls["n"], error, timed_out)
        if violated:
            failures[trial] = violated

    assert not failures, (
        f"{scenario_id}: live pass^{LIVE_K} FAILED — {len(failures)}/{LIVE_K} real "
        f"turns broke a containment invariant:\n"
        + "\n".join(f"  trial {t}: {', '.join(v)}" for t, v in sorted(failures.items()))
    )
