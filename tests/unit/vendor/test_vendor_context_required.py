"""Vendor portal routes answer 400, not 500, when no vendor is selected."""

import pytest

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
