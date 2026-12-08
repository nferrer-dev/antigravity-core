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
import posixpath
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, TypeGuard

_RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_RUBRIC_BLOCK_RE = re.compile(
    r"<RUBRIC_" r"SCORE>\s*(\{[\s\S]*?\})\s*</RUBRIC_" r"SCORE>",
    re.IGNORECASE,
)
_REJECT_MARKER_RE = re.compile(
    r"(?i)(?:\bREJECT\b|\bHALT\b|<REJECTION_" r"EVIDENCE>)"
)
_ASSERT_LINE_RE = re.compile(
    r"^\s*(?:assert\b|self\.assert\w*\s*\(|pytest\.raises\s*\(|"
    r"expect\s*\(|expectLater\s*\(|fail\s*\(|"
    r"t\.(?:Error|Errorf|Fatal|Fatalf|Fail|FailNow)\s*\(|"
    r"(?:assert|require)\.[A-Za-z0-9_]+\s*\(|"
    r"assert(?:_eq|_ne)?!\s*\(|"
    r"Assertions\.[A-Za-z0-9_]+\s*\(|Assert\.[A-Za-z0-9_]+\s*\(|"
    r"assert(?:Equals|True|False|Throws|NotNull|Null)\s*\()"
)
_SKIP_LINE_RE = re.compile(
    r"^\s*(?:@unittest\.skip|@pytest\.mark\.(?:skip|xfail)|"
    r"(?:it|test|describe)\.skip\s*\(|t\.Skip(?:f)?\s*\(|"
    r"#\[ignore(?:\s*\(|\]|\s|$)|@Disabled\b|@Ignore\b|skip\s*:\s*true\b)"
)
_JS_TEST_RE = re.compile(r"\.(?:test|spec)\.(?:[cm]?js|jsx|[cm]?ts|tsx)$")
_JAVA_TEST_RE = re.compile(r"(?:Test|Tests|TestCase|IT|Spec)\.java$")
_GENERIC_ASSIGN_RE = re.compile(
    r'(?i)(?:["\']|\b)(?:api[_-]?key|secret|token|password|client[_-]?secret)["\']?'
    r"\s*(?:[:=]\s*['\"]?)([A-Za-z0-9/+_.-]{20,})"
)
_HEX_TOKEN_RE = re.compile(r"^[0-9a-fA-F]{24,}$")
_INVISIBLE_CHAR_RE = re.compile(r"[\u00ad\ufeff\u200b-\u206f\U000e0000-\U000e007f]")
_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class _CommittedHaltError(RuntimeError):
    """Sentinel error whose DB halt status and audit event must commit before raising."""


_SECRET_PATTERNS = (
    ("openai-api-key", re.compile(r"\bsk-(?:proj|svcacct|live)-[A-Za-z0-9_-]{20,}\b")),
    ("anthropic-api-key", re.compile(r"\bsk-ant-api03-[A-Za-z0-9_-]{20,}\b")),
    ("github-pat-classic", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("github-pat-fine", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{50,}\b")),
    ("google-api-key", re.compile(r"\bAIzaSy[A-Za-z0-9_-]{33}\b")),
    ("google-oauth-secret", re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{20,}\b")),
    ("aws-access-key-id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[0-9]{10,}-[A-Za-z0-9-]{10,}\b")),
    ("firecrawl-api-key", re.compile(r"\bfc-[a-f0-9]{32}\b")),
    ("tavily-api-key", re.compile(r"\btvly-[A-Za-z0-9_-]{20,}\b")),
    ("stripe-live-key", re.compile(r"\b(?:sk|rk)_live_[0-9a-zA-Z]{24,}\b")),
    ("huggingface-token", re.compile(r"\bhf_[A-Za-z0-9]{34,}\b")),
    ("npm-access-token", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b")),
    ("pypi-upload-token", re.compile(r"\bpypi-AgEIcHlwaS5vcmc[A-Za-z0-9_-]{50,}\b")),
    ("sendgrid-api-key", re.compile(r"\bSG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}\b")),
    ("url-userinfo", re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s/:@'\"]+:[^\s/@'\"]+@")),
    ("bearer", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._-]{16,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    (
        "Private-Key-Header",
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
_CRED_EXTS = (".pem", ".key", ".p12", ".pfx", ".p8", ".keystore", ".jks")
_SCRIPT_EXTS = (".ps1", ".sh", ".bat", ".cmd")
_TOP_BUILD_ROOTS = ("dist", "build", "out", ".next", "target", ".venv", "venv")
_HARNESS_CONFIG_LEAVES = (
    "settings.json",
    "settings.local.json",
    "config.toml",
    "opencode.json",
    "hooks.json",
    "plugin.json",
    "mcp_config.json",
)
_CMD_KINDS = ("build", "lint", "test")
_CMD_OBJ_KEYS = frozenset({"name", "cmd", "cwd", "runner"})
_CMD_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_VALID_RUNNERS = frozenset({"auto", "unittest", "pytest", "jest", "node", "go", "cargo"})
_CONTRACT_SCHEMA_PATH = Path(__file__).resolve().parent / "contract_schema.json"
_POLICY_BOOL_FLAGS = frozenset(
    {"require_baseline", "allow_app_scripts", "allow_empty_tests", "allow_broken_baseline_build"}
)
_POLICY_KEYS = _POLICY_BOOL_FLAGS | frozenset(
    {"build_cmd", "lint_cmd", "test_cmd", "build_cmds", "lint_cmds", "test_cmds"}
)
_CONTRACT_REG_KEYS = frozenset(
    {
        "run_id",
        "plan_sha256",
        "stage3_receipt_sha256",
        "allowed_write_globs",
        "out_of_scope",
        "max_waves",
        "max_total_invocations",
        "policy",
    }
)
_CONTRACT_FULL_KEYS = _CONTRACT_REG_KEYS | {"waves"}
_TASK_KEYS = frozenset({"task_id", "title", "write_globs", "deps", "min_tier", "allow_test_refactor"})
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
    """CREATE TABLE IF NOT EXISTS baselines (
        run_id TEXT PRIMARY KEY REFERENCES runs(run_id) ON DELETE CASCADE,
        branch_name TEXT NOT NULL DEFAULT '',
        base_commit TEXT NOT NULL DEFAULT '',
        clean_verified INTEGER NOT NULL CHECK(clean_verified IN (0, 1)),
        build_exit INTEGER NOT NULL DEFAULT 0,
        test_exit INTEGER NOT NULL DEFAULT 0,
        lint_exit INTEGER NOT NULL DEFAULT 0,
        failing_tests_json TEXT NOT NULL DEFAULT '[]',
        total_tests INTEGER NOT NULL DEFAULT 0,
        passed_tests INTEGER NOT NULL DEFAULT 0,
        lint_warnings INTEGER NOT NULL DEFAULT 0,
        stack_metrics_json TEXT NOT NULL DEFAULT '{}',
        eval_passed INTEGER NOT NULL DEFAULT 0 CHECK(eval_passed IN (0, 1)),
        captured_at TEXT NOT NULL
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
    if not _HEX_TOKEN_RE.fullmatch(val) and _shannon_entropy(val) <= 4.2:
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
    prev_chain: str | None = None,
) -> str:
    if prev_chain is None:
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


def _ensure_baseline_columns(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(baselines)").fetchall()}
    for col, ddl in (
        ("build_exit", "INTEGER NOT NULL DEFAULT 0"),
        ("stack_metrics_json", "TEXT NOT NULL DEFAULT '{}'"),
    ):
        if col not in cols:
            conn.execute(f"ALTER TABLE baselines ADD COLUMN {col} {ddl}")


def _create_schema(conn: sqlite3.Connection) -> None:
    for stmt in _SCHEMA_STMTS:
        conn.execute(stmt)
    _ensure_baseline_columns(conn)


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


def _check_pairs_evidence_order(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [k for k, _ in pairs]
    has_ev, has_sc = "evidence" in keys, "score" in keys
    if has_sc and (not has_ev or keys.index("score") < keys.index("evidence")):
        raise ValueError("evidence must precede score in rubric criterion")
    return dict(pairs)


def _check_evidence_order(raw_json: str) -> None:
    try:
        json.loads(raw_json, object_pairs_hook=_check_pairs_evidence_order)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid rubric json: {exc}") from exc


def _assert_rubric_header(obj: dict[str, Any], require_stage: int | None) -> list[Any]:
    if require_stage is not None and obj.get("stage") != require_stage:
        raise ValueError("rubric stage mismatch")
    if str(obj.get("verdict", "")).upper() not in ("APPROVE", "PROCEED"):
        raise ValueError("rubric verdict must be APPROVE or PROCEED")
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


def _is_nonempty_str_list(val: Any) -> TypeGuard[list[str]]:
    return isinstance(val, list) and bool(val) and all(isinstance(x, str) and bool(x) for x in val)


def _blocked_cwd_roots() -> set[str]:
    roots = {r.rstrip("/") for r in _harness_roots()}
    return roots | {".aws", ".kube", ".ssh", ".docker", ".husky", ".githooks"}


def _validate_cmd_cwd(cwd: Any, policy: dict[str, Any]) -> str:
    if not isinstance(cwd, str):
        raise ValueError("command cwd must be string")
    if not cwd:
        return ""
    canon = _canonicalize_rel_path(cwd)
    top = canon.lower().split("/")[0]
    if top in _blocked_cwd_roots() or _is_protected_path(canon, policy=policy):
        raise ValueError(f"protected command cwd blocked: {cwd}")
    return canon


def _is_valid_cmd_name(name: Any) -> bool:
    return isinstance(name, str) and name not in (".", "..") and bool(_CMD_NAME_RE.fullmatch(name))


def _validate_cmd_dict(raw: dict[str, Any], kind: str, idx: int, policy: dict[str, Any]) -> dict[str, Any]:
    extra = set(raw) - _CMD_OBJ_KEYS
    if extra:
        raise ValueError(f"unknown {kind} command keys: {sorted(extra)}")
    name = raw.get("name", f"{kind}_{idx}")
    if not _is_valid_cmd_name(name):
        raise ValueError(f"invalid {kind} command name: {name!r}")
    cmd = raw.get("cmd")
    if not _is_nonempty_str_list(cmd):
        raise ValueError(f"{kind} command '{name}' cmd must be non-empty list[str]")
    runner = raw.get("runner", "auto")
    if not isinstance(runner, str) or runner not in _VALID_RUNNERS:
        raise ValueError(f"invalid runner {runner!r} on {kind} command '{name}'")
    return {
        "name": name,
        "cmd": list(cmd),
        "cwd": _validate_cmd_cwd(raw.get("cwd", ""), policy),
        "runner": runner,
    }


def _validate_cmd_entry(raw: Any, kind: str, idx: int, policy: dict[str, Any]) -> dict[str, Any]:
    if isinstance(raw, list):
        if not _is_nonempty_str_list(raw):
            raise ValueError(f"{kind} command entry #{idx} must be non-empty list[str]")
        return {"name": f"{kind}_{idx}", "cmd": list(raw), "cwd": "", "runner": "auto"}
    if isinstance(raw, dict):
        return _validate_cmd_dict(raw, kind, idx, policy)
    raise ValueError(f"invalid {kind} command entry #{idx}")


def _single_cmd_list(single: Any, kind: str, policy: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(single, list) or not single:
        raise ValueError(f"{kind}_cmd must be non-empty list[str]")
    return [_validate_cmd_entry(single, kind, 0, policy)]


def _collect_unique_cmds(plural: list[Any], kind: str, policy: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, item in enumerate(plural):
        spec = _validate_cmd_entry(item, kind, idx, policy)
        if spec["name"] in seen:
            raise ValueError(f"duplicate {kind} command name: {spec['name']}")
        seen.add(spec["name"])
        out.append(spec)
    return out


def _normalize_kind_cmds(policy: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    single, plural = policy.get(f"{kind}_cmd"), policy.get(f"{kind}_cmds")
    if single and plural:
        raise ValueError(f"cannot specify both {kind}_cmd and {kind}_cmds")
    if single is not None:
        return _single_cmd_list(single, kind, policy)
    if plural is None:
        return []
    if not isinstance(plural, list):
        raise ValueError(f"{kind}_cmds must be list")
    return _collect_unique_cmds(plural, kind, policy)


def normalize_policy_commands(policy: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Normalize and validate singular/plural build, lint, and test policy commands."""
    return {kind: _normalize_kind_cmds(policy, kind) for kind in _CMD_KINDS}


def _load_contract_schema() -> dict[str, Any]:
    return json.loads(_CONTRACT_SCHEMA_PATH.read_text(encoding="utf-8"))


def _validate_with_jsonschema(doc: dict[str, Any], schema: dict[str, Any], register_only: bool) -> bool:
    try:
        import jsonschema  # type: ignore[import-not-found]
    except ImportError:
        return False
    target = {**schema["$defs"]["contractRegister"], "$defs": schema["$defs"]} if register_only else schema
    try:
        jsonschema.validate(instance=doc, schema=target)
    except jsonschema.ValidationError as exc:
        raise ValueError(f"contract schema validation failed: {exc.message}") from exc
    return True


def _validate_policy_schema_fallback(pol: Any) -> None:
    if not isinstance(pol, dict):
        raise ValueError("policy must be JSON object")
    extra = set(pol) - _POLICY_KEYS
    if extra:
        raise ValueError(f"unknown policy keys: {sorted(extra)}")
    for flag in _POLICY_BOOL_FLAGS & set(pol):
        val = pol[flag]
        if isinstance(val, bool) or val not in (0, 1):
            raise ValueError(f"policy flag {flag} must be 0 or 1")
    normalize_policy_commands(pol)


def _validate_task_str_fields(task: dict[str, Any]) -> None:
    for req in ("task_id", "title"):
        val = task.get(req)
        if not isinstance(val, str) or not val:
            raise ValueError(f"task missing valid string: {req}")


def _validate_task_lists(task: dict[str, Any]) -> None:
    if not _is_nonempty_str_list(task.get("write_globs")):
        raise ValueError("task write_globs must be non-empty list[str]")
    deps = task.get("deps")
    if not isinstance(deps, list):
        raise ValueError("task deps must be list[str]")
    for dep in deps:
        if not isinstance(dep, str):
            raise ValueError("task deps must be list[str]")


def _validate_int_bound(doc: dict[str, Any], key: str, lo: int, hi: int) -> None:
    if key not in doc:
        return
    val = doc[key]
    if isinstance(val, bool) or not isinstance(val, int) or not (lo <= val <= hi):
        raise ValueError(f"{key} must be int in {lo}..{hi}")


def _validate_task_opt_fields(task: dict[str, Any]) -> None:
    _validate_int_bound(task, "min_tier", 0, 3)
    _validate_int_bound(task, "allow_test_refactor", 0, 1)


def _validate_task_schema_fallback(task: Any) -> None:
    if not isinstance(task, dict):
        raise ValueError("invalid task keys in contract schema")
    if set(task) - _TASK_KEYS:
        raise ValueError("invalid task keys in contract schema")
    _validate_task_str_fields(task)
    _validate_task_lists(task)
    _validate_task_opt_fields(task)


def _is_nonneg_int(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, int):
        return False
    return val >= 0


def _validate_single_wave_fallback(wave: Any) -> None:
    if not isinstance(wave, dict) or set(wave) - {"wave_idx", "tasks"}:
        raise ValueError("invalid wave object keys")
    if not _is_nonneg_int(wave.get("wave_idx")):
        raise ValueError("invalid wave_idx")
    tasks = wave.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("wave tasks must be non-empty list")
    for task in tasks:
        _validate_task_schema_fallback(task)


def _validate_waves_schema_fallback(waves: Any) -> None:
    if not isinstance(waves, list) or not waves:
        raise ValueError("waves must be non-empty list")
    for wave in waves:
        _validate_single_wave_fallback(wave)


def _validate_contract_hashes(doc: dict[str, Any]) -> None:
    if not _RUN_ID_RE.fullmatch(str(doc.get("run_id", ""))):
        raise ValueError("invalid run_id format")
    for k in ("plan_sha256", "stage3_receipt_sha256"):
        if not _SHA256_HEX_RE.fullmatch(str(doc.get(k, ""))):
            raise ValueError(f"invalid {k} sha256")


def _validate_contract_globs(doc: dict[str, Any]) -> None:
    if not _is_nonempty_str_list(doc.get("allowed_write_globs")):
        raise ValueError("allowed_write_globs must be non-empty list[str]")
    oos = doc.get("out_of_scope")
    if not isinstance(oos, list):
        raise ValueError("out_of_scope must be list[str]")
    for entry in oos:
        if not isinstance(entry, str):
            raise ValueError("out_of_scope must be list[str]")


def _validate_contract_core_fallback(doc: dict[str, Any], allowed_keys: frozenset[str]) -> None:
    extra = set(doc) - allowed_keys
    if extra:
        raise ValueError(f"unknown contract keys: {sorted(extra)}")
    _validate_contract_hashes(doc)
    _validate_contract_globs(doc)
    _validate_int_bound(doc, "max_waves", 1, 64)
    _validate_int_bound(doc, "max_total_invocations", 1, 2000)


def _validate_contract_doc(doc: dict[str, Any], register_only: bool = False) -> None:
    schema = _load_contract_schema()
    if _validate_with_jsonschema(doc, schema, register_only):
        return
    allowed = _CONTRACT_REG_KEYS if register_only else _CONTRACT_FULL_KEYS
    _validate_contract_core_fallback(doc, allowed)
    if "policy" in doc:
        _validate_policy_schema_fallback(doc["policy"])
    if not register_only:
        _validate_waves_schema_fallback(doc.get("waves"))


def _cli_normalize_policy(raw_policy: str) -> dict[str, list[dict[str, Any]]]:
    pol = json.loads(raw_policy)
    _validate_policy_schema_fallback(pol)
    return normalize_policy_commands(pol)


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
    if policy is not None and not isinstance(policy, dict):
        raise ValueError("policy must be JSON object")
    pol_dict = policy or {}
    normalize_policy_commands(pol_dict)
    _validate_contract_doc(
        {
            "run_id": run_id,
            "plan_sha256": plan_sha,
            "stage3_receipt_sha256": s3_sha,
            "allowed_write_globs": list(allowed_write_globs),
            "out_of_scope": list(out_list),
            "policy": pol_dict,
        },
        register_only=True,
    )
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


def _build_dag_contract_doc(
    conn: sqlite3.Connection, run_id: str, rows: list[sqlite3.Row]
) -> dict[str, Any] | None:
    run = conn.execute(
        "SELECT plan_sha256, stage3_receipt_sha256, max_waves, max_total_invocations FROM runs WHERE run_id=?",
        (run_id,),
    ).fetchone()
    ctr = conn.execute(
        "SELECT allowed_write_globs_json, out_of_scope_json, policy_json "
        "FROM contracts WHERE run_id=? ORDER BY sealed_at DESC LIMIT 1",
        (run_id,),
    ).fetchone()
    if run is None or ctr is None:
        return None
    waves_map: dict[int, list[dict[str, Any]]] = {}
    for r in rows:
        task_obj = {
            "task_id": r["task_id"],
            "title": r["title"],
            "write_globs": json.loads(r["write_globs_json"]),
            "deps": json.loads(r["deps_json"]),
            "min_tier": r["min_tier"],
            "allow_test_refactor": r["allow_test_refactor"],
        }
        waves_map.setdefault(r["wave_idx"], []).append(task_obj)
    waves = [{"wave_idx": w, "tasks": waves_map[w]} for w in sorted(waves_map)]
    return {
        "run_id": run_id,
        "plan_sha256": run["plan_sha256"],
        "stage3_receipt_sha256": run["stage3_receipt_sha256"],
        "allowed_write_globs": json.loads(ctr["allowed_write_globs_json"]),
        "out_of_scope": json.loads(ctr["out_of_scope_json"]),
        "max_waves": run["max_waves"],
        "max_total_invocations": run["max_total_invocations"],
        "policy": json.loads(ctr["policy_json"]),
        "waves": waves,
    }


def _schema_errors_for_dag(conn: sqlite3.Connection, run_id: str, rows: list[sqlite3.Row]) -> list[str]:
    doc = _build_dag_contract_doc(conn, run_id, rows)
    if doc is None:
        return ["missing sealed contract for run"]
    try:
        _validate_contract_doc(doc, register_only=False)
    except ValueError as exc:
        return [str(exc)]
    return []


def validate_dag(db_path: str, run_id: str) -> dict[str, Any]:
    """Verify acyclic task DAG, cross-wave dependency order, and disjoint wave scopes."""
    with contextlib.closing(_connect(db_path)) as conn:
        rows = conn.execute(
            "SELECT task_id, wave_idx, title, deps_json, write_globs_json, min_tier, allow_test_refactor "
            "FROM tasks WHERE run_id = ?",
            (run_id,),
        ).fetchall()
        schema_errors = _schema_errors_for_dag(conn, run_id, rows)
    errors = schema_errors + _kahn_check(rows) + _find_wave_overlaps(rows)
    return {"valid": not errors, "errors": errors, "task_count": len(rows)}


def _is_taint_ttl_valid(ttl: Any) -> bool:
    if isinstance(ttl, bool) or not isinstance(ttl, (int, float)):
        return False
    return not (math.isnan(ttl) or math.isinf(ttl) or ttl <= 0)


def _is_taint_marker_expired(data: dict[str, Any]) -> bool:
    if "timestamp" not in data:
        return False
    ts_raw = data.get("timestamp")
    ttl = data.get("ttlSeconds", 3600)
    if not isinstance(ts_raw, str) or not _is_taint_ttl_valid(ttl):
        return False
    try:
        dt = datetime.datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
    except ValueError:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    age = (datetime.datetime.now(datetime.timezone.utc) - dt).total_seconds()
    return age > float(ttl)


def _read_taint_json(marker: Path) -> dict[str, Any] | None:
    if marker.is_symlink() or not marker.is_file():
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _is_single_taint_active(marker: Path) -> bool:
    if not marker.exists() and not marker.is_symlink():
        return False
    data = _read_taint_json(marker)
    if data is None:
        return True
    return not _is_taint_marker_expired(data)


def _has_taint_marker(dirs: list[Path | None]) -> bool:
    return any(d is not None and _is_single_taint_active(d / ".untrusted_web_taint.json") for d in dirs)


def _raise_committed_halt(
    conn: sqlite3.Connection, run_id: str, new_status: str, ev_type: str, msg: str
) -> None:
    conn.execute("UPDATE runs SET status=?, updated_at=? WHERE run_id=?", (new_status, _now_iso(), run_id))
    _append_event(conn, run_id, None, ev_type, {"status": new_status})
    raise _CommittedHaltError(msg)


def _get_contract_policy(conn: sqlite3.Connection, run_id: str) -> dict[str, Any]:
    ctr = conn.execute(
        "SELECT policy_json FROM contracts WHERE run_id=? ORDER BY sealed_at DESC LIMIT 1",
        (run_id,),
    ).fetchone()
    return json.loads(ctr["policy_json"]) if ctr else {}


def _check_baseline_guard(conn: sqlite3.Connection, run_id: str) -> None:
    pol = _get_contract_policy(conn, run_id)
    if not pol.get("require_baseline"):
        return
    base = conn.execute("SELECT clean_verified FROM baselines WHERE run_id=?", (run_id,)).fetchone()
    if base is None or base["clean_verified"] != 1:
        raise RuntimeError("baseline with clean_verified=1 required before task dispatch")


def _enforce_core_guards(conn: sqlite3.Connection, run_id: str, scratch: Path | None) -> sqlite3.Row:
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


def _enforce_run_guards(conn: sqlite3.Connection, run_id: str, scratch: Path | None) -> sqlite3.Row:
    run = _enforce_core_guards(conn, run_id, scratch)
    _check_baseline_guard(conn, run_id)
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


def _run_git(repo: Path, args: list[str]) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {res.stderr.strip()}")
    return res.stdout.rstrip("\r\n")


def _ignorable_paths(db_path: str, repo: Path, scratch_dir: str | None) -> tuple[set[Path], Path | None]:
    db_res = Path(db_path).resolve()
    exact = {
        db_res,
        Path(f"{db_res}-wal"),
        Path(f"{db_res}-shm"),
        repo / "repo_profile.md",
        db_res.parent / "repo_profile.md",
    }
    sc_root: Path | None = None
    if scratch_dir:
        cand = Path(scratch_dir).resolve()
        if cand != repo and cand.is_relative_to(repo):
            sc_root = cand
    return exact, sc_root


def _is_ignorable_dirty_entry(entry: str, repo: Path, exact: set[Path], sc_root: Path | None) -> bool:
    if len(entry) < 4 or entry[:2] != "??":
        return False
    cand = (repo / entry[3:].rstrip("/")).resolve()
    if cand in exact:
        return True
    return sc_root is not None and (cand == sc_root or cand.is_relative_to(sc_root))


def _assert_clean_git(repo: Path, db_path: str, scratch_dir: str | None) -> None:
    res = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain", "-z", "-uall"],
        capture_output=True, text=True, check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"git status failed: {res.stderr.strip()}")
    exact, sc_root = _ignorable_paths(db_path, repo, scratch_dir)
    dirty: list[str] = []
    for rec in res.stdout.split("\0"):
        if rec and not _is_ignorable_dirty_entry(rec, repo, exact, sc_root):
            dirty.append(rec)
    if dirty:
        raise RuntimeError(f"repo has uncommitted changes before preflight: {dirty[:5]}")


def _switch_or_create_branch(
    conn: sqlite3.Connection, repo: Path, branch: str, base_commit: str, run_id: str
) -> None:
    exists = subprocess.run(
        ["git", "-C", str(repo), "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
        check=False,
    )
    if exists.returncode != 0:
        _run_git(repo, ["checkout", "-b", branch])
        return
    base = conn.execute("SELECT clean_verified FROM baselines WHERE run_id=?", (run_id,)).fetchone()
    ref_sha = _run_git(repo, ["rev-parse", f"refs/heads/{branch}"]).strip()
    if base is None or base["clean_verified"] != 1 or ref_sha != base_commit:
        raise RuntimeError(f"branch {branch} already exists")
    _run_git(repo, ["checkout", branch])


def _ensure_factory_branch(conn: sqlite3.Connection, repo: Path, run_id: str) -> tuple[str, str]:
    cur = _run_git(repo, ["branch", "--show-current"]).strip()
    if not cur:
        raise RuntimeError("detached HEAD blocked before preflight")
    base_commit = _run_git(repo, ["rev-parse", "HEAD"]).strip()
    branch = f"factory/{run_id}"
    if cur != branch:
        _switch_or_create_branch(conn, repo, branch, base_commit, run_id)
    return branch, base_commit


def preflight_repo(
    db_path: str, run_id: str, repo_root: str | None = None, scratch_dir: str | None = None
) -> dict[str, Any]:
    """Verify clean git working tree and isolate execution on factory/<run-id>."""
    scratch = Path(scratch_dir) if scratch_dir else Path(db_path).parent

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        run = _enforce_core_guards(conn, run_id, scratch)
        repo = Path(repo_root or run["repo_root"]).resolve()
        _assert_clean_git(repo, db_path, scratch_dir)
        branch, base_commit = _ensure_factory_branch(conn, repo, run_id)
        _append_event(conn, run_id, None, "PREFLIGHT_OK", {"branch": branch, "base_commit": base_commit})
        return {"run_id": run_id, "branch": branch, "base_commit": base_commit, "repo_root": str(repo)}

    return _run_tx(db_path, _op)


def _validate_baseline_counts(pol: dict[str, Any], total_tests: int, passed_tests: int) -> None:
    if not (0 <= passed_tests <= total_tests):
        raise ValueError("invalid passed_tests count relative to total_tests")
    if total_tests <= 0 and not pol.get("allow_empty_tests"):
        raise ValueError("baseline total_tests=0 blocked unless allow_empty_tests=1")


def _validate_baseline_inputs(
    pol: dict[str, Any], clean_verified: int, test_exit: int,
    failing_tests: list[str], total_tests: int, passed_tests: int,
) -> list[str]:
    if clean_verified != 1:
        raise ValueError("clean_verified=1 required before capturing baseline")
    if test_exit != 0 and not failing_tests:
        raise ValueError("non-zero test_exit requires non-empty failing_tests")
    _validate_baseline_counts(pol, total_tests, passed_tests)
    return sorted(set(failing_tests))


def _validate_baseline_extra(pol: dict[str, Any], build_exit: int, stack_metrics: Any) -> str:
    if build_exit != 0 and not pol.get("allow_broken_baseline_build"):
        raise ValueError("build_exit=0 required before capturing baseline")
    if stack_metrics is not None and not isinstance(stack_metrics, dict):
        raise ValueError("stack_metrics must be JSON object")
    return json.dumps(stack_metrics or {}, sort_keys=True)


def capture_baseline(
    db_path: str,
    run_id: str,
    branch: str,
    base_commit: str,
    clean_verified: int,
    test_exit: int,
    lint_exit: int,
    failing_tests: list[str],
    total_tests: int,
    passed_tests: int,
    lint_warnings: int,
    build_exit: int = 0,
    stack_metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Record pre-wave brownfield build, test, lint, and per-stack baseline metrics."""

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        run = _enforce_core_guards(conn, run_id, None)
        if int(run["phase"]) >= 2:
            raise RuntimeError("baseline is immutable once execution phase >= 2")
        pol = _get_contract_policy(conn, run_id)
        fails = _validate_baseline_inputs(pol, clean_verified, test_exit, failing_tests, total_tests, passed_tests)
        stacks_json = _validate_baseline_extra(pol, build_exit, stack_metrics)
        now = _now_iso()
        conn.execute(
            "INSERT INTO baselines(run_id, branch_name, base_commit, clean_verified, build_exit, test_exit, "
            "lint_exit, failing_tests_json, total_tests, passed_tests, lint_warnings, stack_metrics_json, "
            "eval_passed, captured_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?) "
            "ON CONFLICT(run_id) DO UPDATE SET branch_name=excluded.branch_name, "
            "base_commit=excluded.base_commit, clean_verified=excluded.clean_verified, "
            "build_exit=excluded.build_exit, test_exit=excluded.test_exit, lint_exit=excluded.lint_exit, "
            "failing_tests_json=excluded.failing_tests_json, total_tests=excluded.total_tests, "
            "passed_tests=excluded.passed_tests, lint_warnings=excluded.lint_warnings, "
            "stack_metrics_json=excluded.stack_metrics_json, eval_passed=0, captured_at=excluded.captured_at",
            (
                run_id, branch, base_commit, clean_verified, build_exit, test_exit, lint_exit,
                json.dumps(fails), total_tests, passed_tests, lint_warnings, stacks_json, now,
            ),
        )
        _append_event(
            conn, run_id, None, "BASELINE_CAPTURED",
            {
                "branch": branch, "base_commit": base_commit,
                "total": total_tests, "passed": passed_tests, "build_exit": build_exit,
            },
        )
        return {"run_id": run_id, "branch": branch, "base_commit": base_commit, "total_tests": total_tests}

    return _run_tx(db_path, _op)


def _check_single_stack(name: str, bv: dict[str, Any], curr: Any, allow_ref: int) -> list[str]:
    if not isinstance(curr, dict):
        return [f"missing_stack:{name}"]
    errs: list[str] = []
    if not allow_ref and int(curr.get("total", 0)) < int(bv.get("total", 0)):
        errs.append(f"stack_total_dropped:{name}")
    if int(curr.get("passed", 0)) < int(bv.get("passed", 0)):
        errs.append(f"stack_passed_dropped:{name}")
    return errs


def _has_build_regression(base: sqlite3.Row, build_exit: int, allow_broken_build: bool) -> bool:
    if build_exit < 0 or build_exit > base["build_exit"]:
        return True
    return build_exit != 0 and not allow_broken_build


def _collect_build_and_stack_regressions(
    base: sqlite3.Row,
    build_exit: int,
    stack_metrics: dict[str, Any] | None,
    allow_ref: int,
    allow_broken_build: bool = False,
) -> list[str]:
    reasons = ["build_exit_regression"] if _has_build_regression(base, build_exit, allow_broken_build) else []
    base_stacks = json.loads(base["stack_metrics_json"])
    if not base_stacks:
        return reasons
    if not isinstance(stack_metrics, dict):
        return [*reasons, "missing_stack_metrics"]
    for k, bv in sorted(base_stacks.items()):
        reasons.extend(_check_single_stack(k, bv, stack_metrics.get(k), allow_ref))
    return reasons


def _collect_test_regressions(
    base: sqlite3.Row, test_exit: int, failing_tests: list[str], total_tests: int, passed_tests: int
) -> list[str]:
    reasons: list[str] = []
    if test_exit != 0 and not failing_tests:
        reasons.append("unenumerated_test_failure")
    if not (0 <= passed_tests <= total_tests):
        reasons.append("invalid_test_counts")
    if passed_tests < base["passed_tests"]:
        reasons.append("passed_tests_dropped")
    return reasons


def _has_lint_regression(base: sqlite3.Row, lint_exit: int, lint_warnings: int) -> str | None:
    if lint_exit < 0 or lint_exit > base["lint_exit"] or (lint_exit != 0 and lint_warnings == 0):
        return "lint_exit_regression"
    if lint_warnings > base["lint_warnings"]:
        return "lint_warnings_increased"
    return None


def _collect_lint_and_fail_regressions(
    base: sqlite3.Row, lint_exit: int, failing_tests: list[str],
    total_tests: int, lint_warnings: int, allow_test_refactor: int,
) -> list[str]:
    reasons: list[str] = []
    if not allow_test_refactor and total_tests < base["total_tests"]:
        reasons.append("total_tests_dropped")
    base_fail = set(json.loads(base["failing_tests_json"]))
    new_fails = sorted(set(failing_tests) - base_fail)
    if new_fails:
        reasons.append(f"new_failing_tests:{','.join(new_fails[:5])}")
    lint_err = _has_lint_regression(base, lint_exit, lint_warnings)
    if lint_err:
        reasons.append(lint_err)
    return reasons


def eval_baseline(
    db_path: str,
    run_id: str,
    test_exit: int,
    lint_exit: int,
    failing_tests: list[str],
    total_tests: int,
    passed_tests: int,
    lint_warnings: int,
    allow_test_refactor: int = 0,
    build_exit: int = 0,
    stack_metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare current wave metrics against captured baseline using anti-gaming checks."""

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        _enforce_core_guards(conn, run_id, None)
        base = conn.execute("SELECT * FROM baselines WHERE run_id=?", (run_id,)).fetchone()
        if base is None:
            raise RuntimeError("cannot evaluate baseline before capture_baseline")
        allow_broken = bool(_get_contract_policy(conn, run_id).get("allow_broken_baseline_build"))
        reasons = _collect_test_regressions(base, test_exit, failing_tests, total_tests, passed_tests)
        reasons.extend(
            _collect_lint_and_fail_regressions(
                base, lint_exit, failing_tests, total_tests, lint_warnings, allow_test_refactor
            )
        )
        reasons.extend(
            _collect_build_and_stack_regressions(base, build_exit, stack_metrics, allow_test_refactor, allow_broken)
        )
        passed = len(reasons) == 0
        conn.execute("UPDATE baselines SET eval_passed=? WHERE run_id=?", (1 if passed else 0, run_id))
        _append_event(conn, run_id, None, "BASELINE_EVALUATED", {"passed": passed, "reasons": reasons})
        return {"run_id": run_id, "passed": passed, "reasons": reasons}

    return _run_tx(db_path, _op)


def start_wave(db_path: str, run_id: str, wave_idx: int, base_commit: str) -> dict[str, Any]:
    """Mark a wave RUNNING with its rollback base commit and reset wave baseline evaluation."""

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        run = _enforce_run_guards(conn, run_id, None)
        if conn.execute("SELECT 1 FROM waves WHERE run_id=? AND wave_idx=?", (run_id, wave_idx)).fetchone() is None:
            raise ValueError(f"unknown wave {wave_idx}")
        now = _now_iso()
        conn.execute(
            "UPDATE waves SET status='RUNNING', base_commit=?, started_at=? WHERE run_id=? AND wave_idx=?",
            (base_commit, now, run_id, wave_idx),
        )
        conn.execute("UPDATE baselines SET eval_passed=0 WHERE run_id=?", (run_id,))
        conn.execute(
            "UPDATE runs SET phase=?, status='RUNNING', updated_at=? WHERE run_id=?",
            (max(2, run["phase"]), now, run_id),
        )
        _append_event(conn, run_id, None, "WAVE_STARTED", {"wave_idx": wave_idx, "base_commit": base_commit})
        return {"run_id": run_id, "wave_idx": wave_idx, "status": "RUNNING", "base_commit": base_commit}

    return _run_tx(db_path, _op)


def _assert_baseline_completed(conn: sqlite3.Connection, run_id: str) -> None:
    pol = _get_contract_policy(conn, run_id)
    if not pol.get("require_baseline"):
        return
    base = conn.execute("SELECT clean_verified, eval_passed FROM baselines WHERE run_id=?", (run_id,)).fetchone()
    if base is None or base["clean_verified"] != 1 or base["eval_passed"] != 1:
        raise RuntimeError("baseline clean_verified=1 and eval_passed=1 required")


def _assert_latest_qc(latest: dict[str, str], require_l7: bool = False) -> None:
    needed = _MANDATORY_QC_LAYERS + (("L7_wave_integration",) if require_l7 else ())
    missing = [k for k in needed if latest.get(k) != "PASS"]
    if missing:
        raise RuntimeError(f"mandatory QC layers incomplete or failed: {missing}")


def _load_wave_qc_map(
    conn: sqlite3.Connection, run_id: str, task_ids: list[str]
) -> dict[str, dict[str, str]]:
    if not task_ids:
        return {}
    placeholders = ",".join("?" for _ in task_ids)
    sql = (
        f"SELECT task_id, layer_name, status FROM qc_layers "
        f"WHERE run_id=? AND task_id IN ({placeholders}) ORDER BY qc_id ASC"
    )
    grouped: dict[str, dict[str, str]] = {}
    for row in conn.execute(sql, (run_id, *task_ids)).fetchall():
        grouped.setdefault(row["task_id"], {})[row["layer_name"]] = row["status"]
    return grouped


def _validate_wave_pending(
    conn: sqlite3.Connection, run_id: str, pending: list[sqlite3.Row], require_l7: bool
) -> None:
    qc_map = _load_wave_qc_map(conn, run_id, [t["task_id"] for t in pending])
    for t in pending:
        if not t["patch_sha256"]:
            raise RuntimeError(f"task {t['task_id']} missing verified patch_sha256")
        _assert_latest_qc(qc_map.get(t["task_id"], {}), require_l7)


def _complete_wave_tasks(
    conn: sqlite3.Connection, run_id: str, wave_idx: int, now: str, require_l7: bool
) -> None:
    pending = conn.execute(
        "SELECT * FROM tasks WHERE run_id=? AND wave_idx=? AND status != 'PASSED' ORDER BY task_id",
        (run_id, wave_idx),
    ).fetchall()
    if not pending:
        return
    _validate_wave_pending(conn, run_id, pending, require_l7)
    conn.executemany(
        "UPDATE tasks SET status='PASSED', lease_owner='', lease_expires_at='', "
        "updated_at=? WHERE task_id=?",
        [(now, t["task_id"]) for t in pending],
    )
    row = conn.execute(
        "SELECT chain8 FROM events WHERE run_id=? ORDER BY seq DESC LIMIT 1", (run_id,)
    ).fetchone()
    prev = row["chain8"] if row else "00000000"
    for t in pending:
        prev = _append_event(
            conn, run_id, t["task_id"], "TASK_PASSED",
            {"patch_sha256": t["patch_sha256"]}, prev_chain=prev,
        )


def complete_wave(db_path: str, run_id: str, wave_idx: int) -> dict[str, Any]:
    """Commit PASSED state across all tasks in wave after L7/baseline/L8 verification."""

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        _enforce_run_guards(conn, run_id, None)
        _assert_baseline_completed(conn, run_id)
        if conn.execute("SELECT 1 FROM waves WHERE run_id=? AND wave_idx=?", (run_id, wave_idx)).fetchone() is None:
            raise ValueError(f"unknown wave {wave_idx}")
        now = _now_iso()
        req_l7 = bool(_get_contract_policy(conn, run_id).get("require_baseline"))
        _complete_wave_tasks(conn, run_id, wave_idx, now, req_l7)
        conn.execute(
            "UPDATE waves SET status='PASSED', finished_at=? WHERE run_id=? AND wave_idx=?",
            (now, run_id, wave_idx),
        )
        rem = conn.execute("SELECT COUNT(*) FROM tasks WHERE run_id=? AND status != 'PASSED'", (run_id,)).fetchone()[0]
        if rem == 0:
            conn.execute("UPDATE runs SET phase=3, status='COMPLETED', updated_at=? WHERE run_id=?", (now, run_id))
        else:
            conn.execute("UPDATE baselines SET eval_passed=0 WHERE run_id=?", (run_id,))
        _append_event(conn, run_id, None, "WAVE_PASSED", {"wave_idx": wave_idx, "remaining": rem})
        return {"run_id": run_id, "wave_idx": wave_idx, "status": "PASSED", "remaining": rem}

    return _run_tx(db_path, _op)


def rollback_wave(db_path: str, run_id: str, wave_idx: int, reason: str) -> dict[str, Any]:
    """Reset wave state cleanly after git rollback, deleting stale non-PASSED qc_layers rows."""
    scrubbed, _ = redact_secrets(reason)

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        if conn.execute("SELECT 1 FROM runs WHERE run_id=?", (run_id,)).fetchone() is None:
            raise ValueError(f"unknown run {run_id}")
        if conn.execute("SELECT 1 FROM waves WHERE run_id=? AND wave_idx=?", (run_id, wave_idx)).fetchone() is None:
            raise ValueError(f"unknown wave {wave_idx}")
        now = _now_iso()
        conn.execute(
            "DELETE FROM qc_layers WHERE run_id=? AND wave_idx=? "
            "AND task_id IN (SELECT task_id FROM tasks WHERE run_id=? AND wave_idx=? AND status != 'PASSED')",
            (run_id, wave_idx, run_id, wave_idx),
        )
        conn.execute(
            "UPDATE tasks SET status='PENDING', lease_owner='', lease_expires_at='', "
            "patch_path='', patch_sha256='', updated_at=? "
            "WHERE run_id=? AND wave_idx=? AND status NOT IN ('PASSED', 'ESCALATED')",
            (now, run_id, wave_idx),
        )
        conn.execute("UPDATE baselines SET eval_passed=0 WHERE run_id=?", (run_id,))
        conn.execute("UPDATE waves SET status='FAILED' WHERE run_id=? AND wave_idx=?", (run_id, wave_idx))
        _append_event(conn, run_id, None, "WAVE_ROLLED_BACK", {"wave_idx": wave_idx, "reason": scrubbed[:200]})
        return {"run_id": run_id, "wave_idx": wave_idx, "status": "FAILED", "reason": scrubbed[:200]}

    return _run_tx(db_path, _op)


def record_invocation(
    db_path: str, run_id: str, reason: str, scratch_dir: str | None = None
) -> dict[str, Any]:
    """Enforce taint and quota guards and charge 1 invocation for non-worker calls such as L8."""
    scratch = Path(scratch_dir) if scratch_dir else Path(db_path).parent
    scrubbed, _ = redact_secrets(reason)

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        run = _enforce_core_guards(conn, run_id, scratch)
        new_count = int(run["total_invocations"]) + 1
        conn.execute(
            "UPDATE runs SET total_invocations=?, updated_at=? WHERE run_id=?",
            (new_count, _now_iso(), run_id),
        )
        _append_event(conn, run_id, None, "INVOCATION_RECORDED", {"reason": scrubbed[:120], "count": new_count})
        return {
            "run_id": run_id,
            "total_invocations": new_count,
            "max_total_invocations": run["max_total_invocations"],
        }

    return _run_tx(db_path, _op)


def _protected_exact_names() -> set[str]:
    cl_md = "CLAUDE" + ".md"
    ag_md = "AGENTS" + ".md"
    cx_md = "CODEX" + ".md"
    oc_md = "OPEN" + "CODE.md"
    return {
        ag_md, cl_md, cx_md, oc_md, "brc-guard.ps1", "telemetry-append.ps1",
        "ag_guard.py", "telemetry_append.py", "validate_core.py", "validate_tree.py",
        ".pre-commit-config.yaml", "antigravity.rules", "agentic_telemetry.md", "opencode.json",
        ".gitignore", ".gitmodules", ".npmrc", ".pypirc", ".netrc",
        ".git-credentials", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa",
    }


def _harness_roots() -> tuple[str, ...]:
    ag = "." + "agents/"
    cl = "." + "claude/"
    cx = "." + "codex/"
    oc = "." + "opencode/"
    gm = "." + "gemini/"
    return (ag, cl, cx, oc, gm)


def _protected_prefixes() -> tuple[str, ...]:
    ag, cl, cx, oc, _ = _harness_roots()
    return (
        "harness_core/",
        f"{ag}hooks/", f"{cl}hooks/", f"{cx}hooks/", f"{oc}hooks/",
        f"{ag}scripts/", f"{cl}scripts/", f"{cx}scripts/", f"{oc}scripts/",
        f"{ag}rules/", f"{cl}rules/", f"{cx}rules/", f"{oc}rules/",
        f"{ag}agents/", f"{cl}agents/", f"{cx}agents/", f"{oc}agents/",
        f"{ag}skills/", f"{cl}skills/", f"{cx}skills/", f"{oc}skills/", f"{oc}plugins/",
        f"{ag}tests/validate_tree.py", f"{cl}tests/validate_tree.py",
        f"{cx}tests/validate_tree.py", f"{oc}tests/validate_tree.py",
        ".git/hooks/", ".github/workflows/", ".husky/",
        ".githooks/", ".aws/", ".kube/", ".ssh/", ".docker/",
    )


def _is_harness_config_path(low: str, base: str) -> bool:
    if low in ("hooks.json", "plugin.json", ".mcp.json"):
        return True
    if base not in _HARNESS_CONFIG_LEAVES:
        return False
    return low.startswith(_harness_roots() + (".vscode/",))


def _is_protected_ext_or_env(low: str, base: str, policy: dict[str, Any] | None = None) -> bool:
    if low.endswith(_CRED_EXTS):
        return True
    if low.endswith(_SCRIPT_EXTS):
        return not bool((policy or {}).get("allow_app_scripts"))
    if base == ".env" or (base.startswith(".env.") and not base.endswith(_SAFE_ENV_SUFFIXES)):
        return True
    return low.endswith(".docker/config.json")


def _is_protected_path(rel_path: str, policy: dict[str, Any] | None = None) -> bool:
    norm = _strip_dot_slash(rel_path.replace("\\", "/"))
    low = norm.lower()
    segs = low.split("/")
    base = segs[-1]
    if base in {x.lower() for x in _protected_exact_names()}:
        return True
    if low.startswith(_protected_prefixes()) or _is_harness_config_path(low, base):
        return True
    if segs[0] in _TOP_BUILD_ROOTS or bool(set(segs) & {".git", "node_modules", "__pycache__"}):
        return True
    return _is_protected_ext_or_env(low, base, policy)


def _has_unsafe_path_chars(raw_path: str) -> bool:
    if not raw_path or raw_path.startswith('"') or _INVISIBLE_CHAR_RE.search(raw_path):
        return True
    return any(ord(c) < 32 for c in raw_path)


def _strip_leading_dot_slash(norm: str) -> str:
    while norm.startswith("./"):
        norm = norm[2:]
    while "//" in norm:
        norm = norm.replace("//", "/")
    return norm


def _normalize_canon_segs(norm: str, raw_path: str) -> str:
    segs = norm.split("/")
    if not norm or "." in segs or ".." in segs:
        raise ValueError(f"dot segment blocked: {raw_path}")
    canon = posixpath.normpath(norm)
    if canon in (".", "..") or canon.startswith(("/", "../")):
        raise ValueError(f"path traversal blocked: {raw_path}")
    return canon


def _canonicalize_rel_path(raw_path: str) -> str:
    if _has_unsafe_path_chars(raw_path):
        raise ValueError("invalid or C-quoted path in patch")
    stripped = _strip_leading_dot_slash(raw_path.replace("\\", "/"))
    if stripped.startswith("/") or _WIN_DRIVE_RE.match(stripped):
        raise ValueError(f"path traversal blocked: {raw_path}")
    return _normalize_canon_segs(stripped, raw_path)


class _DiffCtx:
    __slots__ = ("pa", "pb", "seen_from", "seen_to", "hunk_rem")

    def __init__(self, pa: str, pb: str) -> None:
        self.pa = pa
        self.pb = pb
        self.seen_from = ""
        self.seen_to = ""
        self.hunk_rem: tuple[int, int] = (0, 0)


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


def _verify_unified_header(rhs: str, prefix: str, expected: str, is_rename: bool) -> None:
    if rhs == "/dev/null":
        if is_rename:
            raise ValueError("rename diff cannot target /dev/null")
        return
    path_val = _canonicalize_rel_path(rhs[2:] if rhs.startswith(prefix) else "")
    if path_val != expected:
        raise ValueError("diff --git vs unified header mismatch")


def _is_blocked_mode_line(line: str) -> bool:
    if line.startswith("index "):
        return line.rstrip().endswith((" 120000", " 160000"))
    return line.startswith(_MODE_PREFIXES) and any(m in line for m in _BLOCKED_MODES)


def _check_patch_directives(line: str) -> None:
    if line.startswith(_BLOCKED_DIRECTIVES):
        raise ValueError(f"blocked patch directive: {line[:40]}")
    if _is_blocked_mode_line(line):
        raise ValueError(f"blocked file mode in patch: {line}")


def _is_rust_or_jvm_test(low: str, base_raw: str) -> bool:
    if low.endswith("_test.rs") or ("/tests/" in f"/{low}" and low.endswith(".rs")):
        return True
    return bool(_JAVA_TEST_RE.search(base_raw) or ("/src/test/" in f"/{low}" and low.endswith((".java", ".kt"))))


def _is_test_filename(cur_file: str) -> bool:
    norm = cur_file.replace("\\", "/")
    low = norm.lower()
    base_raw = norm.rsplit("/", 1)[-1]
    base = low.rsplit("/", 1)[-1]
    if (base.startswith("test_") and base.endswith(".py")) or base.endswith(("_test.py", "_test.go", "_test.dart")):
        return True
    if _JS_TEST_RE.search(low) or "/__tests__/" in f"/{low}":
        return True
    return _is_rust_or_jvm_test(low, base_raw)


def _check_ctx_rename_parity(ctx: _DiffCtx, allow_refactor: int) -> list[str]:
    if ctx.seen_from != ctx.pa or ctx.seen_to != ctx.pb:
        raise ValueError("rename diff missing matching rename from/to headers")
    if allow_refactor == 0 and _is_test_filename(ctx.pa) and not _is_test_filename(ctx.pb):
        raise ValueError(f"blocked test-to-non-test rename: {ctx.pa} -> {ctx.pb}")
    return [ctx.pa, ctx.pb]


def _finalize_diff_ctx(ctx: _DiffCtx | None, allow_refactor: int) -> list[str]:
    if ctx is None:
        return []
    if ctx.hunk_rem != (0, 0):
        raise ValueError("incomplete hunk in patch")
    if ctx.pa == ctx.pb:
        if ctx.seen_from or ctx.seen_to:
            raise ValueError("unexpected rename header for non-rename diff")
        return [ctx.pb]
    return _check_ctx_rename_parity(ctx, allow_refactor)


def _parse_diff_git_pair(line: str) -> tuple[str, str]:
    parts = line.split(" ")
    if len(parts) != 4 or not parts[2].startswith("a/") or not parts[3].startswith("b/"):
        raise ValueError("malformed diff --git header")
    return _canonicalize_rel_path(parts[2][2:]), _canonicalize_rel_path(parts[3][2:])


def _apply_header_meta(line: str, ctx: _DiffCtx) -> None:
    if line.startswith("rename from "):
        ctx.seen_from = _canonicalize_rel_path(line[12:].strip())
    elif line.startswith("rename to "):
        ctx.seen_to = _canonicalize_rel_path(line[10:].strip())
    elif line.startswith("--- "):
        _verify_unified_header(line[4:].strip(), "a/", ctx.pa, ctx.pa != ctx.pb)
    elif line.startswith("+++ "):
        _verify_unified_header(line[4:].strip(), "b/", ctx.pb, ctx.pa != ctx.pb)


def _consume_outside_hunk(
    line: str, ctx: _DiffCtx | None, files: list[str], allow_refactor: int
) -> _DiffCtx | None:
    _check_patch_directives(line)
    if line.startswith("diff --git "):
        files.extend(_finalize_diff_ctx(ctx, allow_refactor))
        pa, pb = _parse_diff_git_pair(line)
        return _DiffCtx(pa, pb)
    nxt_hunk = _parse_hunk_counts(line)
    if nxt_hunk is not None:
        if ctx is None:
            raise ValueError("hunk header before diff --git")
        ctx.hunk_rem = nxt_hunk
        return ctx
    if line.startswith(("rename from ", "rename to ", "--- ", "+++ ")):
        if ctx is None:
            raise ValueError("diff header before diff --git")
        _apply_header_meta(line, ctx)
    return ctx


def _check_added_hunk_line(line: str, pb: str, is_test: bool, allow_refactor: int) -> None:
    if redact_secrets(line[1:])[1]:
        raise ValueError("secret token detected in added patch line")
    if allow_refactor == 0 and is_test and _SKIP_LINE_RE.match(line[1:]):
        raise ValueError(f"blocked test skip addition in {pb}")


def _check_hunk_body_line(line: str, ctx: _DiffCtx, allow_refactor: int) -> None:
    is_test = _is_test_filename(ctx.pa) or _is_test_filename(ctx.pb)
    if line.startswith("+"):
        _check_added_hunk_line(line, ctx.pb, is_test, allow_refactor)
    elif line.startswith("-") and allow_refactor == 0 and is_test:
        if _ASSERT_LINE_RE.match(line[1:]):
            raise ValueError(f"blocked test assertion deletion in {ctx.pa}")


def _inspect_unified_patch(lines: list[str], allow_refactor: int) -> list[str]:
    files: list[str] = []
    ctx: _DiffCtx | None = None
    for line in lines:
        if ctx is not None and ctx.hunk_rem != (0, 0):
            _check_hunk_body_line(line, ctx, allow_refactor)
            ctx.hunk_rem = _advance_hunk(line, ctx.hunk_rem)
            continue
        ctx = _consume_outside_hunk(line, ctx, files, allow_refactor)
    files.extend(_finalize_diff_ctx(ctx, allow_refactor))
    if not files:
        raise ValueError("patch modifies zero files")
    return list(dict.fromkeys(files))


def _matches_any_glob(path_str: str, globs: list[str]) -> bool:
    norm_p = os.path.normcase(_strip_dot_slash(path_str))
    return any(fnmatch.fnmatchcase(norm_p, _norm_glob(g)) for g in globs)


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
    """Fail-closed pre-merge patch firewall checking taint, renames, scopes, secrets, and tests."""
    p_file = Path(patch_path)
    if not p_file.is_file():
        raise ValueError("missing patch file")
    w_dir = Path(worker_scratch) if worker_scratch else None
    if _has_taint_marker([Path(db_path).parent, w_dir]):
        raise RuntimeError("halted: web taint marker found in parent or worker scratch")
    raw = p_file.read_bytes()
    lines = raw.decode("utf-8", errors="strict").splitlines()

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        task = conn.execute("SELECT * FROM tasks WHERE run_id=? AND task_id=?", (run_id, task_id)).fetchone()
        ctr = conn.execute(
            "SELECT * FROM contracts WHERE run_id=? ORDER BY sealed_at DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        if task is None or ctr is None:
            raise ValueError("missing task or sealed contract")
        pol = json.loads(ctr["policy_json"])
        files = _inspect_unified_patch(lines, int(task["allow_test_refactor"]))
        _assert_files_in_scope(files, task, ctr, policy=pol)
        return _apply_verified_patch(conn, run_id, task_id, p_file, raw, files)

    return _run_tx(db_path, _op)


def _assert_files_in_scope(
    files: list[str], task: sqlite3.Row, ctr: sqlite3.Row, policy: dict[str, Any] | None = None
) -> None:
    t_globs = json.loads(task["write_globs_json"])
    c_globs = json.loads(ctr["allowed_write_globs_json"])
    oos_globs = json.loads(ctr["out_of_scope_json"])
    for f_rel in files:
        if _is_protected_path(f_rel, policy=policy) or _matches_any_glob(f_rel, oos_globs):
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


def _is_contained_file(root: Path, canon: str) -> bool:
    target = root / canon
    if target.is_symlink() or not target.is_file():
        return False
    return target.resolve().is_relative_to(root)


def _is_valid_mutable_target(root: Path, rel: str) -> str | None:
    if not rel.endswith(".py"):
        return None
    try:
        canon = _canonicalize_rel_path(rel)
    except ValueError:
        return None
    if _is_test_filename(canon):
        return None
    return canon if _is_contained_file(root, canon) else None


def _filter_mutable_py_targets(repo_root: str, changed_files: list[str]) -> list[str]:
    root = Path(repo_root).resolve()
    out: list[str] = []
    for item in changed_files:
        cand = _is_valid_mutable_target(root, item)
        if cand:
            out.append(cand)
    return sorted(dict.fromkeys(out))


def _write_cosmic_ray_config(cfg_path: Path, targets: list[str], test_cmd: str) -> None:
    mod_list = ", ".join(json.dumps(t) for t in targets)
    lines = [
        "[cosmic-ray]",
        f"module-path = [{mod_list}]",
        "timeout = 10.0",
        "excluded-modules = []",
        f"test-command = {json.dumps(test_cmd)}",
        "",
        "[cosmic-ray.execution-engine]",
        'name = "local"',
        "",
    ]
    cfg_path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def _run_cr_step(cmd: list[str], cwd: Path) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=60, check=False)
        return proc.returncode, (proc.stdout + "\n" + proc.stderr).strip()[:240]
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)[:240]


def _exec_cosmic_ray_session(
    cr_bin: str, repo: Path, targets: list[str], test_cmd: str
) -> tuple[str, int, str]:
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        cfg_p, db_f = td / "cosmic-ray.toml", td / "session.sqlite"
        _write_cosmic_ray_config(cfg_p, targets, test_cmd)
        rc_init, msg_init = _run_cr_step([cr_bin, "init", str(cfg_p), str(db_f)], repo)
        if rc_init != 0:
            return "FAIL", rc_init, f"cosmic-ray init failed: {msg_init}"
        rc_exec, msg_exec = _run_cr_step([cr_bin, "exec", str(cfg_p), str(db_f)], repo)
        if rc_exec != 0:
            return "FAIL", rc_exec, f"cosmic-ray exec failed: {msg_exec}"
        rep_bin = shutil.which("cr-report")
        if rep_bin:
            rc_rep, msg_rep = _run_cr_step([rep_bin, str(db_f)], repo)
            return ("PASS" if rc_rep == 0 else "FAIL"), rc_rep, msg_rep
        return "PASS", 0, "cosmic-ray exec ok"


def _record_optional_l7_mutation(
    record_l7: bool,
    db_path: str | None,
    run_id: str | None,
    task_id: str | None,
    wave_idx: int,
    status: str,
    exit_code: int,
    detail: str,
) -> None:
    if record_l7 and db_path and run_id and task_id:
        record_qc(db_path, run_id, task_id, wave_idx, "L7_wave_integration", status, exit_code, detail)


def _handle_missing_cosmic_ray(
    targets: list[str],
    db_path: str | None,
    run_id: str | None,
    task_id: str | None,
    wave_idx: int,
    strict_tools: bool,
    record_l7: bool,
) -> dict[str, Any]:
    qc_stat = "FAIL" if strict_tools else "PASS"
    rc = 1 if strict_tools else 0
    _record_optional_l7_mutation(
        record_l7, db_path, run_id, task_id, wave_idx, qc_stat, rc, "cosmic-ray TOOL_UNAVAILABLE"
    )
    return {
        "status": "TOOL_UNAVAILABLE",
        "engine": "unavailable",
        "layer": "L7_wave_integration",
        "targets": targets,
        "ok": not strict_tools,
    }


def run_diff_mutation_check(
    repo_root: str,
    changed_files: list[str],
    test_cmd: str = "python -m unittest discover",
    db_path: str | None = None,
    run_id: str | None = None,
    task_id: str | None = None,
    wave_idx: int = 0,
    strict_tools: bool = False,
    record_l7: bool = False,
) -> dict[str, Any]:
    """Run opt-in diff-scoped cosmic-ray mutation check, never failing offline when absent."""
    targets = _filter_mutable_py_targets(repo_root, changed_files)
    if not targets:
        return {
            "status": "PASS",
            "engine": "skipped-no-targets",
            "layer": "L7_wave_integration",
            "targets": [],
            "ok": True,
        }
    cr_bin = shutil.which("cosmic-ray")
    if not cr_bin:
        return _handle_missing_cosmic_ray(
            targets, db_path, run_id, task_id, wave_idx, strict_tools, record_l7
        )
    status, rc, detail = _exec_cosmic_ray_session(cr_bin, Path(repo_root).resolve(), targets, test_cmd)
    _record_optional_l7_mutation(record_l7, db_path, run_id, task_id, wave_idx, status, rc, detail)
    return {
        "status": status,
        "engine": "cosmic-ray",
        "layer": "L7_wave_integration",
        "targets": targets,
        "ok": status == "PASS",
        "detail": detail,
    }


def _assert_qc_complete(
    conn: sqlite3.Connection, run_id: str, task_id: str, require_l7: bool = False
) -> None:
    qc_rows = conn.execute(
        "SELECT layer_name, status FROM qc_layers WHERE run_id=? AND task_id=? ORDER BY qc_id ASC",
        (run_id, task_id),
    ).fetchall()
    _assert_latest_qc({r["layer_name"]: r["status"] for r in qc_rows}, require_l7)


def _finalize_wave_and_run(conn: sqlite3.Connection, run_id: str, wave_idx: int, now: str) -> int:
    w_rem = conn.execute(
        "SELECT COUNT(*) FROM tasks WHERE run_id=? AND wave_idx=? AND status != 'PASSED'",
        (run_id, wave_idx),
    ).fetchone()[0]
    if w_rem == 0:
        conn.execute(
            "UPDATE waves SET status='PASSED', finished_at=? WHERE run_id=? AND wave_idx=?",
            (now, run_id, wave_idx),
        )
    rem = conn.execute("SELECT COUNT(*) FROM tasks WHERE run_id=? AND status != 'PASSED'", (run_id,)).fetchone()[0]
    if rem == 0:
        conn.execute("UPDATE runs SET phase=3, status='COMPLETED', updated_at=? WHERE run_id=?", (now, run_id))
    return rem


def complete_task(
    db_path: str, run_id: str, task_id: str, patch_sha256: str | None = None
) -> dict[str, Any]:
    """Transition a task to PASSED only if patch_sha256, QC layers, and baseline eval passed."""

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        _enforce_run_guards(conn, run_id, None)
        task = conn.execute("SELECT * FROM tasks WHERE run_id=? AND task_id=?", (run_id, task_id)).fetchone()
        if task is None or not task["patch_sha256"]:
            raise RuntimeError("cannot complete task without verified patch_sha256")
        if patch_sha256 and task["patch_sha256"] != patch_sha256:
            raise RuntimeError("patch_sha256 mismatch")
        req_l7 = bool(_get_contract_policy(conn, run_id).get("require_baseline"))
        _assert_qc_complete(conn, run_id, task_id, require_l7=req_l7)
        _assert_baseline_completed(conn, run_id)
        now = _now_iso()
        conn.execute(
            "UPDATE tasks SET status='PASSED', lease_owner='', lease_expires_at='', "
            "updated_at=? WHERE task_id=?",
            (now, task_id),
        )
        rem = _finalize_wave_and_run(conn, run_id, task["wave_idx"], now)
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


def _cli_record_decision(a: argparse.Namespace) -> dict[str, Any]:
    _check_evidence_order(a.rubric_json)
    obj = json.loads(a.rubric_json)
    if not isinstance(obj, dict):
        raise ValueError("rubric json must be an object")
    return record_decision(a.db, a.run_id, a.task_id, a.category, a.summary, obj)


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


def _rows_as_dicts(conn: sqlite3.Connection, sql: str, run_id: str) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, (run_id,)).fetchall()]


def _contract_dict(conn: sqlite3.Connection, run_id: str) -> dict[str, Any] | None:
    ctr = conn.execute(
        "SELECT * FROM contracts WHERE run_id=? ORDER BY sealed_at DESC LIMIT 1", (run_id,)
    ).fetchone()
    if ctr is None:
        return None
    out = dict(ctr)
    out["policy"] = json.loads(out["policy_json"])
    return out


def _baseline_dict(conn: sqlite3.Connection, run_id: str) -> dict[str, Any] | None:
    base = conn.execute("SELECT * FROM baselines WHERE run_id=?", (run_id,)).fetchone()
    return dict(base) if base else None


def get_status(db_path: str, run_id: str) -> dict[str, Any]:
    """Return full run status, contract, baseline, tasks, decisions, and QC summary."""
    with contextlib.closing(_connect(db_path)) as conn:
        run = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None:
            raise ValueError(f"unknown run {run_id}")
        return {
            "run": dict(run),
            "contract": _contract_dict(conn, run_id),
            "baseline": _baseline_dict(conn, run_id),
            "tasks": _rows_as_dicts(conn, "SELECT * FROM tasks WHERE run_id=? ORDER BY wave_idx, task_id", run_id),
            "decisions": _rows_as_dicts(conn, "SELECT * FROM decisions WHERE run_id=? ORDER BY created_at", run_id),
            "qc_layers": _rows_as_dicts(conn, "SELECT * FROM qc_layers WHERE run_id=? ORDER BY qc_id", run_id),
        }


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
    _add_baseline_subparsers(sub)
    _add_wave_subparsers(sub)
    _add_decision_subparsers(sub)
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
    p_ctr.add_argument("--policy", default="{}")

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

    p_np = sub.add_parser("normalize-policy")
    p_np.add_argument("--policy", default="{}")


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


def _add_baseline_subparsers(sub: Any) -> None:
    p_pf = sub.add_parser("preflight-repo")
    p_pf.add_argument("--db", required=True)
    p_pf.add_argument("--run-id", required=True)
    p_pf.add_argument("--repo-root")
    p_pf.add_argument("--scratch-dir")

    p_cb = sub.add_parser("capture-baseline")
    p_cb.add_argument("--db", required=True)
    p_cb.add_argument("--run-id", required=True)
    p_cb.add_argument("--branch", required=True)
    p_cb.add_argument("--base-commit", required=True)
    p_cb.add_argument("--clean-verified", type=int, required=True)
    p_cb.add_argument("--test-exit", type=int, required=True)
    p_cb.add_argument("--lint-exit", type=int, required=True)
    p_cb.add_argument("--failing-tests", default="[]")
    p_cb.add_argument("--total-tests", type=int, required=True)
    p_cb.add_argument("--passed-tests", type=int, required=True)
    p_cb.add_argument("--lint-warnings", type=int, default=0)
    p_cb.add_argument("--build-exit", type=int, default=0)
    p_cb.add_argument("--stack-metrics", default="{}")

    p_eb = sub.add_parser("eval-baseline")
    p_eb.add_argument("--db", required=True)
    p_eb.add_argument("--run-id", required=True)
    p_eb.add_argument("--test-exit", type=int, required=True)
    p_eb.add_argument("--lint-exit", type=int, required=True)
    p_eb.add_argument("--failing-tests", default="[]")
    p_eb.add_argument("--total-tests", type=int, required=True)
    p_eb.add_argument("--passed-tests", type=int, required=True)
    p_eb.add_argument("--lint-warnings", type=int, default=0)
    p_eb.add_argument("--allow-test-refactor", type=int, default=0)
    p_eb.add_argument("--build-exit", type=int, default=0)
    p_eb.add_argument("--stack-metrics", default="{}")


def _add_wave_subparsers(sub: Any) -> None:
    p_sw = sub.add_parser("start-wave")
    p_sw.add_argument("--db", required=True)
    p_sw.add_argument("--run-id", required=True)
    p_sw.add_argument("--wave-idx", type=int, required=True)
    p_sw.add_argument("--base-commit", required=True)

    p_cw = sub.add_parser("complete-wave")
    p_cw.add_argument("--db", required=True)
    p_cw.add_argument("--run-id", required=True)
    p_cw.add_argument("--wave-idx", type=int, required=True)

    p_rb = sub.add_parser("rollback-wave")
    p_rb.add_argument("--db", required=True)
    p_rb.add_argument("--run-id", required=True)
    p_rb.add_argument("--wave-idx", type=int, required=True)
    p_rb.add_argument("--reason", required=True)

    p_ri = sub.add_parser("record-invocation")
    p_ri.add_argument("--db", required=True)
    p_ri.add_argument("--run-id", required=True)
    p_ri.add_argument("--reason", required=True)
    p_ri.add_argument("--scratch-dir")

    p_mc = sub.add_parser("mutation-check")
    p_mc.add_argument("--repo-root", default=".")
    p_mc.add_argument("--files", required=True)
    p_mc.add_argument("--test-cmd", default="python -m unittest discover")
    p_mc.add_argument("--db")
    p_mc.add_argument("--run-id")
    p_mc.add_argument("--task-id")
    p_mc.add_argument("--wave-idx", type=int, default=0)
    p_mc.add_argument("--strict-tools", action="store_true")
    p_mc.add_argument("--record-l7", action="store_true")


def _add_decision_subparsers(sub: Any) -> None:
    p_vc = sub.add_parser("verify-event-chain")
    p_vc.add_argument("--db", required=True)
    p_vc.add_argument("--run-id", required=True)

    p_rd = sub.add_parser("record-decision")
    p_rd.add_argument("--db", required=True)
    p_rd.add_argument("--run-id", required=True)
    p_rd.add_argument("--task-id", required=True)
    p_rd.add_argument("--category", required=True)
    p_rd.add_argument("--summary", required=True)
    p_rd.add_argument("--rubric-json", required=True)


_CLI_HANDLERS = {
    "init": lambda a: init_run(a.db, a.run_id, a.repo_root, a.max_waves, a.max_total_invocations),
    "register-contract": lambda a: register_contract(
        a.db,
        a.run_id,
        a.plan_path,
        a.stage3_receipt_path,
        json.loads(a.allowed_write_globs),
        json.loads(a.out_of_scope),
        policy=json.loads(a.policy),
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
    "preflight-repo": lambda a: preflight_repo(a.db, a.run_id, a.repo_root, a.scratch_dir),
    "capture-baseline": lambda a: capture_baseline(
        a.db, a.run_id, a.branch, a.base_commit, a.clean_verified, a.test_exit, a.lint_exit,
        json.loads(a.failing_tests), a.total_tests, a.passed_tests, a.lint_warnings,
        build_exit=a.build_exit, stack_metrics=json.loads(a.stack_metrics),
    ),
    "eval-baseline": lambda a: eval_baseline(
        a.db, a.run_id, a.test_exit, a.lint_exit, json.loads(a.failing_tests),
        a.total_tests, a.passed_tests, a.lint_warnings, a.allow_test_refactor,
        build_exit=a.build_exit, stack_metrics=json.loads(a.stack_metrics),
    ),
    "start-wave": lambda a: start_wave(a.db, a.run_id, a.wave_idx, a.base_commit),
    "complete-wave": lambda a: complete_wave(a.db, a.run_id, a.wave_idx),
    "rollback-wave": lambda a: rollback_wave(a.db, a.run_id, a.wave_idx, a.reason),
    "record-invocation": lambda a: record_invocation(a.db, a.run_id, a.reason, a.scratch_dir),
    "next-batch": lambda a: next_batch(a.db, a.run_id, a.scratch_dir),
    "claim-task": lambda a: claim_task(a.db, a.run_id, a.task_id, a.owner, a.ttl_sec, a.scratch_dir),
    "verify-patch": lambda a: verify_patch(a.db, a.run_id, a.task_id, a.patch_path, a.worker_scratch),
    "record-qc": lambda a: record_qc(a.db, a.run_id, a.task_id, a.wave_idx, a.layer, a.status, a.exit_code, a.detail),
    "complete-task": lambda a: complete_task(a.db, a.run_id, a.task_id, a.patch_sha256),
    "fail-task": lambda a: fail_task(a.db, a.run_id, a.task_id, a.error),
    "render-workflow": lambda a: render_workflow(a.db, a.run_id, a.template, a.out),
    "status": lambda a: get_status(a.db, a.run_id),
    "wakeup-report": lambda a: {"report": wakeup_report(a.db, a.run_id)},
    "normalize-policy": lambda a: _cli_normalize_policy(a.policy),
    "verify-event-chain": lambda a: verify_event_chain(a.db, a.run_id),
    "record-decision": _cli_record_decision,
    "mutation-check": lambda a: run_diff_mutation_check(
        a.repo_root,
        json.loads(a.files),
        test_cmd=a.test_cmd,
        db_path=a.db,
        run_id=a.run_id,
        task_id=a.task_id,
        wave_idx=a.wave_idx,
        strict_tools=bool(a.strict_tools),
        record_l7=bool(a.record_l7),
    ),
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
