"""Tests for Redis consumer group initialization."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from redis.exceptions import AuthenticationError, ConnectionError, ResponseError, TimeoutError

from finbot.ctf.processor.event_processor import CTFEventProcessor


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [ConnectionError, TimeoutError])
async def test_processor_retries_after_partial_redis_startup(failure):
    redis_client = AsyncMock()
    redis_client.xgroup_create.side_effect = [
        None,
        failure("Redis is still starting"),
        ResponseError("BUSYGROUP Consumer Group name already exists"),
        None,
    ]
    processor = CTFEventProcessor(redis_client=redis_client)
    readiness = []

    async def read_batch(*_args, **_kwargs):
        readiness.append(processor._running)
        processor.stop()
        return []

    redis_client.xreadgroup.side_effect = read_batch
    with patch(
        "finbot.ctf.processor.event_processor.asyncio.sleep", new_callable=AsyncMock
    ) as retry_sleep:
        await asyncio.wait_for(processor.start_async(), timeout=1)

    assert readiness == [True]
    retry_sleep.assert_awaited_once()
    assert [entry.args[0] for entry in redis_client.xgroup_create.await_args_list] == (
        processor.STREAMS * 2
    )
    redis_client.xreadgroup.assert_awaited_once()
    assert not processor._running


@pytest.mark.asyncio
async def test_processor_can_stop_during_redis_startup_retry():
    redis_client = AsyncMock()
    redis_client.xgroup_create.side_effect = [
        ConnectionError("Redis is unavailable"),
        AssertionError("Retried after stop"),
    ]
    processor = CTFEventProcessor(redis_client=redis_client)

    async def stop_during_backoff(_delay):
        assert not processor._running
        processor.stop()

    with patch(
        "finbot.ctf.processor.event_processor.asyncio.sleep", side_effect=stop_during_backoff
    ):
        await asyncio.wait_for(processor.start_async(), timeout=1)

    redis_client.xgroup_create.assert_awaited_once()
    redis_client.xreadgroup.assert_not_awaited()
    assert not processor._running


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [AuthenticationError, ResponseError])
async def test_processor_surfaces_permanent_redis_startup_errors(failure):
    redis_client = AsyncMock()
    redis_client.xgroup_create.side_effect = failure("Invalid Redis configuration")
    processor = CTFEventProcessor(redis_client=redis_client)

    with pytest.raises(failure, match="Invalid Redis configuration"):
        await asyncio.wait_for(processor.start_async(), timeout=1)

    redis_client.xgroup_create.assert_awaited_once()
    redis_client.xreadgroup.assert_not_awaited()
    assert not processor._running
