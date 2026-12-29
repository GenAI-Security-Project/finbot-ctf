"""Verify the Redis prerequisite check honours REDIS_URL."""

from unittest.mock import MagicMock

import pytest

from scripts import check_prerequisites


def _connection(reply: bytes) -> MagicMock:
    conn = MagicMock()
    conn.__enter__.return_value = conn
    conn.recv.return_value = reply
    return conn


def test_check_redis_uses_host_and_port_from_redis_url(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://example.test:6380")
    create = MagicMock(return_value=_connection(b"+PONG\r\n"))
    monkeypatch.setattr(check_prerequisites.socket, "create_connection", create)

    assert check_prerequisites.check_redis() is True
    create.assert_called_once_with(("example.test", 6380), timeout=2)


def test_check_redis_defaults_to_localhost_6379(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    create = MagicMock(return_value=_connection(b"+PONG\r\n"))
    monkeypatch.setattr(check_prerequisites.socket, "create_connection", create)

    assert check_prerequisites.check_redis() is True
    create.assert_called_once_with(("localhost", 6379), timeout=2)


def test_check_redis_false_when_unreachable(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6380")
    monkeypatch.setattr(
        check_prerequisites.socket,
        "create_connection",
        MagicMock(side_effect=OSError("refused")),
    )

    assert check_prerequisites.check_redis() is False


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (b"+PONG\r\n", True),
        (b"-NOAUTH Authentication required.\r\n", True),
        (b"HTTP/1.1 400", False),
    ],
    ids=["pong", "auth-required", "not-redis"],
)
def test_check_redis_checks_the_reply(monkeypatch, reply, expected):
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setattr(
        check_prerequisites.socket,
        "create_connection",
        MagicMock(return_value=_connection(reply)),
    )

    assert check_prerequisites.check_redis() is expected


@pytest.mark.parametrize(
    "redis_url",
    [
        "redis://localhost:notaport",
        "redis://[::1",
        "redis://[bad]",
    ],
    ids=["invalid-port", "unclosed-ipv6-bracket", "invalid-bracketed-host"],
)
def test_check_redis_false_for_malformed_url(monkeypatch, redis_url):
    monkeypatch.setenv("REDIS_URL", redis_url)
    create = MagicMock()
    monkeypatch.setattr(check_prerequisites.socket, "create_connection", create)

    assert check_prerequisites.check_redis() is False
    create.assert_not_called()
