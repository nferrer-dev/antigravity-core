"""Cross-platform locked SHA-256 hash-chained causal telemetry appender.

Pure Python 3.11+ stdlib (`python -S` compatible, zero third-party imports).
Supports `--harness antigravity|claude|codex` Stop/SubagentStop lifecycle hooks.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path

_REDACTED = "[REDACTED]"
_AUTH_SCHEME_WORD_PAT = (
    r"(?:bearer|basic|token|api[_-]?key|apikey|digest|oauth|bot|ssws|splunk|sharedkey|negotiate|pat|hoba|mutual|vapid)"
)
_QUOTED_SCHEME_RE = re.compile(rf"^({_AUTH_SCHEME_WORD_PAT}[ \t]+)(.+)$", re.IGNORECASE)
_ALREADY_REDACTED_RE = re.compile(
    rf"^(?:{_AUTH_SCHEME_WORD_PAT}[ \t]+)?\[REDACTED(?::sha256:[0-9a-f]{{8}})?\]$",
    re.IGNORECASE,
)
_PEM_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]{0,32}PRIVATE KEY-----"
    r"(?:(?!-----END)[^\r\n]*\r?\n){0,128}[^\r\n]*?-----END [A-Z0-9 ]{0,32}PRIVATE KEY-----"
)
_PEM_HEADER_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]{0,32}PRIVATE KEY-----"
    r"(?:[ \t]+[A-Za-z0-9+/=]{16,}"
    r"|(?:[ \t]*\r?\n)+[ \t]*(?:(?:Proc-Type|DEK-Info):[^\r\n]*|[A-Za-z0-9+/=]{4,}(?=[ \t]*(?:\r?\n|$))))*"
)
_URL_USERINFO_RE = re.compile(
    r"(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]{0,23}://)"
    r"(?:[^\s/'\"<>?#,\[\]:@]+:[^\s/'\"<>?#,\[\]]*|:[^\s/'\"<>?#,\[\]]+)@"
)
_KEY_BOUNDARY = r"(?<![A-Za-z0-9_.-])"
_SECRET_CORE_SUFFIX = r"(?:api[_-]?key|apikey|token|secret|password|passwd|pwd|auth|key|sig|signature|credential)"
_SECRET_KEY_STEM = (
    rf"(?:(?:[A-Za-z0-9_.-]{{0,40}}[_.-])?(?:{_SECRET_CORE_SUFFIX}|authorization)"
    r"|[A-Za-z0-9_.-]{0,40}(?:api[_-]?key|apikey|token|secret|password|passwd))"
)
_SECRET_COLON_STEM = (
    rf"(?:(?:[A-Za-z0-9_.-]{{0,40}}[_.-])?{_SECRET_CORE_SUFFIX}"
    r"|[A-Za-z0-9_.-]{0,40}(?:api[_-]?key|apikey|token|secret|password|passwd))"
)
_VAL_QUOTES = r"\"([^\"\r\n]+)\"|'([^'\r\n]+)'|\\\"([^\"\r\n]+)\\\"|\\'([^'\r\n]+)\\'"
_UNQUOTED_SCHEME = rf"({_AUTH_SCHEME_WORD_PAT}[ \t]+)?"
_UNQUOTED_VAL_BODY = r"(?:(?!\\[\"'])[^\s'\"&;,)<>}])+"
_UNQUOTED_QUERY_BODY = r"(?:(?!\\[\"'])[^\s'\"&;#,)<>}])+"
_KV_VAL_PAT = rf"(?:{_VAL_QUOTES}|{_UNQUOTED_SCHEME}({_UNQUOTED_VAL_BODY}))"
_QUERY_VAL_PAT = rf"(?:{_VAL_QUOTES}|{_UNQUOTED_SCHEME}({_UNQUOTED_QUERY_BODY}))"
_CLI_VAL_PAT = rf"(?:{_VAL_QUOTES}|{_UNQUOTED_SCHEME}(?!-)({_UNQUOTED_VAL_BODY}))"
_QUERY_SECRET_RE = re.compile(
    rf"(?i)([?&](?:\\?[\"']|--?)?(?:{_SECRET_KEY_STEM})(?:\\?[\"'])?[ \t]*(?<![!<>])=(?!=)[ \t]*)"
    + _QUERY_VAL_PAT
)
_AUTH_HEADER_RE = re.compile(
    rf"(?i){_KEY_BOUNDARY}"
    r"((?:\\?[\"'])?(?:proxy-)?authorization(?:\\?[\"'])?[ \t]*:[ \t]*)"
    + _KV_VAL_PAT
)
_BEARER_RE = re.compile(
    r"\b([Bb][Ee][Aa][Rr][Ee][Rr])([ \t]+)"
    r"(?=(?:[A-Za-z0-9._~+/=-]{16,}(?![A-Za-z0-9._~+/=-])|[A-Za-z]*[0-9._~+/=-]|[A-Za-z][a-z]*[A-Z]))"
    r"([A-Za-z0-9._~+/=-]{6,})"
)
_BASIC_RE = re.compile(
    r"\b([Bb][Aa][Ss][Ii][Cc])([ \t]+)"
    r"(?=(?:[A-Za-z]*[0-9+/=]|(?=[A-Za-z]{8,}(?![A-Za-z0-9+/=]))(?=[A-Za-z]*[a-z])[A-Za-z]+[A-Z]"
    r"|[A-Z]{12,}(?![A-Za-z0-9+/=])))"
    r"([A-Za-z0-9+/][A-Za-z0-9+/=]{3,})"
)
_GITHUB_TOKEN_RE = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{16,}|github_pat_[A-Za-z0-9_]{16,})\b")
_AWS_KEY_RE = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
_SK_KEY_RE = re.compile(
    r"\bsk-(?:(?:ant|proj|svcacct|live|admin|test|org)-[A-Za-z0-9_-]{12,}|[A-Za-z0-9_-]{20,})\b"
)
_SLACK_TOKEN_RE = re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\b")
_OTHER_VENDOR_TOKEN_RE = re.compile(
    r"\b(?:AIzaSy[A-Za-z0-9_-]{33}|GOCSPX-[A-Za-z0-9_-]{20,}|(?:sk|rk)_live_[0-9A-Za-z]{20,}"
    r"|hf_[A-Za-z0-9]{30,}|npm_[A-Za-z0-9]{36}|pypi-AgEIcHlwaS5vcmc[A-Za-z0-9_-]{40,}"
    r"|SG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}|tvly-[A-Za-z0-9_-]{20,}|fc-[a-f0-9]{32})\b"
)
_KV_EQ_RE = re.compile(
    rf"(?i)(?<![A-Za-z0-9_.?&-])"
    rf"((?:\\?[\"']|--?)?(?:{_SECRET_KEY_STEM})(?:\\?[\"'])?[ \t]*(?<![!<>])=(?!=)[ \t]*)"
    + _KV_VAL_PAT
)
_KV_COLON_RE = re.compile(
    rf"(?i){_KEY_BOUNDARY}"
    rf"((?:\\?[\"']|--?)?(?:{_SECRET_COLON_STEM})(?:\\?[\"'])?[ \t]*:(?!//)[ \t]*)"
    + _KV_VAL_PAT
)
_CLI_FLAG_RE = re.compile(rf"(?i)((?:^|[\s;|&(])--?(?:{_SECRET_KEY_STEM})[ \t]+)" + _CLI_VAL_PAT)
_CLI_USER_PASS_RE = re.compile(
    r"(?i)((?:^|[\s;|&(])(?:-u|--user)[ \t]+)"
    r"(?:\"([^\"\r\n:]+:[^\"\r\n]+)\"|'([^'\r\n:]+:[^'\r\n]+)'"
    r"|\\\"([^\"\r\n:]+:[^\"\r\n]+)\\\"|\\'([^'\r\n:]+:[^'\r\n]+)\\'"
    r"|()(?!\\[\"'])([^\s'\"&;,:<>)}]+:[^\s'\"&;,<>)}]+))"
)
_WIN_HOME_RE = re.compile(
    r"(?i)(?:(?:\\\\\?\\|//\?/|\\\\\.\\|//\./)?[A-Za-z]:|[\\/]{2}[^\\/\s]+[\\/][A-Za-z]\$|/mnt/[A-Za-z])"
    r"[\\/]+Users[\\/]+([^\\/\s'\"<>|;,)\]]+)([\\/]+)?"
)
_POSIX_HOME_RE = re.compile(r"(?<![A-Za-z0-9._-])/(?:[Uu][Ss][Ee][Rr][Ss]|home)/+([^/\s'\"<>|;,)\]:]+)(/+)?")

_CHAIN_LINE_RE = re.compile(r"^(.*)\s\[chain:([0-9a-fA-F]{8})\]$")
_FENCED_BLOCK_RE = re.compile(r"```[\s\S]*?```")
_INLINE_CODE_RE = re.compile(r"`[^`\r\n]+`")
_CRITICAL_MARKERS: tuple[tuple[str, str], ...] = (
    ("[VERDICT: REJECT]", "VERDICT:REJECT"),
    ("[VERDICT: PROCEED_FIX]", "VERDICT:PROCEED_FIX"),
    ("[GLOBAL VERDICT: REJECT]", "GLOBAL_VERDICT:REJECT"),
    ("[GLOBAL VERDICT: PROCEED]", "GLOBAL_VERDICT:PROCEED"),
    ("<BLAST_RADIUS>", "BLAST_RADIUS"),
    ("BLOCKING:", "BLOCKING"),
)
_MARKER_TOKENS = tuple(tok for tok, _ in _CRITICAL_MARKERS)  # noqa: F841 - contract check


def _strip_code_spans(text: str) -> str:
    """Remove fenced code blocks and inline backtick spans prior to marker scanning."""
    cleaned = _FENCED_BLOCK_RE.sub("", text or "")
    return _INLINE_CODE_RE.sub("", cleaned)


def extract_critical_tags(text: str) -> list[str]:
    """Return deduplicated ordered critical telemetry tags found outside code spans."""
    cleaned = _strip_code_spans(text)
    tags: list[str] = []
    for token, tag in _CRITICAL_MARKERS:
        if token in cleaned and tag not in tags:
            tags.append(tag)
    return tags


def _acquire_file_lock(fd: int, timeout_s: float = 2.5, step_s: float = 0.02) -> None:
    """Acquire non-blocking cross-platform lock inside a bounded 20ms backoff loop."""
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            if os.name == "nt":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                os.lseek(fd, 0, os.SEEK_SET)
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError as exc:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Telemetry lock timeout after {timeout_s}s: {exc}") from exc
            time.sleep(step_s)


def _release_file_lock(fd: int) -> None:
    """Release file lock acquired via _acquire_file_lock."""
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        os.lseek(fd, 0, os.SEEK_SET)
        fcntl.flock(fd, fcntl.LOCK_UN)


def _last_chain_and_tail(telemetry_path: Path) -> tuple[str, str]:
    """Read last SHA-256 chain tag and trailing non-empty line from telemetry_path."""
    if not telemetry_path.is_file():
        return "00000000", ""
    prev_chain = "00000000"
    last_line = ""
    raw = telemetry_path.read_text(encoding="utf-8", errors="replace")
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        last_line = stripped
        match = _CHAIN_LINE_RE.match(stripped)
        if match:
            prev_chain = match.group(2).lower()
    return prev_chain, last_line


def _peel_unbalanced_brackets(val: str) -> tuple[str, str]:
    """Strip unmatched trailing closing brackets from an unquoted match value."""
    idx = len(val)
    opens = val.count("[")
    closes = val.count("]")
    while idx > 0 and val[idx - 1] == "]" and opens < closes:
        idx -= 1
        closes -= 1
    return val[:idx], val[idx:]


def _redact_quoted_kv(prefix: str, match: re.Match[str]) -> str | None:
    """Redact a quoted KV/auth value (groups 2..5), preserving any leading auth scheme."""
    for idx, delim in ((2, '"'), (3, "'"), (4, r'\"'), (5, r"\'")):
        qval = match.group(idx)
        if qval is None:
            continue
        if _ALREADY_REDACTED_RE.fullmatch(qval):
            return match.group(0)
        m_sch = _QUOTED_SCHEME_RE.match(qval)
        inner = f"{m_sch.group(1)}{_REDACTED}" if m_sch else _REDACTED
        return f"{prefix}{delim}{inner}{delim}"
    return None


def _redact_kv_match(match: re.Match[str]) -> str:
    """Redact quoted or unquoted values matched by Query, Auth header, key=val, key:val, or CLI rules."""
    prefix = match.group(1)
    quoted = _redact_quoted_kv(prefix, match)
    if quoted is not None:
        return quoted
    scheme = match.group(6) or ""
    core, suffix = _peel_unbalanced_brackets(match.group(7))
    if _ALREADY_REDACTED_RE.fullmatch(core):
        return match.group(0)
    return f"{prefix}{scheme}{_REDACTED}{suffix}"


def _redact_scheme_match(match: re.Match[str]) -> str:
    """Preserve Bearer/Basic scheme prefix and redact matched credential token."""
    return f"{match.group(1)}{match.group(2)}{_REDACTED}"


def _redact_home_match(match: re.Match[str]) -> str:
    """Replace local user home directory prefix with platform-neutral <USER_HOME> marker."""
    return "<USER_HOME>/" if match.group(2) else "<USER_HOME>"


_RedactRepl = str | Callable[[re.Match[str]], str]
_REDACT_RULES: tuple[tuple[re.Pattern[str], _RedactRepl], ...] = (
    (_PEM_BLOCK_RE, _REDACTED),
    (_PEM_HEADER_RE, _REDACTED),
    (_URL_USERINFO_RE, rf"\1{_REDACTED}@"),
    (_QUERY_SECRET_RE, _redact_kv_match),
    (_AUTH_HEADER_RE, _redact_kv_match),
    (_BEARER_RE, _redact_scheme_match),
    (_BASIC_RE, _redact_scheme_match),
    (_GITHUB_TOKEN_RE, _REDACTED),
    (_AWS_KEY_RE, _REDACTED),
    (_SK_KEY_RE, _REDACTED),
    (_SLACK_TOKEN_RE, _REDACTED),
    (_JWT_RE, _REDACTED),
    (_OTHER_VENDOR_TOKEN_RE, _REDACTED),
    (_KV_EQ_RE, _redact_kv_match),
    (_KV_COLON_RE, _redact_kv_match),
    (_CLI_FLAG_RE, _redact_kv_match),
    (_CLI_USER_PASS_RE, _redact_kv_match),
    (_WIN_HOME_RE, _redact_home_match),
    (_POSIX_HOME_RE, _redact_home_match),
)


def redact_telemetry_text(text: str) -> str:
    """Scrub secrets, URL credentials/query tokens, and user home paths from telemetry text."""
    if not text:
        return ""
    out = text
    for pat, repl in _REDACT_RULES:
        if pat is _URL_USERINFO_RE and ("://" not in out or "@" not in out):
            continue
        out = pat.sub(repl, out)
    return out


def _collapse_and_trim(text: str, limit: int) -> str:
    """Collapse pipes/whitespace and slice an already-redacted string to limit."""
    flat = " ".join((text or "").replace("|", "/").split())
    return flat[:limit]


def _scrub_and_collapse(raw_text: str, limit: int) -> str:
    """Redact secrets/home paths first, then collapse pipes/whitespace and slice to limit."""
    return _collapse_and_trim(redact_telemetry_text(raw_text or ""), limit)


def _sanitize_meta_field(raw_val: str, default: str, limit: int = 160) -> str:
    """Scrub metadata field (source/conv_id) and collapse pipes/whitespace safely."""
    trimmed = _scrub_and_collapse(raw_val, limit)
    return trimmed if trimmed else default


def _already_recorded(last_line: str, conv_id: str, tags_csv: str, excerpt: str) -> bool:
    """Return True if last telemetry line already records identical conv_id, tags, and excerpt."""
    stripped = last_line.strip()
    if not stripped:
        return False
    match = _CHAIN_LINE_RE.match(stripped)
    body = match.group(1).rstrip() if match else stripped
    sig = f"| {conv_id} | {tags_csv} | {excerpt}"
    return body.endswith(sig)


def append_telemetry_record(
    telemetry_path: Path,
    raw_text: str,
    *,
    conv_id: str = "unknown",
    source: str = "Hook",
    events_jsonl: Path | None = None,
    deduplicate: bool = True,
) -> bool:
    """Append SHA-256 hash-chained causal trace under OS file lock; return True if appended."""
    clean_text = redact_telemetry_text(raw_text or "")
    tags = extract_critical_tags(clean_text)
    if not tags:
        return False
    clean_conv_id = _sanitize_meta_field(conv_id, "unknown")
    clean_source = _sanitize_meta_field(source, "Hook")
    telemetry_path = Path(telemetry_path)
    telemetry_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = telemetry_path.with_name(telemetry_path.name + ".lock")
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        _acquire_file_lock(fd)
        try:
            prev_chain, last_line = _last_chain_and_tail(telemetry_path)
            tags_csv = ",".join(tags)
            excerpt = _collapse_and_trim(clean_text, 180)
            if deduplicate and _already_recorded(last_line, clean_conv_id, tags_csv, excerpt):
                return False
            ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            body = f"- [{ts}] | {clean_source} | {clean_conv_id} | {tags_csv} | {excerpt}"
            chain = hashlib.sha256(f"{prev_chain}|{body}".encode("utf-8")).hexdigest()[:8]
            line = f"{body} [chain:{chain}]\n"
            with open(telemetry_path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(line)
                fh.flush()
                os.fsync(fh.fileno())
            if events_jsonl is not None:
                _append_jsonl_event(events_jsonl, ts, clean_source, clean_conv_id, tags, prev_chain, chain, excerpt)
            return True
        finally:
            _release_file_lock(fd)
    finally:
        os.close(fd)


def _append_jsonl_event(
    events_path: Path,
    ts: str,
    source: str,
    conv_id: str,
    tags: list[str],
    prev_chain: str,
    chain: str,
    excerpt: str,
) -> None:
    """Append structured JSONL event matching locked markdown chain write."""
    events_path = Path(events_path)
    events_path.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "ts": ts,
        "source": source,
        "conversation_id": conv_id,
        "tags": tags,
        "prev_chain": prev_chain,
        "chain": chain,
        "excerpt": excerpt,
    }
    with open(events_path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


_SKIP_TRANSCRIPT_SOURCES = frozenset({"USER_EXPLICIT", "SYSTEM", "TOOL"})
_SKIP_TRANSCRIPT_TYPES = frozenset({
    "USER_INPUT",
    "TOOL_RESPONSE",
    "tool_use",
    "tool_result",
    "function_call",
    "function_call_output",
})
_SKIP_TRANSCRIPT_ROLES = frozenset({"user", "tool", "system"})


def _extract_entry_text(obj: dict) -> str:
    """Extract assistant/response text from one parsed transcript entry, skipping user/tool turns."""
    if obj.get("source") in _SKIP_TRANSCRIPT_SOURCES:
        return ""
    if obj.get("type") in _SKIP_TRANSCRIPT_TYPES or obj.get("role") in _SKIP_TRANSCRIPT_ROLES:
        return ""
    for key in ("content", "last_assistant_message", "lastAssistantMessage", "last_message", "message", "text"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return ""


def _extract_transcript_assistant_text(transcript_path: Path) -> str:
    """Extract concatenated assistant/planner text (ignoring tool_calls) from transcript JSONL."""
    if not transcript_path.is_file():
        return ""
    lines = transcript_path.read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
    chunks: list[str] = []
    for raw in lines:
        raw_s = raw.strip()
        if not raw_s:
            continue
        try:
            obj = json.loads(raw_s)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            txt = _extract_entry_text(obj)
            if txt:
                chunks.append(txt)
    return "\n".join(chunks)


def _nonempty_str(val: object) -> str:
    return val.strip() if isinstance(val, str) and val.strip() else ""


def _resolve_antigravity_path(art_dir: str, cwd: str) -> Path | None:
    if art_dir:
        return Path(art_dir) / "agentic_telemetry.md"
    return (Path(cwd) / ".agents" / "agentic_telemetry.md") if cwd else None


_TEL_HARNESS_MAP: dict[str, tuple[str, str]] = {
    "claude": ("CLAUDE_PROJECT_DIR", ".claude"),
    "codex": ("CODEX_PROJECT_DIR", ".codex"),
    "opencode": ("OPENCODE_PROJECT_DIR", ".opencode"),
}


def _resolve_telemetry_path(payload: dict, harness: str) -> Path | None:
    """Determine harness-appropriate agentic_telemetry.md output path."""
    art_dir = _nonempty_str(payload.get("artifactDirectoryPath"))
    cwd = _nonempty_str(payload.get("cwd"))
    if harness == "antigravity":
        return _resolve_antigravity_path(art_dir, cwd)
    env_key, sub_tree = _TEL_HARNESS_MAP.get(harness, ("CODEX_PROJECT_DIR", ".codex"))
    root_val = _nonempty_str(os.environ.get(env_key)) or cwd
    if not root_val:
        return None
    return Path(root_val) / sub_tree / "telemetry" / "agentic_telemetry.md"


def _extract_stop_message_text(payload: dict) -> str:
    """Extract assistant response text from Stop/SubagentStop hook JSON payload."""
    for key in ("last_assistant_message", "lastAssistantMessage", "message", "content"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val
    if payload.get("fullyIdle") is False:
        return ""
    for tp_key in ("transcriptPath", "transcript_path"):
        tp_val = payload.get(tp_key)
        if isinstance(tp_val, str) and tp_val.strip():
            return _extract_transcript_assistant_text(Path(tp_val))
    return ""


def _emit_stop_result(harness: str, diag: str = "") -> int:
    """Emit Stop/SubagentStop result (non-blocking exit 0 across all harnesses)."""
    if diag:
        sys.stderr.write(diag.rstrip() + "\n")
    if harness == "antigravity":
        sys.stdout.write(json.dumps({"decision": "allow"}) + "\n")
    return 0


def _parse_stop_payload(raw: str) -> tuple[dict | None, str]:
    """Parse Stop/SubagentStop stdin JSON, returning (payload, diag_error)."""
    if not raw.strip():
        return None, "telemetry_append: empty stdin payload"
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, f"telemetry_append: invalid stdin JSON ({exc})"
    if not isinstance(payload, dict):
        return None, "telemetry_append: non-object JSON payload"
    return payload, ""


def _record_stop_payload(payload: dict, harness: str) -> None:
    """Extract critical markers from Stop payload and append to telemetry file."""
    tel_path = _resolve_telemetry_path(payload, harness)
    if tel_path is None:
        return
    msg_text = _extract_stop_message_text(payload)
    if not msg_text:
        return
    conv_id = str(
        payload.get("conversationId")
        or payload.get("session_id")
        or payload.get("thread_id")
        or "unknown"
    )
    raw_source = payload.get("hook_event_name") or payload.get("terminationReason") or "Stop"
    source = str(raw_source).strip() or "Stop"
    append_telemetry_record(
        tel_path,
        msg_text,
        conv_id=conv_id,
        source=source,
        events_jsonl=tel_path.with_name("telemetry_events.jsonl"),
    )


def run_cli(argv: list[str] | None = None, default_harness: str = "antigravity") -> int:
    """Run telemetry Stop/SubagentStop CLI entrypoint safely (always non-blocking exit 0)."""
    parser = argparse.ArgumentParser(description="Locked SHA-256 causal telemetry hook.")
    parser.add_argument(
        "--harness",
        default=default_harness,
        choices=("antigravity", "claude", "codex", "opencode"),
        help="Active harness envelope contract.",
    )
    args, _ = parser.parse_known_args(argv)
    raw = "" if sys.stdin.isatty() else sys.stdin.read()
    payload, err = _parse_stop_payload(raw)
    if payload is None:
        return _emit_stop_result(args.harness, err)
    try:
        _record_stop_payload(payload, args.harness)
    except Exception as exc:
        return _emit_stop_result(args.harness, f"telemetry_append: non-blocking error ({exc})")
    return _emit_stop_result(args.harness)


if __name__ == "__main__":
    raise SystemExit(run_cli())
