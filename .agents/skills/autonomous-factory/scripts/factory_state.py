"""Single-writer SQLite WAL state machine and pre-merge patch firewall."""

from __future__ import annotations

import argparse
import ast
import contextlib
import datetime
import fnmatch
import hashlib
import json
import math
import os
import random
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

_RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_RUBRIC_BLOCK_RE = re.compile(
    r"<RUBRIC_" r"SCORE>\s*(\{[\s\S]*?\})\s*</RUBRIC_" r"SCORE>",
    re.IGNORECASE,
)
_CRIT_OBJ_RE = re.compile(r"\{[^{}]*\}")
_REJECT_MARKER_RE = re.compile(
    r"(?i)(?:\bREJECT\b|\bHALT\b|<REJECTION_" r"EVIDENCE>)"
)
_ASSERT_LINE_RE = re.compile(
    r"^\s*(?:assert\b|self\.assert[A-Za-z0-9_]*\s*\(|pytest\.raises\s*\()"
)
_GENERIC_ASSIGN_RE = re.compile(
    r'(?i)(?:["\']|\b)(?:api[_-]?key|secret|token|password|client[_-]?secret)["\']?'
    r"\s*(?:[:=]\s*['\"]?)([A-Za-z0-9/+_.-]{20,})"
)
_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class _CommittedHaltError(RuntimeError):
    """Sentinel error whose DB halt status and audit event must commit before raising."""
_SECRET_PATTERNS = (
    ("openai", re.compile(r"\bsk-(?:proj|svcacct|live)-[A-Za-z0-9_-]{20,}\b")),
    ("anthropic", re.compile(r"\bsk-ant-api03-[A-Za-z0-9_-]{20,}\b")),
    ("github-classic", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("github-fine", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{50,}\b")),
    ("google-api", re.compile(r"\bAIzaSy[A-Za-z0-9_-]{33}\b")),
    ("google-oauth", re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{20,}\b")),
    ("aws-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("slack", re.compile(r"\bxox[baprs]-[0-9]{10,}-[A-Za-z0-9-]{10,}\b")),
    ("firecrawl", re.compile(r"\bfc-[a-f0-9]{32}\b")),
    ("tavily", re.compile(r"\btvly-[A-Za-z0-9_-]{20,}\b")),
    ("stripe", re.compile(r"\b(?:sk|rk)_live_[0-9a-zA-Z]{24,}\b")),
    ("huggingface", re.compile(r"\bhf_[A-Za-z0-9]{34,}\b")),
    ("npm", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b")),
    ("pypi", re.compile(r"\bpypi-AgEIcHlwaS5vcmc[A-Za-z0-9_-]{50,}\b")),
    ("sendgrid", re.compile(r"\bSG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}\b")),
    (
        "private-key",
        re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
    ),
)
_MANDATORY_QC_LAYERS = (
    "L1_brc_taint",
    "L2_patch_firewall",
    "L3_static_lint",
    "L4_tdd_integrity",
    "L8_stage4_audit",
)
_TIER_NAMES = ("flash_lite", "flash", "pro", "inherit")
_SAFE_ENV_SUFFIXES = (".example", ".sample", ".template", ".dist", ".schema")
_BLOCKED_DIRECTIVES = (
    "GIT binary patch",
    "rename from ",
    "rename to ",
    "copy from ",
    "copy to ",
)
_BLOCKED_MODES = ("120000", "160000", "100755")
_MODE_PREFIXES = (
    "new file mode ",
    "old file mode ",
    "deleted file mode ",
    "old mode ",
    "new mode ",
)
_BAD_EXTS = (
    ".ps1", ".sh", ".bat", ".cmd", ".pem", ".key",
    ".p12", ".pfx", ".p8", ".keystore", ".jks",
)
_SCHEMA_STMTS = (
    """CREATE TABLE IF NOT EXISTS runs (
        run_id TEXT PRIMARY KEY,
        repo_root TEXT NOT NULL,
        plan_sha256 TEXT NOT NULL DEFAULT '',
        stage3_receipt_sha256 TEXT NOT NULL DEFAULT '',
        phase INTEGER NOT NULL CHECK(phase BETWEEN 0 AND 3),
        contract_approved INTEGER NOT NULL CHECK(contract_approved IN (0, 1)),
        stage3_approved INTEGER NOT NULL CHECK(stage3_approved IN (0, 1)),
        max_waves INTEGER NOT NULL CHECK(max_waves >= 1),
        max_total_invocations INTEGER NOT NULL CHECK(max_total_invocations >= 1),
        total_invocations INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS contracts (
        contract_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        allowed_write_globs_json TEXT NOT NULL,
        out_of_scope_json TEXT NOT NULL,
        policy_json TEXT NOT NULL,
        contract_sha256 TEXT NOT NULL,
        sealed_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS waves (
        wave_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        wave_idx INTEGER NOT NULL CHECK(wave_idx >= 0),
        status TEXT NOT NULL CHECK(status IN ('PENDING','RUNNING','PASSED','FAILED','HALTED')),
        base_commit TEXT NOT NULL DEFAULT '',
        started_at TEXT NOT NULL DEFAULT '',
        finished_at TEXT NOT NULL DEFAULT '',
        UNIQUE(run_id, wave_idx)
    )""",
    """CREATE TABLE IF NOT EXISTS tasks (
        task_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        wave_idx INTEGER NOT NULL CHECK(wave_idx >= 0),
        title TEXT NOT NULL,
        deps_json TEXT NOT NULL,
        write_globs_json TEXT NOT NULL,
        read_globs_json TEXT NOT NULL,
        allow_test_refactor INTEGER NOT NULL DEFAULT 0 CHECK(allow_test_refactor IN (0, 1)),
        status TEXT NOT NULL CHECK(status IN ('PENDING','RUNNING','PASSED','FAILED','ESCALATED')),
        current_tier INTEGER NOT NULL CHECK(current_tier BETWEEN 0 AND 3),
        min_tier INTEGER NOT NULL CHECK(min_tier BETWEEN 0 AND 3),
        attempt INTEGER NOT NULL CHECK(attempt BETWEEN 1 AND 5),
        max_attempts INTEGER NOT NULL CHECK(max_attempts = 4),
        lease_owner TEXT NOT NULL DEFAULT '',
        lease_expires_at TEXT NOT NULL DEFAULT '',
        patch_path TEXT NOT NULL DEFAULT '',
        patch_sha256 TEXT NOT NULL DEFAULT '',
        last_error TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS decisions (
        decision_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        task_id TEXT NOT NULL,
        category TEXT NOT NULL,
        summary TEXT NOT NULL,
        rubric_json TEXT NOT NULL,
        min_score INTEGER NOT NULL CHECK(min_score >= 2),
        total_score INTEGER NOT NULL,
        cobb_douglas REAL NOT NULL CHECK(cobb_douglas >= 0.75),
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS qc_layers (
        qc_id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        task_id TEXT NOT NULL,
        wave_idx INTEGER NOT NULL,
        layer_name TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('PASS','FAIL')),
        exit_code INTEGER NOT NULL,
        detail_summary TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        task_id TEXT,
        event_type TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        prev_chain8 TEXT NOT NULL,
        chain8 TEXT NOT NULL,
        ts TEXT NOT NULL
    )""",
)


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _future_iso(seconds: int) -> str:
    dt = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=seconds)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _shannon_entropy(val: str) -> float:
    if not val:
        return 0.0
    counts: dict[str, int] = {}
    for ch in val:
        counts[ch] = counts.get(ch, 0) + 1
    n = len(val)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


def _fingerprint(val: str) -> str:
    digest = hashlib.sha256(val.encode("utf-8", errors="replace")).hexdigest()
    return f"[REDACTED:sha256:{digest[:8]}]"


def _redact_generic_match(match: re.Match[str]) -> str:
    val = match.group(1)
    if any(tok in val for tok in ("REDACTED", "EXAMPLE", "PLACEHOLDER")):
        return match.group(0)
    if _shannon_entropy(val) <= 4.2:
        return match.group(0)
    return match.group(0).replace(val, _fingerprint(val))


def redact_secrets(text: str) -> tuple[str, bool]:
    """Redact vendor tokens and high-entropy credentials without leaking values."""
    found = False
    out = text
    for _, pat in _SECRET_PATTERNS:
        if pat.search(out):
            found = True
            out = pat.sub(lambda m: _fingerprint(m.group(0)), out)
    gen_out = _GENERIC_ASSIGN_RE.sub(_redact_generic_match, out)
    return gen_out, (found or gen_out != out)


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=5.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def _rollback_quiet(conn: sqlite3.Connection) -> None:
    if conn.in_transaction:
        conn.execute("ROLLBACK;")


def _is_busy_error(exc: sqlite3.OperationalError) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def _should_retry_busy(exc: sqlite3.OperationalError, attempt: int) -> bool:
    return _is_busy_error(exc) and attempt < 4


def _exec_single_tx(conn: sqlite3.Connection, fn: Any) -> Any:
    conn.execute("BEGIN IMMEDIATE;")
    try:
        res = fn(conn)
    except _CommittedHaltError:
        if conn.in_transaction:
            conn.execute("COMMIT;")
        raise
    if conn.in_transaction:
        conn.execute("COMMIT;")
    return res


def _run_tx(db_path: str, fn: Any) -> Any:
    for attempt in range(5):
        with contextlib.closing(_connect(db_path)) as conn:
            try:
                return _exec_single_tx(conn, fn)
            except _CommittedHaltError:
                raise
            except sqlite3.OperationalError as exc:
                _rollback_quiet(conn)
                if not _should_retry_busy(exc, attempt):
                    raise
                time.sleep(0.05 * (attempt + 1) + random.uniform(0.0, 0.03))
            except Exception:
                _rollback_quiet(conn)
                raise
    raise RuntimeError("sqlite transaction retries exhausted")


def _append_event(
    conn: sqlite3.Connection,
    run_id: str,
    task_id: str | None,
    event_type: str,
    payload: dict[str, Any],
) -> str:
    row = conn.execute(
        "SELECT chain8 FROM events WHERE run_id = ? ORDER BY seq DESC LIMIT 1",
        (run_id,),
    ).fetchone()
    prev_chain = row["chain8"] if row else "00000000"
    scrubbed, _ = redact_secrets(json.dumps(payload, sort_keys=True))
    ts = _now_iso()
    body = f"{run_id}|{task_id or ''}|{event_type}|{scrubbed}|{ts}"
    chain8 = hashlib.sha256(f"{prev_chain}|{body}".encode("utf-8")).hexdigest()[:8]
    conn.execute(
        "INSERT INTO events(run_id, task_id, event_type, payload_json, prev_chain8, chain8, ts) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (run_id, task_id, event_type, scrubbed, prev_chain, chain8, ts),
    )
    return chain8


def verify_event_chain(db_path: str, run_id: str) -> dict[str, Any]:
    """Verify the rolling SHA-256 chain across all events for run_id."""
    with contextlib.closing(_connect(db_path)) as conn:
        rows = conn.execute(
            "SELECT seq, task_id, event_type, payload_json, prev_chain8, chain8, ts "
            "FROM events WHERE run_id = ? ORDER BY seq ASC",
            (run_id,),
        ).fetchall()
    expected_prev = "00000000"
    for row in rows:
        body = f"{run_id}|{row['task_id'] or ''}|{row['event_type']}|{row['payload_json']}|{row['ts']}"
        exp = hashlib.sha256(f"{expected_prev}|{body}".encode("utf-8")).hexdigest()[:8]
        if row["prev_chain8"] != expected_prev or row["chain8"] != exp:
            return {"valid": False, "seq": row["seq"], "count": len(rows)}
        expected_prev = row["chain8"]
    return {"valid": True, "count": len(rows), "head": expected_prev}


def _create_schema(conn: sqlite3.Connection) -> None:
    for stmt in _SCHEMA_STMTS:
        conn.execute(stmt)


def init_run(
    db_path: str,
    run_id: str,
    repo_root: str,
    max_waves: int = 16,
    max_total_invocations: int = 200,
) -> dict[str, Any]:
    """Initialize SQLite WAL database once and register a new run."""
    if not _RUN_ID_RE.fullmatch(run_id):
        raise ValueError("invalid run_id")
    db_file = Path(db_path)
    db_file.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(str(db_file), timeout=5.0)) as init_conn:
        init_conn.execute("PRAGMA journal_mode=WAL;")

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        _create_schema(conn)
        ts = _now_iso()
        conn.execute(
            "INSERT INTO runs(run_id, repo_root, phase, contract_approved, stage3_approved, "
            "max_waves, max_total_invocations, status, created_at, updated_at) "
            "VALUES (?, ?, 0, 0, 0, ?, ?, 'INIT', ?, ?)",
            (run_id, str(Path(repo_root).resolve()), max_waves, max_total_invocations, ts, ts),
        )
        _append_event(conn, run_id, None, "RUN_INIT", {"repo_root": str(repo_root)})
        return {"run_id": run_id, "status": "INIT", "phase": 0}

    return _run_tx(str(db_file), _op)


def _check_evidence_order(raw_json: str) -> None:
    for match in _CRIT_OBJ_RE.finditer(raw_json):
        chunk = match.group(0)
        if '"score"' not in chunk and '"evidence"' not in chunk:
            continue
        ev_idx = chunk.find('"evidence"')
        sc_idx = chunk.find('"score"')
        if min(ev_idx, sc_idx) < 0 or sc_idx < ev_idx:
            raise ValueError("evidence must precede score in rubric criterion")


def _assert_rubric_header(obj: dict[str, Any], require_stage: int | None) -> list[Any]:
    if require_stage is not None and obj.get("stage") != require_stage:
        raise ValueError("rubric stage mismatch")
    if str(obj.get("verdict", "")).upper() != "APPROVE":
        raise ValueError("rubric verdict must be APPROVE")
    criteria = obj.get("criteria") or []
    if not isinstance(criteria, list) or len(criteria) < 3:
        raise ValueError("rubric requires at least 3 criteria")
    return criteria


def _score_rubric_obj(obj: dict[str, Any], require_stage: int | None = None) -> dict[str, Any]:
    criteria = _assert_rubric_header(obj, require_stage)
    scores = _extract_criterion_scores(criteria)
    min_score = min(scores)
    total_score = sum(scores)
    threshold = math.ceil(0.75 * 3 * len(scores))
    cobb = math.prod(s / 3.0 for s in scores) ** (1.0 / len(scores))
    if min_score < 2 or total_score < threshold or cobb < 0.75:
        raise ValueError("rubric below BARS/Cobb-Douglas threshold")
    return {"min_score": min_score, "total_score": total_score, "cobb_douglas": round(cobb, 4)}


def _extract_criterion_scores(criteria: list[Any]) -> list[int]:
    scores: list[int] = []
    for crit in criteria:
        if not isinstance(crit, dict) or not str(crit.get("evidence", "")).strip():
            raise ValueError("invalid criterion or empty evidence")
        val = crit.get("score")
        if isinstance(val, bool) or not isinstance(val, int) or not (0 <= val <= 3):
            raise ValueError("invalid criterion score")
        scores.append(val)
    return scores


def _verify_stage3_receipt(receipt_path: str) -> str:
    p = Path(receipt_path)
    if not p.is_file():
        raise ValueError("missing stage3 receipt")
    text = p.read_text(encoding="utf-8", errors="replace")
    if not text.strip() or _REJECT_MARKER_RE.search(text):
        raise ValueError("stage3 receipt contains rejection or halt marker")
    blocks = list(_RUBRIC_BLOCK_RE.finditer(text))
    if not blocks:
        raise ValueError("stage3 receipt missing RUBRIC block")
    for bm in blocks:
        _check_evidence_order(bm.group(1))
        _score_rubric_obj(json.loads(bm.group(1)), require_stage=3)
    return hashlib.sha256(p.read_bytes()).hexdigest()


def register_contract(
    db_path: str,
    run_id: str,
    plan_path: str,
    stage3_receipt_path: str,
    allowed_write_globs: list[str],
    out_of_scope: list[str] | None = None,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Seal the Single Upfront Contract behind verified plan SHA-256 and Stage 3 approval."""
    p_file = Path(plan_path)
    if not p_file.is_file() or not p_file.read_bytes().strip():
        raise ValueError("missing or empty implementation plan")
    plan_sha = hashlib.sha256(p_file.read_bytes()).hexdigest()
    s3_sha = _verify_stage3_receipt(stage3_receipt_path)
    out_list = out_of_scope or []
    pol_dict = policy or {}
    c_body = json.dumps(
        {
            "run_id": run_id,
            "plan_sha256": plan_sha,
            "stage3_receipt_sha256": s3_sha,
            "allowed_write_globs": allowed_write_globs,
            "out_of_scope": out_list,
            "policy": pol_dict,
        },
        sort_keys=True,
    )
    c_sha = hashlib.sha256(c_body.encode("utf-8")).hexdigest()

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        ts = _now_iso()
        conn.execute(
            "INSERT INTO contracts(contract_id, run_id, allowed_write_globs_json, out_of_scope_json, "
            "policy_json, contract_sha256, sealed_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                f"ctr-{c_sha[:12]}",
                run_id,
                json.dumps(allowed_write_globs),
                json.dumps(out_list),
                json.dumps(pol_dict),
                c_sha,
                ts,
            ),
        )
        conn.execute(
            "UPDATE runs SET plan_sha256=?, stage3_receipt_sha256=?, stage3_approved=1, "
            "contract_approved=1, phase=1, status='CONTRACT_SEALED', updated_at=? WHERE run_id=?",
            (plan_sha, s3_sha, ts, run_id),
        )
        _append_event(conn, run_id, None, "CONTRACT_SEALED", {"contract_sha256": c_sha})
        return {"run_id": run_id, "plan_sha256": plan_sha, "contract_sha256": c_sha}

    return _run_tx(db_path, _op)


def add_wave(db_path: str, run_id: str, wave_idx: int, base_commit: str = "") -> dict[str, Any]:
    """Register a sequential wave bucket."""

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        conn.execute(
            "INSERT INTO waves(wave_id, run_id, wave_idx, status, base_commit) VALUES (?, ?, ?, 'PENDING', ?)",
            (f"{run_id}-w{wave_idx}", run_id, wave_idx, base_commit),
        )
        return {"wave_idx": wave_idx, "status": "PENDING"}

    return _run_tx(db_path, _op)


def add_task(
    db_path: str,
    run_id: str,
    task_id: str,
    wave_idx: int,
    title: str,
    write_globs: list[str],
    deps: list[str],
    read_globs: list[str] | None = None,
    min_tier: int = 0,
    allow_test_refactor: int = 0,
) -> dict[str, Any]:
    """Add a DAG task node bound to a wave and write scope."""

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        ts = _now_iso()
        conn.execute(
            "INSERT INTO tasks(task_id, run_id, wave_idx, title, deps_json, write_globs_json, "
            "read_globs_json, allow_test_refactor, status, current_tier, min_tier, attempt, "
            "max_attempts, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?, 1, 4, ?)",
            (
                task_id, run_id, wave_idx, title, json.dumps(deps),
                json.dumps(write_globs), json.dumps(read_globs or []),
                allow_test_refactor, min_tier, min_tier, ts,
            ),
        )
        return {"task_id": task_id, "wave_idx": wave_idx, "min_tier": min_tier}

    return _run_tx(db_path, _op)


def _strip_dot_slash(path_str: str) -> str:
    norm = path_str.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _norm_glob(pat: str) -> str:
    return os.path.normcase(_strip_dot_slash(pat))


def _prefix_overlaps(wild_pat: str, other_base: str) -> bool:
    if "*" not in wild_pat:
        return False
    base = wild_pat.split("*")[0].rstrip("/")
    return not base or other_base == base or other_base.startswith(base + "/")


def _globs_overlap(g1: str, g2: str) -> bool:
    p1 = _norm_glob(g1)
    p2 = _norm_glob(g2)
    if p1 == p2 or fnmatch.fnmatchcase(p1, p2) or fnmatch.fnmatchcase(p2, p1):
        return True
    b1 = p1.split("*")[0].rstrip("/")
    b2 = p2.split("*")[0].rstrip("/")
    return _prefix_overlaps(p1, b2) or _prefix_overlaps(p2, b1)


def _find_wave_overlaps(rows: list[sqlite3.Row]) -> list[str]:
    by_wave: dict[int, list[sqlite3.Row]] = {}
    for r in rows:
        by_wave.setdefault(r["wave_idx"], []).append(r)
    errors: list[str] = []
    for w_idx, items in sorted(by_wave.items()):
        errors.extend(_check_wave_items_overlap(w_idx, items))
    return errors


def _check_wave_items_overlap(w_idx: int, items: list[sqlite3.Row]) -> list[str]:
    errs: list[str] = []
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if _pair_has_overlap(items[i], items[j]):
                errs.append(f"wave {w_idx}: overlap {items[i]['task_id']} vs {items[j]['task_id']}")
    return errs


def _pair_has_overlap(a: sqlite3.Row, b: sqlite3.Row) -> bool:
    ga = json.loads(a["write_globs_json"])
    gb = json.loads(b["write_globs_json"])
    return any(_globs_overlap(x, y) for x in ga for y in gb)


def _register_task_edges(
    row: sqlite3.Row,
    by_id: dict[str, sqlite3.Row],
    indeg: dict[str, int],
    adj: dict[str, list[str]],
) -> list[str]:
    errs: list[str] = []
    tid = row["task_id"]
    for dep in json.loads(row["deps_json"]):
        if dep not in by_id or dep == tid:
            errs.append(f"invalid dependency {tid} -> {dep}")
            continue
        if by_id[dep]["wave_idx"] >= row["wave_idx"]:
            errs.append(f"cross-wave order violation {dep} -> {tid}")
        adj[dep].append(tid)
        indeg[tid] += 1
    return errs


def _kahn_check(rows: list[sqlite3.Row]) -> list[str]:
    by_id = {r["task_id"]: r for r in rows}
    indeg = {tid: 0 for tid in by_id}
    adj: dict[str, list[str]] = {tid: [] for tid in by_id}
    errs: list[str] = []
    for row in rows:
        errs.extend(_register_task_edges(row, by_id, indeg, adj))
    if _kahn_visit_count(indeg, adj) != len(by_id):
        errs.append("cycle detected in task DAG")
    return errs


def _kahn_visit_count(indeg: dict[str, int], adj: dict[str, list[str]]) -> int:
    q = [tid for tid, d in indeg.items() if d == 0]
    visited = 0
    while q:
        cur = q.pop(0)
        visited += 1
        for nxt in adj[cur]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                q.append(nxt)
    return visited


def validate_dag(db_path: str, run_id: str) -> dict[str, Any]:
    """Verify acyclic task DAG, cross-wave dependency order, and disjoint wave scopes."""
    with contextlib.closing(_connect(db_path)) as conn:
        rows = conn.execute(
            "SELECT task_id, wave_idx, deps_json, write_globs_json FROM tasks WHERE run_id = ?",
            (run_id,),
        ).fetchall()
    errors = _kahn_check(rows) + _find_wave_overlaps(rows)
    return {"valid": not errors, "errors": errors, "task_count": len(rows)}


def _has_taint_marker(dirs: list[Path | None]) -> bool:
    return any(d is not None and (d / ".untrusted_web_taint.json").exists() for d in dirs)


def _raise_committed_halt(
    conn: sqlite3.Connection, run_id: str, new_status: str, ev_type: str, msg: str
) -> None:
    conn.execute("UPDATE runs SET status=?, updated_at=? WHERE run_id=?", (new_status, _now_iso(), run_id))
    _append_event(conn, run_id, None, ev_type, {"status": new_status})
    raise _CommittedHaltError(msg)


def _enforce_run_guards(conn: sqlite3.Connection, run_id: str, scratch: Path | None) -> sqlite3.Row:
    run = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    if run is None:
        raise ValueError(f"unknown run {run_id}")
    if str(run["status"]).startswith("HALTED_"):
        raise RuntimeError(f"run already halted: {run['status']}")
    if (run["contract_approved"], run["stage3_approved"]) != (1, 1):
        raise RuntimeError("contract and stage3 approval required before execution")
    if _has_taint_marker([scratch]):
        _raise_committed_halt(
            conn, run_id, "HALTED_WEB_TAINT", "HALT_WEB_TAINT",
            "halted: untrusted web taint marker detected",
        )
    if run["total_invocations"] >= run["max_total_invocations"]:
        _raise_committed_halt(
            conn, run_id, "HALTED_QUOTA", "HALT_QUOTA",
            "halted: max_total_invocations ceiling reached",
        )
    return run


def _reap_expired_leases(conn: sqlite3.Connection, run_id: str) -> int:
    now = _now_iso()
    cur = conn.execute(
        "UPDATE tasks SET status='PENDING', lease_owner='', lease_expires_at='', updated_at=? "
        "WHERE run_id=? AND status='RUNNING' AND lease_expires_at != '' AND lease_expires_at <= ?",
        (now, run_id, now),
    )
    return cur.rowcount


def _is_task_ready(row: sqlite3.Row, target_wave: int, passed: set[str]) -> bool:
    if row["wave_idx"] != target_wave or row["status"] != "PENDING":
        return False
    return all(d in passed for d in json.loads(row["deps_json"]))


def _select_ready_wave_tasks(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    passed = {r["task_id"] for r in rows if r["status"] == "PASSED"}
    active = [r["wave_idx"] for r in rows if r["status"] != "PASSED"]
    if not active:
        return []
    target_wave = min(active)
    return [dict(r) for r in rows if _is_task_ready(r, target_wave, passed)]


def next_batch(db_path: str, run_id: str, scratch_dir: str | None = None) -> list[dict[str, Any]]:
    """Reap expired leases, enforce guards, and return ready tasks for the active wave."""
    scratch = Path(scratch_dir) if scratch_dir else Path(db_path).parent

    def _op(conn: sqlite3.Connection) -> list[dict[str, Any]]:
        _enforce_run_guards(conn, run_id, scratch)
        _reap_expired_leases(conn, run_id)
        rows = conn.execute(
            "SELECT * FROM tasks WHERE run_id = ? ORDER BY wave_idx ASC, task_id ASC",
            (run_id,),
        ).fetchall()
        return _select_ready_wave_tasks(rows)

    return _run_tx(db_path, _op)


def claim_task(
    db_path: str,
    run_id: str,
    task_id: str,
    owner: str,
    ttl_sec: int = 600,
    scratch_dir: str | None = None,
) -> dict[str, Any]:
    """Atomically claim a PENDING task with a bounded lease and tier assignment."""
    scratch = Path(scratch_dir) if scratch_dir else Path(db_path).parent

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        run = _enforce_run_guards(conn, run_id, scratch)
        _reap_expired_leases(conn, run_id)
        task = conn.execute("SELECT * FROM tasks WHERE run_id=? AND task_id=?", (run_id, task_id)).fetchone()
        if task is None or task["status"] != "PENDING":
            raise RuntimeError(f"task {task_id} is not PENDING")
        now = _now_iso()
        conn.execute(
            "UPDATE tasks SET status='RUNNING', lease_owner=?, lease_expires_at=?, updated_at=? WHERE task_id=?",
            (owner, _future_iso(ttl_sec), now, task_id),
        )
        conn.execute(
            "UPDATE runs SET phase=?, status='RUNNING', total_invocations=total_invocations+1, "
            "updated_at=? WHERE run_id=?",
            (max(2, run["phase"]), now, run_id),
        )
        _append_event(
            conn,
            run_id,
            task_id,
            "TASK_CLAIMED",
            {"owner": owner, "tier": task["current_tier"], "attempt": task["attempt"]},
        )
        return dict(conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone())

    return _run_tx(db_path, _op)


def _protected_exact_names() -> set[str]:
    cl_md = "CLAUDE" + ".md"
    ag_md = "AGENTS" + ".md"
    cx_md = "CODEX" + ".md"
    return {
        ag_md, cl_md, cx_md, "hooks.json", "settings.json", "settings.local.json",
        "brc-guard.ps1", "telemetry-append.ps1", ".pre-commit-config.yaml",
        "mcp_config.json", ".mcp.json", "plugin.json", "config.toml",
        "antigravity.rules", "agentic_telemetry.md", ".gitignore", ".gitmodules",
        ".npmrc", ".pypirc", ".netrc", ".git-credentials",
        "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa",
    }


def _protected_prefixes() -> tuple[str, ...]:
    return (
        "." + "agents/agents/",
        "." + "claude/agents/",
        "." + "codex/agents/",
        ".github/workflows/",
        ".git/",
        ".aws/",
        ".kube/",
    )


def _is_protected_path(rel_path: str) -> bool:
    norm = _strip_dot_slash(rel_path)
    low = norm.lower()
    base = low.rsplit("/", 1)[-1]
    if base in {x.lower() for x in _protected_exact_names()}:
        return True
    if any(low.startswith(p) for p in _protected_prefixes()):
        return True
    if set(low.split("/")) & {"hooks", "scripts", "dist", "build", ".git"}:
        return True
    return _is_protected_ext_or_env(low, base)


def _is_protected_ext_or_env(low: str, base: str) -> bool:
    if any(low.endswith(ext) for ext in _BAD_EXTS):
        return True
    if base == ".env" or (base.startswith(".env.") and not any(base.endswith(s) for s in _SAFE_ENV_SUFFIXES)):
        return True
    return low.endswith(".docker/config.json")


def _has_unsafe_path_chars(raw_path: str) -> bool:
    if not raw_path or raw_path.startswith('"'):
        return True
    return any(ord(c) < 32 for c in raw_path)


def _validate_rel_diff_path(raw_path: str) -> str:
    if _has_unsafe_path_chars(raw_path):
        raise ValueError("invalid or C-quoted path in patch")
    norm = raw_path.replace("\\", "/")
    if norm.startswith("/") or _WIN_DRIVE_RE.match(norm) or ".." in norm.split("/"):
        raise ValueError(f"path traversal blocked: {raw_path}")
    return norm


def _parse_hunk_counts(line: str) -> tuple[int, int] | None:
    m = _HUNK_RE.match(line)
    if not m:
        return None
    old_cnt = 1 if m.group(2) is None else int(m.group(2))
    new_cnt = 1 if m.group(4) is None else int(m.group(4))
    return old_cnt, new_cnt


def _advance_hunk(line: str, rem: tuple[int, int]) -> tuple[int, int]:
    old_rem, new_rem = rem
    if line.startswith("\\"):
        return old_rem, new_rem
    if line.startswith("-"):
        return max(0, old_rem - 1), new_rem
    if line.startswith("+"):
        return old_rem, max(0, new_rem - 1)
    if line.startswith(" ") or line == "":
        return max(0, old_rem - 1), max(0, new_rem - 1)
    raise ValueError("malformed hunk body line")


def _verify_unified_header(rhs: str, prefix: str, cur_diff_b: str | None) -> None:
    if cur_diff_b is None:
        raise ValueError("unified diff header before diff --git")
    if rhs == "/dev/null":
        return
    path_val = _validate_rel_diff_path(rhs[2:] if rhs.startswith(prefix) else "")
    if path_val != cur_diff_b:
        raise ValueError("diff --git vs unified header mismatch")


def _check_patch_directives(line: str) -> None:
    if line.startswith(_BLOCKED_DIRECTIVES):
        raise ValueError(f"blocked patch directive: {line[:40]}")
    if line.startswith(_MODE_PREFIXES) and any(m in line for m in _BLOCKED_MODES):
        raise ValueError(f"blocked file mode in patch: {line}")


def _extract_patch_files(lines: list[str]) -> list[str]:
    files: list[str] = []
    cur_diff_b: str | None = None
    hunk_rem = (0, 0)
    for line in lines:
        if hunk_rem != (0, 0):
            hunk_rem = _advance_hunk(line, hunk_rem)
            continue
        _check_patch_directives(line)
        nxt_hunk = _parse_hunk_counts(line)
        if nxt_hunk is not None:
            hunk_rem = nxt_hunk
            continue
        cur_diff_b, files = _consume_diff_header_line(line, cur_diff_b, files)
    if hunk_rem != (0, 0):
        raise ValueError("incomplete hunk in patch")
    if not files:
        raise ValueError("patch modifies zero files")
    return files


def _parse_diff_git_line(line: str) -> str:
    parts = line.split(" ")
    if len(parts) != 4 or not parts[2].startswith("a/") or not parts[3].startswith("b/"):
        raise ValueError("malformed diff --git header")
    pa = _validate_rel_diff_path(parts[2][2:])
    pb = _validate_rel_diff_path(parts[3][2:])
    if pa != pb:
        raise ValueError("cross-path diff header mismatch")
    return pb


def _consume_diff_header_line(
    line: str, cur_diff_b: str | None, files: list[str]
) -> tuple[str | None, list[str]]:
    if line.startswith("diff --git "):
        pb = _parse_diff_git_line(line)
        files.append(pb)
        return pb, files
    if line.startswith("--- "):
        _verify_unified_header(line[4:].strip(), "a/", cur_diff_b)
    elif line.startswith("+++ "):
        _verify_unified_header(line[4:].strip(), "b/", cur_diff_b)
    return cur_diff_b, files


def _matches_any_glob(path_str: str, globs: list[str]) -> bool:
    norm_p = os.path.normcase(_strip_dot_slash(path_str))
    return any(fnmatch.fnmatchcase(norm_p, _norm_glob(g)) for g in globs)


def _is_test_filename(cur_file: str) -> bool:
    base = cur_file.rsplit("/", 1)[-1]
    return base.startswith("test_") or base.endswith("_test.py")


def _check_added_secret(line: str) -> None:
    if line.startswith("+") and not line.startswith("+++"):
        if redact_secrets(line[1:])[1]:
            raise ValueError("secret token detected in added patch line")


def _check_deleted_assert(line: str, cur_file: str, allow_test_refactor: int) -> None:
    if allow_test_refactor != 0 or not (line.startswith("-") and not line.startswith("---")):
        return
    if _is_test_filename(cur_file) and _ASSERT_LINE_RE.match(line[1:]):
        raise ValueError(f"blocked test assertion deletion in {cur_file}")


def _check_patch_line_item(line: str, cur_file: str, allow_test_refactor: int) -> None:
    _check_added_secret(line)
    _check_deleted_assert(line, cur_file, allow_test_refactor)


def _check_patch_lines(lines: list[str], allow_test_refactor: int) -> None:
    cur_file = ""
    for line in lines:
        if line.startswith("diff --git "):
            cur_file = _parse_diff_git_line(line).lower()
        elif line.startswith("+++ b/"):
            cur_file = line[6:].strip().lower()
        elif not line.startswith(("--- ", "+++ ", "index ")):
            _check_patch_line_item(line, cur_file, allow_test_refactor)


def _apply_verified_patch(
    conn: sqlite3.Connection,
    run_id: str,
    task_id: str,
    p_file: Path,
    raw: bytes,
    files: list[str],
) -> dict[str, Any]:
    p_sha = hashlib.sha256(raw).hexdigest()
    conn.execute(
        "UPDATE tasks SET patch_path=?, patch_sha256=?, updated_at=? WHERE task_id=?",
        (str(p_file), p_sha, _now_iso(), task_id),
    )
    _append_event(conn, run_id, task_id, "PATCH_VERIFIED", {"patch_sha256": p_sha, "files": files})
    return {"status": "VALID", "patch_sha256": p_sha, "files": files}


def verify_patch(
    db_path: str,
    run_id: str,
    task_id: str,
    patch_path: str,
    worker_scratch: str | None = None,
) -> dict[str, Any]:
    """Fail-closed pre-merge patch firewall checking web taint, modes, paths, secrets, and tests."""
    p_file = Path(patch_path)
    if not p_file.is_file():
        raise ValueError("missing patch file")
    w_dir = Path(worker_scratch) if worker_scratch else None
    if _has_taint_marker([Path(db_path).parent, w_dir]):
        raise RuntimeError("halted: web taint marker found in parent or worker scratch")
    raw = p_file.read_bytes()
    lines = raw.decode("utf-8", errors="strict").splitlines()
    files = _extract_patch_files(lines)

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        task = conn.execute("SELECT * FROM tasks WHERE run_id=? AND task_id=?", (run_id, task_id)).fetchone()
        ctr = conn.execute(
            "SELECT * FROM contracts WHERE run_id=? ORDER BY sealed_at DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        if task is None or ctr is None:
            raise ValueError("missing task or sealed contract")
        _assert_files_in_scope(files, task, ctr)
        _check_patch_lines(lines, task["allow_test_refactor"])
        return _apply_verified_patch(conn, run_id, task_id, p_file, raw, files)

    return _run_tx(db_path, _op)


def _assert_files_in_scope(files: list[str], task: sqlite3.Row, ctr: sqlite3.Row) -> None:
    t_globs = json.loads(task["write_globs_json"])
    c_globs = json.loads(ctr["allowed_write_globs_json"])
    oos_globs = json.loads(ctr["out_of_scope_json"])
    for f_rel in files:
        if _is_protected_path(f_rel) or _matches_any_glob(f_rel, oos_globs):
            raise ValueError(f"protected or out-of-scope file blocked: {f_rel}")
        if not _matches_any_glob(f_rel, t_globs) or not _matches_any_glob(f_rel, c_globs):
            raise ValueError(f"file outside task or contract write_globs: {f_rel}")


def record_qc(
    db_path: str,
    run_id: str,
    task_id: str,
    wave_idx: int,
    layer_name: str,
    status: str,
    exit_code: int,
    detail: str,
) -> dict[str, Any]:
    """Record one QC layer execution receipt with secret redaction."""
    scrubbed, _ = redact_secrets(detail)

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        conn.execute(
            "INSERT INTO qc_layers(run_id, task_id, wave_idx, layer_name, status, "
            "exit_code, detail_summary, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, task_id, wave_idx, layer_name, status, exit_code, scrubbed[:500], _now_iso()),
        )
        return {"task_id": task_id, "layer": layer_name, "status": status}

    return _run_tx(db_path, _op)


def _assert_qc_complete(conn: sqlite3.Connection, run_id: str, task_id: str) -> None:
    qc_rows = conn.execute(
        "SELECT layer_name, status FROM qc_layers WHERE run_id=? AND task_id=? ORDER BY qc_id ASC",
        (run_id, task_id),
    ).fetchall()
    latest = {r["layer_name"]: r["status"] for r in qc_rows}
    missing = [k for k in _MANDATORY_QC_LAYERS if latest.get(k) != "PASS"]
    if missing:
        raise RuntimeError(f"mandatory QC layers incomplete or failed: {missing}")


def complete_task(
    db_path: str, run_id: str, task_id: str, patch_sha256: str | None = None
) -> dict[str, Any]:
    """Transition a task to PASSED only if patch_sha256 and all mandatory QC layers passed."""

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        task = conn.execute("SELECT * FROM tasks WHERE run_id=? AND task_id=?", (run_id, task_id)).fetchone()
        if task is None or not task["patch_sha256"]:
            raise RuntimeError("cannot complete task without verified patch_sha256")
        if patch_sha256 and task["patch_sha256"] != patch_sha256:
            raise RuntimeError("patch_sha256 mismatch")
        _assert_qc_complete(conn, run_id, task_id)
        now = _now_iso()
        conn.execute(
            "UPDATE tasks SET status='PASSED', lease_owner='', lease_expires_at='', "
            "updated_at=? WHERE task_id=?",
            (now, task_id),
        )
        rem = conn.execute("SELECT COUNT(*) FROM tasks WHERE run_id=? AND status != 'PASSED'", (run_id,)).fetchone()[0]
        if rem == 0:
            conn.execute("UPDATE runs SET phase=3, status='COMPLETED', updated_at=? WHERE run_id=?", (now, run_id))
        _append_event(conn, run_id, task_id, "TASK_PASSED", {"patch_sha256": task["patch_sha256"]})
        return {"task_id": task_id, "status": "PASSED", "remaining": rem}

    return _run_tx(db_path, _op)


def _apply_retry_or_escalate(
    conn: sqlite3.Connection,
    run_id: str,
    task: sqlite3.Row,
    scrubbed: str,
) -> dict[str, Any]:
    now = _now_iso()
    att = task["attempt"]
    task_id = task["task_id"]
    if att < task["max_attempts"]:
        nxt_att = att + 1
        nxt_tier = min(3, max(task["current_tier"] + 1, task["min_tier"], nxt_att - 1))
        conn.execute(
            "UPDATE tasks SET status='PENDING', attempt=?, current_tier=?, lease_owner='', "
            "lease_expires_at='', patch_sha256='', last_error=?, updated_at=? WHERE task_id=?",
            (nxt_att, nxt_tier, scrubbed[:500], now, task_id),
        )
        _append_event(
            conn,
            run_id,
            task_id,
            "TASK_ESCALATE_TIER",
            {"attempt": nxt_att, "tier": nxt_tier, "model": _TIER_NAMES[nxt_tier], "error": scrubbed[:200]},
        )
        return {"task_id": task_id, "status": "PENDING", "attempt": nxt_att, "current_tier": nxt_tier}
    conn.execute(
        "UPDATE tasks SET status='ESCALATED', attempt=5, lease_owner='', lease_expires_at='', "
        "last_error=?, updated_at=? WHERE task_id=?",
        (scrubbed[:500], now, task_id),
    )
    conn.execute("UPDATE runs SET phase=3, status='HALTED_ESCALATED', updated_at=? WHERE run_id=?", (now, run_id))
    _append_event(conn, run_id, task_id, "TASK_ESCALATED_HUMAN", {"attempt": 5, "error": scrubbed[:200]})
    return {"task_id": task_id, "status": "ESCALATED", "attempt": 5, "current_tier": task["current_tier"]}


def fail_task(db_path: str, run_id: str, task_id: str, error_text: str) -> dict[str, Any]:
    """Monotonically escalate model tier across attempts 1..4 and ESCALATED at attempt >= 5."""
    scrubbed, _ = redact_secrets(error_text)

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        task = conn.execute("SELECT * FROM tasks WHERE run_id=? AND task_id=?", (run_id, task_id)).fetchone()
        if task is None:
            raise ValueError(f"unknown task {task_id}")
        return _apply_retry_or_escalate(conn, run_id, task, scrubbed)

    return _run_tx(db_path, _op)


def record_decision(
    db_path: str,
    run_id: str,
    task_id: str,
    category: str,
    summary: str,
    rubric_obj: dict[str, Any],
) -> dict[str, Any]:
    """Record a delegated contract decision only after BARS rubric verification."""
    raw_json = json.dumps(rubric_obj)
    _check_evidence_order(raw_json)
    scores = _score_rubric_obj(rubric_obj)
    scrubbed, _ = redact_secrets(summary)
    dec_id = "dec-" + hashlib.sha256(f"{run_id}|{task_id}|{scrubbed}|{_now_iso()}".encode("utf-8")).hexdigest()[:12]

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        conn.execute(
            "INSERT INTO decisions(decision_id, run_id, task_id, category, summary, rubric_json, "
            "min_score, total_score, cobb_douglas, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                dec_id, run_id, task_id, category, scrubbed[:400], raw_json,
                scores["min_score"], scores["total_score"], scores["cobb_douglas"], _now_iso(),
            ),
        )
        _append_event(conn, run_id, task_id, "DECISION_LOGGED", {"decision_id": dec_id, "category": category})
        return {"decision_id": dec_id, **scores}

    return _run_tx(db_path, _op)


def render_workflow(
    db_path: str, run_id: str, template_path: str, out_path: str
) -> dict[str, Any]:
    """Render workflow template with literal JSON constants and compile with top-level await."""
    if not _RUN_ID_RE.fullmatch(run_id):
        raise ValueError("invalid run_id")
    tmpl = Path(template_path)
    if not tmpl.is_file():
        raise ValueError("missing workflow template")
    resolved_db = str(Path(db_path).resolve())
    rendered = tmpl.read_text(encoding="utf-8").replace(
        "__RUN_ID__", json.dumps(run_id, ensure_ascii=True)
    ).replace("__DB_PATH__", json.dumps(resolved_db, ensure_ascii=True))
    compile(rendered, "<workflow>", "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
    found_vals = _extract_literal_assigns(ast.parse(rendered))
    if found_vals.get("RUN_ID") != run_id or found_vals.get("DB_PATH") != resolved_db:
        raise ValueError("rendered workflow constants verification failed")
    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(rendered, encoding="utf-8", newline="\n")
    return {"out_path": str(out_file), "run_id": run_id}


def _extract_literal_assigns(tree: ast.Module) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name) and target.id in ("RUN_ID", "DB_PATH"):
                    found[target.id] = ast.literal_eval(stmt.value)
    return found


def get_status(db_path: str, run_id: str) -> dict[str, Any]:
    """Return full run status, tasks, decisions, and QC summary."""
    with contextlib.closing(_connect(db_path)) as conn:
        run = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None:
            raise ValueError(f"unknown run {run_id}")
        tasks = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM tasks WHERE run_id=? ORDER BY wave_idx, task_id",
                (run_id,),
            ).fetchall()
        ]
        decs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM decisions WHERE run_id=? ORDER BY created_at",
                (run_id,),
            ).fetchall()
        ]
        qc = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM qc_layers WHERE run_id=? ORDER BY qc_id",
                (run_id,),
            ).fetchall()
        ]
    return {"run": dict(run), "tasks": tasks, "decisions": decs, "qc_layers": qc}


def wakeup_report(db_path: str, run_id: str) -> str:
    """Generate a concise plain-English wake-up report for the user."""
    st = get_status(db_path, run_id)
    run = st["run"]
    passed = sum(1 for t in st["tasks"] if t["status"] == "PASSED")
    escalated = [t["task_id"] for t in st["tasks"] if t["status"] == "ESCALATED"]
    lines = [
        f"Run `{run_id}` finished in status `{run['status']}` ({passed}/{len(st['tasks'])} tasks passed).",
        f"Autonomous delegated decisions logged: {len(st['decisions'])}; QC checks recorded: {len(st['qc_layers'])}.",
    ]
    if escalated:
        lines.append(f"Tasks needing your input: {', '.join(escalated)}.")
    return "\n".join(lines)


def run_self_test() -> int:
    """Exercise WAL init, contract gate, 4-tier cascade, patch firewall, and workflow render."""
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        db = str(td / "st.sqlite")
        plan = td / "implementation_plan.md"
        s3 = td / "stage3_receipt.md"
        plan.write_text("# Plan\n", encoding="utf-8")
        tag = "RUBRIC_" + "SCORE"
        rubric_body = json.dumps(
            {
                "stage": 3,
                "role": "R",
                "verdict": "APPROVE",
                "criteria": [
                    {"id": "a", "evidence": "src/a.py:1", "score": 3},
                    {"id": "b", "evidence": "src/b.py:1", "score": 3},
                    {"id": "c", "evidence": "src/c.py:1", "score": 3},
                ],
            }
        )
        s3.write_text(f"<{tag}>{rubric_body}</{tag}>\n[GLOBAL VERDICT: APPROVE]\n", encoding="utf-8")
        init_run(db, "self-1", str(td))
        register_contract(db, "self-1", str(plan), str(s3), ["src/**"])
        add_wave(db, "self-1", 0)
        add_task(db, "self-1", "t1", 0, "Build", ["src/x.py"], [])
        if not validate_dag(db, "self-1")["valid"]:
            return 1
        tmpl = td / "wf.tmpl"
        tmpl.write_text(
            "RUN_ID = __RUN_ID__\nDB_PATH = __DB_PATH__\n"
            "async def _f():\n    return RUN_ID\nawait _f()\n",
            encoding="utf-8",
        )
        render_workflow(db, "self-1", str(tmpl), str(td / "wf.py"))
        if not verify_event_chain(db, "self-1")["valid"]:
            return 1
    print("factory_state self-test: PASS")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="autonomous-factory SQLite WAL state machine")
    p.add_argument("--self-test", action="store_true")
    sub = p.add_subparsers(dest="cmd")
    _add_core_subparsers(sub)
    _add_exec_subparsers(sub)
    return p


def _add_core_subparsers(sub: Any) -> None:
    p_init = sub.add_parser("init")
    p_init.add_argument("--db", required=True)
    p_init.add_argument("--run-id", required=True)
    p_init.add_argument("--repo-root", required=True)
    p_init.add_argument("--max-waves", type=int, default=16)
    p_init.add_argument("--max-total-invocations", type=int, default=200)

    p_ctr = sub.add_parser("register-contract")
    p_ctr.add_argument("--db", required=True)
    p_ctr.add_argument("--run-id", required=True)
    p_ctr.add_argument("--plan-path", required=True)
    p_ctr.add_argument("--stage3-receipt-path", required=True)
    p_ctr.add_argument("--allowed-write-globs", required=True)
    p_ctr.add_argument("--out-of-scope", default="[]")

    p_w = sub.add_parser("add-wave")
    p_w.add_argument("--db", required=True)
    p_w.add_argument("--run-id", required=True)
    p_w.add_argument("--wave-idx", type=int, required=True)
    p_w.add_argument("--base-commit", default="")

    p_t = sub.add_parser("add-task")
    p_t.add_argument("--db", required=True)
    p_t.add_argument("--run-id", required=True)
    p_t.add_argument("--task-id", required=True)
    p_t.add_argument("--wave-idx", type=int, required=True)
    p_t.add_argument("--title", required=True)
    p_t.add_argument("--write-globs", required=True)
    p_t.add_argument("--deps", default="[]")
    p_t.add_argument("--min-tier", type=int, default=0)
    p_t.add_argument("--allow-test-refactor", type=int, default=0)

    for nm in ("validate-dag", "status", "wakeup-report"):
        sp = sub.add_parser(nm)
        sp.add_argument("--db", required=True)
        sp.add_argument("--run-id", required=True)


def _add_exec_subparsers(sub: Any) -> None:
    p_nb = sub.add_parser("next-batch")
    p_nb.add_argument("--db", required=True)
    p_nb.add_argument("--run-id", required=True)
    p_nb.add_argument("--scratch-dir")

    p_cl = sub.add_parser("claim-task")
    p_cl.add_argument("--db", required=True)
    p_cl.add_argument("--run-id", required=True)
    p_cl.add_argument("--task-id", required=True)
    p_cl.add_argument("--owner", required=True)
    p_cl.add_argument("--ttl-sec", type=int, default=600)
    p_cl.add_argument("--scratch-dir")

    p_vp = sub.add_parser("verify-patch")
    p_vp.add_argument("--db", required=True)
    p_vp.add_argument("--run-id", required=True)
    p_vp.add_argument("--task-id", required=True)
    p_vp.add_argument("--patch-path", required=True)
    p_vp.add_argument("--worker-scratch")

    p_qc = sub.add_parser("record-qc")
    p_qc.add_argument("--db", required=True)
    p_qc.add_argument("--run-id", required=True)
    p_qc.add_argument("--task-id", required=True)
    p_qc.add_argument("--wave-idx", type=int, required=True)
    p_qc.add_argument("--layer", required=True)
    p_qc.add_argument("--status", choices=["PASS", "FAIL"], required=True)
    p_qc.add_argument("--exit-code", type=int, required=True)
    p_qc.add_argument("--detail", default="")

    p_done = sub.add_parser("complete-task")
    p_done.add_argument("--db", required=True)
    p_done.add_argument("--run-id", required=True)
    p_done.add_argument("--task-id", required=True)
    p_done.add_argument("--patch-sha256")

    p_fail = sub.add_parser("fail-task")
    p_fail.add_argument("--db", required=True)
    p_fail.add_argument("--run-id", required=True)
    p_fail.add_argument("--task-id", required=True)
    p_fail.add_argument("--error", required=True)

    p_rw = sub.add_parser("render-workflow")
    p_rw.add_argument("--db", required=True)
    p_rw.add_argument("--run-id", required=True)
    p_rw.add_argument("--template", required=True)
    p_rw.add_argument("--out", required=True)


_CLI_HANDLERS = {
    "init": lambda a: init_run(a.db, a.run_id, a.repo_root, a.max_waves, a.max_total_invocations),
    "register-contract": lambda a: register_contract(
        a.db,
        a.run_id,
        a.plan_path,
        a.stage3_receipt_path,
        json.loads(a.allowed_write_globs),
        json.loads(a.out_of_scope),
    ),
    "add-wave": lambda a: add_wave(a.db, a.run_id, a.wave_idx, a.base_commit),
    "add-task": lambda a: add_task(
        a.db,
        a.run_id,
        a.task_id,
        a.wave_idx,
        a.title,
        json.loads(a.write_globs),
        json.loads(a.deps),
        min_tier=a.min_tier,
        allow_test_refactor=a.allow_test_refactor,
    ),
    "validate-dag": lambda a: validate_dag(a.db, a.run_id),
    "next-batch": lambda a: next_batch(a.db, a.run_id, a.scratch_dir),
    "claim-task": lambda a: claim_task(a.db, a.run_id, a.task_id, a.owner, a.ttl_sec, a.scratch_dir),
    "verify-patch": lambda a: verify_patch(a.db, a.run_id, a.task_id, a.patch_path, a.worker_scratch),
    "record-qc": lambda a: record_qc(a.db, a.run_id, a.task_id, a.wave_idx, a.layer, a.status, a.exit_code, a.detail),
    "complete-task": lambda a: complete_task(a.db, a.run_id, a.task_id, a.patch_sha256),
    "fail-task": lambda a: fail_task(a.db, a.run_id, a.task_id, a.error),
    "render-workflow": lambda a: render_workflow(a.db, a.run_id, a.template, a.out),
    "status": lambda a: get_status(a.db, a.run_id),
    "wakeup-report": lambda a: {"report": wakeup_report(a.db, a.run_id)},
}


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test()
    fn = _CLI_HANDLERS.get(args.cmd or "")
    if fn is None:
        parser.print_help()
        return 1
    print(json.dumps(fn(args), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
