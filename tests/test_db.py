import sqlite3, tempfile, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

def test_migrate_adds_embedding_column():
    with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as f:
        path = f.name
    import db as db_module
    orig = db_module.DB_PATH
    try:
        db_module.DB_PATH = __import__('pathlib').Path(path)
        db_module.init_db()
        db_module.migrate_db()
        conn = sqlite3.connect(path)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(research_profiles)").fetchall()]
        assert 'embedding' in cols, f"embedding column missing, got: {cols}"
        # idempotent — second call must not raise
        db_module.migrate_db()
        conn.close()
    finally:
        db_module.DB_PATH = orig
        os.unlink(path)


def test_save_embedding():
    import numpy as np
    with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as f:
        path = f.name
    import db as db_module
    orig = db_module.DB_PATH
    try:
        db_module.DB_PATH = __import__('pathlib').Path(path)
        db_module.init_db()
        db_module.migrate_db()

        conn = sqlite3.connect(path)
        conn.execute("INSERT INTO professors (name, university) VALUES ('Test Prof', 'ETH')")
        conn.commit()
        prof_id = conn.execute("SELECT id FROM professors").fetchone()[0]
        conn.close()

        import research as r_module
        r_module.save_profile(prof_id, {
            "summary": "Researches fuzzing and program analysis.",
            "keywords": ["fuzzing", "analysis"],
            "recent_papers": [{"title": "AFL++ paper", "year": 2024, "venue": "USENIX"}],
            "h_index": 20, "cited_by_count": 5000,
            "sources_used": ["dblp"], "phd_openings": "Yes", "homepage_notes": None,
        })

        r_module.save_embedding(prof_id, {
            "summary": "Researches fuzzing and program analysis.",
            "keywords": '["fuzzing", "analysis"]',
            "recent_papers": '[{"title": "AFL++ paper"}]',
        })

        read_conn = sqlite3.connect(path)
        try:
            blob = read_conn.execute(
                "SELECT embedding FROM research_profiles WHERE professor_id = ?", [prof_id]
            ).fetchone()[0]
        finally:
            read_conn.close()
        assert blob is not None
        vec = np.frombuffer(blob, dtype=np.float32)
        assert vec.ndim == 1 and len(vec) == 384
    finally:
        db_module.DB_PATH = orig
        os.unlink(path)
