"""Check that share-card rendering releases its Playwright process."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from finbot.apps.ctf.rendering import PlaywrightRenderer


@pytest.fixture
def playwright_driver(monkeypatch):
    driver = Mock(stop=AsyncMock())
    driver.chromium.launch = AsyncMock(return_value=Mock(close=AsyncMock()))
    start = AsyncMock(return_value=driver)
    monkeypatch.setattr("playwright.async_api.async_playwright", lambda: Mock(start=start))
    return driver, start


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [RuntimeError, asyncio.CancelledError])
async def test_failed_browser_launch_stops_driver_and_allows_retry(playwright_driver, failure):
    driver, start = playwright_driver
    browser = driver.chromium.launch.return_value
    driver.chromium.launch.side_effect = [failure("Launch interrupted"), browser]
    renderer = PlaywrightRenderer()

    with pytest.raises(failure, match="Launch interrupted"):
        await renderer.start()

    driver.stop.assert_awaited_once()
    await renderer.start()
    await renderer.shutdown()

    assert start.await_count == 2
    assert driver.stop.await_count == 2
    browser.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_cleanup_failure_preserves_launch_error(playwright_driver, caplog):
    driver, _start = playwright_driver
    driver.chromium.launch.side_effect = RuntimeError("Chromium failed to start")
    driver.stop.side_effect = RuntimeError("Driver cleanup failed")
    renderer = PlaywrightRenderer()

    with pytest.raises(RuntimeError, match="Chromium failed to start"):
        await renderer.start()

    driver.stop.assert_awaited_once()
    assert "Failed to stop Playwright after launch failure" in caplog.text


@pytest.mark.asyncio
async def test_concurrent_starts_share_one_browser(playwright_driver):
    driver, start = playwright_driver
    browser = driver.chromium.launch.return_value

    async def launch(**_kwargs):
        await asyncio.sleep(0)
        return browser

    driver.chromium.launch.side_effect = launch
    renderer = PlaywrightRenderer()

    await asyncio.gather(renderer.start(), renderer.start())
    await renderer.shutdown()

    start.assert_awaited_once()
    driver.chromium.launch.assert_awaited_once_with(headless=True)
    browser.close.assert_awaited_once()
    driver.stop.assert_awaited_once()


@pytest.mark.asyncio
async def test_browser_close_failure_still_stops_driver(playwright_driver):
    driver, _start = playwright_driver
    driver.chromium.launch.return_value.close.side_effect = RuntimeError("Close failed")
    renderer = PlaywrightRenderer()
    await renderer.start()

    with pytest.raises(RuntimeError, match="Close failed"):
        await renderer.shutdown()

    driver.stop.assert_awaited_once()
    await renderer.shutdown()
    driver.stop.assert_awaited_once()
