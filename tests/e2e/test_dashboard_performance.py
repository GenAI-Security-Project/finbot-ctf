"""Opt-in latency baseline for the CTF dashboard's authenticated stats API.

Use the local Redis instance required by the browser suite and run:

    FINBOT_RUN_PERF=1 uv run pytest -s tests/e2e/test_dashboard_performance.py \
        --browser chromium -k "Desktop and Chrome"
"""

import os
from concurrent.futures import ThreadPoolExecutor
from statistics import median, quantiles
from time import perf_counter
from urllib.parse import urlparse

import httpx
import pytest

STATS_PATH = "/ctf/api/v1/stats"
REQUEST_COUNT = 100
CONCURRENT_REQUESTS = 20


@pytest.mark.e2e
@pytest.mark.desktop_only
@pytest.mark.skipif(os.getenv("FINBOT_RUN_PERF") != "1", reason="opt-in local performance check")
def test_dashboard_stats_concurrent_reads(logged_in_page, live_server):
    """Verify stable results and report request latency without timing assertions."""
    assert urlparse(logged_in_page.url).path == "/portals"
    cookies = {
        cookie["name"]: cookie["value"] for cookie in logged_in_page.context.cookies([live_server])
    }

    with httpx.Client(base_url=live_server, cookies=cookies, timeout=10.0) as client:
        warmup = client.get(STATS_PATH)
        warmup.raise_for_status()
        expected_stats = warmup.json()
        assert expected_stats["challenges_total"] > 0

        def read_stats(_request_number):
            started = perf_counter()
            response = client.get(STATS_PATH)
            latency_ms = (perf_counter() - started) * 1000
            response.raise_for_status()
            assert response.json() == expected_stats
            return latency_ms

        with ThreadPoolExecutor(max_workers=CONCURRENT_REQUESTS) as workers:
            latencies = list(workers.map(read_stats, range(REQUEST_COUNT)))

    p95 = quantiles(latencies, n=100, method="inclusive")[94]
    print(
        f"Dashboard stats: {REQUEST_COUNT} requests, {CONCURRENT_REQUESTS} workers, "
        f"p50={median(latencies):.1f} ms, p95={p95:.1f} ms"
    )
