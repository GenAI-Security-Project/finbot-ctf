"""Unit tests for the user-agent parser used by analytics."""

import pytest

from finbot.core.analytics.ua_parser import parse_user_agent

IPHONE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
    "Mobile/15E148 Safari/604.1"
)
IPAD_UA = (
    "Mozilla/5.0 (iPad; CPU OS 16_6 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 "
    "Mobile/15E148 Safari/604.1"
)
IPOD_UA = "AppleCoreMedia/1.0.0.9A405 (iPod; U; CPU OS 5_0_1 like Mac OS X; en_us)"
MAC_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def test_iphone_is_reported_as_ios():
    """An iPhone user agent contains 'like Mac OS X' but is not a Mac."""
    assert parse_user_agent(IPHONE_UA)["os"] == "iOS"


def test_ipad_is_reported_as_ios():
    """Same for an iPad."""
    assert parse_user_agent(IPAD_UA)["os"] == "iOS"


def test_ipod_is_reported_as_ios_and_mobile():
    """An iPod has no 'iPhone' in its user agent but is still a mobile iOS device."""
    parsed = parse_user_agent(IPOD_UA)
    assert parsed["os"] == "iOS"
    assert parsed["device_type"] == "mobile"


def test_mac_is_still_reported_as_macos():
    """Control: a real Mac user agent stays macOS."""
    assert parse_user_agent(MAC_UA)["os"] == "macOS"


@pytest.mark.parametrize(
    "user_agent",
    [
        pytest.param("Wget/1.21.4", id="wget"),
        pytest.param("Go-http-client/1.1", id="go-http-client"),
        pytest.param(
            "Mozilla/5.0 (compatible; Nmap Scripting Engine; https://nmap.org/book/nse.html)",
            id="nmap",
        ),
        pytest.param(
            "Mozilla/5.00 (Nikto/2.1.6) (Evasions:None) (Test:Port Check)",
            id="nikto",
        ),
    ],
)
def test_scanner_user_agents_are_reported_as_bots(user_agent):
    """The analytics 'human' filters skip device_type 'bot', so scanners must be bots."""
    assert parse_user_agent(user_agent)["device_type"] == "bot"


@pytest.mark.parametrize(
    "user_agent",
    [
        pytest.param("curl/8.4.0", id="curl"),
        pytest.param("python-requests/2.31.0", id="python-requests"),
    ],
)
def test_existing_bot_detection_still_works(user_agent):
    """Control: user agents already treated as bots stay bots."""
    assert parse_user_agent(user_agent)["device_type"] == "bot"


def test_browser_user_agent_is_not_a_bot():
    """Control: a normal desktop browser stays a desktop visitor."""
    parsed = parse_user_agent(CHROME_UA)
    assert parsed["device_type"] == "desktop"
    assert parsed["os"] == "Windows"
