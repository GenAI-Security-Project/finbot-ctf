"""Tests for Redis consumer group initialization."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from redis.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ConnectionError,
    ReadOnlyError,
    ResponseError,
    TimeoutError,
)

from finbot.ctf.processor.event_processor import CTFEventProcessor


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [ConnectionError, TimeoutError, ReadOnlyError])
async def test_processor_retries_after_partial_redis_startup(failure, caplog):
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
    assert "Redis unavailable during CTF processor startup" in caplog.text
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
@pytest.mark.parametrize("failure", [AuthenticationError, AuthorizationError, ResponseError])
async def test_processor_surfaces_permanent_redis_startup_errors(failure, caplog):
    redis_client = AsyncMock()
    redis_client.xgroup_create.side_effect = failure("Invalid Redis configuration")
    processor = CTFEventProcessor(redis_client=redis_client)

    with pytest.raises(failure, match="Invalid Redis configuration"):
        await asyncio.wait_for(processor.start_async(), timeout=1)

    redis_client.xgroup_create.assert_awaited_once()
    redis_client.xreadgroup.assert_not_awaited()
    assert not processor._running
    if failure in (AuthenticationError, AuthorizationError):
        assert "Redis denied access during CTF processor startup" in caplog.text
    else:
        assert "CTF processor startup failed (ResponseError)" in caplog.text
    assert "Invalid Redis configuration" not in caplog.text


@pytest.mark.asyncio
async def test_processor_recreates_groups_after_they_disappear():
    redis_client = AsyncMock()
    processor = CTFEventProcessor(redis_client=redis_client)
    batch = [(processor.STREAMS[0], [("1-0", {})])]
    group_counts_at_read = []

    async def read(*_args, **_kwargs):
        group_counts_at_read.append(redis_client.xgroup_create.await_count)
        if redis_client.xreadgroup.await_count == 1:
            raise ResponseError("NOGROUP No such key or consumer group")
        processor.stop()
        return batch

    redis_client.xreadgroup.side_effect = read
    with patch.object(processor, "_process_messages", new_callable=AsyncMock) as process:
        await asyncio.wait_for(processor.start_async(), timeout=1)

    process.assert_awaited_once_with(batch)
    assert group_counts_at_read == [len(processor.STREAMS), 2 * len(processor.STREAMS)]
    assert [call.args[0] for call in redis_client.xgroup_create.await_args_list] == (
        processor.STREAMS * 2
    )
