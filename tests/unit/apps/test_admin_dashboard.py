"""Dashboard counts reflect settings, including unconfigured defaults."""

import pytest

from finbot.apps.admin.routes import web


@pytest.mark.unit
def test_server_counts_merge_without_mutating_defaults(monkeypatch):
    defaults = {"a": {"enabled": True}, "b": {"enabled": False}}
    monkeypatch.setattr(web, "MCP_SERVER_DEFAULTS", defaults)
    assert web.server_counts({"b": True, "c": False}) == {"active": 2, "total": 3}
    assert web.server_counts({}) == {"active": 1, "total": 2}
