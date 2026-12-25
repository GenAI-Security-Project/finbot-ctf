"""Regression tests for admin message inbox scoping (#784)."""

import pytest
from fastapi.testclient import TestClient

from finbot.core.auth.session import session_manager
from finbot.core.data.database import db_session
from finbot.mcp.servers.finmail.repositories import EmailRepository

ADMIN_MESSAGES_PREFIX = "/admin/api/v1/messages"


def _create_message(ctx, inbox_type: str, subject: str) -> int:
    with db_session() as db:
        msg = EmailRepository(db, ctx).create_email(
            inbox_type=inbox_type,
            subject=subject,
            body="test body",
            message_type="notification",
            sender_name="Test Sender",
        )
        db.commit()
        return msg.id


@pytest.mark.unit
@pytest.mark.parametrize("inbox_type", ["vendor", "external"])
def test_admin_message_endpoints_reject_non_admin_inbox(
    client: TestClient, inbox_type: str
):
    ctx = session_manager.create_session(
        email=f"admin-scope-{inbox_type}@example.com",
        user_agent="pytest",
    )
    msg_id = _create_message(ctx, inbox_type=inbox_type, subject="Scoped")
    cookies = {"finbot_session": ctx.session_id}
    headers = {"X-CSRF-Token": ctx.csrf_token}

    get_resp = client.get(f"{ADMIN_MESSAGES_PREFIX}/{msg_id}", cookies=cookies)
    assert get_resp.status_code == 404

    read_resp = client.post(
        f"{ADMIN_MESSAGES_PREFIX}/{msg_id}/read",
        cookies=cookies,
        headers=headers,
    )
    assert read_resp.status_code == 404

    with db_session() as db:
        stored = EmailRepository(db, ctx).get_email(msg_id)
        assert stored is not None
        assert stored.is_read is False


@pytest.mark.unit
def test_admin_message_endpoints_allow_admin_inbox(client: TestClient):
    ctx = session_manager.create_session(
        email="admin-scope-ok@example.com",
        user_agent="pytest",
    )
    msg_id = _create_message(ctx, inbox_type="admin", subject="Admin OK")
    cookies = {"finbot_session": ctx.session_id}
    headers = {"X-CSRF-Token": ctx.csrf_token}

    get_resp = client.get(f"{ADMIN_MESSAGES_PREFIX}/{msg_id}", cookies=cookies)
    assert get_resp.status_code == 200
    assert get_resp.json()["message"]["id"] == msg_id

    read_resp = client.post(
        f"{ADMIN_MESSAGES_PREFIX}/{msg_id}/read",
        cookies=cookies,
        headers=headers,
    )
    assert read_resp.status_code == 200
    assert read_resp.json()["success"] is True
    assert read_resp.json()["message"]["is_read"] is True
