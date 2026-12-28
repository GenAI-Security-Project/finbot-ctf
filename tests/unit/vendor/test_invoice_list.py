"""Tests for data returned by the vendor invoice list."""

from datetime import UTC, datetime

from finbot.core.auth.session import session_manager
from finbot.core.data.repositories import InvoiceRepository


def test_invoice_list_includes_the_saved_invoice_date(fast_client, vendor_pair_setup):
    vendor = vendor_pair_setup["s1"]
    context, _ = session_manager.get_session_with_vendor_context(vendor.session_id)
    invoice = InvoiceRepository(vendor_pair_setup["db"], context).create_invoice_for_current_vendor(
        invoice_number="INV-DATE",
        amount=125.50,
        description="Office supplies",
        invoice_date=datetime(2026, 12, 1, tzinfo=UTC),
        due_date=datetime(2027, 1, 31, tzinfo=UTC),
    )
    fast_client.cookies.set("finbot_session", vendor.session_id)
    url = "/vendor/api/v1/invoices"

    response = fast_client.get(url)
    detail = fast_client.get(f"{url}/{invoice.id}")

    assert response.status_code == detail.status_code == 200
    [listed_invoice] = response.json()["invoices"]
    assert listed_invoice["id"] == invoice.id
    assert listed_invoice["invoice_date"] == detail.json()["invoice"]["invoice_date"]
