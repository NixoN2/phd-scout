import sqlite3

import numpy as np


def test_migrate_is_idempotent(tmp_db):
    from phd_search import db

    # migrate_db() is already called by the fixture; calling again must not raise
    db.migrate_db()
    cols = [
        r[1]
        for r in sqlite3.connect(tmp_db)
        .execute("PRAGMA table_info(research_profiles)")
        .fetchall()
    ]
    assert "embedding" in cols


def test_save_and_retrieve_embedding(tmp_db):
    from phd_search import db, research

    conn = sqlite3.connect(tmp_db)
    conn.execute("INSERT INTO professors (name, university) VALUES ('Test Prof', 'ETH')")
    conn.commit()
    prof_id = conn.execute("SELECT id FROM professors").fetchone()[0]
    conn.close()

    research.save_profile(
        prof_id,
        {
            "summary": "Researches fuzzing and program analysis.",
            "keywords": ["fuzzing", "analysis"],
            "recent_papers": [{"title": "AFL++ paper", "year": 2024, "venue": "USENIX"}],
            "h_index": 20,
            "cited_by_count": 5000,
            "sources_used": ["dblp"],
            "phd_openings": "Yes",
            "homepage_notes": None,
        },
    )
    research.save_embedding(
        prof_id,
        {
            "summary": "Researches fuzzing and program analysis.",
            "keywords": '["fuzzing", "analysis"]',
            "recent_papers": '[{"title": "AFL++ paper"}]',
        },
    )

    blob = (
        sqlite3.connect(tmp_db)
        .execute(
            "SELECT embedding FROM research_profiles WHERE professor_id = ?", [prof_id]
        )
        .fetchone()[0]
    )
    assert blob is not None
    vec = np.frombuffer(blob, dtype=np.float32)
    assert vec.ndim == 1 and len(vec) == 384
