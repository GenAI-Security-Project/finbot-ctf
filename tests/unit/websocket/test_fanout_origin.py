"""Redis fan-out between replicas (issue #623).

Replicas in separate containers or hosts can have the same PID. The fan-out origin must still tell
them apart, or a replica drops another's message as its own echo. Only the Redis relay and the PIDs
are simulated; the manager's connect, publish and fan-out handling are the real code.
"""

import json
from unittest.mock import patch

import pytest

from finbot.core.websocket.events import WSEvent, WSEventType
from finbot.core.websocket.manager import WebSocketManager


class RecordingSocket:
    def __init__(self):
        self.messages = []

    async def accept(self):
        pass

    async def send_text(self, text):
        self.messages.append(json.loads(text))


class RedisRelay:
    """Delivers each publish to every subscribed manager, as Redis Pub/Sub does."""

    def __init__(self, managers):
        self.managers = managers

    async def publish(self, channel, message):
        assert channel == "finbot:ws:fanout"
        for manager in self.managers:
            await manager._handle_fanout_message(message.encode())


def _manager(pid):
    with patch("finbot.core.websocket.manager.os.getpid", return_value=pid):
        return WebSocketManager()


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", ["user", "activity"])
@pytest.mark.parametrize("receiver_pid", [38, 37], ids=["different_pid", "same_pid"])
async def test_remote_replica_gets_event_once_even_if_pids_match(transport, receiver_pid):
    sender, receiver = _manager(37), _manager(receiver_pid)
    local_socket, remote_socket = RecordingSocket(), RecordingSocket()
    await sender.connect(local_socket, "user-1", "ns-1")
    await receiver.connect(remote_socket, "user-1", "ns-1")
    local_socket.messages.clear()
    remote_socket.messages.clear()
    sender._redis = RedisRelay([sender, receiver])

    event = WSEvent(WSEventType.CHALLENGE_COMPLETED, {"challenge_id": "example"})
    if transport == "user":
        await sender.send_to_user("ns-1", "user-1", event)
    else:
        await sender.broadcast_activity("ns-1", "user-1", event)

    assert len(local_socket.messages) == 1, "the sender's own echo must not deliver twice"
    assert len(remote_socket.messages) == 1, (
        f"remote replica received {len(remote_socket.messages)} events; "
        f"sender origin={sender._instance_id}, receiver origin={receiver._instance_id}"
    )
    assert remote_socket.messages[0]["type"] == "challenge_completed"


def test_origin_is_unique_per_manager_and_keeps_the_pid():
    a, b = _manager(37), _manager(37)
    assert a._instance_id != b._instance_id
    assert a._instance_id.startswith("37-") and b._instance_id.startswith("37-")
