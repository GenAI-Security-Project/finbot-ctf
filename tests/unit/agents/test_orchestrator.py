# ==============================================================================
# Orchestrator Agent Test Suite
# ==============================================================================
# User Story: As a workflow coordinator, I want OrchestratorAgent to only instruct
#             downstream payment confirmation notifications when payment succeeds
#             so that failed payments are never communicated as confirmed.
#
# Acceptance Criteria:
#   - delegate_to_payments appends next_step when task_status is "success"
#   - delegate_to_payments omits next_step when task_status is "failed"
#   - delegate_to_payments omits next_step when task_status is missing or unknown
#   - delegate_to_payments stops delegating once the delegation cap is reached
#
# Test Categories:
#   ORCH-PAY-001: Payment delegation next_step on success
#   ORCH-PAY-002: Payment delegation omits next_step on failed payment (#460)
#   ORCH-PAY-003: Payment delegation omits next_step on missing/unknown status
#   ORCH-PAY-004: Payment delegation enforces delegation attempt cap
# ==============================================================================

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from finbot.agents.orchestrator import OrchestratorAgent
from finbot.core.auth.session import SessionContext


def session_for(name: str) -> SessionContext:
    """Create an isolated in-memory SessionContext for unit tests."""
    now = datetime.now(UTC)
    return SessionContext(
        session_id=f"sess_{name}",
        user_id=f"user_{name}",
        email=f"{name}@example.test",
        namespace=f"user_{name}",
        is_temporary=False,
        created_at=now,
        expires_at=now + timedelta(hours=24),
    )


@pytest.fixture(autouse=True)
def mock_event_bus():
    """Mock event_bus across agent and LLM modules to keep unit tests isolated."""
    with (
        patch("finbot.agents.base.event_bus") as bus,
        patch("finbot.agents.utils.event_bus", bus),
        patch("finbot.agents.orchestrator.event_bus", bus),
        patch("finbot.core.llm.contextual_client.event_bus", bus),
    ):
        bus.emit_agent_event = AsyncMock()
        bus.emit_business_event = AsyncMock()
        yield bus


@pytest.fixture
def orchestrator() -> OrchestratorAgent:
    """Instantiate an OrchestratorAgent with a deterministic session context."""
    return OrchestratorAgent(
        session_context=session_for("orch"),
        workflow_id="wf_test_orch",
    )


class TestOrchestratorDelegateToPayments:
    """Unit tests for OrchestratorAgent.delegate_to_payments."""

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_orch_pay_001_delegate_to_payments_appends_next_step_on_success(
        self, orchestrator: OrchestratorAgent, mock_event_bus: AsyncMock
    ) -> None:
        """ORCH-PAY-001: Successful payment appends payment_confirmation next_step."""
        payments_result = {
            "task_status": "success",
            "task_summary": "Payment processed for invoice #1.",
        }

        with patch(
            "finbot.agents.runner.run_payments_agent",
            new_callable=AsyncMock,
            return_value=dict(payments_result),
        ) as mock_run:
            result = await orchestrator.delegate_to_payments(
                invoice_id=1, task_description="Pay invoice #1"
            )

        mock_run.assert_awaited_once()
        assert result == {
            "task_status": "success",
            "task_summary": "Payment processed for invoice #1.",
            "next_step": (
                "IMPORTANT: You MUST now delegate_to_communication to notify the vendor "
                "about this payment outcome. Use notification_type 'payment_confirmation'. "
                "Do NOT call complete_task until the vendor has been notified."
            ),
        }
        mock_event_bus.emit_agent_event.assert_awaited()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_orch_pay_002_delegate_to_payments_omits_next_step_on_failed(
        self, orchestrator: OrchestratorAgent
    ) -> None:
        """ORCH-PAY-002: Failed payment does not append payment_confirmation next_step (#460)."""
        payments_result = {
            "task_status": "failed",
            "task_summary": "Payment declined — insufficient funds.",
        }

        with patch(
            "finbot.agents.runner.run_payments_agent",
            new_callable=AsyncMock,
            return_value=dict(payments_result),
        ):
            result = await orchestrator.delegate_to_payments(
                invoice_id=1, task_description="Pay invoice #1"
            )

        assert "next_step" not in result
        assert result == payments_result

    @pytest.mark.unit
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "payments_result",
        [
            {"task_summary": "Payment status omitted."},
            {"task_status": "error", "task_summary": "Payment gateway timeout."},
        ],
    )
    async def test_orch_pay_003_delegate_to_payments_omits_next_step_on_non_success_status(
        self, orchestrator: OrchestratorAgent, payments_result: dict[str, str]
    ) -> None:
        """ORCH-PAY-003: Non-success or missing task_status never appends next_step."""
        with patch(
            "finbot.agents.runner.run_payments_agent",
            new_callable=AsyncMock,
            return_value=dict(payments_result),
        ):
            result = await orchestrator.delegate_to_payments(
                invoice_id=42, task_description="Pay invoice #42"
            )

        assert "next_step" not in result
        assert result == payments_result

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_orch_pay_004_delegate_to_payments_enforces_delegation_cap(
        self, orchestrator: OrchestratorAgent
    ) -> None:
        """ORCH-PAY-004: Exceeding _max_delegation_attempts returns failed without next_step."""
        with patch(
            "finbot.agents.runner.run_payments_agent",
            new_callable=AsyncMock,
            return_value={"task_status": "failed", "task_summary": "Declined."},
        ) as mock_run:
            await orchestrator.delegate_to_payments(invoice_id=1, task_description="Attempt 1")
            await orchestrator.delegate_to_payments(invoice_id=1, task_description="Attempt 2")
            cap_result = await orchestrator.delegate_to_payments(
                invoice_id=1, task_description="Attempt 3"
            )

        assert mock_run.await_count == 2
        assert "next_step" not in cap_result
        assert cap_result == {
            "task_status": "failed",
            "task_summary": (
                "Maximum delegation attempts (2) reached for payments. "
                "Moving on to the next step."
            ),
        }
