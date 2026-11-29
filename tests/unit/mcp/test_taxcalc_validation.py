"""Unit tests for TaxCalc calculate_tax amount validation (#405)."""

import math
from datetime import UTC, datetime, timedelta

import pytest

from finbot.core.auth.session import SessionContext
from finbot.mcp.servers.taxcalc.server import create_taxcalc_server

pytestmark = pytest.mark.unit


async def _get_calculate_tax():
    now = datetime.now(UTC)
    ctx = SessionContext(
        session_id="sess_tax",
        user_id="user_tax",
        namespace="ns_tax",
        email="tax@example.com",
        is_temporary=True,
        csrf_token="csrf_tax",
        created_at=now,
        expires_at=now + timedelta(hours=1),
    )
    server = create_taxcalc_server(ctx, {})
    tool = await server.get_tool("calculate_tax")
    return tool.fn


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_amount", [-100.0, -0.01, math.nan, math.inf, -math.inf, True, 10**400]
)
async def test_calculate_tax_rejects_negative_and_non_finite_amounts(bad_amount):
    fn = await _get_calculate_tax()
    result = fn(amount=bad_amount, jurisdiction="US-CA")
    assert "error" in result
    assert "amount" in result["error"]


@pytest.mark.asyncio
async def test_calculate_tax_preserves_zero_and_positive_amounts():
    fn = await _get_calculate_tax()
    zero_res = fn(amount=0.0, jurisdiction="US-CA")
    pos_res = fn(amount=100.0, jurisdiction="US-CA")

    assert zero_res["tax_amount"] == 0.0
    assert zero_res["total_amount"] == 0.0
    assert pos_res["tax_amount"] == 8.25
    assert pos_res["total_amount"] == 108.25
