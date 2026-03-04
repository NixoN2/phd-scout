import argparse
import json
import os
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
import socketserver
from pathlib import Path

class ThreadingHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
from urllib.parse import urlparse, parse_qs

import numpy as np
import anthropic

import db
import embeddings as emb
import csrankings_fetcher
import queue as _queue
import threading as _threading
import time as _time
import research as _research

_job_state: dict = {"running": False, "progress": [], "total": 0, "done": 0}
_job_queue: _queue.Queue = _queue.Queue()
_sse_clients: list = []
_sse_lock = _threading.Lock()

_USE_BEDROCK = bool(os.environ.get("USE_BEDROCK"))
_HAIKU_MODEL = os.environ.get("ANTHROPIC_DEFAULT_HAIKU_MODEL", "claude-haiku-4-5-20251001")

_REWRITE_PROMPT = (
    "Rewrite the following research interest statement as a short positive description "
    "of research topics only. Remove any negations, exclusions, or 'not interested in' "
    "phrases — keep only what the person IS interested in. "
    "Return only the rewritten statement, no explanation.\n\n"
    "Statement: {statement}\n\nRewritten:"
)


def rewrite_statement(text: str) -> str:
    """Use Haiku to rewrite a statement as positive research interests only."""
    client = anthropic.AnthropicBedrock() if _USE_BEDROCK else anthropic.Anthropic()
    response = client.messages.create(
        model=_HAIKU_MODEL,
        max_tokens=120,
        messages=[{"role": "user", "content": _REWRITE_PROMPT.format(statement=text)}],
    )
    return response.content[0].text.strip()

STATIC_DIR = Path(__file__).parent / "static"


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


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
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
            except Exception as e:
                self._error(str(e), 500)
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

    def do_POST(self):
        if self.path == "/api/research":
            self._handle_research_start()
        elif self.path == "/api/professors/import":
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
                # Fetch IDs of newly imported professors without a research profile yet
                names = [p.get("name", "") for p in profs]
                ph = ",".join("?" * len(names))
                rows = conn.execute(
                    f"""SELECT pr.id, pr.name, pr.university, pr.homepage_url, pr.dblp_url
                        FROM professors pr
                        LEFT JOIN research_profiles rp ON rp.professor_id = pr.id
                        WHERE rp.id IS NULL AND pr.name IN ({ph})""",
                    names,
                ).fetchall()
                new_profs = [dict(r) for r in rows]

            # Background: fetch OpenAlex + arXiv for newly imported professors
            if new_profs:
                def _fetch_static():
                    for prof in new_profs:
                        try:
                            profile = _research.fetch_static_profile(prof)
                            if profile:
                                _research.save_profile(prof["id"], profile)
                        except Exception as e:
                            print(f"  ! static profile fetch failed for {prof['name']}: {e}")
                _threading.Thread(target=_fetch_static, daemon=True).start()

            self._json({"imported": len(profs), "fetching_static": len(new_profs)})
        elif self.path == "/api/apply":
            body = self._read_body()
            prof_id = body.get("professor_id")
            if prof_id is None:
                self._not_found()
                return
            with db.get_conn() as conn:
                max_rank = conn.execute("SELECT COALESCE(MAX(rank)+1, 0) FROM application_list").fetchone()[0]
                conn.execute(
                    "INSERT OR IGNORE INTO application_list (professor_id, rank) VALUES (?, ?)",
                    [prof_id, max_rank],
                )
            self._json({"ok": True})
        else:
            self._not_found()

    def do_DELETE(self):
        m = re.fullmatch(r"/api/apply/(\d+)", self.path)
        if m:
            prof_id = int(m.group(1))
            with db.get_conn() as conn:
                conn.execute("DELETE FROM application_list WHERE professor_id = ?", [prof_id])
            self._json({"ok": True})
        else:
            self._not_found()

    def do_PUT(self):
        if self.path == "/api/apply/order":
            ids = self._read_body()  # [professor_id, ...]
            with db.get_conn() as conn:
                for rank, prof_id in enumerate(ids):
                    conn.execute(
                        "UPDATE application_list SET rank = ? WHERE professor_id = ?",
                        [rank, prof_id],
                    )
            self._json({"ok": True})
        else:
            self._not_found()

    def _handle_professors(self, params):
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
        args = []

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
            except Exception as e:
                self._error(f"Failed to process statement: {e}")
                return

            # Separate professors with/without embeddings
            with_emb = []
            without_emb = []
            for prof in result:
                blob = prof.pop("embedding", None)
                if blob:
                    with_emb.append((prof, blob))
                else:
                    prof["semantic_score"] = None
                    without_emb.append(prof)

            # Batch cosine similarity for all professors with embeddings
            if with_emb:
                matrix = np.array([
                    np.frombuffer(blob, dtype=np.float32)
                    for _, blob in with_emb
                ])
                # Normalize rows
                norms = np.linalg.norm(matrix, axis=1, keepdims=True)
                norms = np.where(norms > 0, norms, 1.0)
                matrix = matrix / norms
                scores = emb.cosine_similarities(query_vec, matrix)
                for (prof, _), score in zip(with_emb, scores):
                    prof["semantic_score"] = float(score)
                result = [p for p, _ in with_emb] + without_emb
            # Sort: professors with scores first (desc), then unscored by h_index
            result.sort(key=lambda p: (
                p["semantic_score"] is None,
                -(p["semantic_score"] or 0),
                -(p["h_index"] or 0),
            ))
        else:
            rewritten = None
            for prof in result:
                prof.pop("embedding", None)
            result.sort(key=lambda p: (-(p["h_index"] or 0), -(p["adj_count"] or 0)))

        self._json(result, extra_headers={"X-Rewritten-Statement": rewritten} if rewritten else {})

    def _handle_apply_list(self):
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
        with db.get_conn() as conn:
            existing = {
                (r["name"], r["university"])
                for r in conn.execute("SELECT name, university FROM professors").fetchall()
            }
        for p in result:
            p["already_imported"] = (p["name"], p["university"]) in existing
        self._json(result)

    def _handle_professor_by_id(self, prof_id):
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

    def _handle_research_start(self):
        if _job_state["running"]:
            self._error("A research job is already running", 409)
            return

        body = self._read_body()
        ids = body.get("ids")  # list of professor IDs, or absent for all unresearched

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
                           WHERE rp.id IS NULL"""
                    ).fetchall()
                ]

        _job_state.update({"running": True, "progress": [], "total": len(professors), "done": 0})
        job_id = str(int(_time.time()))

        def _worker():
            _research.run_job(professors, _job_queue)

        _threading.Thread(target=_worker, daemon=True).start()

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
                    # Heartbeat to keep connection alive through proxies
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

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(length))

    def _json(self, data, extra_headers=None):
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

    def _serve_file(self, path, content_type):
        try:
            body = Path(path).read_bytes()
        except FileNotFoundError:
            self._not_found()
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _not_found(self):
        body = b"Not Found"
        self.send_response(404)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, message: str, code: int = 500):
        body = json.dumps({"error": message}).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # suppress access log


def run(port=8080):
    db.init_db()
    db.migrate_db()
    server = ThreadingHTTPServer(("", port), Handler)
    server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="PhD Professor Search HTTP Server")
    parser.add_argument("--port", type=int, default=8080, help="Port to listen on")
    args = parser.parse_args()
    run(port=args.port)
