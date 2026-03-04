import sys
import os
import json
import threading
import time
import urllib.request
import urllib.error
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

_server_started = False


def start_test_server():
    global _server_started
    if _server_started:
        return
    import serve
    t = threading.Thread(target=serve.run, kwargs={"port": 18081}, daemon=True)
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
    full = json.loads(urllib.request.urlopen(f"http://localhost:18081/api/professors/{prof_id}").read())
    assert full["id"] == prof_id
    assert "name" in full


@pytest.mark.skipif(not os.environ.get("ANTHROPIC_API_KEY"), reason="requires ANTHROPIC_API_KEY")
def test_semantic_statement():
    start_test_server()
    data = json.loads(urllib.request.urlopen(
        "http://localhost:18081/api/professors?statement=fuzzing+program+analysis"
    ).read())
    assert isinstance(data, list)
    # Professors with stored embeddings get a semantic_score
    scored = [p for p in data if p.get("semantic_score") is not None]
    for p in scored:
        assert isinstance(p["semantic_score"], float)
        assert -1.0 <= p["semantic_score"] <= 1.0
    # No raw embedding bytes in response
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
    resp = urllib.request.urlopen(req)
    data = json.loads(resp.read())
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
    resp = urllib.request.urlopen(req)
    data = json.loads(resp.read())
    assert data["imported"] == 1


def test_csrankings_endpoint_returns_list():
    start_test_server()
    # This makes a real network call — skip if offline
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
        p = data[0]
        assert "name" in p
        assert "university" in p
        assert "already_imported" in p


def test_research_post_returns_job_id():
    start_test_server()
    import serve as srv
    import research

    # Patch run_job so it completes immediately without doing real work
    original_run_job = getattr(research, 'run_job', None)
    research.run_job = lambda profs, q: q.put({"type": "done", "total": 0})
    # Reset job state
    srv._job_state["running"] = False

    payload = json.dumps({"ids": []}).encode()
    req = urllib.request.Request(
        "http://localhost:18081/api/research",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    resp = urllib.request.urlopen(req)
    data = json.loads(resp.read())
    assert "job_id" in data
    assert "total" in data

    if original_run_job:
        research.run_job = original_run_job


def test_research_post_409_when_job_running():
    start_test_server()
    import serve as srv

    # Force running state
    srv._job_state["running"] = True
    try:
        payload = json.dumps({"ids": []}).encode()
        req = urllib.request.Request(
            "http://localhost:18081/api/research",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req)
            assert False, "Expected 409"
        except urllib.error.HTTPError as e:
            assert e.code == 409
    finally:
        srv._job_state["running"] = False


def test_research_status_endpoint():
    start_test_server()
    resp = urllib.request.urlopen("http://localhost:18081/api/research/status")
    assert resp.status == 200
    data = json.loads(resp.read())
    assert "running" in data
    assert "done" in data
    assert "total" in data
