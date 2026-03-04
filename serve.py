import argparse
import json
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import db

STATIC_DIR = Path(__file__).parent / "static"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        params = parse_qs(parsed.query)

        if path == "/":
            self._serve_file(STATIC_DIR / "index.html", "text/html")
        elif path == "/api/professors":
            self._handle_professors(params)
        else:
            m = re.fullmatch(r"/api/professors/(\d+)", path)
            if m:
                self._handle_professor_by_id(int(m.group(1)))
            else:
                self._not_found()

    def _handle_professors(self, params):
        min_fit = params.get("min_fit", [None])[0]
        university = params.get("university", [None])[0]
        areas = params.get("areas", [None])[0]

        sql = """
            SELECT
                p.id, p.name, p.university, p.areas,
                p.pub_count, p.adj_count, p.homepage_url,
                r.summary, r.keywords, r.fit_score,
                r.h_index, r.cited_by_count, r.phd_openings
            FROM professors p
            LEFT JOIN research_profiles r ON r.professor_id = p.id
            WHERE 1=1
        """
        args = []

        if min_fit is not None:
            sql += " AND r.fit_score >= ?"
            args.append(int(min_fit))
        if university is not None:
            sql += " AND p.university LIKE ?"
            args.append(f"%{university}%")
        if areas is not None:
            sql += " AND p.areas LIKE ?"
            args.append(f"%{areas}%")

        sql += " ORDER BY r.fit_score DESC, p.adj_count DESC"

        with db.get_conn() as conn:
            rows = conn.execute(sql, args).fetchall()

        self._json([dict(row) for row in rows])

    def _handle_professor_by_id(self, prof_id):
        sql = """
            SELECT p.*, r.summary, r.keywords, r.recent_papers,
                   r.fit_score, r.h_index, r.cited_by_count,
                   r.sources_used, r.fetched_at, r.phd_openings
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

    def _json(self, data):
        body = json.dumps(data).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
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

    def log_message(self, *args):
        pass  # suppress access log


def run(port=8080):
    server = HTTPServer(("", port), Handler)
    server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="PhD Professor Search HTTP Server")
    parser.add_argument("--port", type=int, default=8080, help="Port to listen on")
    args = parser.parse_args()
    run(port=args.port)
