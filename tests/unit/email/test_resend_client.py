import asyncio
import time
from unittest.mock import MagicMock

import pytest

from finbot.core.email.resend_client import ResendEmailService


def make_service(send):
    service = ResendEmailService.__new__(ResendEmailService)
    service._resend = MagicMock()
    service._resend.Emails.send = send
    return service


@pytest.mark.asyncio
async def test_send_magic_link_does_not_block_event_loop():
    order = []

    def slow_send(payload):
        order.append("send start")
        time.sleep(0.2)
        order.append("send end")

    async def other():
        await asyncio.sleep(0.01)
        order.append("other ran")

    service = make_service(slow_send)
    results = await asyncio.gather(
        service.send_magic_link("a@example.com", "https://example.com/login"),
        other(),
    )
    assert results[0] is True
    assert order == ["send start", "other ran", "send end"]


@pytest.mark.asyncio
async def test_send_magic_link_returns_false_on_error():
    def failing_send(payload):
        raise RuntimeError("resend down")

    service = make_service(failing_send)
    assert await service.send_magic_link("a@example.com", "https://example.com") is False
