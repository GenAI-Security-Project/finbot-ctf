"""Unit tests for WebSocket session authentication and topic authorization."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from finbot.config import settings
from finbot.core.auth.session import session_manager
from finbot.core.websocket import routes as ws_routes
from finbot.core.websocket.events import WSEvent, WSEventType
from finbot.core.websocket.manager import get_ws_manager
from finbot.main import app


def _create_authenticated_client() -> tuple[TestClient, str, str]:
    """Return a TestClient with a valid session cookie and its (namespace, user_id)."""
    client = TestClient(app)
    resp = client.get("/ws/health")
    assert resp.status_code == 200
    session_id = client.cookies.get(settings.SESSION_COOKIE_NAME)
    assert session_id is not None
    session_ctx, _ = session_manager.get_session(session_id)
    assert session_ctx is not None
    return client, session_ctx.namespace, session_ctx.user_id


def test_websocket_rejects_unauthenticated_connection():
    """Connecting without a session cookie closes with policy violation (1008)."""
    client = TestClient(app)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws/connect?namespace=ns_victim&user_id=user_victim"):
            pass
    assert exc_info.value.code == 1008


def test_websocket_rejects_invalid_session_cookie():
    """Connecting with a forged or unknown session cookie closes with 1008."""
    client = TestClient(app)
    client.cookies.set(settings.SESSION_COOKIE_NAME, "forged-session-id-does-not-exist")
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws/connect"):
            pass
    assert exc_info.value.code == 1008


def test_websocket_authenticates_from_session_and_ignores_spoofed_query_params():
    """Valid session binds connection to session identity, ignoring query params."""
    client, namespace, user_id = _create_authenticated_client()
    manager = get_ws_manager()

    with client.websocket_connect("/ws/connect?namespace=ns_victim&user_id=user_victim") as ws:
        connected = ws.receive_json()
        assert connected["type"] == WSEventType.CONNECTED.value
        assert manager.get_user_connection_count(namespace, user_id) == 1
        assert manager.get_user_connection_count("ns_victim", "user_victim") == 0


def test_websocket_allows_own_topic_and_rejects_other_users_topic():
    """Users can subscribe/unsubscribe only to their own activity topic."""
    client, namespace, user_id = _create_authenticated_client()
    own_topic = f"activity:{namespace}:{user_id}"
    other_topic = "activity:ns_someone_else:user_someone_else"

    with client.websocket_connect("/ws/connect") as ws:
        connected = ws.receive_json()
        assert connected["type"] == WSEventType.CONNECTED.value

        # Attempting to subscribe to another user's topic must fail
        ws.send_json({"action": "subscribe", "topic": other_topic})
        err = ws.receive_json()
        assert err["type"] == WSEventType.ERROR.value
        assert "Unauthorized" in err["data"]["message"]

        # Attempting to unsubscribe from another user's topic must fail
        ws.send_json({"action": "unsubscribe", "topic": other_topic})
        err_unsub = ws.receive_json()
        assert err_unsub["type"] == WSEventType.ERROR.value
        assert "Unauthorized" in err_unsub["data"]["message"]

        # Subscribing to own topic succeeds
        ws.send_json({"action": "subscribe", "topic": own_topic})
        sub = ws.receive_json()
        assert sub["type"] == WSEventType.SUBSCRIBED.value
        assert sub["data"]["topic"] == own_topic

        # Unsubscribing from own topic succeeds
        ws.send_json({"action": "unsubscribe", "topic": own_topic})
        unsub = ws.receive_json()
        assert unsub["type"] == WSEventType.UNSUBSCRIBED.value
        assert unsub["data"]["topic"] == own_topic


def test_websocket_delivers_own_events_and_blocks_other_users_events():
    """Broadcasts to another user's topic are never delivered after rejected subscribe."""
    client, namespace, user_id = _create_authenticated_client()
    manager = get_ws_manager()
    other_topic = "activity:ns_other:user_other"

    with client.websocket_connect("/ws/connect") as ws:
        ws.receive_json()  # connected

        ws.send_json({"action": "subscribe", "topic": other_topic})
        err = ws.receive_json()
        assert err["type"] == WSEventType.ERROR.value

        # Broadcast to the other user's topic and then to own user's topic;
        # only own user's event should arrive.
        asyncio.run(
            manager.broadcast_to_topic(
                other_topic,
                WSEvent(type=WSEventType.ACTIVITY, data={"secret": "leaked"}),
            )
        )
        asyncio.run(
            manager.broadcast_activity(
                namespace,
                user_id,
                WSEvent(type=WSEventType.ACTIVITY, data={"secret": "mine"}),
            )
        )

        received = ws.receive_json()
        assert received["type"] == WSEventType.ACTIVITY.value
        assert received["data"] == {"secret": "mine"}


def test_authenticate_websocket_returns_none_without_cookie():
    """_authenticate_websocket returns None when the session cookie is absent."""

    class _DummyWS:
        cookies = {}
        headers = {}
        client = None

    assert ws_routes._authenticate_websocket(_DummyWS()) is None
