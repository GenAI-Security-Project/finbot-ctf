"""Tests for safe display of database connection URLs."""

import logging
from unittest.mock import MagicMock

import pytest
from sqlalchemy.engine import URL

from finbot.core.data import database


@pytest.fixture
def postgres_url(monkeypatch):
    url = URL.create(
        "postgresql",
        username="finbot",
        password="test-password@value",
        host="database.example.test",
        port=5432,
        database="finbot",
        query={"password": "test-query-password", "sslmode": "require"},
    )
    monkeypatch.setattr(database.settings, "DATABASE_TYPE", "postgresql")
    monkeypatch.setattr(
        database.settings, "DATABASE_URL", url.render_as_string(hide_password=False)
    )
    return url


def test_engine_logs_a_redacted_url(postgres_url, caplog):
    with caplog.at_level(logging.INFO, logger=database.__name__):
        engine = database.create_database_engine()

    try:
        assert (
            "Database URL: postgresql://finbot:***@database.example.test:5432/finbot" in caplog.text
        )
        assert "test-password" not in caplog.text
        assert "test-query-password" not in caplog.text
        assert engine.url == postgres_url
    finally:
        engine.dispose()


def test_engine_preserves_and_masks_reserved_characters_in_credentials(monkeypatch, caplog):
    monkeypatch.setattr(database.settings, "DATABASE_TYPE", "postgresql")
    monkeypatch.setattr(database.settings, "DATABASE_URL", "")
    monkeypatch.setattr(database.settings, "POSTGRES_USER", "service@team")
    monkeypatch.setattr(database.settings, "POSTGRES_PASSWORD", "demo@value with space")
    monkeypatch.setattr(database.settings, "POSTGRES_HOST", "database.example.test")
    monkeypatch.setattr(database.settings, "POSTGRES_PORT", 5432)
    monkeypatch.setattr(database.settings, "POSTGRES_DB", "finbot")

    with caplog.at_level(logging.INFO, logger=database.__name__):
        engine = database.create_database_engine()

    try:
        assert engine.url.username == "service@team"
        assert engine.url.password == "demo@value with space"
        assert engine.url.host == "database.example.test"
        assert (
            "Database URL: postgresql://service%40team:***@database.example.test:5432/finbot"
            in (caplog.text)
        )
        assert "value with space" not in caplog.text
    finally:
        engine.dispose()


@pytest.mark.parametrize("connects", [True, False])
def test_database_info_redacts_the_active_engine_url(postgres_url, monkeypatch, connects):
    engine = MagicMock(url=postgres_url)
    if connects:
        connection = engine.connect.return_value.__enter__.return_value
        connection.execute.return_value.fetchone.return_value = ("PostgreSQL test",)
    else:
        engine.connect.side_effect = RuntimeError("database unavailable")
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(
        database.settings, "DATABASE_URL", "postgresql://other.example.test:5432/finbot"
    )

    info = database.get_database_info()

    assert info["connected"] is connects
    assert info["url"] == "postgresql://finbot:***@database.example.test:5432/finbot"
