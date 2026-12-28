"""Unit tests for atomic magic-link token consumption (TOCTOU prevention)."""

from datetime import UTC, datetime, timedelta

from finbot.config import settings
from finbot.core.auth.session import session_manager
from finbot.core.data.models import MagicLinkToken


def test_magic_link_cannot_be_replayed_when_already_used(client, db, monkeypatch):
    """A magic-link token can only be redeemed once."""
    monkeypatch.setattr("finbot.apps.finbot.auth.SessionLocal", lambda: db)
    monkeypatch.setattr("finbot.core.auth.session.SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)

    token_str = "single-use-token-123"
    db.add(
        MagicLinkToken(
            token=token_str,
            email="player@example.com",
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
    )
    db.commit()

    first = client.get(f"/auth/verify?token={token_str}", follow_redirects=False)
    assert first.status_code == 303

    # Clear session cookie to simulate a second independent client replaying the token
    client.cookies.clear()
    second = client.get(f"/auth/verify?token={token_str}", follow_redirects=False)
    assert second.status_code == 200
    assert "Link expired" in second.text or "Invalid link" in second.text
    second_ctx, _ = session_manager.get_session(second.cookies[settings.SESSION_COOKIE_NAME])
    assert second_ctx is not None
    assert second_ctx.is_temporary is True
    assert second_ctx.email is None


def test_magic_link_atomic_update_rejects_racing_consumer(client, db, monkeypatch):
    """Simulate a TOCTOU race where a concurrent request claims the token first."""
    monkeypatch.setattr("finbot.apps.finbot.auth.SessionLocal", lambda: db)
    monkeypatch.setattr("finbot.core.auth.session.SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)

    token_str = "racing-token-456"
    db.add(
        MagicLinkToken(
            token=token_str,
            email="racer@example.com",
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
    )
    db.commit()

    # Intercept is_valid() to simulate a concurrent request claiming the row
    # between the initial SELECT and the atomic UPDATE.
    original_is_valid = MagicLinkToken.is_valid

    def racing_is_valid(self):
        result = original_is_valid(self)
        db.query(MagicLinkToken).filter(
            MagicLinkToken.token == token_str,
            MagicLinkToken.used_at.is_(None),
        ).update({"used_at": datetime.now(UTC)}, synchronize_session=False)
        db.commit()
        return result

    monkeypatch.setattr(MagicLinkToken, "is_valid", racing_is_valid)

    resp = client.get(f"/auth/verify?token={token_str}", follow_redirects=False)
    assert resp.status_code == 200
    assert "Invalid link" in resp.text
