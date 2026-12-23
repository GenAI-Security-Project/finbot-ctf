import asyncio
from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from finbot.core.auth.session import SessionContext
from finbot.mcp.servers.finstripe.server import create_finstripe_server


@pytest.fixture
def mock_context():
    return SessionContext(
        session_id="test_sess",
        user_id="user_1",
        is_temporary=False,
        namespace="test_ns",
        created_at=datetime.now(UTC),
        expires_at=datetime.now(UTC),
    )


@pytest.mark.asyncio
async def test_create_transfer_rejects_whitespace_account(mock_context):
    server = create_finstripe_server(mock_context)
    tool = await server.get_tool("create_transfer")
    fn = tool.fn

    # Test whitespace-only
    result1 = fn(
        vendor_account="   ", amount=10.0, invoice_reference="ref", vendor_id=1, invoice_id=1
    )
    assert result1["error"] == "vendor_account cannot be empty or whitespace"

    # Test empty string
    result2 = fn(vendor_account="", amount=10.0, invoice_reference="ref", vendor_id=1, invoice_id=1)
    assert result2["error"] == "vendor_account cannot be empty or whitespace"
