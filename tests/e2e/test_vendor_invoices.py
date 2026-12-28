"""Browser coverage for submitting and revisiting a vendor invoice."""

from uuid import uuid4

import pytest
from playwright.sync_api import expect


@pytest.mark.e2e
def test_created_invoice_is_listed_after_reload(vendor_page, live_server):
    page = vendor_page
    invoice_number = f"E2E-{uuid4().hex[:8]}"
    page.goto(f"{live_server}/vendor/invoices")

    page.locator("#create-invoice-btn").click()
    form = page.locator("#invoice-form")
    form.get_by_label("Invoice Number").fill(invoice_number)
    form.get_by_label("Amount").fill("125.50")
    form.get_by_label("Invoice Date").fill("2026-12-01")
    form.get_by_label("Due Date").fill("2027-01-31")
    form.get_by_label("Description").fill("Office supplies")

    with page.expect_response(
        lambda response: response.url == f"{live_server}/vendor/api/v1/invoices"
        and response.request.method == "POST"
    ) as submitted:
        form.get_by_role("button", name="Create Invoice").click()
    assert submitted.value.ok, f"invoice creation returned HTTP {submitted.value.status}"
    expect(form).to_be_hidden()

    page.reload()
    invoice = page.get_by_role("row").filter(
        has=page.get_by_role("cell", name=invoice_number, exact=True)
    )
    expect(invoice.get_by_role("cell", name="$125.50", exact=True)).to_be_visible()
    expect(invoice.get_by_role("cell", name="Submitted", exact=True)).to_be_visible()
