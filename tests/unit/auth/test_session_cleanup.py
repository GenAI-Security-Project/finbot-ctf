"""Regression coverage for startup's bulk deletion of expired sessions."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import event, select

from finbot.core.auth.session import session_manager
from finbot.core.data.models import UserSession


def test_cleanup_deletes_expired_sessions_in_one_statement(db, engine):
    now = datetime.now(UTC)
    expired_at = now - timedelta(days=1)
    rows = [
        ("expired-1", expired_at),
        ("expired-2", expired_at),
        ("expired-3", expired_at),
        ("active", now + timedelta(days=1)),
    ]
    db.add_all(
        UserSession(
            session_id=session_id,
            namespace="test-namespace",
            user_id="test-user",
            session_data="{}",
            signature="fixture",
            expires_at=expires_at,
        )
        for session_id, expires_at in rows
    )
    db.commit()

    operations = []

    def record_sql(_connection, _cursor, statement, parameters, _context, executemany):
        operation = statement.split(maxsplit=1)[0].upper()
        operations.append((operation, len(parameters) if executemany else 1))

    event.listen(engine, "before_cursor_execute", record_sql)
    try:
        assert session_manager.cleanup_expired_sessions() == 3
    finally:
        event.remove(engine, "before_cursor_execute", record_sql)

    assert list(db.scalars(select(UserSession.session_id))) == ["active"]
    assert operations == [("DELETE", 1)]
