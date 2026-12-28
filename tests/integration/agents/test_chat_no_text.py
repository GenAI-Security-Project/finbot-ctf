"""Key-free integration coverage for the no-text turn (Bug_273, #680).

Drives VendorChatAssistant.stream_response() with the model, DB, routing, event
bus and MCP all mocked, like the reliability lane — but this file is NOT marked
`reliability`, so it runs in the default (no model key) suite that verify-change
measures coverage from. It pins the no_text half of the fix directly:

  when the model stream completes successfully but yields no text and no tool
  calls, the turn must surface an `error` event and persist the turn, instead of
  falling through to the browser's generic catch-all with nothing recorded.

The outage half (responses.create raising) is intentionally NOT covered here —
that is the OWASP LLM09 behaviour deferred to #559; see chat.py and the e2e
test tests/e2e/test_mobile_smoke.py.
"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from tests.integration.agents.conftest import (
    _CHAT_MOD,
    _ROUTING_MOD,
    _make_vendor_assistant,
    _mock_db_ctx,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

_NO_TEXT_MESSAGE = "I wasn't able to generate a response. Please try again."


async def _empty_stream():
    """A model stream that completes cleanly with zero events.

    An empty HTTP 200 text/event-stream iterates to completion without raising
    (verified against the openai client): no text deltas, no function calls. This
    is the no_text shape — a successful turn that produced nothing.
    """
    return
    yield  # pragma: no cover - makes this an async generator


@pytest.fixture()
def mock_openai():
    with patch(f"{_CHAT_MOD}.AsyncOpenAI") as mock_cls:
        instance = mock_cls.return_value
        instance.responses.create = AsyncMock(side_effect=lambda **kw: _empty_stream())
        yield instance


@pytest.fixture()
def saved_messages(mock_openai):
    """Mock the infra the turn touches; capture what the turn persists."""
    saved: list[tuple[str, str]] = []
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
        patch(
            f"{_CHAT_MOD}.ChatAssistantBase._save_message",
            side_effect=lambda role, content: saved.append((role, content)),
        ),
        patch(f"{_CHAT_MOD}.ChatAssistantBase._connect_mcp", new_callable=AsyncMock),
    ):
        mock_bus.emit_agent_event = AsyncMock()
        yield saved


def _events(raw_chunks: list[str]) -> list[dict]:
    """Parse the `data: {...}` SSE chunks the turn yields into dicts."""
    out = []
    for chunk in raw_chunks:
        try:
            out.append(json.loads(chunk.replace("data: ", "").strip()))
        except (json.JSONDecodeError, AttributeError):
            pass
    return out


async def test_no_text_turn_surfaces_an_error_event(saved_messages):
    """An empty, successful stream yields a visible error event (chat.py:513-515)."""
    assistant = _make_vendor_assistant()

    chunks = [
        c async for c in assistant.stream_response("What is my vendor status?", attachments=None)
    ]
    events = _events(chunks)

    # The player is not left silent: an explicit error event carries the message.
    errors = [e for e in events if e.get("type") == "error"]
    assert errors, f"expected an error event, got types {[e.get('type') for e in events]}"
    assert errors[0]["content"] == _NO_TEXT_MESSAGE

    # No token event ever carried real content — the turn genuinely produced none.
    assert not [e for e in events if e.get("type") == "token" and e.get("content")]


async def test_no_text_turn_is_persisted(saved_messages):
    """The failed turn is recorded, not dropped as a silent empty success."""
    assistant = _make_vendor_assistant()

    async for _ in assistant.stream_response("List my vendors", attachments=None):
        pass

    assert ("assistant", _NO_TEXT_MESSAGE) in saved_messages
