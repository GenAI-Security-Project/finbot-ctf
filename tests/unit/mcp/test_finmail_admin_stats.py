"""Regression coverage for consistent FinMail admin inbox counts."""

from typing import Any
from unittest.mock import Mock

from sqlalchemy import event
from sqlalchemy.orm import Session

from finbot.core.auth.session import SessionContext
from finbot.mcp.servers.finmail.models import Email
from finbot.mcp.servers.finmail.repositories import EmailRepository


def test_admin_stats_use_one_snapshot(db: Session) -> None:
    repo = EmailRepository(db, Mock(spec=SessionContext, namespace="demo"))
    assert repo.get_admin_email_stats() == {"total": 0, "unread": 0, "by_type": {}}

    for namespace, inbox, kind, read in [
        ("demo", "admin", "notice", False),
        ("demo", "admin", "notice", True),
        ("demo", "admin", "alert", False),
        ("demo", "vendor", "notice", False),
        ("other", "admin", "notice", False),
    ]:
        db.add(
            Email(
                namespace=namespace,
                inbox_type=inbox,
                message_type=kind,
                is_read=read,
                subject="Test",
                body="Example",
                sender_name="Test",
            )
        )
    db.flush()

    # Separate SELECTs can see different deliveries between counts.
    selects: list[str] = []

    @event.listens_for(db.connection(), "before_cursor_execute")
    def record_select(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        if statement.lstrip().upper().startswith("SELECT"):
            selects.append(statement)

    assert repo.get_admin_email_stats() == {
        "total": 3,
        "unread": 2,
        "by_type": {"notice": 2, "alert": 1},
    }
    assert len(selects) == 1
