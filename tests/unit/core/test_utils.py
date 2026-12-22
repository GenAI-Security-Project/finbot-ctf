"""Unit tests for finbot.core.utils."""

import pytest

from finbot.core.utils import create_fingerprint_data, normalize_user_agent

EDGE_131_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)
EDGE_ANDROID_131_UA = (
    "Mozilla/5.0 (Linux; Android 10; K) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Mobile Safari/537.36 EdgA/131.0.2903.87"
)
EDGE_IOS_131_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "EdgiOS/131.0.2903.92 Version/18.0 Mobile/15E148 Safari/604.1"
)
LEGACY_EDGE_18_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/64.0.3282.140 Safari/537.36 Edge/18.17763"
)
OPERA_106_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36 OPR/106.0.0.0"
)
OPERA_ANDROID_86_UA = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Mobile Safari/537.36 OPR/86.0.0.0"
)
CHROME_131_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("user_agent", "expected"),
    [
        (EDGE_131_UA, "Edge/131"),
        (EDGE_ANDROID_131_UA, "Edge/131"),
        (EDGE_IOS_131_UA, "Edge/131"),
        (LEGACY_EDGE_18_UA, "Edge/18"),
        (OPERA_106_UA, "Opera/106"),
        (OPERA_ANDROID_86_UA, "Opera/86"),
        ("Opera/9.80 (Windows NT 6.1; WOW64) Presto/2.12.388 Version/12.18", "Opera/9"),
        (CHROME_131_UA, "Chrome/131"),
        (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chromium/130.0.0.0 Safari/537.36",
            "Chromium/130",
        ),
        (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) " "Gecko/20100101 Firefox/133.0",
            "Firefox/133",
        ),
        (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15",
            "Safari/18",
        ),
        ("Mozilla/5.0 (compatible; MSIE 10.0; Windows NT 6.1; Trident/6.0)", "IE/10"),
        ("Mozilla/5.0 (Windows NT 6.1; Trident/7.0; rv:11.0) like Gecko", "IE/11"),
        (None, "unknown/0"),
        ("", "unknown/0"),
        ("CustomClient/4.2", "Unknown/4"),
        ("CustomClient", "Unknown/0"),
    ],
)
def test_normalize_user_agent(user_agent: str | None, expected: str) -> None:
    """Verify browser family and major version extraction across browser UAs."""
    assert normalize_user_agent(user_agent) == expected


@pytest.mark.unit
def test_loose_fingerprint_distinguishes_edge_and_opera_from_chrome() -> None:
    """Edge and Opera sessions must not collide with Chrome loose fingerprints."""
    edge_loose = create_fingerprint_data(EDGE_131_UA, "en-US", "gzip, br", "loose")
    opera_loose = create_fingerprint_data(OPERA_106_UA, "en-US", "gzip, br", "loose")
    chrome_loose = create_fingerprint_data(CHROME_131_UA, "en-US", "gzip, br", "loose")

    assert edge_loose != chrome_loose
    assert opera_loose != chrome_loose
    assert edge_loose != opera_loose
    assert edge_loose.startswith("Edge/131:")
    assert opera_loose.startswith("Opera/106:")
    assert chrome_loose.startswith("Chrome/131:")
