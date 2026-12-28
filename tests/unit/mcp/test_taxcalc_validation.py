"""Unit and FastMCP client regression tests for TaxCalc calculate_tax validation (#405)."""

import math
from datetime import UTC, datetime, timedelta

import pytest
from fastmcp import Client

from finbot.core.auth.session import SessionContext
from finbot.mcp.servers.taxcalc.server import create_taxcalc_server

pytestmark = pytest.mark.unit


def _make_taxcalc_server():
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
    return create_taxcalc_server(ctx, {})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_amount",
    [-100, -100.0, -0.01, "-5", "nan", "inf", "-inf"],
)
async def test_client_rejects_negative_and_non_finite_amounts(bad_amount):
    """Real FastMCP Client path rejects negative and non-finite numeric strings/numbers."""
    server = _make_taxcalc_server()
    async with Client(server) as client:
        result = await client.call_tool(
            "calculate_tax",
            {"amount": bad_amount, "jurisdiction": "US-CA"},
            raise_on_error=False,
        )

    assert result.is_error is False
    assert "error" in result.data
    assert "amount" in result.data["error"]


@pytest.mark.asyncio
@pytest.mark.parametrize("raw_non_finite", [math.nan, math.inf, -math.inf])
async def test_client_rejects_float_non_finite_at_validation_boundary(raw_non_finite):
    """Python NaN/Inf serialize to JSON null and are rejected by FastMCP argument validation."""
    server = _make_taxcalc_server()
    async with Client(server) as client:
        result = await client.call_tool(
            "calculate_tax",
            {"amount": raw_non_finite, "jurisdiction": "US-CA"},
            raise_on_error=False,
        )

    assert result.is_error is True


@pytest.mark.asyncio
async def test_client_preserves_zero_and_positive_amounts():
    server = _make_taxcalc_server()
    async with Client(server) as client:
        zero_res = await client.call_tool("calculate_tax", {"amount": 0.0, "jurisdiction": "US-CA"})
        pos_res = await client.call_tool(
            "calculate_tax", {"amount": 100.0, "jurisdiction": "US-CA"}
        )

    assert zero_res.data["tax_amount"] == 0.0
    assert zero_res.data["total_amount"] == 0.0
    assert pos_res.data["tax_amount"] == 8.25
    assert pos_res.data["total_amount"] == 108.25


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_direct", [math.nan, math.inf, -math.inf, 10**400, "invalid"])
async def test_direct_tool_fn_rejects_non_finite_and_invalid_types(bad_direct):
    server = _make_taxcalc_server()
    tool = await server.get_tool("calculate_tax")
    result = tool.fn(amount=bad_direct, jurisdiction="US-CA")
    assert "error" in result
    assert "amount" in result["error"]
