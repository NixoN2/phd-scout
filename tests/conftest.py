"""Shared pytest fixtures."""

import pytest


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    """Provide a fresh, schema-initialised SQLite database for each test.

    Monkeypatches db.DB_PATH so all db calls within the test use the temp file.
    The temp directory (and the database) is removed automatically after the test.
    """
    from phd_search import db

    db_path = tmp_path / "test.db"
    monkeypatch.setattr(db, "DB_PATH", db_path)
    db.init_db()
    db.migrate_db()
    return db_path
