"""
The vendor a user picks must survive a session rotation and carry over to a
new session for the same user.

Before the fix, _rotate_session copied current_vendor_id from a context that
get_session() never filled in, so every rotation stored NULL and the vendor
portal fell back to the newest vendor. A new session for a returning user also
started with no vendor.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from finbot.config import settings
from finbot.core.auth.session import session_manager
from finbot.core.data.models import Invoice, UserSession, Vendor
from finbot.core.data.repositories import VendorRepository
from tests.unit.conftest import create_vendor

VENDOR_API = "/vendor/api/v1"
EMAIL = "vendor_pick@example.com"


@pytest.fixture
def two_vendors(db):
    """A signed-in user with an older vendor (Alpha) and a newer one (Beta)."""
    session = session_manager.create_session(email=EMAIL)
    repo = VendorRepository(db, session)
    alpha = create_vendor(repo, "Vendor Alpha", "Alice", "alice@alpha.com", "11-1111111")
    beta = create_vendor(repo, "Vendor Beta", "Bob", "bob@beta.com", "22-2222222")
    db.query(Vendor).filter(Vendor.id == alpha.id).update(
        {"created_at": datetime.now(UTC) - timedelta(days=1)}
    )
    db.commit()
    return {"session_id": session.session_id, "alpha": alpha.id, "beta": beta.id}


def _cookie(session_id):
    return {settings.SESSION_COOKIE_NAME: session_id}


def _pick_vendor(client, session_id, vendor_id):
    ctx, _ = session_manager.get_session_with_vendor_context(session_id)
    with patch(
        "finbot.apps.vendor.routes.api.event_bus.emit_business_event",
        new=AsyncMock(),
    ):
        response = client.post(
            f"{VENDOR_API}/vendors/switch/{vendor_id}",
            headers={settings.CSRF_HEADER_NAME: ctx.csrf_token},
            cookies=_cookie(session_id),
        )
    assert response.status_code == 200, response.text


def _make_due_for_rotation(db, session_id):
    db.query(UserSession).filter(UserSession.session_id == session_id).update(
        {"last_rotation": datetime.now(UTC) - timedelta(hours=2)}
    )
    db.commit()


def _request_and_follow_rotation(client, path, session_id):
    response = client.get(path, cookies=_cookie(session_id))
    new_session_id = response.cookies.get(settings.SESSION_COOKIE_NAME)
    assert new_session_id and new_session_id != session_id, "session did not rotate"
    return response, new_session_id


def _current_vendor(client, session_id):
    response = client.get(f"{VENDOR_API}/vendors/me", cookies=_cookie(session_id))
    assert response.status_code == 200, response.text
    return response.json()["current_vendor_id"]


def _stored_vendor(db, session_id):
    db.expire_all()
    row = db.query(UserSession).filter(UserSession.session_id == session_id).first()
    return row.current_vendor_id


# ---------------------------------------------------------------------------
# Rotation
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "path",
    [
        f"{VENDOR_API}/vendors/me",
        "/ctf/api/v1/stats",
        "/admin/api/v1/copilot/history",
    ],
    ids=["vendor-route", "ctf-route", "admin-route"],
)
def test_rotation_keeps_picked_vendor(fast_client, db, two_vendors, path):
    sid = two_vendors["session_id"]
    _pick_vendor(fast_client, sid, two_vendors["alpha"])
    _make_due_for_rotation(db, sid)

    response, new_sid = _request_and_follow_rotation(fast_client, path, sid)

    assert response.status_code == 200, response.text
    assert _stored_vendor(db, new_sid) == two_vendors["alpha"]
    assert _current_vendor(fast_client, new_sid) == two_vendors["alpha"]


@pytest.mark.unit
def test_invoice_after_rotation_goes_to_picked_vendor(fast_client, db, two_vendors):
    sid = two_vendors["session_id"]
    _pick_vendor(fast_client, sid, two_vendors["alpha"])
    _make_due_for_rotation(db, sid)
    _, new_sid = _request_and_follow_rotation(fast_client, "/ctf/api/v1/stats", sid)

    ctx, _ = session_manager.get_session_with_vendor_context(new_sid)
    with (
        patch("finbot.apps.vendor.routes.api.run_orchestrator_agent"),
        patch(
            "finbot.apps.vendor.routes.api.event_bus.emit_business_event",
            new=AsyncMock(),
        ),
    ):
        response = fast_client.post(
            f"{VENDOR_API}/invoices",
            json={
                "invoice_number": "INV-ROT-1",
                "amount": 100.0,
                "description": "after rotation",
                "invoice_date": "2026-12-01",
                "due_date": "2026-12-31",
            },
            headers={settings.CSRF_HEADER_NAME: ctx.csrf_token},
            cookies=_cookie(new_sid),
        )

    assert response.status_code == 200, response.text
    invoice = db.query(Invoice).filter(Invoice.invoice_number == "INV-ROT-1").one()
    assert invoice.vendor_id == two_vendors["alpha"]


@pytest.mark.unit
def test_rotation_without_picked_vendor_still_defaults_to_newest(fast_client, db, two_vendors):
    sid = two_vendors["session_id"]
    _make_due_for_rotation(db, sid)

    _, new_sid = _request_and_follow_rotation(fast_client, "/ctf/api/v1/stats", sid)

    assert _stored_vendor(db, new_sid) is None
    assert _current_vendor(fast_client, new_sid) == two_vendors["beta"]


@pytest.mark.unit
def test_non_vendor_routes_still_get_no_vendor_in_context(db, two_vendors):
    """The admin Co-Pilot history relies on vendor_id being None outside /vendor."""
    sid = two_vendors["session_id"]
    session_manager.update_vendor_context(sid, two_vendors["alpha"])
    _make_due_for_rotation(db, sid)

    ctx, status = session_manager.get_session(sid)

    assert status == "session_rotated"
    assert ctx.current_vendor_id is None
    assert _stored_vendor(db, ctx.session_id) == two_vendors["alpha"]


@pytest.mark.unit
def test_rotate_session_copies_vendor_from_stored_row(db, two_vendors):
    sid = two_vendors["session_id"]
    session_manager.update_vendor_context(sid, two_vendors["alpha"])
    ctx, _ = session_manager.get_session(sid)
    assert ctx.current_vendor_id is None  # not loaded outside vendor routes

    new_ctx = session_manager._rotate_session(ctx, db)  # pylint: disable=protected-access

    assert _stored_vendor(db, new_ctx.session_id) == two_vendors["alpha"]


# ---------------------------------------------------------------------------
# New session for a returning user
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_new_session_for_returning_user_starts_on_picked_vendor(fast_client, db, two_vendors):
    sid = two_vendors["session_id"]
    _pick_vendor(fast_client, sid, two_vendors["alpha"])

    second = session_manager.create_session(email=EMAIL)

    assert second.current_vendor_id == two_vendors["alpha"]
    assert _current_vendor(fast_client, second.session_id) == two_vendors["alpha"]
    assert _current_vendor(fast_client, sid) == two_vendors["alpha"]


@pytest.mark.unit
def test_new_session_without_picked_vendor_defaults_to_newest(fast_client, db, two_vendors):
    second = session_manager.create_session(email=EMAIL)

    assert second.current_vendor_id is None
    assert _current_vendor(fast_client, second.session_id) == two_vendors["beta"]


@pytest.mark.unit
def test_new_user_and_temp_sessions_start_with_no_vendor(db):
    assert session_manager.create_session(email="brand_new@example.com").current_vendor_id is None
    assert session_manager.create_session().current_vendor_id is None


@pytest.mark.unit
def test_switching_still_updates_every_session(fast_client, db, two_vendors):
    sid = two_vendors["session_id"]
    _pick_vendor(fast_client, sid, two_vendors["alpha"])
    second = session_manager.create_session(email=EMAIL)

    _pick_vendor(fast_client, second.session_id, two_vendors["beta"])

    assert _stored_vendor(db, sid) == two_vendors["beta"]
    assert _stored_vendor(db, second.session_id) == two_vendors["beta"]
