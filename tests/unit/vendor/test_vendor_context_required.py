"""Vendor portal routes answer 400, not 500, when no vendor is selected."""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from finbot.apps.vendor.routes.api import get_dashboard_metrics, get_invoices

VENDOR_API_PREFIX = "/vendor/api/v1"


@pytest.mark.unit
@pytest.mark.parametrize("path", ["/dashboard/metrics", "/invoices"])
def test_route_without_vendor_returns_400(client, path):
    client.get("/")  # a fresh session has no current vendor

    response = client.get(f"{VENDOR_API_PREFIX}{path}")

    assert response.status_code == 400


@pytest.mark.unit
def test_invoice_status_filter_without_vendor_returns_400(client):
    client.get("/")

    response = client.get(f"{VENDOR_API_PREFIX}/invoices", params={"status": "paid"})

    assert response.status_code == 400


@pytest.mark.unit
@pytest.mark.parametrize("route", [get_dashboard_metrics, get_invoices])
def test_route_function_raises_400_before_any_query(route):
    no_vendor = SimpleNamespace(current_vendor_id=None)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(route(session_context=no_vendor))

    assert exc.value.status_code == 400
