"""Test retry timing without real model calls or delays."""

from unittest.mock import AsyncMock, call, patch

import pytest

from finbot.core.llm.utils import retry

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]


@pytest.fixture
def sleep():
    with patch("finbot.core.llm.utils.asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        yield mock_sleep


async def test_retry_uses_default_backoff_until_recovery(sleep):
    request = AsyncMock(side_effect=[TimeoutError(), ConnectionError(), "ok"])
    send = retry()(request)

    result = await send("prompt")

    assert result == "ok"
    assert request.await_args_list == [call("prompt")] * 3
    assert sleep.await_args_list == [call(0.5), call(1.0)]


async def test_retry_exhausts_custom_backoff_and_reraises_last_error(sleep):
    last_error = TimeoutError("final timeout")
    request = AsyncMock(side_effect=[ConnectionError(), TimeoutError(), TimeoutError(), last_error])
    send = retry(max_retries=3, backoff_seconds=0.25)(request)

    with pytest.raises(TimeoutError) as exc:
        await send()

    assert exc.value is last_error
    assert request.await_count == 4
    assert sleep.await_args_list == [call(0.25), call(0.5), call(1.0)]


async def test_zero_retries_still_makes_initial_request(sleep):
    request = AsyncMock(side_effect=ConnectionError("offline"))
    send = retry(max_retries=0)(request)

    with pytest.raises(ConnectionError, match="offline"):
        await send()

    request.assert_awaited_once_with()
    sleep.assert_not_awaited()
