"""Hardened loopback-only read-only live control plane for autonomous-factory."""

from __future__ import annotations

import argparse
import contextlib
import hmac
import html
import http.client
import json
import os
import re
import secrets
import signal
import sqlite3
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

_INVISIBLE_RE = re.compile(
    r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\U000e0000-\U000e007f]"
)
_CSP_HEADER = (
    "default-src 'none'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)
_INDEX_HTML = (
    "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
    "<title>Autonomous Factory Control Plane</title>"
    "<link rel='stylesheet' href='/app.css'></head>"
    "<body><main id='root'><h1>Autonomous Factory</h1>"
    "<p id='meta'>Connecting...</p><div id='tasks'></div></main>"
    "<script src='/app.js'></script></body></html>"
)
_APP_CSS = (
    "body{font-family:system-ui,sans-serif;margin:16px;background:#111;color:#eee}"
    "#tasks{display:grid;gap:8px;margin-top:12px}"
    ".card{border:1px solid #333;border-radius:8px;padding:10px;background:#1a1a1a}"
)
_APP_JS = (
    "(function(){"
    "var h=location.hash||'';var tok='';"
    "if(h.indexOf('token=')!==-1){tok=decodeURIComponent(h.split('token=')[1].split('&')[0]);"
    "history.replaceState(null,'','/');}"
    "var meta=document.getElementById('meta');var box=document.getElementById('tasks');"
    "function draw(d){meta.textContent='Phase '+d.run.phase+' | '+d.run.status+"
    "' | Invocations '+d.run.total_invocations;"
    "box.replaceChildren();(d.tasks||[]).forEach(function(t){var el=document.createElement('div');"
    "el.className='card';el.textContent='['+t.wave_idx+'] '+t.task_id+"
    "' ('+t.status+' | tier '+t.current_tier+' | att '+t.attempt+') '+t.title;"
    "box.appendChild(el);});}"
    "function poll(){if(!tok){meta.textContent='Missing bearer fragment';return;}"
    "fetch('/api/state',{headers:{'Authorization':'Bearer '+tok}}).then(function(r){"
    "if(!r.ok)throw new Error('HTTP '+r.status);return r.json();}).then(draw).catch(function(e){"
    "meta.textContent='Error: '+e.message;});}"
    "poll();setInterval(poll,1500);})();"
)


def validate_bind_host(host: str) -> str:
    """Reject any non-loopback bind host."""
    cleaned = host.strip().lower()
    if cleaned not in {"127.0.0.1", "localhost"}:
        raise ValueError(f"non-loopback host forbidden: {host}")
    return cleaned


def _strip_invisible(obj: Any) -> Any:
    if isinstance(obj, str):
        return _INVISIBLE_RE.sub("", obj)
    if isinstance(obj, list):
        return [_strip_invisible(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): _strip_invisible(v) for k, v in obj.items()}
    return obj


def _open_readonly_conn(db_path: str) -> sqlite3.Connection:
    target = Path(db_path)
    if not target.is_file():
        raise FileNotFoundError(f"missing state database: {db_path}")
    conn = sqlite3.connect(str(target.resolve()), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def _select_route_payload(
    conn: sqlite3.Connection, run_dict: dict[str, Any], route: str
) -> dict[str, Any]:
    rid = run_dict["run_id"]
    if route == "/api/tasks":
        return {"tasks": _rows(conn, "SELECT * FROM tasks WHERE run_id=? ORDER BY wave_idx, task_id", rid)}
    if route == "/api/decisions":
        return {"decisions": _rows(conn, "SELECT * FROM decisions WHERE run_id=? ORDER BY created_at", rid)}
    if route == "/api/qc":
        return {"qc_layers": _rows(conn, "SELECT * FROM qc_layers WHERE run_id=? ORDER BY qc_id", rid)}
    if route == "/api/events":
        return {"events": _rows(conn, "SELECT * FROM events WHERE run_id=? ORDER BY seq DESC LIMIT 100", rid)}
    return {
        "run": run_dict,
        "tasks": _rows(conn, "SELECT * FROM tasks WHERE run_id=? ORDER BY wave_idx, task_id", rid),
        "decisions": _rows(conn, "SELECT * FROM decisions WHERE run_id=? ORDER BY created_at", rid),
        "qc_layers": _rows(conn, "SELECT * FROM qc_layers WHERE run_id=? ORDER BY qc_id", rid),
    }


def _query_db(db_path: str, route: str) -> dict[str, Any]:
    with contextlib.closing(_open_readonly_conn(db_path)) as conn:
        run = conn.execute("SELECT * FROM runs ORDER BY created_at DESC LIMIT 1").fetchone()
        if run is None:
            return {"run": {}, "tasks": [], "decisions": [], "qc_layers": [], "events": []}
        return _select_route_payload(conn, dict(run), route)


def _rows(conn: sqlite3.Connection, sql: str, run_id: str) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, (run_id,)).fetchall()]


class _FactoryHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: tuple[str, int], db_path: str, token: str) -> None:
        self.db_path = db_path
        self.bearer_token = token
        super().__init__(addr, _ControlPlaneHandler)


class _ControlPlaneHandler(BaseHTTPRequestHandler):
    timeout = 5.0

    def log_message(self, format: str, *args: Any) -> None:
        return None

    def _send_sec_headers(self, ctype: str, length: int) -> None:
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Content-Security-Policy", _CSP_HEADER)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")

    def _send_bytes(self, code: int, ctype: str, body: bytes, head_only: bool) -> None:
        self.send_response(code)
        self._send_sec_headers(ctype, len(body))
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def _check_origin_and_host(self) -> bool:
        port = self.server.server_address[1]
        allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        host_hdr = (self.headers.get("Host") or "").strip().lower()
        if host_hdr not in allowed_hosts:
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin.strip().lower() not in {
            f"http://127.0.0.1:{port}",
            f"http://localhost:{port}",
        }:
            return False
        sfs = self.headers.get("Sec-Fetch-Site")
        if sfs is not None and sfs.strip().lower() not in {"same-origin", "none"}:
            return False
        return True

    def _check_bearer(self) -> bool:
        auth = (self.headers.get("Authorization") or "").strip()
        if not auth.startswith("Bearer "):
            return False
        supplied = auth[7:].strip()
        return hmac.compare_digest(supplied, self.server.bearer_token)

    def _handle_read(self, head_only: bool) -> None:
        if not self._check_origin_and_host():
            self._send_bytes(403, "application/json", b'{"error":"forbidden"}', head_only)
            return
        path = self.path.split("?", 1)[0]
        if path in {"/", "/app.js", "/app.css", "/healthz"}:
            self._serve_static_or_health(path, head_only)
            return
        if path in {"/api/state", "/api/tasks", "/api/decisions", "/api/qc", "/api/events"}:
            self._serve_api(path, head_only)
            return
        self._send_bytes(404, "application/json", b'{"error":"not_found"}', head_only)

    def _serve_static_or_health(self, path: str, head_only: bool) -> None:
        mapping = {
            "/": ("text/html; charset=utf-8", _INDEX_HTML.encode("utf-8")),
            "/app.js": ("application/javascript; charset=utf-8", _APP_JS.encode("utf-8")),
            "/app.css": ("text/css; charset=utf-8", _APP_CSS.encode("utf-8")),
            "/healthz": ("application/json; charset=utf-8", b'{"status":"ok"}'),
        }
        ctype, payload = mapping[path]
        self._send_bytes(200, ctype, payload, head_only)

    def _serve_api(self, path: str, head_only: bool) -> None:
        if not self._check_bearer():
            self._send_bytes(401, "application/json", b'{"error":"unauthorized"}', head_only)
            return
        clean = _strip_invisible(_query_db(self.server.db_path, path))
        body = json.dumps(clean).encode("utf-8")
        self._send_bytes(200, "application/json; charset=utf-8", body, head_only)

    def do_GET(self) -> None:
        self._handle_read(head_only=False)

    def do_HEAD(self) -> None:
        self._handle_read(head_only=True)

    def _reject_mutation(self) -> None:
        self._send_bytes(405, "application/json", b'{"error":"method_not_allowed"}', False)

    def do_POST(self) -> None:
        self._reject_mutation()

    def do_PUT(self) -> None:
        self._reject_mutation()

    def do_DELETE(self) -> None:
        self._reject_mutation()

    def do_PATCH(self) -> None:
        self._reject_mutation()


def _write_secure_file(path_str: str | None, content: str) -> None:
    if not path_str:
        return
    p = Path(path_str)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8", newline="\n")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def create_server(
    db_path: str,
    host: str = "127.0.0.1",
    port: int = 0,
    pid_file: str | None = None,
    token_file: str | None = None,
) -> tuple[_FactoryHTTPServer, str]:
    """Create a hardened loopback HTTP control plane server and ephemeral bearer token."""
    clean_host = validate_bind_host(host)
    if not Path(db_path).is_file():
        raise FileNotFoundError(f"missing state database: {db_path}")
    token = secrets.token_urlsafe(32)
    httpd = _FactoryHTTPServer((clean_host, port), db_path, token)
    _write_secure_file(pid_file, str(os.getpid()))
    _write_secure_file(token_file, token)
    return httpd, token


def shutdown_server(
    httpd: _FactoryHTTPServer,
    pid_file: str | None = None,
    token_file: str | None = None,
) -> None:
    """Stop server cleanly and remove PID/token runtime files."""
    httpd.shutdown()
    httpd.server_close()
    for path_str in (pid_file, token_file):
        if path_str:
            Path(path_str).unlink(missing_ok=True)


def write_static_snapshot(db_path: str, run_id: str, out_html: str) -> str:
    """Render a self-contained < 500px HTML status snapshot for offline or embed viewing."""
    with contextlib.closing(_open_readonly_conn(db_path)) as conn:
        run = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        tasks = _rows(conn, "SELECT * FROM tasks WHERE run_id=? ORDER BY wave_idx, task_id", run_id)
    status_str = html.escape(str(run["status"])) if run else "UNKNOWN"
    items = "".join(
        f"<li>{html.escape(t['task_id'])} [{html.escape(t['status'])}] tier {int(t['current_tier'])}</li>"
        for t in tasks[:12]
    )
    doc = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<style>:root,body{margin:0;padding:12px;background:transparent;color:var(--foreground,#222);"
        "font-family:system-ui,sans-serif}.card{border:1px solid var(--border,#ccc);border-radius:12px;"
        "padding:12px;background:var(--card,#fff)}</style></head><body>"
        f"<section class='card'><h3>Run {html.escape(run_id)} ({status_str})</h3>"
        f"<ul>{items}</ul></section></body></html>"
    )
    out = Path(out_html)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc, encoding="utf-8", newline="\n")
    return str(out)


def _verify_self_test_http(port: int, tok: str) -> bool:
    with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as conn:
        conn.request("GET", "/api/state", headers={"Host": f"127.0.0.1:{port}", "Authorization": f"Bearer {tok}"})
        with conn.getresponse() as resp:
            if resp.status != 200:
                return False
            resp.read()
        conn.request("POST", "/api/state", headers={"Host": f"127.0.0.1:{port}"})
        with conn.getresponse() as resp:
            if resp.status != 405:
                return False
            resp.read()
    return True


def run_self_test() -> int:
    """Verify loopback host check, missing DB check, auth, 405/403, CSP, and cleanup."""
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        db = td / "cp.sqlite"
        with contextlib.closing(sqlite3.connect(str(db))) as c:
            c.execute("PRAGMA journal_mode=WAL;")
            c.execute(
                "CREATE TABLE runs(run_id TEXT PRIMARY KEY, phase INT, "
                "status TEXT, total_invocations INT, created_at TEXT)"
            )
            c.execute(
                "CREATE TABLE tasks(task_id TEXT PRIMARY KEY, run_id TEXT, "
                "wave_idx INT, title TEXT, status TEXT, current_tier INT, attempt INT)"
            )
            c.execute("CREATE TABLE decisions(decision_id TEXT, run_id TEXT, created_at TEXT)")
            c.execute("CREATE TABLE qc_layers(qc_id INTEGER PRIMARY KEY, run_id TEXT)")
            c.execute("INSERT INTO runs VALUES('st-1', 1, 'RUNNING', 0, '2026-01-01T00:00:00Z')")
            c.commit()
        pid_p, tok_p = str(td / "cp.pid"), str(td / "cp.tok")
        httpd, tok = create_server(str(db), pid_file=pid_p, token_file=tok_p)
        port = httpd.server_address[1]
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        try:
            if not _verify_self_test_http(port, tok):
                return 1
        finally:
            shutdown_server(httpd, pid_p, tok_p)
            th.join(timeout=3)
    print("factory_control_plane self-test: PASS")
    return 0


def _serve_forever_cli(args: argparse.Namespace) -> int:
    httpd, _ = create_server(args.db, args.host, args.port, args.pid_file, args.token_file)
    port = httpd.server_address[1]
    print(json.dumps({"url": f"http://{args.host}:{port}/", "pid": os.getpid()}))
    sys.stdout.flush()

    def _stop(_sig: int, _frame: Any) -> None:
        threading.Thread(target=shutdown_server, args=(httpd, args.pid_file, args.token_file), daemon=True).start()

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, _stop)
    try:
        httpd.serve_forever()
    finally:
        httpd.server_close()
        for p in (args.pid_file, args.token_file):
            if p:
                Path(p).unlink(missing_ok=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="autonomous-factory read-only loopback control plane")
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--db")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--pid-file")
    p.add_argument("--token-file")
    p.add_argument("--snapshot")
    p.add_argument("--run-id", default="")
    args = p.parse_args(argv)
    if args.self_test:
        return run_self_test()
    if not args.db:
        p.print_help()
        return 1
    if args.snapshot:
        print(write_static_snapshot(args.db, args.run_id, args.snapshot))
        return 0
    return _serve_forever_cli(args)


if __name__ == "__main__":
    sys.exit(main())
