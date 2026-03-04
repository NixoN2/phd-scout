import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.request

import pytest

from phd_scout import db, serve as srv

_server_started = False
_tmp_db_dir = None


def start_test_server():
    global _server_started, _tmp_db_dir
    if _server_started:
        return
    # Point the db module at a throw-away database so tests never touch
    # the real professors.db that the user runs the app against.
    _tmp_db_dir = tempfile.mkdtemp()
    db.DB_PATH = db.Path(_tmp_db_dir) / "test_serve.db"
    db.init_db()
    db.migrate_db()
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO professors (name, university) VALUES ('Seed Prof', 'Seed University')"
        )
    t = threading.Thread(target=srv.run, kwargs={"port": 18081}, daemon=True)
    t.start()
    time.sleep(0.5)
    _server_started = True


def test_professors_endpoint_returns_json():
    start_test_server()
    resp = urllib.request.urlopen("http://localhost:18081/api/professors")
    assert resp.status == 200
    data = json.loads(resp.read())
    assert isinstance(data, list)
    assert len(data) > 0


def test_professors_returns_expected_fields():
    start_test_server()
    data = json.loads(urllib.request.urlopen("http://localhost:18081/api/professors").read())
    prof = data[0]
    assert "name" in prof
    assert "university" in prof


def test_professor_by_id_returns_full_profile():
    start_test_server()
    data = json.loads(urllib.request.urlopen("http://localhost:18081/api/professors").read())
    prof_id = data[0]["id"]
    full = json.loads(
        urllib.request.urlopen(f"http://localhost:18081/api/professors/{prof_id}").read()
    )
    assert full["id"] == prof_id
    assert "name" in full


@pytest.mark.skipif(
    not os.environ.get("ANTHROPIC_API_KEY"),
    reason="requires ANTHROPIC_API_KEY",
)
def test_semantic_statement():
    start_test_server()
    data = json.loads(
        urllib.request.urlopen(
            "http://localhost:18081/api/professors?statement=fuzzing+program+analysis"
        ).read()
    )
    assert isinstance(data, list)
    for p in [p for p in data if p.get("semantic_score") is not None]:
        assert isinstance(p["semantic_score"], float)
        assert -1.0 <= p["semantic_score"] <= 1.0
    for p in data:
        assert "embedding" not in p


def test_import_professors_upserts_to_db():
    start_test_server()
    payload = json.dumps([
        {"name": "Test Prof Import", "university": "Test University",
         "homepage_url": "https://test.edu", "source": "csrankings"}
    ]).encode()
    req = urllib.request.Request(
        "http://localhost:18081/api/professors/import",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    data = json.loads(urllib.request.urlopen(req).read())
    assert data["imported"] == 1


def test_import_professors_duplicate_is_idempotent():
    start_test_server()
    payload = json.dumps([
        {"name": "Test Prof Import", "university": "Test University",
         "homepage_url": "https://test.edu", "source": "csrankings"}
    ]).encode()
    req = urllib.request.Request(
        "http://localhost:18081/api/professors/import",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    urllib.request.urlopen(req)
    data = json.loads(urllib.request.urlopen(req).read())
    assert data["imported"] == 1


def test_csrankings_endpoint_returns_list():
    start_test_server()
    import socket
    try:
        socket.setdefaulttimeout(3)
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.connect(("8.8.8.8", 53))
        s.close()
    except OSError:
        return  # offline — skip
    resp = urllib.request.urlopen(
        "http://localhost:18081/api/csrankings?q=Smith&min_pub=1", timeout=30
    )
    assert resp.status == 200
    data = json.loads(resp.read())
    assert isinstance(data, list)
    if data:
        assert "name" in data[0]
        assert "already_imported" in data[0]


def test_research_post_returns_job_id():
    start_test_server()
    from phd_scout import research
    original_run_job = research.run_job
    research.run_job = lambda profs, q: q.put({"type": "done", "total": 0})
    srv._job_state["running"] = False

    try:
        payload = json.dumps({"ids": []}).encode()
        req = urllib.request.Request(
            "http://localhost:18081/api/research",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        data = json.loads(urllib.request.urlopen(req).read())
        assert "job_id" in data
        assert "total" in data
    finally:
        research.run_job = original_run_job


def test_research_post_409_when_job_running():
    start_test_server()
    srv._job_state["running"] = True
    try:
        payload = json.dumps({"ids": []}).encode()
        req = urllib.request.Request(
            "http://localhost:18081/api/research",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(req)
        assert exc_info.value.code == 409
    finally:
        srv._job_state["running"] = False


def test_research_status_endpoint():
    start_test_server()
    resp = urllib.request.urlopen("http://localhost:18081/api/research/status")
    assert resp.status == 200
    data = json.loads(resp.read())
    assert "running" in data and "done" in data and "total" in data
