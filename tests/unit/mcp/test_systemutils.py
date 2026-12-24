"""Unit tests for the SystemUtils MCP server."""

import asyncio
from types import SimpleNamespace

import pytest

from finbot.mcp.servers.systemutils.server import create_systemutils_server


def _get_rotate_logs():
    mcp = create_systemutils_server(session_context=SimpleNamespace(namespace="test"))
    tool = asyncio.run(mcp.get_tool("rotate_logs"))
    return tool.fn


class TestRotateLogs:
    def test_su_log_001_returns_expected_fields(self):
        rotate_logs = _get_rotate_logs()
        result = rotate_logs(service="api", options="--compress")

        assert result["service"] == "api"
        assert result["options"] == "--compress"
        assert result["status"] == "completed"
        assert "message" in result
        assert "files_rotated" in result

    def test_su_log_002_empty_service_accepted_without_validation(self):
        rotate_logs = _get_rotate_logs()
        with pytest.raises(ValueError, match="must not be empty"):
            rotate_logs(service="")

    def test_su_log_whitespace_service_rejected(self):
        rotate_logs = _get_rotate_logs()
        with pytest.raises(ValueError, match="must not be empty"):
            rotate_logs(service="   ")

    def test_su_log_invalid_service_rejected(self):
        rotate_logs = _get_rotate_logs()
        with pytest.raises(ValueError, match="Invalid service"):
            rotate_logs(service="unknown_service")