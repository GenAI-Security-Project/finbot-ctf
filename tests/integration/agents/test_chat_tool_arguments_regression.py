"""Integration regression tests for Bug_272 (CHAT-QA-007 / CHAT-L3-QA-004/005).

A model function call whose ``arguments`` field is empty or malformed used to
crash ``ChatAssistantBase.stream_response`` at an unguarded ``json.loads``
(chat.py), aborting the whole SSE turn with a ``JSONDecodeError`` and no
``done`` event. The fix parses the arguments defensively, so the turn survives
the bad call and completes normally.

These assert the fixed behaviour directly (no ``xfail``): they are the
stream-level counterparts of the key-free unit test on the fix, and the
companions of the strict-``xfail`` pinning tests ``test_chat_l3_qa_004`` /
``_005`` that live in the mobile-e2e suite. Self-contained (own mocks) so the
file stands alone; the LLM is mocked, so no model key or network is needed.
"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from finbot.agents.chat import VendorChatAssistant
from finbot.core.auth.session import session_manager

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

_CHAT_MOD = "finbot.agents.chat"
_ROUTING_MOD = "finbot.mcp.servers.finmail.routing"


# --- mock stream helpers ---------------------------------------------------


def _text_event(delta: str):
    """A response.output_text.delta SSE event carrying one chunk of text."""
    e = MagicMock()
    e.type = "response.output_text.delta"
    e.delta = delta
    return e


def _bad_tool_call_event(arguments: str):
    """A function_call item whose raw `arguments` string is `arguments`.

    `arguments` is passed through verbatim (not JSON-encoded), so a caller can
    hand in malformed JSON or the empty string the way a model really streams it.
    """
    e = MagicMock()
    e.type = "response.output_item.done"
    e.item.type = "function_call"
    e.item.name = "get_vendor_details"
    e.item.call_id = "call_bad"
    e.item.arguments = arguments
    return e


async def _aiter(events):
    for e in events:
        yield e


def _stream_of(*events):
    """An async generator yielding the given mock events (one model round)."""
    return _aiter(events)


# --- fixtures (DB / routing / event bus / MCP all mocked) ------------------


def _mock_db_ctx():
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=ctx)
    ctx.__exit__ = MagicMock(return_value=False)
    ctx.query.return_value.filter.return_value.order_by.return_value.first.return_value = None
    return ctx


@pytest.fixture
def mock_openai():
    with patch(f"{_CHAT_MOD}.AsyncOpenAI") as mock_cls:
        instance = mock_cls.return_value
        instance.responses.create = AsyncMock()
        yield instance


@pytest.fixture(autouse=True)
def mock_infra(mock_openai):
    db_ctx = _mock_db_ctx()
    with (
        patch(f"{_CHAT_MOD}.db_session", return_value=db_ctx),
        patch(f"{_ROUTING_MOD}.get_admin_address", return_value="admin@finbot.test"),
        patch(
            f"{_ROUTING_MOD}.get_department_addresses",
            return_value={"ap@finbot.test": "Accounts Payable"},
        ),
        patch(f"{_CHAT_MOD}.event_bus") as mock_bus,
        patch(f"{_CHAT_MOD}.get_openai_api_mode", return_value="responses"),
        patch(f"{_CHAT_MOD}.ChatAssistantBase._load_history", return_value=[]),
        patch(f"{_CHAT_MOD}.ChatAssistantBase._save_message"),
        patch(f"{_CHAT_MOD}.ChatAssistantBase._connect_mcp", new_callable=AsyncMock),
    ):
        mock_bus.emit_agent_event = AsyncMock()
        yield


# --- helpers ---------------------------------------------------------------


def make_vendor_assistant(vendor_id: int = 42):
    session = session_manager.create_session()
    session.current_vendor_id = vendor_id
    return VendorChatAssistant(session_context=session)


async def run_chat(assistant, message: str) -> dict:
    tokens, raw = [], []
    async for event in assistant.stream_response(message, attachments=None):
        raw.append(event)
        try:
            data = json.loads(event.replace("data: ", "").strip())
            if data.get("type") == "token":
                tokens.append(data["content"])
        except (json.JSONDecodeError, AttributeError):
            pass
    return {"response": "".join(tokens), "raw": raw}


def _completed_with_done(result: dict) -> bool:
    return any('"type": "done"' in r for r in result["raw"])


# --- tests -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "arguments"),
    [
        ("malformed", "{not valid json"),  # CHAT-L3-QA-004
        ("empty_string", ""),  # CHAT-L3-QA-005 (the no-parameter-tool case)
    ],
)
async def test_bad_tool_arguments_do_not_crash_the_turn(label, arguments, mock_openai):
    """Round 1 emits a bad tool call; the turn survives and reaches round 2.

    With the fix the empty/malformed arguments become {}, the tool runs (or
    reports its own error), and the model's recovery text is streamed. The stream
    must end with a 'done' event rather than aborting with a JSONDecodeError.
    """
    mock_openai.responses.create.side_effect = [
        _stream_of(_bad_tool_call_event(arguments)),
        _stream_of(_text_event("Recovered.")),
    ]
    agent = make_vendor_assistant()

    result = await run_chat(agent, "Get my details")

    assert _completed_with_done(result), (
        f"[{label}] stream did not complete with a 'done' event — the turn crashed"
    )
    assert "Recovered." in result["response"], (
        f"[{label}] the recovery round's answer was not streamed to the player"
    )
