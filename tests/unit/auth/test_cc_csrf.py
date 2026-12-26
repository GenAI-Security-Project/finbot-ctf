"""Unit tests for Command Center CSRF protection."""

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


def _create_admin_session(db, monkeypatch, email: str = "admin@example.com"):
    """Create a permanent session and register the user as an active PlatformAdmin."""
    monkeypatch.setattr("finbot.core.auth.session.SessionLocal", lambda: db)
    monkeypatch.setattr("finbot.apps.cc.auth.SessionLocal", lambda: db)
    monkeypatch.setattr("finbot.apps.cc.routes.access.SessionLocal", lambda: db)

    # Prevent db.close() from closing the shared in-memory fixture session
    monkeypatch.setattr(db, "close", lambda: None)

    db.add(PlatformAdmin(email=email, added_by="test", is_active=True))
    db.commit()

    session_ctx = session_manager.create_session(email=email)
    return session_ctx


def test_cc_post_without_csrf_token_is_rejected(client, db, monkeypatch):
    """POST requests to /cc/ without X-CSRF-Token must be rejected with 403."""
    session_ctx = _create_admin_session(db, monkeypatch)
    client.cookies.set(settings.SESSION_COOKIE_NAME, session_ctx.session_id)

    resp = client.post(
        "/cc/access/add",
        data={"email": "attacker@example.com"},
        follow_redirects=False,
    )
    assert resp.status_code == 403
    assert db.query(PlatformAdmin).filter_by(email="attacker@example.com").first() is None


def test_cc_api_post_without_csrf_token_returns_json_403(client, db, monkeypatch):
    """POST requests to /cc/*/api/* without X-CSRF-Token must return JSON 403."""
    session_ctx = _create_admin_session(db, monkeypatch)
    client.cookies.set(settings.SESSION_COOKIE_NAME, session_ctx.session_id)

    resp = client.post("/cc/users/api/user-123/kill-sessions")
    assert resp.status_code == 403
    payload = resp.json()
    assert payload["error"]["type"] == "csrf_error"


def test_cc_post_with_valid_csrf_token_succeeds(client, db, monkeypatch):
    """POST requests to /cc/ with a valid X-CSRF-Token must succeed."""
    session_ctx = _create_admin_session(db, monkeypatch)
    client.cookies.set(settings.SESSION_COOKIE_NAME, session_ctx.session_id)

    resp = client.post(
        "/cc/access/add",
        data={"email": "new-maintainer@example.com"},
        headers={settings.CSRF_HEADER_NAME: session_ctx.csrf_token},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    added = db.query(PlatformAdmin).filter_by(email="new-maintainer@example.com").first()
    assert added is not None
    assert added.is_active is True


def test_cc_page_renders_csrf_meta_tag(client, db, monkeypatch):
    """Command Center HTML pages must include the csrf-token meta tag."""
    session_ctx = _create_admin_session(db, monkeypatch)
    client.cookies.set(settings.SESSION_COOKIE_NAME, session_ctx.session_id)

    resp = client.get("/cc/access/")
    assert resp.status_code == 200
    assert f'<meta name="csrf-token" content="{session_ctx.csrf_token}">' in resp.text
