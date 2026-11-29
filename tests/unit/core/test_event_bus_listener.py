"""Regression tests for EventBus._listen_to_stream poison-pill and cancellation."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from finbot.core.messaging.events import EventBus

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_listen_to_stream_advances_last_id_when_callback_raises():
    """A failing callback on one message must not re-deliver the same message forever."""
    with patch("finbot.core.messaging.events.redis.from_url", return_value=MagicMock()):
        bus = EventBus()

    seen_last_ids: list[str] = []

    async def fake_xread(streams, block=1000):
        last_id = streams["finbot:events:business"]
        seen_last_ids.append(last_id)
        if len(seen_last_ids) == 1:
            return [
                (
                    b"finbot:events:business",
                    [
                        (b"1-0", {b"event_type": b"bad"}),
                        (b"2-0", {b"event_type": b"good"}),
                    ],
                )
            ]
        raise asyncio.CancelledError()

    bus.redis.xread = AsyncMock(side_effect=fake_xread)

    processed: list[str] = []

    async def callback(event_data):
        if event_data.get("event_type") == "bad":
            raise RuntimeError("poison pill")
        processed.append(event_data["event_type"])

    with pytest.raises(asyncio.CancelledError):
        await bus._listen_to_stream("finbot:events:business", callback)

    assert seen_last_ids == ["$", "2-0"]
    assert processed == ["good"]
