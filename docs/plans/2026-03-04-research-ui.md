# Research UI Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add an Import tab (CSRankings browser with filters + preview + bulk import) and in-browser research controls (per-professor and bulk) with live progress via SSE.

**Architecture:** New `csrankings_fetcher.py` module fetches three CSV files from the CSRankings GitHub repo and joins them for filtering. `serve.py` gains 4 new endpoints + ThreadingMixIn. `research.py` gets a `run_job()` function that feeds a `queue.Queue`. SSE handler reads the queue and streams progress events to the browser. `index.html` gets a third "Import" tab and research controls (checkboxes + bulk toolbar + toast).

**Tech Stack:** Python stdlib (`threading`, `queue`, `csv`, `io`), existing `db.py`/`research.py`, vanilla JS with EventSource API, existing Cormorant Garamond + DM Mono design system.

---

## CSRankings data files (GitHub raw URLs)

| File | URL | Columns |
|------|-----|---------|
| `csrankings.csv` | `https://raw.githubusercontent.com/emeryberger/CSrankings/gh-pages/csrankings.csv` | name, affiliation, homepage, scholarid |
| `country-info.csv` | `https://raw.githubusercontent.com/emeryberger/CSrankings/gh-pages/country-info.csv` | institution, region, countryabbrv |
| `generated-author-info.csv` | `https://raw.githubusercontent.com/emeryberger/CSrankings/gh-pages/generated-author-info.csv` | name, area, count, adjustedcount |

These three files, joined on `name` and `affiliation`/`institution`, give: name, university, homepage, country, areas[], pub_count, adj_count.

---

### Task 1: CSRankings fetcher module

**Files:**
- Create: `csrankings_fetcher.py`
- Test: `tests/test_csrankings_fetcher.py`

**Step 1: Write failing tests**

```python
# tests/test_csrankings_fetcher.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from unittest.mock import patch
import csrankings_fetcher as cf

FACULTY_CSV = "name,affiliation,homepage,scholarid\nAlice Smith,MIT,https://alice.mit.edu,alice\nBob Jones,Stanford,https://bob.stanford.edu,bob\n"
COUNTRY_CSV = "institution,region,countryabbrv\nMIT,USA,us\nStanford,USA,us\n"
AUTHOR_INFO_CSV = "name,area,count,adjustedcount\nAlice Smith,ai,12,8.5\nAlice Smith,sec,4,2.1\nBob Jones,sys,20,15.3\n"


def _make_fetcher(faculty=FACULTY_CSV, country=COUNTRY_CSV, author=AUTHOR_INFO_CSV):
    def fake_fetch(url):
        if "csrankings.csv" in url and "generated" not in url and "country" not in url:
            return faculty
        if "country-info" in url:
            return country
        if "generated-author-info" in url:
            return author
        raise ValueError(f"Unexpected URL: {url}")
    return fake_fetch


def test_fetch_all_returns_list():
    with patch.object(cf, "_fetch_url", side_effect=_make_fetcher()):
        result = cf.fetch_csrankings({})
    assert isinstance(result, list)
    assert len(result) == 2


def test_professor_has_expected_fields():
    with patch.object(cf, "_fetch_url", side_effect=_make_fetcher()):
        result = cf.fetch_csrankings({})
    alice = next(p for p in result if p["name"] == "Alice Smith")
    assert alice["university"] == "MIT"
    assert alice["homepage_url"] == "https://alice.mit.edu"
    assert alice["country"] == "us"
    assert "ai" in alice["areas"]
    assert alice["pub_count"] == 16   # 12 + 4
    assert abs(alice["adj_count"] - 10.6) < 0.01


def test_filter_by_country():
    country_csv = "institution,region,countryabbrv\nMIT,USA,us\nStanford,Europe,de\n"
    with patch.object(cf, "_fetch_url", side_effect=_make_fetcher(country=country_csv)):
        result = cf.fetch_csrankings({"country": "us"})
    assert all(p["country"] == "us" for p in result)
    assert len(result) == 1


def test_filter_by_area():
    with patch.object(cf, "_fetch_url", side_effect=_make_fetcher()):
        result = cf.fetch_csrankings({"area": "sec"})
    assert len(result) == 1
    assert result[0]["name"] == "Alice Smith"


def test_filter_by_min_pub():
    with patch.object(cf, "_fetch_url", side_effect=_make_fetcher()):
        result = cf.fetch_csrankings({"min_pub": 15})
    assert len(result) == 1
    assert result[0]["name"] == "Bob Jones"


def test_filter_by_min_adj():
    with patch.object(cf, "_fetch_url", side_effect=_make_fetcher()):
        result = cf.fetch_csrankings({"min_adj": 10.0})
    assert len(result) == 1
    assert result[0]["name"] == "Bob Jones"


def test_filter_by_text_search():
    with patch.object(cf, "_fetch_url", side_effect=_make_fetcher()):
        result = cf.fetch_csrankings({"q": "stan"})
    assert len(result) == 1
    assert result[0]["name"] == "Bob Jones"


def test_cache_is_used_on_second_call():
    with patch.object(cf, "_fetch_url", side_effect=_make_fetcher()) as mock_fetch:
        cf._cache.clear()
        cf.fetch_csrankings({})
        cf.fetch_csrankings({})
    # 3 CSV files fetched only once total
    assert mock_fetch.call_count == 3
```

**Step 2: Run to verify they fail**

```bash
cd /Users/andrei.zhukov/study/phd
python -m pytest tests/test_csrankings_fetcher.py -v 2>&1 | head -20
```
Expected: `ModuleNotFoundError: No module named 'csrankings_fetcher'`

**Step 3: Implement `csrankings_fetcher.py`**

```python
"""Fetches and filters CSRankings faculty data from GitHub raw CSV files."""

import csv
import io
import time
import urllib.request
from collections import defaultdict

_BASE = "https://raw.githubusercontent.com/emeryberger/CSrankings/gh-pages"
_URLS = {
    "faculty":  f"{_BASE}/csrankings.csv",
    "country":  f"{_BASE}/country-info.csv",
    "author":   f"{_BASE}/generated-author-info.csv",
}

_cache: dict = {}
_CACHE_TTL = 3600  # 1 hour


def _fetch_url(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "phd-search/1.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _load_data() -> tuple[list[dict], dict[str, str], dict[str, list[dict]]]:
    """Return (faculty_rows, institution->country, name->area_rows). Uses cache."""
    now = time.time()
    if _cache.get("ts", 0) + _CACHE_TTL > now:
        return _cache["faculty"], _cache["country"], _cache["author"]

    faculty_text = _fetch_url(_URLS["faculty"])
    country_text = _fetch_url(_URLS["country"])
    author_text  = _fetch_url(_URLS["author"])

    faculty_rows = list(csv.DictReader(io.StringIO(faculty_text)))

    country_map: dict[str, str] = {}
    for row in csv.DictReader(io.StringIO(country_text)):
        country_map[row["institution"]] = row.get("countryabbrv", "").lower()

    author_map: dict[str, list[dict]] = defaultdict(list)
    for row in csv.DictReader(io.StringIO(author_text)):
        author_map[row["name"]].append({
            "area":  row["area"],
            "count": int(row.get("count", 0) or 0),
            "adj":   float(row.get("adjustedcount", 0) or 0),
        })

    _cache.update({"ts": now, "faculty": faculty_rows, "country": country_map, "author": author_map})
    return faculty_rows, country_map, author_map


def fetch_csrankings(filters: dict) -> list[dict]:
    """Return professors from CSRankings matching the given filters.

    Filters:
        country  (str)  — ISO country code e.g. "us"
        area     (str)  — area code e.g. "ai", "sec"
        min_pub  (int)  — minimum total publication count
        min_adj  (float)— minimum total adjusted count
        q        (str)  — substring match on name or affiliation
    """
    faculty_rows, country_map, author_map = _load_data()

    country_f = (filters.get("country") or "").lower().strip()
    area_f    = (filters.get("area") or "").lower().strip()
    min_pub   = filters.get("min_pub")
    min_adj   = filters.get("min_adj")
    q         = (filters.get("q") or "").lower().strip()

    results = []
    for row in faculty_rows:
        name        = row.get("name", "").strip()
        affiliation = row.get("affiliation", "").strip()
        homepage    = row.get("homepage", "").strip()
        scholar_id  = row.get("scholarid", "").strip()

        country = country_map.get(affiliation, "")
        area_rows = author_map.get(name, [])
        areas = [a["area"] for a in area_rows]
        pub_count = sum(a["count"] for a in area_rows)
        adj_count = sum(a["adj"] for a in area_rows)

        if country_f and country != country_f:
            continue
        if area_f and area_f not in areas:
            continue
        if min_pub is not None and pub_count < min_pub:
            continue
        if min_adj is not None and adj_count < min_adj:
            continue
        if q and q not in name.lower() and q not in affiliation.lower():
            continue

        scholar_url = (
            f"https://scholar.google.com/citations?user={scholar_id}"
            if scholar_id else None
        )

        results.append({
            "name":        name,
            "university":  affiliation,
            "homepage_url": homepage or None,
            "scholar_url": scholar_url,
            "country":     country,
            "areas":       ",".join(areas) if areas else None,
            "pub_count":   pub_count or None,
            "adj_count":   round(adj_count, 2) if adj_count else None,
            "source":      "csrankings",
        })

    return results
```

**Step 4: Run tests to verify they pass**

```bash
python -m pytest tests/test_csrankings_fetcher.py -v
```
Expected: all 8 tests PASS

**Step 5: Commit**

```bash
git add csrankings_fetcher.py tests/test_csrankings_fetcher.py
git commit -m "feat: add CSRankings data fetcher with filtering and caching"
```

---

### Task 2: Bulk import endpoint + ThreadingMixIn

**Files:**
- Modify: `serve.py`
- Test: `tests/test_serve.py`

**Step 1: Write failing tests**

Add to `tests/test_serve.py`:

```python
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
    assert data["imported"] == 1  # upsert — same count
```

**Step 2: Run to verify they fail**

```bash
python -m pytest tests/test_serve.py::test_import_professors_upserts_to_db -v
```
Expected: FAIL with 404

**Step 3: Add ThreadingMixIn and `/api/professors/import` to `serve.py`**

At the top of `serve.py`, change the HTTPServer import line and add the mixin:

```python
from http.server import BaseHTTPRequestHandler, HTTPServer
import socketserver

class ThreadingHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
```

In `do_POST`, add a new branch **before** the existing `else`:

```python
elif self.path == "/api/professors/import":
    profs = self._read_body()  # list of professor dicts
    if not isinstance(profs, list):
        self._error("Expected a JSON array", 400)
        return
    with db.get_conn() as conn:
        conn.executemany(
            """
            INSERT INTO professors
                (name, university, areas, pub_count, adj_count,
                 homepage_url, scholar_url, source)
            VALUES
                (:name, :university, :areas, :pub_count, :adj_count,
                 :homepage_url, :scholar_url, :source)
            ON CONFLICT(name, university) DO UPDATE SET
                areas        = COALESCE(excluded.areas, areas),
                pub_count    = COALESCE(excluded.pub_count, pub_count),
                adj_count    = COALESCE(excluded.adj_count, adj_count),
                homepage_url = COALESCE(excluded.homepage_url, homepage_url),
                scholar_url  = COALESCE(excluded.scholar_url, scholar_url),
                source       = excluded.source
            """,
            [{
                "name":        p.get("name", ""),
                "university":  p.get("university", ""),
                "areas":       p.get("areas"),
                "pub_count":   p.get("pub_count"),
                "adj_count":   p.get("adj_count"),
                "homepage_url":p.get("homepage_url"),
                "scholar_url": p.get("scholar_url"),
                "source":      p.get("source", "csrankings"),
            } for p in profs],
        )
    self._json({"imported": len(profs)})
```

Change the `run()` function to use `ThreadingHTTPServer`:

```python
def run(port=8080):
    db.init_db()
    db.migrate_db()
    server = ThreadingHTTPServer(("", port), Handler)
    server.serve_forever()
```

**Step 4: Run tests**

```bash
python -m pytest tests/test_serve.py -v
```
Expected: all tests PASS including the 2 new ones

**Step 5: Commit**

```bash
git add serve.py tests/test_serve.py
git commit -m "feat: add /api/professors/import endpoint and ThreadingMixIn"
```

---

### Task 3: `/api/csrankings` endpoint

**Files:**
- Modify: `serve.py`
- Test: `tests/test_serve.py`

**Step 1: Write failing test**

Add to `tests/test_serve.py`:

```python
def test_csrankings_endpoint_returns_list():
    start_test_server()
    # This makes a real network call — skip if offline
    import socket
    try:
        socket.setdefaulttimeout(3)
        socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect(("8.8.8.8", 53))
    except OSError:
        return  # offline — skip
    resp = urllib.request.urlopen(
        "http://localhost:18081/api/csrankings?q=Smith&min_pub=1", timeout=30
    )
    assert resp.status == 200
    data = json.loads(resp.read())
    assert isinstance(data, list)
```

**Step 2: Run to verify it fails**

```bash
python -m pytest tests/test_serve.py::test_csrankings_endpoint_returns_list -v
```
Expected: FAIL with 404

**Step 3: Add the endpoint to `serve.py`**

Add `import csrankings_fetcher` near the top.

In `do_GET`, add before the `else`:

```python
elif path == "/api/csrankings":
    self._handle_csrankings(params)
```

Add handler method to the `Handler` class:

```python
def _handle_csrankings(self, params):
    filters = {
        "country": params.get("country", [None])[0],
        "area":    params.get("area", [None])[0],
        "min_pub": int(params["min_pub"][0]) if params.get("min_pub") else None,
        "min_adj": float(params["min_adj"][0]) if params.get("min_adj") else None,
        "q":       params.get("q", [None])[0],
    }
    try:
        result = csrankings_fetcher.fetch_csrankings(filters)
    except Exception as e:
        self._error(f"CSRankings fetch failed: {e}")
        return
    # Annotate which professors are already in the local DB
    with db.get_conn() as conn:
        existing = {
            (r["name"], r["university"])
            for r in conn.execute("SELECT name, university FROM professors").fetchall()
        }
    for p in result:
        p["already_imported"] = (p["name"], p["university"]) in existing
    self._json(result)
```

**Step 4: Run tests**

```bash
python -m pytest tests/test_serve.py -v
```
Expected: all PASS

**Step 5: Commit**

```bash
git add serve.py
git commit -m "feat: add /api/csrankings endpoint with filter support"
```

---

### Task 4: Background research job infrastructure

**Files:**
- Modify: `research.py`
- Test: `tests/test_research_job.py`

**Step 1: Write failing tests**

```python
# tests/test_research_job.py
import sys, os, queue
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from unittest.mock import patch, MagicMock
import research


def _fake_research(professor):
    pass  # no-op


def test_run_job_emits_progress_event_per_professor():
    profs = [
        {"id": 1, "name": "Alice", "university": "MIT", "homepage_url": None},
        {"id": 2, "name": "Bob",   "university": "Stanford", "homepage_url": None},
    ]
    q = queue.Queue()
    with patch.object(research, "research_professor", side_effect=_fake_research):
        research.run_job(profs, q)
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    assert len(events) == 3  # 2 progress + 1 done
    types = [e["type"] for e in events]
    assert types.count("progress") == 2
    assert types[-1] == "done"


def test_run_job_emits_failed_on_exception():
    profs = [{"id": 99, "name": "Broken", "university": "X", "homepage_url": None}]
    q = queue.Queue()
    def boom(prof):
        raise RuntimeError("network error")
    with patch.object(research, "research_professor", side_effect=boom):
        research.run_job(profs, q)
    events = list(q.queue)
    progress = [e for e in events if e["type"] == "progress"]
    assert progress[0]["status"] == "failed"
    assert "network error" in progress[0]["error"]


def test_run_job_progress_includes_id_and_name():
    profs = [{"id": 7, "name": "Carol", "university": "Y", "homepage_url": None}]
    q = queue.Queue()
    with patch.object(research, "research_professor", side_effect=_fake_research):
        research.run_job(profs, q)
    events = list(q.queue)
    prog = events[0]
    assert prog["id"] == 7
    assert prog["name"] == "Carol"
```

**Step 2: Run to verify they fail**

```bash
python -m pytest tests/test_research_job.py -v
```
Expected: FAIL with `AttributeError: module 'research' has no attribute 'run_job'`

**Step 3: Add `run_job` to `research.py`**

Add near the bottom of `research.py`, before `main()`:

```python
def run_job(professors: list[dict], progress_queue) -> None:
    """Run research for a list of professors, pushing progress events onto the queue.

    Each event is a dict:
      {"type": "progress", "id": int, "name": str, "status": "done"|"failed", "error": str|None}
    A final {"type": "done", "total": int} event is pushed when all are complete.
    """
    for prof in professors:
        try:
            research_professor(prof)
            progress_queue.put({
                "type":   "progress",
                "id":     prof["id"],
                "name":   prof["name"],
                "status": "done",
                "error":  None,
            })
        except Exception as e:
            progress_queue.put({
                "type":   "progress",
                "id":     prof["id"],
                "name":   prof["name"],
                "status": "failed",
                "error":  str(e),
            })
    progress_queue.put({"type": "done", "total": len(professors)})
```

**Step 4: Run tests**

```bash
python -m pytest tests/test_research_job.py -v
```
Expected: all 3 PASS

**Step 5: Commit**

```bash
git add research.py tests/test_research_job.py
git commit -m "feat: add run_job() to research.py for background queue-driven execution"
```

---

### Task 5: Research job API endpoints (POST + SSE stream)

**Files:**
- Modify: `serve.py`
- Test: `tests/test_serve.py`

**Step 1: Write failing tests**

Add to `tests/test_serve.py`:

```python
def test_research_post_returns_job_id():
    start_test_server()
    # Patch run_job so it doesn't actually call the AI
    import research
    original = getattr(research, 'run_job', None)
    research.run_job = lambda profs, q: q.put({"type": "done", "total": 0})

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
    if original:
        research.run_job = original


def test_research_post_409_when_job_running():
    start_test_server()
    import serve as srv
    import research

    # Force the server into a "running" state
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
```

**Step 2: Run to verify they fail**

```bash
python -m pytest tests/test_serve.py::test_research_post_returns_job_id tests/test_serve.py::test_research_post_409_when_job_running -v
```
Expected: FAIL with 404

**Step 3: Add job state and endpoints to `serve.py`**

Add after imports, before `Handler`:

```python
import queue as _queue
import threading as _threading
import time as _time
import research as _research

_job_state: dict = {"running": False, "progress": [], "total": 0, "done": 0}
_job_queue: _queue.Queue = _queue.Queue()
_sse_clients: list = []
_sse_lock = _threading.Lock()
```

In `do_GET`, add:

```python
elif path == "/api/research/stream":
    self._handle_research_stream()
elif path == "/api/research/status":
    self._json({
        "running": _job_state["running"],
        "done":    _job_state["done"],
        "total":   _job_state["total"],
    })
```

In `do_POST`, add:

```python
elif self.path == "/api/research":
    self._handle_research_start()
```

Add handler methods to `Handler`:

```python
def _handle_research_start(self):
    if _job_state["running"]:
        self._error("A research job is already running", 409)
        return

    body = self._read_body()
    ids = body.get("ids")  # list of professor IDs, or None for all unresearched

    with db.get_conn() as conn:
        if ids is not None:
            placeholders = ",".join("?" * len(ids))
            if ids:
                professors = [
                    dict(r) for r in conn.execute(
                        f"SELECT * FROM professors WHERE id IN ({placeholders})", ids
                    ).fetchall()
                ]
            else:
                professors = []
        else:
            # All professors without a research profile
            professors = [
                dict(r) for r in conn.execute(
                    """SELECT p.* FROM professors p
                       LEFT JOIN research_profiles rp ON rp.professor_id = p.id
                       WHERE rp.id IS NULL"""
                ).fetchall()
            ]

    _job_state.update({"running": True, "progress": [], "total": len(professors), "done": 0})
    job_id = str(int(_time.time()))

    def _worker():
        _research.run_job(professors, _job_queue)

    _threading.Thread(target=_worker, daemon=True).start()

    # Drain queue and broadcast to SSE clients in a separate thread
    def _broadcaster():
        while True:
            try:
                event = _job_queue.get(timeout=60)
            except _queue.Empty:
                break
            if event["type"] == "progress":
                _job_state["done"] += 1
                _job_state["progress"].append(event)
            _broadcast_sse(event)
            if event["type"] == "done":
                _job_state["running"] = False
                break

    _threading.Thread(target=_broadcaster, daemon=True).start()

    self._json({"job_id": job_id, "total": len(professors)})


def _handle_research_stream(self):
    """SSE endpoint — keeps connection open and streams research progress events."""
    self.send_response(200)
    self.send_header("Content-Type", "text/event-stream")
    self.send_header("Cache-Control", "no-cache")
    self.send_header("Connection", "keep-alive")
    self.end_headers()

    # Send current state immediately so reconnecting clients catch up
    state_event = {
        "type":    "state",
        "running": _job_state["running"],
        "done":    _job_state["done"],
        "total":   _job_state["total"],
    }
    try:
        self.wfile.write(f"data: {json.dumps(state_event)}\n\n".encode())
        self.wfile.flush()
    except Exception:
        return

    client_q: _queue.Queue = _queue.Queue()
    with _sse_lock:
        _sse_clients.append(client_q)

    try:
        while True:
            try:
                event = client_q.get(timeout=15)
            except _queue.Empty:
                # Heartbeat
                try:
                    self.wfile.write(b": heartbeat\n\n")
                    self.wfile.flush()
                except Exception:
                    break
                continue
            try:
                self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                self.wfile.flush()
            except Exception:
                break
            if event.get("type") == "done":
                break
    finally:
        with _sse_lock:
            _sse_clients.discard(client_q) if hasattr(_sse_clients, "discard") else None
            try:
                _sse_clients.remove(client_q)
            except ValueError:
                pass


def _broadcast_sse(event: dict):
    with _sse_lock:
        dead = []
        for q in _sse_clients:
            try:
                q.put_nowait(event)
            except _queue.Full:
                dead.append(q)
        for q in dead:
            try:
                _sse_clients.remove(q)
            except ValueError:
                pass
```

**Step 4: Run tests**

```bash
python -m pytest tests/test_serve.py -v
```
Expected: all PASS

**Step 5: Commit**

```bash
git add serve.py tests/test_serve.py
git commit -m "feat: add /api/research POST and /api/research/stream SSE endpoints"
```

---

### Task 6: Import tab HTML + JS

**Files:**
- Modify: `static/index.html`

The Import tab has two panels: left filter panel, right preview table.

**Step 1: Add the "Import" tab button** in the `<div class="tabs">` section (after "My List"):

```html
<button class="tab" id="tabImport" onclick="switchTab('import')">Import</button>
```

**Step 2: Add the Import view div** after `</div><!-- #list-view -->`:

```html
<div id="import-view" style="display:none; padding:1.25rem 2rem;">
  <div style="display:flex; gap:1.5rem; align-items:flex-start;">

    <!-- Filter panel -->
    <div style="width:220px; flex-shrink:0;">
      <div style="font-family:var(--mono);font-size:.67rem;text-transform:uppercase;letter-spacing:.08em;color:var(--text-muted);margin-bottom:.65rem;">Filters</div>

      <div style="display:flex;flex-direction:column;gap:.5rem;">
        <input class="ctrl" id="imp-q" placeholder="Name or university…" style="width:100%">
        <input class="ctrl" id="imp-country" placeholder="Country code (e.g. us, de)…" style="width:100%">
        <input class="ctrl" id="imp-area" placeholder="Area (e.g. ai, sec, sys)…" style="width:100%">
        <input class="ctrl" id="imp-min-pub" type="number" placeholder="Min publications" style="width:100%">
        <input class="ctrl" id="imp-min-adj" type="number" step="0.1" placeholder="Min adj. count" style="width:100%">
        <button class="ctrl" id="imp-search-btn" onclick="importSearch()"
          style="background:var(--accent-dim);border-color:var(--accent-ring);color:var(--accent);cursor:pointer;width:100%;margin-top:.25rem;">
          Search CSRankings
        </button>
      </div>

      <div id="imp-filter-error" style="display:none;margin-top:.65rem;font-family:var(--mono);font-size:.7rem;color:var(--red);"></div>
    </div>

    <!-- Preview panel -->
    <div style="flex:1;min-width:0;">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:.65rem;">
        <span id="imp-count" style="font-family:var(--mono);font-size:.7rem;color:var(--text-muted);">—</span>
        <button id="imp-import-btn" onclick="importSelected()" disabled
          style="font-family:var(--mono);font-size:.72rem;padding:.35rem .9rem;background:var(--accent-dim);border:1px solid var(--accent-ring);color:var(--accent);border-radius:var(--r);cursor:pointer;opacity:.4;transition:opacity .15s;">
          Import Selected (0)
        </button>
      </div>

      <div style="overflow-x:auto;">
        <table style="width:100%;border-collapse:collapse;" id="imp-table">
          <thead>
            <tr style="background:var(--surface);border-bottom:1px solid var(--border);">
              <th style="width:32px;padding:.45rem .6rem;">
                <input type="checkbox" id="imp-select-all" onchange="importToggleAll(this.checked)"
                  style="accent-color:var(--accent);cursor:pointer;">
              </th>
              <th style="padding:.45rem .6rem;font-family:var(--mono);font-size:.67rem;font-weight:500;color:var(--text-muted);text-transform:uppercase;letter-spacing:.08em;text-align:left;">Name</th>
              <th style="padding:.45rem .6rem;font-family:var(--mono);font-size:.67rem;font-weight:500;color:var(--text-muted);text-transform:uppercase;letter-spacing:.08em;text-align:left;">University</th>
              <th style="padding:.45rem .6rem;font-family:var(--mono);font-size:.67rem;font-weight:500;color:var(--text-muted);text-transform:uppercase;letter-spacing:.08em;text-align:left;">Country</th>
              <th style="padding:.45rem .6rem;font-family:var(--mono);font-size:.67rem;font-weight:500;color:var(--text-muted);text-transform:uppercase;letter-spacing:.08em;text-align:left;">Areas</th>
              <th style="padding:.45rem .6rem;font-family:var(--mono);font-size:.67rem;font-weight:500;color:var(--text-muted);text-transform:uppercase;letter-spacing:.08em;text-align:right;">Pubs</th>
              <th style="padding:.45rem .6rem;font-family:var(--mono);font-size:.67rem;font-weight:500;color:var(--text-muted);text-transform:uppercase;letter-spacing:.08em;text-align:right;">Adj</th>
            </tr>
          </thead>
          <tbody id="imp-tbody"></tbody>
        </table>
        <div id="imp-empty" style="display:none;font-family:var(--serif);font-style:italic;color:var(--text-muted);padding:2.5rem;text-align:center;">
          Use the filters above and click Search CSRankings.
        </div>
      </div>
    </div>
  </div>
</div>
```

**Step 3: Add Import JS** — add inside the `<script>` block:

```javascript
let importResults = [];
let importSelected = new Set();

function importSearch() {
  const q       = document.getElementById('imp-q').value.trim();
  const country = document.getElementById('imp-country').value.trim();
  const area    = document.getElementById('imp-area').value.trim();
  const minPub  = document.getElementById('imp-min-pub').value.trim();
  const minAdj  = document.getElementById('imp-min-adj').value.trim();

  const errEl = document.getElementById('imp-filter-error');
  errEl.style.display = 'none';

  const btn = document.getElementById('imp-search-btn');
  btn.textContent = 'Searching…';
  btn.disabled = true;

  const params = new URLSearchParams();
  if (q)       params.set('q', q);
  if (country) params.set('country', country);
  if (area)    params.set('area', area);
  if (minPub)  params.set('min_pub', minPub);
  if (minAdj)  params.set('min_adj', minAdj);

  fetch('/api/csrankings?' + params.toString())
    .then(r => {
      if (!r.ok) return r.json().then(e => { throw new Error(e.error || 'Failed'); });
      return r.json();
    })
    .then(data => {
      importResults = data;
      importSelected = new Set(
        data.filter(p => !p.already_imported).map((_, i) => i)
      );
      renderImportTable();
    })
    .catch(err => {
      errEl.textContent = err.message;
      errEl.style.display = '';
    })
    .finally(() => {
      btn.textContent = 'Search CSRankings';
      btn.disabled = false;
    });
}

function renderImportTable() {
  const tbody = document.getElementById('imp-tbody');
  const empty = document.getElementById('imp-empty');
  const countEl = document.getElementById('imp-count');

  if (!importResults.length) {
    tbody.innerHTML = '';
    empty.style.display = '';
    countEl.textContent = 'No results.';
    updateImportBtn();
    return;
  }
  empty.style.display = 'none';

  const alreadyCount = importResults.filter(p => p.already_imported).length;
  countEl.textContent = `${importResults.length} found · ${alreadyCount} already imported · ${importSelected.size} selected`;

  tbody.innerHTML = importResults.map((p, i) => {
    const checked = importSelected.has(i) ? 'checked' : '';
    const dim = p.already_imported ? 'opacity:.4;' : '';
    const badge = p.already_imported
      ? '<span style="font-family:var(--mono);font-size:.62rem;color:var(--text-muted);border:1px solid var(--border);padding:1px 5px;border-radius:3px;margin-left:.4rem;">in db</span>'
      : '';
    return `<tr style="${dim}border-bottom:1px solid var(--border-sub);">
      <td style="padding:.5rem .6rem;"><input type="checkbox" ${checked} data-idx="${i}" onchange="importToggleOne(${i}, this.checked)" style="accent-color:var(--accent);cursor:pointer;"></td>
      <td style="padding:.5rem .6rem;font-family:var(--serif);font-size:.98rem;">${p.name}${badge}</td>
      <td style="padding:.5rem .6rem;font-size:.8rem;color:var(--text-muted);">${p.university || '—'}</td>
      <td style="padding:.5rem .6rem;font-family:var(--mono);font-size:.72rem;color:var(--text-muted);">${(p.country || '').toUpperCase()}</td>
      <td style="padding:.5rem .6rem;font-family:var(--mono);font-size:.7rem;color:#54597a;">${(p.areas || '').split(',').slice(0,4).join(', ')}</td>
      <td style="padding:.5rem .6rem;font-family:var(--mono);font-size:.78rem;color:var(--text-muted);text-align:right;">${p.pub_count ?? '—'}</td>
      <td style="padding:.5rem .6rem;font-family:var(--mono);font-size:.78rem;color:var(--text-muted);text-align:right;">${p.adj_count ?? '—'}</td>
    </tr>`;
  }).join('');

  updateImportBtn();
}

function importToggleOne(idx, checked) {
  if (checked) importSelected.add(idx); else importSelected.delete(idx);
  updateImportBtn();
  const countEl = document.getElementById('imp-count');
  const alreadyCount = importResults.filter(p => p.already_imported).length;
  countEl.textContent = `${importResults.length} found · ${alreadyCount} already imported · ${importSelected.size} selected`;
}

function importToggleAll(checked) {
  importResults.forEach((_, i) => { if (checked) importSelected.add(i); else importSelected.delete(i); });
  document.querySelectorAll('#imp-tbody input[type=checkbox]').forEach(cb => cb.checked = checked);
  updateImportBtn();
}

function updateImportBtn() {
  const btn = document.getElementById('imp-import-btn');
  btn.textContent = `Import Selected (${importSelected.size})`;
  btn.disabled = importSelected.size === 0;
  btn.style.opacity = importSelected.size > 0 ? '1' : '.4';
  btn.style.cursor  = importSelected.size > 0 ? 'pointer' : 'default';
}

function importSelected() {
  const profs = [...importSelected].map(i => importResults[i]);
  fetch('/api/professors/import', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(profs),
  })
    .then(r => r.json())
    .then(data => {
      showToast(`Imported ${data.imported} professors`, 'green');
      // Mark imported ones in the results
      [...importSelected].forEach(i => { importResults[i].already_imported = true; });
      importSelected.clear();
      renderImportTable();
      fetchAndRender();  // refresh directory
    })
    .catch(err => showToast(`Import failed: ${err.message}`, 'red'));
}
```

**Step 4: Update `switchTab` function** to handle the new tab:

```javascript
function switchTab(tab) {
  const isAll    = tab === 'all';
  const isList   = tab === 'list';
  const isImport = tab === 'import';
  document.getElementById('all-view').style.display    = isAll    ? '' : 'none';
  document.getElementById('list-view').classList.toggle('active', isList);
  document.getElementById('import-view').style.display = isImport ? '' : 'none';
  document.getElementById('tabAll').classList.toggle('active', isAll);
  document.getElementById('tabList').classList.toggle('active', isList);
  document.getElementById('tabImport').classList.toggle('active', isImport);
  if (isList) renderList();
}
```

**Step 5: Manual test**

```bash
python serve.py
# Open http://localhost:8080
# Click "Import" tab
# Enter "us" in Country, click Search CSRankings
# Verify preview table loads with professors
# Check some, click Import Selected
# Switch to Directory tab, verify professors appear
```

**Step 6: Commit**

```bash
git add static/index.html
git commit -m "feat: add Import tab with CSRankings filter, preview table, and bulk import"
```

---

### Task 7: Research controls in Directory tab + toast + SSE client

**Files:**
- Modify: `static/index.html`

**Step 1: Add toast CSS** — inside `<style>`:

```css
/* ── Toast ──────────────────────────────────────────────────── */
#toast {
  position: fixed; bottom: 1.5rem; right: 1.5rem; z-index: 500;
  background: var(--surface-3); border: 1px solid var(--border);
  border-radius: var(--r); padding: .65rem 1rem;
  font-family: var(--mono); font-size: .75rem; color: var(--text);
  box-shadow: 0 4px 16px rgba(0,0,0,.4);
  transform: translateY(120%); opacity: 0;
  transition: transform .25s cubic-bezier(.4,0,.2,1), opacity .25s;
  max-width: 320px;
}
#toast.show { transform: translateY(0); opacity: 1; }
#toast.green { border-color: var(--green); color: var(--green); }
#toast.red   { border-color: var(--red);   color: var(--red); }
```

**Step 2: Add toast HTML** — just before `</body>`:

```html
<div id="toast"></div>
```

**Step 3: Add research control CSS** — inside `<style>`:

```css
/* ── Research bulk toolbar ───────────────────────────────────── */
#research-toolbar {
  display: none;
  padding: .45rem 2rem;
  background: var(--surface-2); border-bottom: 1px solid var(--border);
  gap: .65rem; align-items: center;
  font-family: var(--mono); font-size: .72rem;
}
#research-toolbar.show { display: flex; }

.res-btn {
  padding: .3rem .75rem;
  background: var(--accent-dim); border: 1px solid var(--accent-ring);
  color: var(--accent); border-radius: var(--r);
  font-family: var(--mono); font-size: .72rem;
  cursor: pointer; transition: background .12s;
}
.res-btn:hover { background: rgba(201,164,71,.22); }
.res-btn.all {
  background: none; border-color: var(--border); color: var(--text-muted);
}
.res-btn.all:hover { border-color: var(--accent); color: var(--accent); }

/* Research pip animation */
@keyframes pip-pulse {
  0%, 100% { opacity: 1; transform: scale(1); }
  50%       { opacity: .4; transform: scale(.7); }
}
.pip-researching { background: var(--accent); animation: pip-pulse 1s ease-in-out infinite; }
.pip-failed      { background: var(--red); }
```

**Step 4: Add research toolbar HTML** — between `<div class="controls">` and `<div id="statusbar">`:

```html
<div id="research-toolbar">
  <input type="checkbox" id="sel-all-chk" onchange="toggleSelectAll(this.checked)"
    style="accent-color:var(--accent);cursor:pointer;">
  <span id="sel-count" style="color:var(--text-muted);">0 selected</span>
  <button class="res-btn" onclick="researchSelected()">Research Selected (<span id="sel-n">0</span>)</button>
  <button class="res-btn all" onclick="researchAll()">Research All Unresearched</button>
</div>
```

**Step 5: Add checkbox column to the table header** — change:

```html
<th style="width:38px"></th>
```
to:
```html
<th style="width:32px;padding:.5rem .4rem;"><input type="checkbox" id="hdr-chk" onchange="toggleSelectAll(this.checked)" style="accent-color:var(--accent);cursor:pointer;display:none;"></th>
<th style="width:38px"></th>
```

**Step 6: Add research JS** — inside `<script>`:

```javascript
// ── Research selection state ───────────────────────────────────
let selectedIds = new Set();
let researchEventSource = null;
let toastTimer = null;

function showToast(msg, type = '') {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.className = 'show ' + type;
  clearTimeout(toastTimer);
  if (type === 'green') {
    toastTimer = setTimeout(() => { el.className = ''; }, 4000);
  }
}

function updateSelectionUI() {
  const n = selectedIds.size;
  const toolbar = document.getElementById('research-toolbar');
  toolbar.classList.toggle('show', n > 0);
  document.getElementById('sel-count').textContent = n + ' selected';
  document.getElementById('sel-n').textContent = n;
  document.getElementById('hdr-chk').style.display = n > 0 ? '' : 'none';
}

function toggleProfessorCheckbox(id, checked) {
  if (checked) selectedIds.add(id); else selectedIds.delete(id);
  updateSelectionUI();
}

function toggleSelectAll(checked) {
  document.querySelectorAll('.prof-chk').forEach(cb => {
    cb.checked = checked;
    const id = parseInt(cb.dataset.id);
    if (checked) selectedIds.add(id); else selectedIds.delete(id);
  });
  updateSelectionUI();
}

function researchSelected() {
  startResearch([...selectedIds]);
  selectedIds.clear();
  updateSelectionUI();
}

function researchAll() {
  startResearch(null);  // null = all unresearched
}

function startResearch(ids) {
  fetch('/api/research', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(ids !== null ? {ids} : {all: true}),
  })
    .then(r => {
      if (r.status === 409) throw new Error('Research already running');
      return r.json();
    })
    .then(data => {
      showToast(`Researching ${data.total} professors…`);
      openResearchStream();
    })
    .catch(err => showToast(err.message, 'red'));
}

function openResearchStream() {
  if (researchEventSource) researchEventSource.close();
  researchEventSource = new EventSource('/api/research/stream');
  researchEventSource.onmessage = e => {
    const evt = JSON.parse(e.data);
    if (evt.type === 'state' || evt.type === 'progress') {
      const done  = evt.type === 'state' ? evt.done  : null;
      const total = evt.type === 'state' ? evt.total : null;
      if (evt.type === 'state' && evt.running) {
        showToast(`Researching ${total} professors… (${done}/${total} done)`);
      }
      if (evt.type === 'progress') {
        const toast = document.getElementById('toast');
        const m = toast.textContent.match(/\((\d+)\/(\d+)/);
        const cur = m ? parseInt(m[1]) + 1 : 1;
        const tot = m ? parseInt(m[2]) : '?';
        showToast(`Researching ${tot} professors… (${cur}/${tot} done)`);
        updateProfessorPip(evt.id, evt.status === 'done' ? 'done' : 'failed');
      }
    }
    if (evt.type === 'done') {
      showToast(`Done. ${evt.total} profiles updated.`, 'green');
      researchEventSource.close();
      researchEventSource = null;
      fetchAndRender();
    }
  };
  researchEventSource.onerror = () => {
    researchEventSource.close();
    researchEventSource = null;
  };
}

function updateProfessorPip(id, status) {
  const pip = document.querySelector(`.prof-pip[data-id="${id}"]`);
  if (!pip) return;
  pip.className = 'prof-pip ' + (status === 'done' ? 'pip-done' : 'pip-failed');
}
```

**Step 7: Update `renderRow` in index.html** to add the checkbox column and per-row data attributes.

Find where professor rows are rendered (the `<tr class="data-row">` template) in the existing JS and:
1. Add a checkbox `<td>` as the first cell: `<td><input type="checkbox" class="prof-chk" data-id="${p.id}" onchange="toggleProfessorCheckbox(${p.id}, this.checked)" style="accent-color:var(--accent);cursor:pointer;"></td>`
2. Add `data-id="${p.id}"` to the pip span: `<span class="prof-pip ${p.summary ? 'pip-done' : 'pip-pending'}" data-id="${p.id}"></span>`

**Step 8: Add "Research" button to the detail panel**

In the existing detail expand template, find `.no-profile` div and change it to also include a research button:

```html
<div class="no-profile">
  No research profile yet.
  <button class="res-btn" onclick="startResearch([${p.id}]); event.stopPropagation();" style="margin-left:.75rem;display:inline;">Research</button>
</div>
```

**Step 9: Manual test**

```bash
python serve.py
# Open http://localhost:8080
# Check a few professors — toolbar should appear
# Click "Research Selected" — toast should appear
# Watch pips update live
# Click "Research All Unresearched" — confirm 409 if one is running
```

**Step 10: Commit**

```bash
git add static/index.html
git commit -m "feat: add research controls, bulk selection, SSE live updates, and toast"
```

---

### Task 8: Smoke test + final wiring check

**Files:**
- Test: `tests/smoke_serve.py` (already exists, check it)

**Step 1: Run all tests**

```bash
python -m pytest tests/ -v --tb=short
```
Expected: all pass. If `test_serve.py` integration tests fail due to port collision, run them separately.

**Step 2: Smoke test the full flow manually**

```bash
python serve.py --port 8080
```

1. Open `http://localhost:8080` → Directory tab loads, professors visible
2. Import tab → filter `country=us`, Search CSRankings → preview loads
3. Select a few, Import Selected → toast "Imported N professors"
4. Directory tab → new professors visible with grey pip
5. Check one professor, click Research Selected → toast "Researching 1 professors…"
6. After a minute → toast "Done. 1 profiles updated.", pip turns green

**Step 3: Commit any fixups, then final commit**

```bash
git add -p  # stage only what changed
git commit -m "fix: post-integration fixups for research UI"
```
