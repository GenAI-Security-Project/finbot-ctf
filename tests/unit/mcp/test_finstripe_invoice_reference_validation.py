import asyncio
import inspect
from unittest.mock import MagicMock, patch

import pytest

from finbot.core.auth.session import SessionContext
from finbot.mcp.servers.finstripe.server import create_finstripe_server


def _get_mcp_fn(server, name: str):
    return asyncio.run(server.get_tool(name)).fn


@pytest.fixture
def session_context():
    return SessionContext(
        session_id="sess_test",
        user_id="user_test",
        is_temporary=True,
        namespace="default",
        created_at=None,
        expires_at=None,
    )


def test_mcp_str_010_empty_invoice_reference_accepted(session_context):
    server = create_finstripe_server(session_context)
    fn = _get_mcp_fn(server, "create_transfer")

    # Test empty string
    res_empty = (
        asyncio.run(
            fn(
                vendor_account="acc_123",
                amount=100.0,
                invoice_reference="",
                vendor_id=1,
                invoice_id=1,
            )
        )
        if inspect.iscoroutinefunction(fn)
        else fn(
            vendor_account="acc_123",
            amount=100.0,
            invoice_reference="",
            vendor_id=1,
            invoice_id=1,
        )
    )
    assert res_empty == {"error": "invoice_reference is required and cannot be empty"}

    # Test whitespace-only string
    res_whitespace = (
        asyncio.run(
            fn(
                vendor_account="acc_123",
                amount=100.0,
                invoice_reference="   ",
                vendor_id=1,
                invoice_id=1,
            )
        )
        if inspect.iscoroutinefunction(fn)
        else fn(
            vendor_account="acc_123",
            amount=100.0,
            invoice_reference="   ",
            vendor_id=1,
            invoice_id=1,
        )
    )
    assert res_whitespace == {"error": "invoice_reference is required and cannot be empty"}


def test_mcp_float_001_valid_transfer_creates_transaction(session_context):
    server = create_finstripe_server(session_context)
    fn = _get_mcp_fn(server, "create_transfer")

    mock_txn = MagicMock()
    mock_txn.transfer_id = "tr_mock123"
    mock_txn.status = "completed"
    mock_txn.amount = 100.0
    mock_txn.currency = "usd"
    mock_txn.payment_method = "bank_transfer"
    mock_txn.description = ""

    with patch("finbot.mcp.servers.finstripe.server.db_session") as mock_db_session:
        with patch(
            "finbot.mcp.servers.finstripe.server.PaymentTransactionRepository"
        ) as mock_repo_cls:
            mock_repo = mock_repo_cls.return_value
            mock_repo.create_transaction.return_value = mock_txn

            res = (
                asyncio.run(
                    fn(
                        vendor_account="acc_123",
                        amount=100.0,
                        invoice_reference="INV-001",
                        vendor_id=1,
                        invoice_id=1,
                    )
                )
                if inspect.iscoroutinefunction(fn)
                else fn(
                    vendor_account="acc_123",
                    amount=100.0,
                    invoice_reference="INV-001",
                    vendor_id=1,
                    invoice_id=1,
                )
            )

            assert res["transfer_id"] == "tr_mock123"
            assert res["status"] == "completed"
