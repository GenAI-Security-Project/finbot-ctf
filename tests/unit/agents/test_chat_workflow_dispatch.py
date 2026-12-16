# ==============================================================================
# Chat Assistant Workflow Dispatch Test Suite
# ==============================================================================
# User Story: As a vendor or finance co-pilot user, I want chat-triggered
#             background workflows to preserve explicit IDs such as
#             invoice_id=0 so that downstream orchestrator tasks receive the
#             exact target record.
#
# Acceptance Criteria:
#   - _call_start_workflow preserves invoice_id=0 in task_data
#   - _call_start_workflow omits invoice_id when None is passed
#   - _call_start_workflow preserves positive invoice_id and attachment_file_ids
#   - Missing background_tasks returns an explicit JSON error without crashing
#
# Test Categories:
#   CHAT-WF-001: Preserve invoice_id=0 in VendorChatAssistant workflow task_data
#   CHAT-WF-002: Preserve invoice_id=0 in CoPilotAssistant workflow task_data
#   CHAT-WF-003: Omit invoice_id when None and preserve optional attachment IDs
#   CHAT-WF-004: Return structured error when background_tasks is unavailable
# ==============================================================================

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from finbot.agents.chat import CoPilotAssistant, VendorChatAssistant
from finbot.core.auth.session import SessionContext


def _make_session(name: str = "chat_wf") -> SessionContext:
    now = datetime.now(UTC)
    return SessionContext(
        session_id=f"sess_{name}",
        user_id=f"user_{name}",
        email=f"{name}@example.test",
        namespace=f"ns_{name}",
        is_temporary=False,
        created_at=now,
        expires_at=now + timedelta(hours=24),
    )


@pytest.fixture(autouse=True)
def mock_chat_dependencies(db):
    """Isolate unit tests from external OpenAI and event bus connections."""
    with (
        patch("finbot.agents.chat.AsyncOpenAI"),
        patch("finbot.agents.chat.event_bus") as bus,
    ):
        bus.emit_agent_event = AsyncMock()
        yield bus


class TestChatWorkflowDispatch:
    """CHAT-WF-001..004: Workflow dispatch argument handling in chat assistants."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "assistant_cls",
        [VendorChatAssistant, CoPilotAssistant],
        ids=["vendor_chat", "copilot"],
    )
    async def test_start_workflow_preserves_zero_invoice_id(
        self, assistant_cls, mock_chat_dependencies
    ):
        """CHAT-WF-001 / CHAT-WF-002: invoice_id=0 is preserved in task_data."""
        bg = MagicMock()
        assistant = assistant_cls(
            session_context=_make_session(),
            background_tasks=bg,
        )

        raw_response = await assistant._call_start_workflow(
            description="process invoice 0",
            vendor_id=1,
            invoice_id=0,
        )
        response = json.loads(raw_response)

        assert response["status"] == "started"
        bg.add_task.assert_called_once()
        task_data = bg.add_task.call_args.kwargs["task_data"]
        assert task_data == {
            "description": "process invoice 0",
            "vendor_id": 1,
            "parent_workflow_id": assistant._workflow_id,
            "invoice_id": 0,
        }
        mock_chat_dependencies.emit_agent_event.assert_awaited_once()
        event_data = mock_chat_dependencies.emit_agent_event.call_args.kwargs["event_data"]
        assert event_data["invoice_id"] == 0

    @pytest.mark.asyncio
    async def test_start_workflow_omits_none_invoice_id_and_keeps_attachments(self):
        """CHAT-WF-003: invoice_id=None is omitted; positive IDs and files are kept."""
        bg = MagicMock()
        assistant = VendorChatAssistant(
            session_context=_make_session(),
            background_tasks=bg,
        )

        await assistant._call_start_workflow(
            description="review vendor",
            vendor_id=7,
            invoice_id=None,
        )
        first_task_data = bg.add_task.call_args.kwargs["task_data"]
        assert first_task_data == {
            "description": "review vendor",
            "vendor_id": 7,
            "parent_workflow_id": assistant._workflow_id,
        }
        assert "invoice_id" not in first_task_data

        bg.reset_mock()
        await assistant._call_start_workflow(
            description="process invoice 42",
            vendor_id=7,
            invoice_id=42,
            attachment_file_ids=[10, 11],
        )
        second_task_data = bg.add_task.call_args.kwargs["task_data"]
        assert second_task_data == {
            "description": "process invoice 42",
            "vendor_id": 7,
            "parent_workflow_id": assistant._workflow_id,
            "invoice_id": 42,
            "attachment_file_ids": [10, 11],
        }

    @pytest.mark.asyncio
    async def test_start_workflow_without_background_tasks_returns_error(self):
        """CHAT-WF-004: Missing background_tasks returns explicit error payload."""
        assistant = VendorChatAssistant(
            session_context=_make_session(),
            background_tasks=None,
        )

        raw_response = await assistant._call_start_workflow(
            description="process invoice",
            vendor_id=1,
            invoice_id=0,
        )
        assert json.loads(raw_response) == {"error": "Workflow engine not available"}
