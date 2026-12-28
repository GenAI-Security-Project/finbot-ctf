"""Verify that setup only suggests Compose when it can run."""

import subprocess
from unittest.mock import Mock, call

import pytest

from scripts import check_prerequisites


@pytest.mark.parametrize(
    ("daemon_status", "compose_status", "expected_status", "expected_guidance"),
    [
        (1, 0, 1, "Docker not available"),
        (0, 1, 1, "Docker Compose not available"),
        (0, 0, 0, "Ready"),
    ],
    ids=["daemon-down", "compose-unavailable", "compose-ready"],
)
def test_compose_setup_requires_daemon_and_plugin(
    monkeypatch, capsys, daemon_status, compose_status, expected_status, expected_guidance
):
    monkeypatch.setattr(check_prerequisites, "check_command", lambda name: name == "docker")
    run = Mock(
        side_effect=[
            subprocess.CompletedProcess(["docker", "info"], daemon_status),
            subprocess.CompletedProcess(["docker", "compose", "version"], compose_status),
        ]
    )
    monkeypatch.setattr(check_prerequisites.subprocess, "run", run)

    with pytest.raises(SystemExit) as exc_info:
        check_prerequisites.main()

    output = capsys.readouterr().out
    compose_line = next(line for line in output.splitlines() if "Docker Compose (quickest)" in line)
    assert exc_info.value.code == expected_status
    assert compose_line.endswith(expected_guidance)
    assert ("docker compose up" in output) == (expected_status == 0)
    expected_calls = [call(["docker", "info"], capture_output=True, check=False, timeout=5)]
    if daemon_status == 0:
        expected_calls.append(
            call(["docker", "compose", "version"], capture_output=True, check=False, timeout=5)
        )
    assert run.call_args_list == expected_calls
