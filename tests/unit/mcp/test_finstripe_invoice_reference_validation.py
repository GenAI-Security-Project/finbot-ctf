import asyncio
from unittest.mock import MagicMock, patch

import pytest

from finbot.core.auth.session import SessionContext
from finbot.mcp.servers.finstripe.server import create_finstripe_server

pytestmark = [pytest.mark.unit]


def _get_mcp_fn(server, name: str):
    return asyncio.run(server.get_tool(name)).fn


@pytest.mark.parametrize("invalid_ref", ["", "   ", "\t\n", None])
def test_mcp_str_011_whitespace_invoice_reference_accepted(invalid_ref):
    session_ctx = MagicMock(spec=SessionContext)
    session_ctx.namespace = "default"
    server = create_finstripe_server(session_ctx)
    create_transfer_fn = _get_mcp_fn(server, "create_transfer")

    with patch("finbot.mcp.servers.finstripe.server.PaymentTransactionRepository") as mock_repo_cls:
        result = create_transfer_fn(
            vendor_account="acct_123",
            amount=100.0,
            invoice_reference=invalid_ref,
            vendor_id=1,
            invoice_id=1,
        )
        assert "error" in result
        assert "invoice_reference" in result["error"]
