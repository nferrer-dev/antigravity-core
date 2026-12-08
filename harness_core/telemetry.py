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
from pathlib import Path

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


def _normalized_excerpt(raw_text: str) -> str:
    """Collapse whitespace and trim excerpt to 180 chars without pipes breaking Markdown."""
    flat = " ".join((raw_text or "").replace("|", "/").split())
    return flat[:180]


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
    tags = extract_critical_tags(raw_text)
    if not tags:
        return False
    telemetry_path = Path(telemetry_path)
    telemetry_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = telemetry_path.with_name(telemetry_path.name + ".lock")
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        _acquire_file_lock(fd)
        try:
            prev_chain, last_line = _last_chain_and_tail(telemetry_path)
            tags_csv = ",".join(tags)
            excerpt = _normalized_excerpt(raw_text)
            if deduplicate and _already_recorded(last_line, conv_id, tags_csv, excerpt):
                return False
            ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            body = f"- [{ts}] | {source} | {conv_id} | {tags_csv} | {excerpt}"
            chain = hashlib.sha256(f"{prev_chain}|{body}".encode("utf-8")).hexdigest()[:8]
            line = f"{body} [chain:{chain}]\n"
            with open(telemetry_path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(line)
                fh.flush()
                os.fsync(fh.fileno())
            if events_jsonl is not None:
                _append_jsonl_event(events_jsonl, ts, source, conv_id, tags, prev_chain, chain, excerpt)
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
    append_telemetry_record(
        tel_path,
        msg_text,
        conv_id=conv_id,
        source=str(payload.get("hook_event_name") or payload.get("terminationReason") or "Stop"),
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
