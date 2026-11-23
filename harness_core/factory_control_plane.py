"""Static HTML snapshot exporter for autonomous-factory SQLite state."""

import argparse
import contextlib
import html
import sqlite3
import tempfile
from pathlib import Path


def write_static_snapshot(db_path: str, run_id: str, out_html: str) -> str:
    """Render a self-contained < 500px HTML status snapshot for offline viewing."""
    if not Path(db_path).is_file():
        raise FileNotFoundError(f"missing state database: {db_path}")
    with contextlib.closing(sqlite3.connect(str(Path(db_path).resolve()), timeout=5.0)) as conn:
        conn.execute("PRAGMA query_only=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        run = conn.execute("SELECT status FROM runs WHERE run_id=?", (run_id,)).fetchone()
        sql = "SELECT task_id, status, current_tier FROM tasks WHERE run_id=? ORDER BY wave_idx, task_id"
        rows = conn.execute(sql, (run_id,)).fetchall()
    st = html.escape(str(run[0])) if run else "UNKNOWN"
    items = "".join(f"<li>{html.escape(r[0])} [{html.escape(r[1])}] tier {int(r[2])}</li>" for r in rows[:12])
    h = "<!doctype html><meta charset='utf-8'><style>body{padding:12px}.card{border:1px solid #ccc}</style>"
    b = f"<section class='card'><h3>Run {html.escape(run_id)} ({st})</h3><ul>{items}</ul></section>"
    Path(out_html).parent.mkdir(parents=True, exist_ok=True)
    Path(out_html).write_text(f"{h}{b}", encoding="utf-8", newline="\n")
    return out_html


def _self_test() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        db, out = Path(tmp) / "cp.sqlite", Path(tmp) / "snap.html"
        ddl = "PRAGMA journal_mode=WAL;CREATE TABLE runs(run_id,status);INSERT INTO runs VALUES('st-1','OK');"
        ddl += "CREATE TABLE tasks(task_id,run_id,wave_idx,status,current_tier);"
        with contextlib.closing(sqlite3.connect(str(db))) as conn:
            conn.executescript(ddl)
        txt = Path(write_static_snapshot(str(db), "st-1", str(out))).read_text(encoding="utf-8")
    ok = "st-1" in txt and "100vh" not in txt
    print("factory_control_plane self-test: PASS" if ok else "FAIL")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for static snapshot generation and self-test."""
    p = argparse.ArgumentParser(description="autonomous-factory static snapshot exporter")
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--db")
    p.add_argument("--snapshot")
    p.add_argument("--run-id", default="")
    args = p.parse_args(argv)
    if args.self_test:
        return _self_test()
    if args.db and args.snapshot:
        print(write_static_snapshot(args.db, args.run_id, args.snapshot))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
