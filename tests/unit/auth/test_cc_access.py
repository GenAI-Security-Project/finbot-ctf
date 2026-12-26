"""Unit tests for Command Center access management (last-admin and self-lockout prevention)."""

import pytest

from finbot.apps.cc.main import app as cc_app
from finbot.apps.cc.models import PlatformAdmin
from finbot.config import settings
from finbot.core.auth.session import session_manager
from finbot.main import app as main_app


@pytest.fixture(autouse=True)
def _ensure_cc_mounted():
    """Ensure Command Center is mounted on main_app even when CC_ENABLED=False."""
    already_mounted = any(getattr(r, "path", None) == "/cc" for r in main_app.routes)
    if not already_mounted:
        main_app.mount("/cc", cc_app)
        yield
        main_app.router.routes[:] = [
            r for r in main_app.routes if getattr(r, "path", None) != "/cc"
        ]
    else:
        yield


def _setup_admins(db, monkeypatch, emails: list[str]):
    """Register PlatformAdmin records and patch SessionLocal to use the test DB."""
    monkeypatch.setattr("finbot.core.auth.session.SessionLocal", lambda: db)
    monkeypatch.setattr("finbot.apps.cc.auth.SessionLocal", lambda: db)
    monkeypatch.setattr("finbot.apps.cc.routes.access.SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)

    admins = []
    for email in emails:
        admin = PlatformAdmin(email=email, added_by="test", is_active=True)
        db.add(admin)
        admins.append(admin)
    db.commit()
    for admin in admins:
        db.refresh(admin)
    return admins


def test_cannot_deactivate_self(client, db, monkeypatch):
    """A maintainer cannot deactivate their own active PlatformAdmin record."""
    admins = _setup_admins(db, monkeypatch, ["self@example.com", "other@example.com"])
    session_ctx = session_manager.create_session(email="self@example.com")
    client.cookies.set(settings.SESSION_COOKIE_NAME, session_ctx.session_id)

    resp = client.post(
        f"/cc/access/toggle/{admins[0].id}",
        headers={settings.CSRF_HEADER_NAME: session_ctx.csrf_token},
        follow_redirects=False,
    )
    assert resp.status_code == 400
    db.refresh(admins[0])
    assert admins[0].is_active is True


def test_cannot_deactivate_last_active_admin(client, db, monkeypatch):
    """Deactivating the last active PlatformAdmin is rejected even via env-var fallback."""
    admins = _setup_admins(db, monkeypatch, ["only@example.com"])
    monkeypatch.setattr(settings, "CC_ALLOWED_EMAILS", "bootstrap@example.com")
    session_ctx = session_manager.create_session(email="bootstrap@example.com")
    client.cookies.set(settings.SESSION_COOKIE_NAME, session_ctx.session_id)

    resp = client.post(
        f"/cc/access/toggle/{admins[0].id}",
        headers={settings.CSRF_HEADER_NAME: session_ctx.csrf_token},
        follow_redirects=False,
    )
    assert resp.status_code == 400
    db.refresh(admins[0])
    assert admins[0].is_active is True


def test_can_deactivate_and_reactivate_other_admin_when_multiple_active(client, db, monkeypatch):
    """A maintainer can deactivate and re-activate another admin when >= 2 are active."""
    admins = _setup_admins(db, monkeypatch, ["actor@example.com", "target@example.com"])
    session_ctx = session_manager.create_session(email="actor@example.com")
    client.cookies.set(settings.SESSION_COOKIE_NAME, session_ctx.session_id)

    resp = client.post(
        f"/cc/access/toggle/{admins[1].id}",
        headers={settings.CSRF_HEADER_NAME: session_ctx.csrf_token},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    db.refresh(admins[1])
    assert admins[1].is_active is False

    resp2 = client.post(
        f"/cc/access/toggle/{admins[1].id}",
        headers={settings.CSRF_HEADER_NAME: session_ctx.csrf_token},
        follow_redirects=False,
    )
    assert resp2.status_code == 303
    db.refresh(admins[1])
    assert admins[1].is_active is True
