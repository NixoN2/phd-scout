import os
import sqlite3
from pathlib import Path

DB_PATH: Path = Path(os.environ.get("PHD_DB_PATH", "professors.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS professors (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL,
    university   TEXT NOT NULL,
    areas        TEXT,
    pub_count    INTEGER,
    adj_count    REAL,
    homepage_url TEXT,
    dblp_url     TEXT,
    scholar_url  TEXT,
    source       TEXT,
    UNIQUE(name, university)
);

CREATE TABLE IF NOT EXISTS application_list (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    professor_id INTEGER NOT NULL REFERENCES professors(id),
    rank         INTEGER NOT NULL DEFAULT 0,
    added_at     DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(professor_id)
);

CREATE TABLE IF NOT EXISTS research_profiles (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    professor_id   INTEGER REFERENCES professors(id),
    summary        TEXT,
    keywords       TEXT,
    recent_papers  TEXT,
    h_index        INTEGER,
    cited_by_count INTEGER,
    sources_used   TEXT,
    phd_openings   TEXT,
    homepage_notes TEXT,
    embedding      BLOB,
    fetched_at     DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(professor_id)
);
"""


def get_conn() -> sqlite3.Connection:
    """Return a SQLite connection with Row factory enabled."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Create all tables if they do not already exist."""
    with get_conn() as conn:
        conn.executescript(SCHEMA)


def migrate_db() -> None:
    """Apply additive schema changes. Safe to run multiple times."""
    with get_conn() as conn:
        try:
            conn.execute("ALTER TABLE research_profiles ADD COLUMN embedding BLOB")
        except sqlite3.OperationalError as e:
            if "duplicate column name" not in str(e).lower():
                raise


if __name__ == "__main__":
    init_db()
    migrate_db()
    print(f"Database initialised at {DB_PATH}")
