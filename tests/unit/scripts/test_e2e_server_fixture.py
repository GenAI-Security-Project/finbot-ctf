"""Tests for the browser suite's app server lifecycle."""

import subprocess
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from tests.e2e import conftest as browser_fixtures


@pytest.fixture
def app_process(monkeypatch, tmp_path):
    process = Mock()
    process.poll.return_value = None
    get = Mock(return_value=SimpleNamespace(status_code=200))

    def start_process(*_args, stdout, **_kwargs):
        stdout.write("Starting test app\n")
        return process

    monkeypatch.setattr(
        browser_fixtures,
        "subprocess",
        SimpleNamespace(
            run=Mock(return_value=SimpleNamespace(returncode=0)),
            Popen=start_process,
            STDOUT=subprocess.STDOUT,
            TimeoutExpired=subprocess.TimeoutExpired,
        ),
    )
    monkeypatch.setattr(browser_fixtures.httpx, "get", get)
    tmp_path_factory = Mock(mktemp=Mock(return_value=tmp_path))
    server = browser_fixtures.live_server.__wrapped__({}, tmp_path_factory)
    yield server, process
    server.close()


def test_readiness_timeout_reaps_server_and_includes_log(monkeypatch, app_process):
    server, process = app_process
    monkeypatch.setattr(browser_fixtures, "SERVER_BOOT_TIMEOUT_S", 0)
    process.wait.side_effect = [subprocess.TimeoutExpired("uvicorn", 10), -9]

    with pytest.raises(pytest.fail.Exception, match="Starting test app"):
        next(server)

    assert process.method_calls == [
        call.poll(),
        call.terminate(),
        call.wait(timeout=10),
        call.kill(),
        call.wait(),
    ]


def test_server_is_reaped_when_the_fixture_closes(app_process):
    server, process = app_process
    assert next(server).startswith("http://127.0.0.1:")

    server.close()

    process.terminate.assert_called_once_with()
    process.wait.assert_called_once_with(timeout=10)
    process.kill.assert_not_called()
