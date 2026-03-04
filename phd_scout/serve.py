"""HTTP server: serves the UI and exposes the JSON API."""

import argparse
import json
import logging
import os
import queue
import re
import socketserver
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

_log = logging.getLogger(__name__)

import anthropic
import numpy as np

from phd_scout import csrankings_fetcher, db, research
from phd_scout import embeddings as emb


class ThreadingHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True


STATIC_DIR = Path(__file__).parent / "static"

_job_state: dict[str, Any] = {"running": False, "progress": [], "total": 0, "done": 0}
_job_queue: queue.Queue = queue.Queue()
_sse_clients: list[queue.Queue] = []
_sse_lock = threading.Lock()

_USE_BEDROCK = bool(os.environ.get("USE_BEDROCK"))
_HAIKU_MODEL = os.environ.get("ANTHROPIC_DEFAULT_HAIKU_MODEL", "claude-haiku-4-5-20251001")

# Timeouts
_SSE_HEARTBEAT_TIMEOUT = 15   # seconds between SSE keepalive pings
_SSE_JOB_TIMEOUT = 60         # seconds to wait for the next job-queue event

_REWRITE_PROMPT = (
    "Rewrite the following research interest statement as a short positive description "
    "of research topics only. Remove any negations, exclusions, or 'not interested in' "
    "phrases — keep only what the person IS interested in. "
    "Return only the rewritten statement, no explanation.\n\n"
    "Statement: {statement}\n\nRewritten:"
)


def _make_client() -> anthropic.Anthropic | anthropic.AnthropicBedrock:
    return anthropic.AnthropicBedrock() if _USE_BEDROCK else anthropic.Anthropic()


def rewrite_statement(text: str) -> str:
    """Use Haiku to rewrite a statement as positive research interests only."""
    client = _make_client()
    response = client.messages.create(
        model=_HAIKU_MODEL,
        max_tokens=120,
        messages=[{"role": "user", "content": _REWRITE_PROMPT.format(statement=text)}],
    )
    return response.content[0].text.strip()


def _broadcast_sse(event: dict) -> None:
    with _sse_lock:
        dead = []
        for q in _sse_clients:
            try:
                q.put_nowait(event)
            except queue.Full:
                dead.append(q)
        for q in dead:
            try:
                _sse_clients.remove(q)
            except ValueError:
                pass


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        params = parse_qs(parsed.query)

        if path == "/":
            self._serve_file(STATIC_DIR / "index.html", "text/html")
        elif path == "/api/professors":
            self._handle_professors(params)
        elif path == "/api/apply":
            self._handle_apply_list()
        elif path == "/api/csrankings":
            self._handle_csrankings(params)
        elif path == "/api/csrankings/meta":
            try:
                self._json(csrankings_fetcher.get_meta())
            except Exception:
                _log.exception("csrankings/meta failed")
                self._error("Failed to load CSRankings metadata", 500)
        elif path == "/api/research/stream":
            self._handle_research_stream()
        elif path == "/api/research/status":
            self._json({
                "running": _job_state["running"],
                "done":    _job_state["done"],
                "total":   _job_state["total"],
            })
        else:
            m = re.fullmatch(r"/api/professors/(\d+)", path)
            if m:
                self._handle_professor_by_id(int(m.group(1)))
            else:
                self._not_found()

    def do_POST(self) -> None:
        if self.path == "/api/research":
            self._handle_research_start()
        elif self.path == "/api/professors/import":
            self._handle_import()
        elif self.path == "/api/apply":
            body = self._read_body()
            prof_id = body.get("professor_id")
            if prof_id is None:
                self._not_found()
                return
            with db.get_conn() as conn:
                max_rank = conn.execute(
                    "SELECT COALESCE(MAX(rank)+1, 0) FROM application_list"
                ).fetchone()[0]
                conn.execute(
                    "INSERT OR IGNORE INTO application_list (professor_id, rank) VALUES (?, ?)",
                    [prof_id, max_rank],
                )
            self._json({"ok": True})
        else:
            self._not_found()

    def do_DELETE(self) -> None:
        m = re.fullmatch(r"/api/apply/(\d+)", self.path)
        if m:
            prof_id = int(m.group(1))
            with db.get_conn() as conn:
                conn.execute(
                    "DELETE FROM application_list WHERE professor_id = ?", [prof_id]
                )
            self._json({"ok": True})
        else:
            self._not_found()

    def do_PUT(self) -> None:
        if self.path == "/api/apply/order":
            ids = self._read_body()
            with db.get_conn() as conn:
                for rank, prof_id in enumerate(ids):
                    conn.execute(
                        "UPDATE application_list SET rank = ? WHERE professor_id = ?",
                        [rank, prof_id],
                    )
            self._json({"ok": True})
        else:
            self._not_found()

    # ── Route handlers ────────────────────────────────────────────────────────

    def _handle_professors(self, params: dict[str, list[str]]) -> None:
        university = params.get("university", [None])[0]
        areas = params.get("areas", [None])[0]
        statement = params.get("statement", [None])[0]

        sql = """
            SELECT
                p.id, p.name, p.university, p.areas,
                p.pub_count, p.adj_count, p.homepage_url,
                r.summary, r.keywords,
                r.h_index, r.cited_by_count, r.phd_openings,
                r.embedding
            FROM professors p
            LEFT JOIN research_profiles r ON r.professor_id = p.id
            WHERE 1=1
        """
        args: list[Any] = []

        if university is not None:
            sql += " AND p.university LIKE ?"
            args.append(f"%{university}%")
        if areas is not None:
            sql += " AND p.areas LIKE ?"
            args.append(f"%{areas}%")

        with db.get_conn() as conn:
            rows = conn.execute(sql, args).fetchall()

        result = [dict(row) for row in rows]

        if statement and statement.strip():
            try:
                rewritten = rewrite_statement(statement.strip())
                query_vec = emb.embed_one(rewritten)
            except Exception:
                _log.exception("statement embedding failed")
                self._error("Failed to process search statement", 500)
                return

            with_emb = []
            without_emb = []
            for prof in result:
                blob = prof.pop("embedding", None)
                if blob:
                    with_emb.append((prof, blob))
                else:
                    prof["semantic_score"] = None
                    without_emb.append(prof)

            if with_emb:
                matrix = np.array([
                    np.frombuffer(blob, dtype=np.float32)
                    for _, blob in with_emb
                ])
                norms = np.linalg.norm(matrix, axis=1, keepdims=True)
                norms = np.where(norms > 0, norms, 1.0)
                matrix = matrix / norms
                scores = emb.cosine_similarities(query_vec, matrix)
                for (prof, _), score in zip(with_emb, scores):
                    prof["semantic_score"] = float(score)
                result = [p for p, _ in with_emb] + without_emb

            result.sort(key=lambda p: (
                p["semantic_score"] is None,
                -(p["semantic_score"] or 0),
                -(p["h_index"] or 0),
            ))
            self._json(
                result,
                extra_headers={"X-Rewritten-Statement": rewritten},
            )
        else:
            for prof in result:
                prof.pop("embedding", None)
            result.sort(key=lambda p: (-(p["h_index"] or 0), -(p["adj_count"] or 0)))
            self._json(result)

    def _handle_apply_list(self) -> None:
        sql = """
            SELECT p.id, p.name, p.university, p.areas,
                   p.adj_count, p.homepage_url,
                   r.summary, r.keywords, r.h_index,
                   r.cited_by_count, r.phd_openings,
                   al.rank
            FROM application_list al
            JOIN professors p ON p.id = al.professor_id
            LEFT JOIN research_profiles r ON r.professor_id = p.id
            ORDER BY al.rank
        """
        with db.get_conn() as conn:
            rows = conn.execute(sql).fetchall()
        self._json([dict(r) for r in rows])

    def _handle_csrankings(self, params: dict[str, list[str]]) -> None:
        filters = {
            "country": params.get("country", [None])[0],
            "area":    params.get("area", [None])[0],
            "min_pub": int(params["min_pub"][0]) if params.get("min_pub") else None,
            "min_adj": float(params["min_adj"][0]) if params.get("min_adj") else None,
            "q":       params.get("q", [None])[0],
        }
        try:
            result = csrankings_fetcher.fetch_csrankings(filters)
        except Exception:
            _log.exception("CSRankings fetch failed")
            self._error("Failed to fetch CSRankings data", 500)
            return
        with db.get_conn() as conn:
            existing = {
                (r["name"], r["university"])
                for r in conn.execute("SELECT name, university FROM professors").fetchall()
            }
        for p in result:
            p["already_imported"] = (p["name"], p["university"]) in existing
        self._json(result)

    def _handle_professor_by_id(self, prof_id: int) -> None:
        sql = """
            SELECT p.*, r.summary, r.keywords, r.recent_papers,
                   r.h_index, r.cited_by_count,
                   r.sources_used, r.fetched_at, r.phd_openings,
                   r.homepage_notes
            FROM professors p
            LEFT JOIN research_profiles r ON r.professor_id = p.id
            WHERE p.id = ?
        """
        with db.get_conn() as conn:
            row = conn.execute(sql, [prof_id]).fetchone()
        if row is None:
            self._not_found()
        else:
            self._json(dict(row))

    def _handle_import(self) -> None:
        profs = self._read_body()
        if not isinstance(profs, list):
            self._error("Expected a JSON array", 400)
            return
        with db.get_conn() as conn:
            conn.executemany(
                """
                INSERT INTO professors
                    (name, university, areas, pub_count, adj_count,
                     homepage_url, scholar_url, dblp_url, source)
                VALUES
                    (:name, :university, :areas, :pub_count, :adj_count,
                     :homepage_url, :scholar_url, :dblp_url, :source)
                ON CONFLICT(name, university) DO UPDATE SET
                    areas        = COALESCE(excluded.areas, areas),
                    pub_count    = COALESCE(excluded.pub_count, pub_count),
                    adj_count    = COALESCE(excluded.adj_count, adj_count),
                    homepage_url = COALESCE(excluded.homepage_url, homepage_url),
                    scholar_url  = COALESCE(excluded.scholar_url, scholar_url),
                    dblp_url     = COALESCE(excluded.dblp_url, dblp_url),
                    source       = excluded.source
                """,
                [{
                    "name":         p.get("name", ""),
                    "university":   p.get("university", ""),
                    "areas":        p.get("areas"),
                    "pub_count":    p.get("pub_count"),
                    "adj_count":    p.get("adj_count"),
                    "homepage_url": p.get("homepage_url"),
                    "scholar_url":  p.get("scholar_url"),
                    "dblp_url":     p.get("dblp_url"),
                    "source":       p.get("source", "csrankings"),
                } for p in profs],
            )
            names = [p.get("name", "") for p in profs]
            ph = ",".join("?" * len(names))
            rows = conn.execute(
                f"""SELECT pr.id, pr.name, pr.university, pr.homepage_url, pr.dblp_url
                    FROM professors pr
                    LEFT JOIN research_profiles rp ON rp.professor_id = pr.id
                    WHERE (rp.id IS NULL OR rp.summary IS NULL OR rp.summary = '') AND pr.name IN ({ph})""",
                names,
            ).fetchall()
            new_profs = [dict(r) for r in rows]

        if new_profs:
            def _fetch_static() -> None:
                for prof in new_profs:
                    try:
                        profile = research.fetch_static_profile(prof)
                        if profile:
                            research.save_profile(prof["id"], profile)
                    except Exception as e:
                        print(f"  ! static profile fetch failed for {prof['name']}: {e}")

            threading.Thread(target=_fetch_static, daemon=True).start()

        self._json({"imported": len(profs), "fetching_static": len(new_profs)})

    def _handle_research_start(self) -> None:
        if _job_state["running"]:
            self._error("A research job is already running", 409)
            return

        body = self._read_body()
        ids = body.get("ids")

        with db.get_conn() as conn:
            if ids is not None:
                if ids:
                    placeholders = ",".join("?" * len(ids))
                    professors = [
                        dict(r) for r in conn.execute(
                            f"SELECT * FROM professors WHERE id IN ({placeholders})", ids
                        ).fetchall()
                    ]
                else:
                    professors = []
            else:
                professors = [
                    dict(r) for r in conn.execute(
                        """SELECT p.* FROM professors p
                           LEFT JOIN research_profiles rp ON rp.professor_id = p.id
                           WHERE (rp.id IS NULL OR rp.summary IS NULL OR rp.summary = '')"""
                    ).fetchall()
                ]

        _job_state.update({
            "running": True,
            "progress": [],
            "total": len(professors),
            "done": 0,
        })
        job_id = str(int(time.time()))

        threading.Thread(
            target=research.run_job,
            args=(professors, _job_queue),
            daemon=True,
        ).start()

        def _broadcaster() -> None:
            while True:
                try:
                    event = _job_queue.get(timeout=_SSE_JOB_TIMEOUT)
                except queue.Empty:
                    break
                if event["type"] == "progress":
                    _job_state["done"] += 1
                    _job_state["progress"].append(event)
                _broadcast_sse(event)
                if event["type"] == "done":
                    _job_state["running"] = False
                    break

        threading.Thread(target=_broadcaster, daemon=True).start()
        self._json({"job_id": job_id, "total": len(professors)})

    def _handle_research_stream(self) -> None:
        """SSE endpoint — keeps connection open and streams research progress events."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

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

        client_q: queue.Queue = queue.Queue()
        with _sse_lock:
            _sse_clients.append(client_q)

        try:
            while True:
                try:
                    event = client_q.get(timeout=_SSE_HEARTBEAT_TIMEOUT)
                except queue.Empty:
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
                try:
                    _sse_clients.remove(client_q)
                except ValueError:
                    pass

    # ── Helpers ───────────────────────────────────────────────────────────────

    _MAX_BODY = 1_000_000  # 1 MB

    def _read_body(self) -> Any:
        length = int(self.headers.get("Content-Length", 0))
        if length > self._MAX_BODY:
            self._error("Payload too large", 413)
            return {}
        return json.loads(self.rfile.read(length))

    def _json(self, data: Any, extra_headers: dict[str, str] | None = None) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for k, v in extra_headers.items():
                if v is not None:
                    self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _serve_file(self, path: Path, content_type: str) -> None:
        try:
            body = path.read_bytes()
        except FileNotFoundError:
            self._not_found()
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _not_found(self) -> None:
        body = b"Not Found"
        self.send_response(404)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, message: str, code: int = 500) -> None:
        body = json.dumps({"error": message}).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:
        pass  # suppress access log


def run(port: int = 8080) -> None:
    """Initialise the database and start the HTTP server."""
    db.init_db()
    db.migrate_db()
    server = ThreadingHTTPServer(("", port), Handler)
    server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="PhD Professor Search HTTP Server")
    parser.add_argument("--port", type=int, default=8080, help="Port to listen on")
    args = parser.parse_args()
    run(port=args.port)
