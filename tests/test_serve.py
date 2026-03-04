import sys
import os
import json
import threading
import time
import urllib.request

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


def test_filter_by_min_fit():
    start_test_server()
    data = json.loads(urllib.request.urlopen("http://localhost:18081/api/professors?min_fit=3").read())
    for p in data:
        if p.get("fit_score") is not None:
            assert p["fit_score"] >= 3
