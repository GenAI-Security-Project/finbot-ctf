"""Checks for the Command Center health page."""

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from finbot.apps.cc import health


@pytest.mark.parametrize("in_memory", [False, True], ids=["custom-file", "in-memory"])
def test_sqlite_size_uses_the_connected_database(monkeypatch, tmp_path, in_memory):
    configured_path = tmp_path / "default.db"
    configured_path.write_bytes(bytes(1024 * 1024))
    actual_path = tmp_path / "custom.db"
    url = URL.create("sqlite", database=":memory:" if in_memory else str(actual_path))
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE example (value BLOB)"))
            conn.execute(text("INSERT INTO example VALUES (zeroblob(2 * 1024 * 1024))"))
        monkeypatch.setattr(health, "SessionLocal", sessionmaker(bind=engine))
        monkeypatch.setattr(health.settings, "DATABASE_TYPE", "sqlite")
        monkeypatch.setattr(health.settings, "SQLITE_DB_PATH", str(configured_path))

        if in_memory:
            assert health.check_db_size() == {"status": "error", "detail": "DB file not found"}
        else:
            size_mb = round(actual_path.stat().st_size / (1024 * 1024), 1)
            assert health.check_db_size() == {"status": "ok", "size_mb": size_mb}
    finally:
        engine.dispose()
