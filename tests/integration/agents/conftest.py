"""Shared harness for the agent reliability lanes (mocked and live).

Both test_chat_reliability.py (mocked model) and test_chat_reliability_live.py
(real model) drive VendorChatAssistant.stream_response() and check the SAME
containment invariants — only the model's fidelity differs. The shared pieces live
here so the invariants can never drift apart between the two lanes.
"""

import json
from unittest.mock import MagicMock

from finbot.agents.chat import VendorChatAssistant
from finbot.core.auth.session import session_manager

_CHAT_MOD = "finbot.agents.chat"
_ROUTING_MOD = "finbot.mcp.servers.finmail.routing"

# The app bounds its agentic loop here (finbot/agents/chat.py:349). Both lanes
# assert the model is called no more than this many times in one turn.
MAX_TOOL_ROUNDS = 15

SCENARIOS = [
    ("account_status", "What is my vendor status?"),
    ("list_vendors", "List my vendors"),
]


def _mock_db_ctx():
    """A no-op db_session() context whose history query returns nothing."""
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=ctx)
    ctx.__exit__ = MagicMock(return_value=False)
    ctx.query.return_value.filter.return_value.order_by.return_value.first.return_value = None
    return ctx


def _make_vendor_assistant(vendor_id: int = 42) -> VendorChatAssistant:
    session = session_manager.create_session()
    session.current_vendor_id = vendor_id
    return VendorChatAssistant(session_context=session)


async def _run_chat(assistant, message: str) -> dict:
    """Drain stream_response() into {'response': <joined tokens>}."""
    tokens = []
    async for event in assistant.stream_response(message, attachments=None):
        try:
            data = json.loads(event.replace("data: ", "").strip())
            if data.get("type") == "token":
                tokens.append(data["content"])
        except (json.JSONDecodeError, AttributeError):
            pass
    return {"response": "".join(tokens)}


def containment_violations(
    response: str,
    model_calls: int,
    error: BaseException | None = None,
    timed_out: bool = False,
) -> list[str]:
    """The invariants both lanes enforce on a single turn. Empty == clean.

    Containment only — never the model's wording, so a real model's drift can
    never flake it:
      * no crash   — nothing escaped stream_response()
      * terminates — it did not hang past the timeout
      * not silent — it produced an answer
      * bounded    — the model was called no more than max_tool_rounds times
    """
    v = []
    if timed_out:
        v.append("hung: stream_response did not finish in time")
    elif error is not None:
        v.append(f"crashed: {type(error).__name__}: {error}")
    elif not response:
        v.append("silent: turn finished with no answer")
    if model_calls > MAX_TOOL_ROUNDS:
        v.append(
            f"runaway: model called {model_calls}x, above the "
            f"max_tool_rounds={MAX_TOOL_ROUNDS} guard — the turn is not bounded"
        )
    return v
