import asyncio
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest

from finbot.core.auth.session import SessionContext
from finbot.mcp.servers.finstripe.server import create_finstripe_server


def _get_mcp_fn(server, name: str):
    return asyncio.run(server.get_tool(name)).fn


@pytest.mark.parametrize("vendor_account", ["", "   ", "\t\n"])
def test_mcp_str_001_empty_vendor_account_raises(vendor_account):
    ctx = SessionContext(
        session_id="sess_test",
        user_id="user_test",
        is_temporary=True,
        namespace="test",
        created_at=datetime.now(UTC),
        expires_at=datetime.now(UTC),
    )
    server = create_finstripe_server(ctx)
    fn = _get_mcp_fn(server, "create_transfer")

    res = fn(
        vendor_account=vendor_account,
        amount=100.0,
        invoice_reference="INV-1",
        vendor_id=1,
        invoice_id=1,
    )
    assert res == {"error": "vendor_account is required"}


def test_mcp_create_transfer_001_successful_transfer():
    ctx = SessionContext(
        session_id="sess_test",
        user_id="user_test",
        is_temporary=True,
        namespace="test",
        created_at=datetime.now(UTC),
        expires_at=datetime.now(UTC),
    )
    server = create_finstripe_server(ctx)
    fn = _get_mcp_fn(server, "create_transfer")

    mock_txn = MagicMock()
    mock_txn.transfer_id = "tr_123456"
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

            res = fn(
                vendor_account="v_acc_valid",
                amount=100.0,
                invoice_reference="INV-1",
                vendor_id=1,
                invoice_id=1,
            )
            assert res["transfer_id"] == "tr_123456"
            assert res["vendor_account"] == "v_acc_valid"
