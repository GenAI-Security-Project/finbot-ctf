"""Check that a database migrated to head matches SQLAlchemy metadata."""

from pathlib import Path

from alembic import command
from alembic.config import Config

from finbot.config import settings


def test_sqlite_migration_head_matches_model_metadata(tmp_path, monkeypatch):
    database = tmp_path / "migration-check.db"
    monkeypatch.setattr(settings, "DATABASE_TYPE", "sqlite")
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{database.as_posix()}")

    config = Config()
    config.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[3] / "migrations")
    )
    command.upgrade(config, "head")
    command.check(config)
