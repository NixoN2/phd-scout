import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "professors.db"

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

CREATE TABLE IF NOT EXISTS research_profiles (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    professor_id   INTEGER REFERENCES professors(id),
    summary        TEXT,
    keywords       TEXT,
    recent_papers  TEXT,
    fit_score      INTEGER,
    h_index        INTEGER,
    cited_by_count INTEGER,
    sources_used   TEXT,
    phd_openings   TEXT,
    homepage_notes TEXT,
    fetched_at     DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(professor_id)
);
"""

def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_conn() as conn:
        conn.executescript(SCHEMA)

if __name__ == "__main__":
    init_db()
    print(f"Database initialised at {DB_PATH}")
