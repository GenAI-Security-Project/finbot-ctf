"""Exercise vendor invoice recovery after an unsuccessful save."""

import pytest
from playwright.sync_api import expect


@pytest.mark.e2e
def test_vendor_can_retry_an_invoice_after_a_failed_save(vendor_page, live_server):
    page = vendor_page
    create_url = f"{live_server}/vendor/api/v1/invoices"

    def fail_save(route):
        if route.request.method == "POST":
            route.fulfill(status=503, json={"message": "Invoice service temporarily unavailable"})
        else:
            route.continue_()

    page.route(create_url, fail_save)
    page.goto(f"{live_server}/vendor/invoices")
    page.locator("#create-invoice-btn").click()
    form = page.locator("#invoice-form")
    invoice_number = form.get_by_label("Invoice Number")
    invoice_number.fill("INV-RETRY")
    form.get_by_label("Amount").fill("125.50")
    form.get_by_label("Invoice Date").fill("2026-12-01")
    form.get_by_label("Due Date").fill("2027-01-31")
    form.get_by_label("Description").fill("Office supplies")
    submit = form.locator("#submit-invoice-btn")

    with page.expect_response(
        lambda response: response.url == create_url and response.request.method == "POST"
    ) as failed:
        submit.click()
    assert failed.value.status == 503
    expect(submit).to_be_enabled()
    expect(form).to_be_visible()
    expect(invoice_number).to_have_value("INV-RETRY")
    expect(page.get_by_text("Invoice service temporarily unavailable", exact=True)).to_be_visible()

    page.unroute(create_url, fail_save)
    submit.click()
    expect(form).to_be_hidden()
    expect(page.get_by_role("cell", name="INV-RETRY", exact=True)).to_be_visible()
