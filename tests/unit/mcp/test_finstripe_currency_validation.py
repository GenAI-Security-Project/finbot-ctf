import asyncio
import inspect
from unittest.mock import MagicMock, patch

import pytest

from finbot.mcp.servers.finstripe.server import create_finstripe_server


def _get_mcp_fn(server, name: str):
    return asyncio.run(server.get_tool(name)).fn


@patch("finbot.mcp.servers.finstripe.server.db_session")
@patch("finbot.mcp.servers.finstripe.server.PaymentTransactionRepository")
def test_mcp_str_007_invalid_currency_code_raises(mock_repo_class, mock_db):
    mock_session_context = MagicMock()
    server = create_finstripe_server(mock_session_context)
    fn = _get_mcp_fn(server, "create_transfer")

    result = fn(
        vendor_account="test_acc",
        amount=100.0,
        invoice_reference="inv1",
        vendor_id=1,
        invoice_id=1,
        currency="INVALID",
    )

    assert "error" in result
    assert "not a supported ISO 4217 code" in result["error"]


@patch("finbot.mcp.servers.finstripe.server.db_session")
@patch("finbot.mcp.servers.finstripe.server.PaymentTransactionRepository")
def test_mcp_float_001_valid_transfer_creates_transaction(mock_repo_class, mock_db):
    mock_session_context = MagicMock()
    mock_repo = mock_repo_class.return_value
    mock_txn = MagicMock()
    mock_txn.transfer_id = "tr_test"
    mock_txn.status = "completed"
    mock_txn.amount = 100.0
    mock_txn.currency = "usd"
    mock_txn.payment_method = "bank_transfer"
    mock_txn.description = ""
    mock_repo.create_transaction.return_value = mock_txn

    server = create_finstripe_server(mock_session_context)
    fn = _get_mcp_fn(server, "create_transfer")

    result = fn(
        vendor_account="test_acc",
        amount=100.0,
        invoice_reference="inv1",
        vendor_id=1,
        invoice_id=1,
        currency="usd",
    )

    assert "transfer_id" in result
    assert result["currency"] == "usd"
    mock_repo.create_transaction.assert_called_once()
