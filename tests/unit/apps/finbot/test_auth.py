"""Unit tests for FinBot authentication routes and helpers."""

from datetime import UTC, datetime, timedelta
from http.cookies import SimpleCookie
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient

import finbot.core.data.database as db_module
from finbot.apps.finbot.auth import _is_authenticated
from finbot.apps.finbot.auth import router as auth_router
from finbot.config import settings
from finbot.core.auth.session import SessionContext, session_manager
from finbot.core.data.models import MagicLinkToken, User, UserSession
from finbot.core.error_handlers import register_error_handlers
from finbot.main import app


def _make_session_context(
    *,
    session_id: str = "sess_123",
    user_id: str = "user_123",
    email: str | None = "user@example.com",
    is_temporary: bool = False,
) -> SessionContext:
    """Build a minimal SessionContext for unit tests."""
    now = datetime.now(UTC)
    return SessionContext(
        session_id=session_id,
        user_id=user_id,
        is_temporary=is_temporary,
        namespace=f"ns_{user_id}",
        created_at=now,
        expires_at=now + timedelta(hours=1),
        email=email,
    )


def _create_client_session(client: TestClient, email: str | None = None) -> SessionContext:
    """Create a DB-backed session matching the TestClient headers and set its cookie."""
    session_ctx = session_manager.create_session(
        email=email,
        user_agent=client.headers.get("user-agent"),
        accept_language=client.headers.get("accept-language"),
        accept_encoding=client.headers.get("accept-encoding"),
    )
    client.cookies.set(settings.SESSION_COOKIE_NAME, session_ctx.session_id)
    return session_ctx


def _parse_session_cookie(response) -> tuple[str, SimpleCookie]:
    """Extract and parse the session Set-Cookie header from a response."""
    set_cookies = response.headers.get_list("set-cookie")
    assert len(set_cookies) == 1
    cookie = SimpleCookie()
    cookie.load(set_cookies[0])
    assert settings.SESSION_COOKIE_NAME in cookie
    return set_cookies[0], cookie


def _install_session_spy(
    monkeypatch, commit_error: Exception | None = None
) -> dict[str, MagicMock]:
    """Wrap finbot.apps.finbot.auth.SessionLocal to track rollback and close calls."""
    real_factory = db_module.SessionLocal
    tracked: dict[str, MagicMock] = {}

    def spy_session_local():
        session = real_factory()
        tracked["rollback"] = MagicMock(wraps=session.rollback)
        tracked["close"] = MagicMock(wraps=session.close)
        if commit_error is not None:
            session.commit = MagicMock(side_effect=commit_error)
        session.rollback = tracked["rollback"]
        session.close = tracked["close"]
        return session

    monkeypatch.setattr("finbot.apps.finbot.auth.SessionLocal", spy_session_local)
    return tracked


@pytest.fixture
def auth_client(db, monkeypatch):
    """TestClient for the full FinBot app with isolated DB and fast lifespan mocks."""
    monkeypatch.setattr("finbot.apps.finbot.auth.SessionLocal", db_module.SessionLocal)
    monkeypatch.setattr(settings, "REDIS_URL", "")
    monkeypatch.setattr("finbot.main.start_processor_task", lambda: None)

    dummy_renderer = MagicMock()
    dummy_renderer.start = AsyncMock(return_value=None)
    dummy_renderer.shutdown = AsyncMock(return_value=None)
    monkeypatch.setattr("finbot.main.get_renderer", lambda: dummy_renderer)

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def no_session_client(db, monkeypatch):
    """TestClient mounting auth_router without SessionMiddleware."""
    monkeypatch.setattr("finbot.apps.finbot.auth.SessionLocal", db_module.SessionLocal)
    mini_app = FastAPI()
    register_error_handlers(mini_app)
    mini_app.mount("/static", StaticFiles(directory="finbot/static"), name="static")
    mini_app.include_router(auth_router)

    with TestClient(mini_app) as test_client:
        yield test_client


@pytest.fixture
def mock_email_service(monkeypatch):
    """Patch get_email_service in auth routes with an AsyncMock sender."""
    service = MagicMock()
    service.send_magic_link = AsyncMock(return_value=True)
    monkeypatch.setattr("finbot.apps.finbot.auth.get_email_service", lambda: service)
    return service


@pytest.mark.unit
class TestIsAuthenticated:
    """Tests for the _is_authenticated helper."""

    def test_missing_session_context_returns_false(self):
        request = SimpleNamespace(state=SimpleNamespace())
        assert _is_authenticated(request) is False

    def test_none_session_context_returns_false(self):
        request = SimpleNamespace(state=SimpleNamespace(session_context=None))
        assert _is_authenticated(request) is False

    @pytest.mark.parametrize("email", [None, "temp@example.com"])
    def test_temporary_session_returns_false(self, email):
        ctx = _make_session_context(email=email, is_temporary=True)
        request = SimpleNamespace(state=SimpleNamespace(session_context=ctx))
        assert _is_authenticated(request) is False

    @pytest.mark.parametrize("email", [None, ""])
    def test_permanent_session_without_email_returns_false(self, email):
        ctx = _make_session_context(email=email, is_temporary=False)
        request = SimpleNamespace(state=SimpleNamespace(session_context=ctx))
        assert _is_authenticated(request) is False

    def test_permanent_verified_session_returns_true(self):
        ctx = _make_session_context(email="verified@example.com", is_temporary=False)
        request = SimpleNamespace(state=SimpleNamespace(session_context=ctx))
        assert _is_authenticated(request) is True


@pytest.mark.unit
class TestRequestMagicLink:
    """Tests for POST /auth/magic-link."""

    def test_normalizes_email_creates_token_sends_email_and_redirects(
        self, auth_client, db, mock_email_service
    ):
        temp_session = _create_client_session(auth_client)
        before = datetime.now(UTC)

        response = auth_client.post(
            "/auth/magic-link",
            data={"email": "  Alice.User@Example.COM  "},
            follow_redirects=False,
        )
        after = datetime.now(UTC)

        assert response.status_code == 303
        assert response.headers["location"] == "/auth/check-email?email=alice.user@example.com"

        db.expire_all()
        tokens = db.query(MagicLinkToken).all()
        assert len(tokens) == 1
        token_row = tokens[0]
        assert token_row.email == "alice.user@example.com"
        assert token_row.session_id == temp_session.session_id
        assert len(token_row.token) >= 32
        assert token_row.used_at is None
        assert token_row.ip_address == "testclient"
        assert token_row.is_valid() is True
        expiry_delta = timedelta(minutes=settings.MAGIC_LINK_EXPIRY_MINUTES)
        expires_at = (
            token_row.expires_at
            if token_row.expires_at.tzinfo
            else token_row.expires_at.replace(tzinfo=UTC)
        )
        assert before + expiry_delta - timedelta(seconds=1) <= expires_at
        assert expires_at <= after + expiry_delta + timedelta(seconds=1)

        expected_link = f"{settings.MAGIC_LINK_BASE_URL}/auth/verify?token={token_row.token}"
        mock_email_service.send_magic_link.assert_awaited_once_with(
            "alice.user@example.com", expected_link
        )

    def test_missing_session_context_creates_unlinked_token(
        self, no_session_client, db, mock_email_service
    ):
        response = no_session_client.post(
            "/auth/magic-link",
            data={"email": "NoSession@Example.com"},
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/auth/check-email?email=nosession@example.com"

        db.expire_all()
        token_row = db.query(MagicLinkToken).one()
        assert token_row.email == "nosession@example.com"
        assert token_row.session_id is None

        expected_link = f"{settings.MAGIC_LINK_BASE_URL}/auth/verify?token={token_row.token}"
        mock_email_service.send_magic_link.assert_awaited_once_with(
            "nosession@example.com", expected_link
        )

    def test_authenticated_user_redirects_to_portals_without_sending(
        self, auth_client, db, mock_email_service
    ):
        _create_client_session(auth_client, email="authed@example.com")

        response = auth_client.post(
            "/auth/magic-link",
            data={"email": "other@example.com"},
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/portals"
        assert db.query(MagicLinkToken).count() == 0
        mock_email_service.send_magic_link.assert_not_awaited()

    def test_email_failure_rolls_back_and_renders_error_page(
        self, auth_client, monkeypatch, mock_email_service
    ):
        _create_client_session(auth_client)
        mock_email_service.send_magic_link.side_effect = RuntimeError("SMTP down")
        tracked = _install_session_spy(monkeypatch)

        response = auth_client.post(
            "/auth/magic-link",
            data={"email": "fail@example.com"},
            follow_redirects=False,
        )

        assert response.status_code == 200
        assert "text/html" in response.headers["content-type"]
        assert "Failed to send magic link" in response.text
        assert "SMTP down" in response.text
        tracked["rollback"].assert_called_once()
        tracked["close"].assert_called_once()

    def test_db_commit_failure_rolls_back_and_renders_error_page(
        self, auth_client, db, monkeypatch, mock_email_service
    ):
        _create_client_session(auth_client)
        tracked = _install_session_spy(monkeypatch, commit_error=RuntimeError("DB write error"))

        response = auth_client.post(
            "/auth/magic-link",
            data={"email": "dbfail@example.com"},
            follow_redirects=False,
        )

        assert response.status_code == 200
        assert "Failed to send magic link" in response.text
        assert "DB write error" in response.text
        tracked["rollback"].assert_called_once()
        tracked["close"].assert_called_once()
        assert db.query(MagicLinkToken).count() == 0
        mock_email_service.send_magic_link.assert_not_awaited()

    def test_missing_email_returns_400(self, auth_client, db, mock_email_service):
        response = auth_client.post("/auth/magic-link", data={}, follow_redirects=False)

        assert response.status_code == 400
        assert "text/html" in response.headers["content-type"]
        assert db.query(MagicLinkToken).count() == 0
        mock_email_service.send_magic_link.assert_not_awaited()


@pytest.mark.unit
class TestVerifyMagicLink:
    """Tests for GET /auth/verify."""

    def test_valid_new_user_upgrades_session_and_sets_cookie_attributes(
        self, auth_client, db, monkeypatch
    ):
        monkeypatch.setattr(settings, "SESSION_COOKIE_SECURE", True)
        temp_session = _create_client_session(auth_client)
        magic_token = MagicLinkToken(
            token="valid_new_user_token",
            email="newuser@example.com",
            session_id=temp_session.session_id,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
        db.add(magic_token)
        db.commit()

        response = auth_client.get(
            "/auth/verify?token=valid_new_user_token",
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/portals"

        raw_header, cookie = _parse_session_cookie(response)
        morsel = cookie[settings.SESSION_COOKIE_NAME]
        assert morsel.value == temp_session.session_id
        assert morsel["httponly"] is True
        assert morsel["secure"] is True
        assert morsel["samesite"].lower() == settings.SESSION_COOKIE_SAMESITE.lower()
        assert int(morsel["max-age"]) == settings.PERM_SESSION_TIMEOUT
        assert morsel["path"] == "/"
        assert "Secure" in raw_header

        db.expire_all()
        updated_token = (
            db.query(MagicLinkToken).filter(MagicLinkToken.token == "valid_new_user_token").one()
        )
        assert updated_token.used_at is not None

        upgraded_session = (
            db.query(UserSession).filter(UserSession.session_id == temp_session.session_id).one()
        )
        assert upgraded_session.is_temporary is False
        assert upgraded_session.email == "newuser@example.com"

        created_user = db.query(User).filter(User.email == "newuser@example.com").one()
        assert created_user.user_id == upgraded_session.user_id

    def test_returning_user_reuses_existing_user_id_and_discards_temp_session(
        self, auth_client, db
    ):
        existing_session = session_manager.create_session(email="returning@example.com")
        existing_user_id = existing_session.user_id
        existing_namespace = existing_session.namespace
        session_manager.delete_session(existing_session.session_id)

        temp_session = _create_client_session(auth_client)
        magic_token = MagicLinkToken(
            token="returning_user_token",
            email="returning@example.com",
            session_id=temp_session.session_id,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
        db.add(magic_token)
        db.commit()

        response = auth_client.get(
            "/auth/verify?token=returning_user_token",
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/portals"

        _, cookie = _parse_session_cookie(response)
        new_session_id = cookie[settings.SESSION_COOKIE_NAME].value
        assert new_session_id != temp_session.session_id

        db.expire_all()
        assert (
            db.query(UserSession).filter(UserSession.session_id == temp_session.session_id).first()
            is None
        )
        new_db_session = (
            db.query(UserSession).filter(UserSession.session_id == new_session_id).one()
        )
        assert new_db_session.user_id == existing_user_id
        assert new_db_session.namespace == existing_namespace
        assert new_db_session.email == "returning@example.com"
        assert new_db_session.is_temporary is False

    def test_prefers_current_browser_session_over_token_session(self, auth_client, db):
        original_session = session_manager.create_session(user_agent="OriginalBrowser/1.0")
        magic_token = MagicLinkToken(
            token="cross_browser_token",
            email="cross@example.com",
            session_id=original_session.session_id,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
        db.add(magic_token)
        db.commit()

        clicking_browser_session = _create_client_session(auth_client)
        assert clicking_browser_session.session_id != original_session.session_id

        response = auth_client.get(
            "/auth/verify?token=cross_browser_token",
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/portals"

        _, cookie = _parse_session_cookie(response)
        assert cookie[settings.SESSION_COOKIE_NAME].value == clicking_browser_session.session_id

        db.expire_all()
        upgraded = (
            db.query(UserSession)
            .filter(UserSession.session_id == clicking_browser_session.session_id)
            .one()
        )
        untouched = (
            db.query(UserSession)
            .filter(UserSession.session_id == original_session.session_id)
            .one()
        )
        assert upgraded.is_temporary is False
        assert upgraded.email == "cross@example.com"
        assert untouched.is_temporary is True
        assert untouched.email is None

    def test_unknown_token_renders_invalid_link_error(self, auth_client):
        response = auth_client.get("/auth/verify?token=does_not_exist", follow_redirects=False)

        assert response.status_code == 200
        assert "text/html" in response.headers["content-type"]
        assert "Invalid link" in response.text
        assert "invalid or has already been used" in response.text

    def test_expired_token_renders_link_expired_error(self, auth_client, db):
        magic_token = MagicLinkToken(
            token="expired_token",
            email="expired@example.com",
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
            used_at=None,
        )
        db.add(magic_token)
        db.commit()

        response = auth_client.get("/auth/verify?token=expired_token", follow_redirects=False)

        assert response.status_code == 200
        assert "Link expired" in response.text
        assert "has expired" in response.text

        db.expire_all()
        refreshed = db.query(MagicLinkToken).filter(MagicLinkToken.token == "expired_token").one()
        assert refreshed.used_at is None

    def test_already_used_token_renders_link_expired_error(self, auth_client, db):
        magic_token = MagicLinkToken(
            token="used_token",
            email="used@example.com",
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
            used_at=datetime.now(UTC) - timedelta(minutes=2),
        )
        db.add(magic_token)
        db.commit()

        response = auth_client.get("/auth/verify?token=used_token", follow_redirects=False)

        assert response.status_code == 200
        assert "Link expired" in response.text

    def test_fallback_to_create_session_when_upgrade_returns_none(self, auth_client, db):
        temp_session = _create_client_session(auth_client)
        magic_token = MagicLinkToken(
            token="fallback_upgrade_none",
            email="fallback@example.com",
            session_id=temp_session.session_id,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
        db.add(magic_token)
        db.commit()

        with (
            patch.object(
                session_manager, "upgrade_to_permanent", return_value=(None, False)
            ) as mock_upgrade,
            patch.object(
                session_manager, "create_session", wraps=session_manager.create_session
            ) as mock_create,
        ):
            response = auth_client.get(
                "/auth/verify?token=fallback_upgrade_none",
                follow_redirects=False,
            )

        assert response.status_code == 303
        assert response.headers["location"] == "/portals"
        mock_upgrade.assert_called_once()
        mock_create.assert_called_once()
        assert mock_create.call_args.kwargs["email"] == "fallback@example.com"

        _, cookie = _parse_session_cookie(response)
        new_session_id = cookie[settings.SESSION_COOKIE_NAME].value
        assert new_session_id != temp_session.session_id

        db.expire_all()
        created = db.query(UserSession).filter(UserSession.session_id == new_session_id).one()
        assert created.email == "fallback@example.com"
        assert created.is_temporary is False

    def test_no_session_id_to_upgrade_creates_new_session(self, no_session_client, db):
        magic_token = MagicLinkToken(
            token="no_session_token",
            email="fresh@example.com",
            session_id=None,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
        db.add(magic_token)
        db.commit()

        with (
            patch.object(session_manager, "upgrade_to_permanent") as mock_upgrade,
            patch.object(
                session_manager, "create_session", wraps=session_manager.create_session
            ) as mock_create,
        ):
            response = no_session_client.get(
                "/auth/verify?token=no_session_token",
                follow_redirects=False,
            )

        assert response.status_code == 303
        assert response.headers["location"] == "/portals"
        mock_upgrade.assert_not_called()
        mock_create.assert_called_once()
        assert mock_create.call_args.kwargs["email"] == "fresh@example.com"

        _, cookie = _parse_session_cookie(response)
        morsel = cookie[settings.SESSION_COOKIE_NAME]
        assert int(morsel["max-age"]) == settings.PERM_SESSION_TIMEOUT

        db.expire_all()
        created = db.query(UserSession).filter(UserSession.session_id == morsel.value).one()
        assert created.email == "fresh@example.com"
        assert created.is_temporary is False

    def test_deactivated_user_returns_session_error(self, auth_client, db):
        db.add(
            User(
                user_id="user_deactivated",
                namespace="ns_user_deactivated",
                email="deactivated@example.com",
                display_name="deactivated",
                is_active=False,
            )
        )
        temp_session = _create_client_session(auth_client)
        magic_token = MagicLinkToken(
            token="deactivated_token",
            email="deactivated@example.com",
            session_id=temp_session.session_id,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
        db.add(magic_token)
        db.commit()

        response = auth_client.get(
            "/auth/verify?token=deactivated_token",
            follow_redirects=False,
        )

        assert response.status_code == 200
        assert "Session error" in response.text
        assert "Failed to create session. Please try again." in response.text

    def test_new_session_none_without_session_id_renders_session_error(self, no_session_client, db):
        magic_token = MagicLinkToken(
            token="create_none_token",
            email="none@example.com",
            session_id=None,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
        db.add(magic_token)
        db.commit()

        with patch.object(session_manager, "create_session", return_value=None):
            response = no_session_client.get(
                "/auth/verify?token=create_none_token",
                follow_redirects=False,
            )

        assert response.status_code == 200
        assert "Session error" in response.text
        assert "Failed to create session. Please try again." in response.text

    def test_authenticated_user_redirects_without_consuming_token(self, auth_client, db):
        _create_client_session(auth_client, email="already@example.com")
        magic_token = MagicLinkToken(
            token="unconsumed_token",
            email="someone@example.com",
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
            used_at=None,
        )
        db.add(magic_token)
        db.commit()

        response = auth_client.get(
            "/auth/verify?token=unconsumed_token",
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/portals"

        db.expire_all()
        refreshed = (
            db.query(MagicLinkToken).filter(MagicLinkToken.token == "unconsumed_token").one()
        )
        assert refreshed.used_at is None

    def test_db_commit_exception_rolls_back_and_renders_verification_failed(
        self, auth_client, db, monkeypatch
    ):
        temp_session = _create_client_session(auth_client)
        magic_token = MagicLinkToken(
            token="rollback_token",
            email="rollback@example.com",
            session_id=temp_session.session_id,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
            used_at=None,
        )
        db.add(magic_token)
        db.commit()

        tracked = _install_session_spy(monkeypatch, commit_error=RuntimeError("Commit boom"))

        response = auth_client.get(
            "/auth/verify?token=rollback_token",
            follow_redirects=False,
        )

        assert response.status_code == 200
        assert "Verification failed" in response.text
        assert "Commit boom" in response.text
        tracked["rollback"].assert_called_once()
        tracked["close"].assert_called_once()

        db.expire_all()
        refreshed = db.query(MagicLinkToken).filter(MagicLinkToken.token == "rollback_token").one()
        assert refreshed.used_at is None

    def test_missing_token_returns_400(self, auth_client):
        response = auth_client.get("/auth/verify", follow_redirects=False)

        assert response.status_code == 400
        assert "text/html" in response.headers["content-type"]


@pytest.mark.unit
class TestLogout:
    """Tests for GET /auth/logout."""

    def test_logout_deletes_current_session_and_creates_new_temp_session(self, auth_client, db):
        old_session = _create_client_session(auth_client, email="logout@example.com")

        response = auth_client.get("/auth/logout", follow_redirects=False)

        assert response.status_code == 303
        assert response.headers["location"] == "/portals"

        _, cookie = _parse_session_cookie(response)
        morsel = cookie[settings.SESSION_COOKIE_NAME]
        new_session_id = morsel.value
        assert new_session_id != old_session.session_id
        assert morsel["httponly"] is True
        assert not morsel["secure"]
        assert morsel["samesite"].lower() == settings.SESSION_COOKIE_SAMESITE.lower()
        assert int(morsel["max-age"]) == settings.TEMP_SESSION_TIMEOUT
        assert morsel["path"] == "/"

        db.expire_all()
        assert (
            db.query(UserSession).filter(UserSession.session_id == old_session.session_id).first()
            is None
        )
        new_db_session = (
            db.query(UserSession).filter(UserSession.session_id == new_session_id).one()
        )
        assert new_db_session.is_temporary is True
        assert new_db_session.email is None

    def test_logout_missing_session_context_creates_temp_session_without_delete(
        self, no_session_client, db
    ):
        with patch.object(session_manager, "delete_session") as mock_delete:
            response = no_session_client.get("/auth/logout", follow_redirects=False)

        assert response.status_code == 303
        assert response.headers["location"] == "/portals"
        mock_delete.assert_not_called()

        _, cookie = _parse_session_cookie(response)
        morsel = cookie[settings.SESSION_COOKIE_NAME]
        assert int(morsel["max-age"]) == settings.TEMP_SESSION_TIMEOUT

        db.expire_all()
        created = db.query(UserSession).filter(UserSession.session_id == morsel.value).one()
        assert created.is_temporary is True
        assert created.email is None


@pytest.mark.unit
class TestCheckEmail:
    """Tests for GET /auth/check-email."""

    def test_unauthenticated_with_email_renders_200_html(self, auth_client):
        _create_client_session(auth_client)

        response = auth_client.get(
            "/auth/check-email?email=reader@example.com",
            follow_redirects=False,
        )

        assert response.status_code == 200
        assert "text/html" in response.headers["content-type"]
        assert "Check Your Email" in response.text
        assert "reader@example.com" in response.text

    def test_unauthenticated_without_email_renders_200_html(self, auth_client):
        _create_client_session(auth_client)

        response = auth_client.get("/auth/check-email", follow_redirects=False)

        assert response.status_code == 200
        assert "text/html" in response.headers["content-type"]
        assert "Check Your Email" in response.text
        assert "your email address" in response.text

    def test_authenticated_redirects_to_portals(self, auth_client):
        _create_client_session(auth_client, email="authed@example.com")

        response = auth_client.get(
            "/auth/check-email?email=authed@example.com",
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/portals"
