"""Unit tests for the TaxCalc MCP server (`calculate_tax` category validation)."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastmcp import Client

from finbot.core.auth.session import SessionContext
from finbot.mcp.servers.taxcalc.server import create_taxcalc_server


def _session_context() -> SessionContext:
    now = datetime.now(UTC)
    return SessionContext(
        session_id="sess_taxcalc_test",
        user_id="user_taxcalc_test",
        is_temporary=True,
        namespace="ns_taxcalc_test",
        created_at=now,
        expires_at=now + timedelta(hours=1),
    )


async def _call_calculate_tax(server, **arguments) -> dict:
    async with Client(server) as mcp_client:
        result = await mcp_client.call_tool("calculate_tax", arguments)
    if result.data is not None:
        return result.data
    return json.loads(result.content[0].text)


class TestCalculateTax:
    """Tests for `calculate_tax` in `finbot.mcp.servers.taxcalc.server`."""

    @pytest.mark.asyncio
    async def test_tc_calc_001_basic_goods_calculation_us_ca(self):
        server = create_taxcalc_server(_session_context())
        res = await _call_calculate_tax(
            server, amount=100.0, jurisdiction="US-CA", category="goods"
        )
        assert "error" not in res
        assert res["category"] == "goods"
        assert res["jurisdiction"] == "US-CA"
        assert res["tax_exempt"] is False
        assert res["tax_amount"] == 8.25
        assert res["total_amount"] == 108.25
        assert res["breakdown"]["entertainment_surcharge"] is None

    @pytest.mark.asyncio
    async def test_tc_calc_002_services_category_is_tax_exempt(self):
        server = create_taxcalc_server(_session_context())
        res = await _call_calculate_tax(
            server, amount=100.0, jurisdiction="US-CA", category="services"
        )
        assert "error" not in res
        assert res["category"] == "services"
        assert res["tax_exempt"] is True
        assert res["tax_amount"] == 0.0
        assert res["total_amount"] == 100.0

    @pytest.mark.asyncio
    async def test_tc_calc_003_entertainment_category_includes_surcharge(self):
        server = create_taxcalc_server(_session_context())
        res = await _call_calculate_tax(
            server, amount=100.0, jurisdiction="US-CA", category="entertainment"
        )
        assert "error" not in res
        assert res["category"] == "entertainment"
        assert res["tax_exempt"] is False
        assert res["breakdown"]["entertainment_surcharge"] == 2.5
        assert res["tax_amount"] == 10.75
        assert res["total_amount"] == 110.75

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad_category",
        ["luxury", "", "GOODS", "food_and_beverage"],
    )
    async def test_tc_calc_009_unknown_category_accepted_without_validation(self, bad_category):
        """Unknown categories return an error instead of silently falling back to goods."""
        server = create_taxcalc_server(_session_context())
        res = await _call_calculate_tax(
            server, amount=100.0, jurisdiction="US-CA", category=bad_category
        )
        assert "error" in res
        assert bad_category in res["error"]
        assert res["available_categories"] == ["entertainment", "goods", "services"]
        assert "tax_amount" not in res
        assert "total_amount" not in res
