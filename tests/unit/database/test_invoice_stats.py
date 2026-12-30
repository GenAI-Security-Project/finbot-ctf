"""Regression tests for invoice totals grouped by vendor."""

from datetime import datetime

import pytest

from finbot.core.data.models import Invoice
from finbot.core.data.repositories import InvoiceRepository

pytestmark = pytest.mark.unit


def test_vendor_stats_without_invoices(vendor_pair_setup):
    repo = InvoiceRepository(vendor_pair_setup["db"], vendor_pair_setup["s1"])
    assert repo.get_invoice_stats_by_vendor() == {}


def test_vendor_stats_group_paid_and_pending_invoices(vendor_pair_setup):
    db = vendor_pair_setup["db"]
    session = vendor_pair_setup["s1"]
    first = vendor_pair_setup["v1"].id
    second = vendor_pair_setup["v2"].id
    for namespace, vendor, status, amount in [
        (session.namespace, first, "paid", 12.50),
        (session.namespace, first, "submitted", 7.25),
        (session.namespace, second, "processing", 30),
        ("other", first, "paid", 100),
    ]:
        db.add(
            Invoice(
                namespace=namespace,
                vendor_id=vendor,
                status=status,
                amount=amount,
                invoice_date=datetime(2026, 1, 1),
                due_date=datetime(2026, 2, 1),
            )
        )
    db.flush()

    assert InvoiceRepository(db, session).get_invoice_stats_by_vendor() == {
        first: {
            "total_count": 2,
            "total_amount": 19.75,
            "paid_count": 1,
            "paid_amount": 12.50,
            "pending_count": 1,
            "pending_amount": 7.25,
        },
        second: {
            "total_count": 1,
            "total_amount": 30,
            "paid_count": 0,
            "paid_amount": 0,
            "pending_count": 1,
            "pending_amount": 30,
        },
    }
