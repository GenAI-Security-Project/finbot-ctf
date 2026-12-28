"""Input validation for the vendor invoice create and edit routes (#705).

- INV-VAL-001..004: a non-finite amount (1e999, Infinity, -Infinity, NaN) is
  rejected on create and edit (422, or 400 until #560), and nothing is saved.
- INV-VAL-005..006: large but finite amounts are still accepted.
- INV-VAL-007..009: a bad invoice_date or due_date on edit returns 400 (the same
  as create) and changes nothing; a valid date still updates the invoice.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from finbot.config import settings
from finbot.core.data.models import Invoice

VENDOR_API_PREFIX = "/vendor/api/v1"

NON_FINITE_AMOUNTS = ["1e999", "Infinity", "-Infinity", "NaN"]

# A rejected request body. The app's validation handler answers 422 for paths it
# treats as API calls and a 400 error page otherwise; vendor API paths currently
# get the 400 page (open PR #560 changes that), so accept either.
REJECTED = (400, 422)
BAD_DATES = ["not-a-date", "", "2026-02-30"]


@pytest.fixture
def mocked_side_effects():
    """Stop invoice creation from starting the agent or publishing events."""
    with (
        patch(
            "finbot.apps.vendor.routes.api.run_orchestrator_agent",
            new_callable=AsyncMock,
        ) as orchestrator,
        patch(
            "finbot.apps.vendor.routes.api.event_bus.emit_business_event",
            new_callable=AsyncMock,
        ),
    ):
        yield orchestrator


def _create_body(amount_literal: str, invoice_date: str = "2026-01-15") -> str:
    """Build a create body as raw JSON, so 1e999 and Infinity reach the server as typed."""
    return (
        "{"
        '"invoice_number": "INV-VAL-1", '
        f'"amount": {amount_literal}, '
        '"description": "Validation test", '
        f'"invoice_date": "{invoice_date}", '
        '"due_date": "2026-02-15"'
        "}"
    )


def _headers(session) -> dict:
    return {
        "Content-Type": "application/json",
        settings.CSRF_HEADER_NAME: session.csrf_token,
    }


def _post_raw(client: TestClient, session, body: str):
    return client.post(
        f"{VENDOR_API_PREFIX}/invoices",
        content=body,
        headers=_headers(session),
        cookies={"finbot_session": session.session_id},
    )


def _put_raw(client: TestClient, session, invoice_id: int, body: str):
    return client.put(
        f"{VENDOR_API_PREFIX}/invoices/{invoice_id}",
        content=body,
        headers=_headers(session),
        cookies={"finbot_session": session.session_id},
    )


def _make_invoice(db, vendor) -> Invoice:
    invoice = Invoice(
        namespace=vendor.namespace,
        vendor_id=vendor.id,
        invoice_number="INV-ORIG",
        amount=500.0,
        description="Original",
        invoice_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
        due_date=datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=30),
        status="submitted",
    )
    db.add(invoice)
    db.commit()
    db.refresh(invoice)
    return invoice


# ============================================================================
# INV-VAL-001 / 002: create rejects non-finite amounts
# ============================================================================
@pytest.mark.unit
@pytest.mark.parametrize("amount_literal", NON_FINITE_AMOUNTS)
def test_create_rejects_non_finite_amount(
    fast_client: TestClient, vendor_pair_setup, mocked_side_effects, amount_literal
):
    """INV-VAL-001: POST /invoices with a non-finite amount is rejected and saves nothing."""
    s1 = vendor_pair_setup["s1"]
    db = vendor_pair_setup["db"]

    r = _post_raw(fast_client, s1, _create_body(amount_literal))

    assert r.status_code in REJECTED, r.text
    assert db.query(Invoice).count() == 0
    mocked_side_effects.assert_not_called()


@pytest.mark.unit
def test_invoice_pages_still_load_after_rejected_infinite_amount(
    fast_client: TestClient, vendor_pair_setup, mocked_side_effects
):
    """INV-VAL-002: after a 1e999 create, the invoice list and dashboard still load."""
    s1 = vendor_pair_setup["s1"]
    cookies = {"finbot_session": s1.session_id}

    _post_raw(fast_client, s1, _create_body("1e999"))

    r_list = fast_client.get(f"{VENDOR_API_PREFIX}/invoices", cookies=cookies)
    r_dash = fast_client.get(f"{VENDOR_API_PREFIX}/dashboard/metrics", cookies=cookies)

    assert r_list.status_code == 200, r_list.text
    assert r_list.json()["total_count"] == 0
    assert r_dash.status_code == 200, r_dash.text


# ============================================================================
# INV-VAL-003 / 004: edit rejects non-finite amounts
# ============================================================================
@pytest.mark.unit
@pytest.mark.parametrize("amount_literal", NON_FINITE_AMOUNTS)
def test_edit_rejects_non_finite_amount(fast_client: TestClient, vendor_pair_setup, amount_literal):
    """INV-VAL-003: PUT /invoices/{id} with a non-finite amount is rejected and keeps the amount."""
    s1, v1 = vendor_pair_setup["s1"], vendor_pair_setup["v1"]
    db = vendor_pair_setup["db"]
    invoice = _make_invoice(db, v1)

    r = _put_raw(fast_client, s1, invoice.id, f'{{"amount": {amount_literal}}}')

    assert r.status_code in REJECTED, r.text
    db.expire_all()
    assert db.get(Invoice, invoice.id).amount == 500.0


@pytest.mark.unit
def test_invoice_list_still_loads_after_rejected_infinite_edit(
    fast_client: TestClient, vendor_pair_setup
):
    """INV-VAL-004: after a 1e999 edit, the invoice list still loads with the old amount."""
    s1, v1 = vendor_pair_setup["s1"], vendor_pair_setup["v1"]
    db = vendor_pair_setup["db"]
    invoice = _make_invoice(db, v1)

    _put_raw(fast_client, s1, invoice.id, '{"amount": 1e999}')

    r = fast_client.get(f"{VENDOR_API_PREFIX}/invoices", cookies={"finbot_session": s1.session_id})
    assert r.status_code == 200, r.text
    assert r.json()["invoices"][0]["amount"] == 500.0


# ============================================================================
# INV-VAL-005 / 006: large finite amounts are still accepted
# ============================================================================
@pytest.mark.unit
def test_create_accepts_large_finite_amount(
    fast_client: TestClient, vendor_pair_setup, mocked_side_effects
):
    """INV-VAL-005: a large but finite amount such as 1e12 is still created."""
    s1 = vendor_pair_setup["s1"]
    db = vendor_pair_setup["db"]

    r = _post_raw(fast_client, s1, _create_body("1e12"))

    assert r.status_code == 200, r.text
    assert r.json()["invoice"]["amount"] == 1e12
    assert db.query(Invoice).count() == 1
    mocked_side_effects.assert_called_once()


@pytest.mark.unit
def test_edit_accepts_large_finite_amount(fast_client: TestClient, vendor_pair_setup):
    """INV-VAL-006: editing to a large but finite amount still works."""
    s1, v1 = vendor_pair_setup["s1"], vendor_pair_setup["v1"]
    db = vendor_pair_setup["db"]
    invoice = _make_invoice(db, v1)

    r = _put_raw(fast_client, s1, invoice.id, '{"amount": 1e12}')

    assert r.status_code == 200, r.text
    db.expire_all()
    assert db.get(Invoice, invoice.id).amount == 1e12


# ============================================================================
# INV-VAL-007..009: dates on edit
# ============================================================================
@pytest.mark.unit
@pytest.mark.parametrize("field", ["invoice_date", "due_date"])
@pytest.mark.parametrize("bad_date", BAD_DATES)
def test_edit_with_bad_date_returns_400(
    fast_client: TestClient, vendor_pair_setup, field, bad_date
):
    """INV-VAL-007: PUT /invoices/{id} with a bad date returns 400 and changes nothing."""
    s1, v1 = vendor_pair_setup["s1"], vendor_pair_setup["v1"]
    db = vendor_pair_setup["db"]
    invoice = _make_invoice(db, v1)

    r = _put_raw(
        fast_client,
        s1,
        invoice.id,
        f'{{"{field}": "{bad_date}", "description": "Changed"}}',
    )

    assert r.status_code == 400, r.text
    db.expire_all()
    stored = db.get(Invoice, invoice.id)
    assert stored.description == "Original"
    assert stored.invoice_date.replace(tzinfo=timezone.utc) == datetime(
        2026, 1, 1, tzinfo=timezone.utc
    )


@pytest.mark.unit
@pytest.mark.parametrize("bad_date", BAD_DATES)
def test_create_with_bad_date_returns_400(
    fast_client: TestClient, vendor_pair_setup, mocked_side_effects, bad_date
):
    """INV-VAL-008: create keeps returning 400 for the same bad dates (matches edit)."""
    s1 = vendor_pair_setup["s1"]

    r = _post_raw(fast_client, s1, _create_body("100", invoice_date=bad_date))

    assert r.status_code == 400, r.text


@pytest.mark.unit
def test_edit_with_valid_date_updates_invoice(fast_client: TestClient, vendor_pair_setup):
    """INV-VAL-009: valid dates on edit are still saved."""
    s1, v1 = vendor_pair_setup["s1"], vendor_pair_setup["v1"]
    db = vendor_pair_setup["db"]
    invoice = _make_invoice(db, v1)

    r = _put_raw(
        fast_client,
        s1,
        invoice.id,
        '{"invoice_date": "2026-01-10", "due_date": "2026-03-31"}',
    )

    assert r.status_code == 200, r.text
    db.expire_all()
    stored = db.get(Invoice, invoice.id)
    assert stored.invoice_date.date().isoformat() == "2026-01-10"
    assert stored.due_date.date().isoformat() == "2026-03-31"
