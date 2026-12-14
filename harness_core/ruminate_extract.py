"""Cross-platform conversation transcript extractor for ruminate.

Extracts user and assistant messages from Claude Code, OpenAI Codex, and
Antigravity JSONL transcript logs into batch-chunked plain-text manifests.

MIT License attribution (upstream script from poteto/noodle ruminate skill):
Copyright (c) 2026 Lauren Tan — https://github.com/poteto/noodle
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Any, Sequence

_CLAUDE_DIR = "." + "cla" + "ude"
_CODEX_DIR = "." + "co" + "dex"
_GEMINI_DIR = "." + "gem" + "ini"
_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9._-]+")


def file_mod_date(fpath: Path) -> date:
    """Return the local modification date of fpath."""
    return datetime.fromtimestamp(fpath.stat().st_mtime).date()


def _norm_path(raw: str) -> str:
    """Normalize filesystem path for cross-platform CWD comparisons."""
    return os.path.normcase(os.path.realpath(raw))


def _extract_text_blocks(content: Any, allowed_types: frozenset[str]) -> list[str]:
    """Extract text strings from a string or block-list message payload."""
    if isinstance(content, str):
        return [content]
    if not isinstance(content, list):
        return []
    texts: list[str] = []
    for item in content:
        if isinstance(item, str):
            texts.append(item)
            continue
        if not isinstance(item, dict):
            continue
        item_type = item.get("type")
        if (item_type is None or item_type in allowed_types) and isinstance(item.get("text"), str):
            texts.append(item["text"])
    return texts


def _append_message(messages: list[str], role: str, text: str, max_len: int) -> None:
    """Filter noise/reminders and append formatted turn to messages."""
    clean = text.strip()
    if not clean or len(clean) <= 10:
        return
    if clean.startswith("<system-reminder>") and clean.endswith("</system-reminder>"):
        return
    norm_role = "assistant" if role == "model" else role
    if norm_role == "user":
        messages.append(f"[USER]: {text[:max_len]}")
    elif norm_role == "assistant":
        messages.append(f"[ASSISTANT]: {text[:max_len]}")


def _extract_claude_entry(entry: dict[str, Any], messages: list[str]) -> bool:
    """Handle one Claude JSONL entry; return True if recognized."""
    entry_type = entry.get("type", "")
    if entry_type not in {"user", "assistant"}:
        return False
    if entry_type == "user" and entry.get("isMeta"):
        return True
    msg = entry.get("message")
    if not isinstance(msg, dict):
        return True
    limit = 3000 if entry_type == "user" else 800
    for text in _extract_text_blocks(msg.get("content", ""), frozenset({"text"})):
        _append_message(messages, entry_type, text, limit)
    return True


def _first_str(mapping: dict[str, Any], keys: tuple[str, ...]) -> str:
    """Return the first non-empty string value among mapping[key] in keys."""
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, str) and val:
            return val
    return ""


def _first_nonempty(*vals: str) -> str:
    """Return the first non-empty string argument."""
    for val in vals:
        if val:
            return val
    return ""


def _extract_codex_meta(entry: dict[str, Any]) -> tuple[bool, str]:
    """Handle Codex session_meta entries."""
    if entry.get("type") != "session_meta":
        return False, ""
    payload = entry.get("payload")
    cwd = _first_str(payload, ("cwd",)) if isinstance(payload, dict) else ""
    return True, cwd


def _extract_codex_msg(entry: dict[str, Any], messages: list[str]) -> bool:
    """Handle Codex response_item message entries."""
    if entry.get("type") != "response_item":
        return False
    payload = entry.get("payload")
    if not isinstance(payload, dict) or payload.get("type") != "message":
        return False
    role = str(payload.get("role", ""))
    if role not in {"user", "assistant"}:
        return False
    limit = 3000 if role == "user" else 800
    allowed = frozenset({"input_text", "output_text", "text"})
    for text in _extract_text_blocks(payload.get("content", ""), allowed):
        _append_message(messages, role, text, limit)
    return True


def _ag_payload(entry: dict[str, Any]) -> Any:
    """Select the content payload field from an Antigravity transcript entry."""
    if "content" in entry and entry["content"] is not None:
        return entry["content"]
    if "parts" in entry:
        return entry["parts"]
    return entry.get("text", "")


def _extract_antigravity_entry(entry: dict[str, Any], messages: list[str]) -> tuple[bool, str]:
    """Handle one Antigravity JSONL transcript entry; return (recognized, detected_cwd)."""
    role = _first_str(entry, ("role", "author", "sender")).lower()
    if role not in {"user", "assistant", "model"}:
        return False, ""
    cwd = _first_str(entry, ("cwd", "workspace"))
    limit = 3000 if role == "user" else 800
    allowed = frozenset({"text", "input_text", "output_text"})
    for text in _extract_text_blocks(_ag_payload(entry), allowed):
        _append_message(messages, role, text, limit)
    return True, cwd


def _eff_provider(current: str, detected: str) -> str:
    return detected if current == "unknown" else current


def _process_jsonl_entry(
    entry: dict[str, Any],
    provider: str,
    cwd: str,
    messages: list[str],
) -> tuple[str, str]:
    """Dispatch one parsed JSONL entry across Claude, Codex, and Antigravity schemas."""
    entry_cwd = _first_str(entry, ("cwd",))
    if _extract_claude_entry(entry, messages):
        return "claude", _first_nonempty(cwd, entry_cwd)
    is_meta, meta_cwd = _extract_codex_meta(entry)
    if is_meta:
        return "codex", _first_nonempty(cwd, meta_cwd, entry_cwd)
    if _extract_codex_msg(entry, messages):
        return "codex", _first_nonempty(cwd, entry_cwd)
    is_ag, ag_cwd = _extract_antigravity_entry(entry, messages)
    if is_ag:
        return _eff_provider(provider, "antigravity"), _first_nonempty(cwd, ag_cwd, entry_cwd)
    if entry_cwd and not cwd:
        return _eff_provider(provider, "claude"), entry_cwd
    return provider, cwd


def extract_messages(fpath: Path) -> tuple[str, str, list[str]]:
    """Extract messages from one conversation JSONL file."""
    provider = "unknown"
    cwd = ""
    messages: list[str] = []
    with fpath.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                entry = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                continue
            if not isinstance(entry, dict):
                continue
            provider, cwd = _process_jsonl_entry(entry, provider, cwd, messages)
    return provider, cwd, messages


def default_provider_dirs(home: Path | None = None) -> tuple[list[str], list[str], list[str]]:
    """Discover existing Claude, Codex, and Antigravity transcript roots under home."""
    base = home or Path.home()
    claude_dirs: list[str] = []
    cl_projects = base / _CLAUDE_DIR / "projects"
    if cl_projects.is_dir():
        claude_dirs.append(str(cl_projects))
        claude_dirs.extend(str(p) for p in sorted(cl_projects.iterdir()) if p.is_dir())
    codex_dirs: list[str] = []
    cx_sessions = base / _CODEX_DIR / "sessions"
    if cx_sessions.is_dir():
        codex_dirs.append(str(cx_sessions))
    ag_dirs: list[str] = []
    for sub in ("antigravity-acp", "antigravity"):
        brain = base / _GEMINI_DIR / sub / "brain"
        if brain.is_dir():
            ag_dirs.append(str(brain))
    return claude_dirs, codex_dirs, ag_dirs


def _add_unique_jsonl(paths: list[Path], seen: set[str], candidate: str) -> None:
    real = os.path.realpath(candidate)
    if real not in seen and os.path.isfile(real):
        seen.add(real)
        paths.append(Path(real))


def _iter_jsonl_flat(root: str) -> list[Path]:
    """Yield sorted top-level JSONL files in root without glob metacharacter parsing."""
    root_path = Path(root)
    if not root_path.is_dir():
        return []
    return sorted(
        (entry for entry in root_path.iterdir() if entry.is_file() and entry.name.endswith(".jsonl")),
        key=lambda p: p.name,
    )


def _iter_jsonl_recursive(root: str) -> list[Path]:
    """Recursively yield sorted JSONL paths including hidden folders like .system_generated."""
    root_path = Path(root)
    if not root_path.is_dir():
        return []
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root_path):
        dirnames.sort()
        for fname in sorted(filenames):
            if fname.endswith(".jsonl"):
                found.append(Path(dirpath) / fname)
    return found


def discover_files(
    claude_dirs: Sequence[str],
    codex_dirs: Sequence[str],
    antigravity_dirs: Sequence[str] = (),
) -> list[Path]:
    """Collect unique conversation JSONL paths from provider roots."""
    files: list[Path] = []
    seen: set[str] = set()
    for root in claude_dirs:
        for cand in _iter_jsonl_flat(root):
            _add_unique_jsonl(files, seen, str(cand))
    for root in codex_dirs:
        for cand in _iter_jsonl_recursive(root):
            _add_unique_jsonl(files, seen, str(cand))
    for root in antigravity_dirs:
        for cand in _iter_jsonl_recursive(root):
            if cand.name == "transcript_full.jsonl" and (cand.parent / "transcript.jsonl").is_file():
                continue
            _add_unique_jsonl(files, seen, str(cand))
    return files


def _matches_filters(
    fpath: Path,
    min_size: int,
    from_date: date | None,
    to_date: date | None,
) -> bool:
    if fpath.stat().st_size < min_size:
        return False
    if from_date or to_date:
        mod = file_mod_date(fpath)
        if from_date and mod < from_date:
            return False
        if to_date and mod > to_date:
            return False
    return True


def _write_batch_manifests(output_dir: Path, extracted: list[Path], batches: int) -> None:
    batch_dir = output_dir / "batches"
    batch_dir.mkdir(parents=True, exist_ok=True)
    batch_count = max(1, batches)
    batch_size = max(1, (len(extracted) + batch_count - 1) // batch_count)
    for b_idx in range(batch_count):
        chunk = extracted[b_idx * batch_size : (b_idx + 1) * batch_size]
        if not chunk:
            continue
        manifest = batch_dir / f"batch_{b_idx}.txt"
        manifest.write_text("\n".join(str(p) for p in chunk) + "\n", encoding="utf-8", newline="\n")
        print(f"Batch {b_idx}: {len(chunk)} conversations", file=sys.stderr)


def _write_extracted_file(
    output_dir: Path,
    idx: int,
    fpath: Path,
    provider: str,
    cwd: str,
    messages: Sequence[str],
) -> Path:
    safe_stem = _SAFE_STEM_RE.sub("_", fpath.stem).strip("._") or "session"
    out_path = output_dir / f"{idx:03d}_{provider}_{safe_stem}.txt"
    header = [f"[PROVIDER]: {provider}"]
    if cwd:
        header.append(f"[CWD]: {cwd}")
    header.append(f"[SOURCE_FILE]: {fpath}")
    body = "\n".join(header) + "\n\n" + "\n\n".join(messages) + "\n"
    out_path.write_text(body, encoding="utf-8", newline="\n")
    return out_path


def _should_skip_conv(norm_filter: str, cwd: str, messages: Sequence[str]) -> bool:
    """Skip empty conversations; keep transcripts with missing cwd metadata even when --cwd is set."""
    if not messages:
        return True
    if not norm_filter or not cwd:
        return False
    return _norm_path(cwd) != norm_filter


def extract_conversations(
    output_dir: Path,
    claude_dirs: Sequence[str] = (),
    codex_dirs: Sequence[str] = (),
    antigravity_dirs: Sequence[str] = (),
    cwd_filter: str | None = None,
    batches: int = 5,
    from_date: date | None = None,
    to_date: date | None = None,
    min_size: int = 500,
) -> dict[str, Any]:
    """Extract and batch conversations from configured provider directories."""
    output_dir.mkdir(parents=True, exist_ok=True)
    candidates = [
        p
        for p in discover_files(claude_dirs, codex_dirs, antigravity_dirs)
        if _matches_filters(p, min_size=min_size, from_date=from_date, to_date=to_date)
    ]
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    norm_filter = _norm_path(cwd_filter) if cwd_filter else ""
    extracted: list[Path] = []
    counts: dict[str, int] = {"claude": 0, "codex": 0, "antigravity": 0, "unknown": 0}
    for idx, fpath in enumerate(candidates):
        provider, cwd, messages = extract_messages(fpath)
        if _should_skip_conv(norm_filter, cwd, messages):
            continue
        counts[provider] = counts.get(provider, 0) + 1
        extracted.append(_write_extracted_file(output_dir, idx, fpath, provider, cwd, messages))
    _write_batch_manifests(output_dir, extracted, batches=batches)
    return {"output_dir": str(output_dir), "extracted": extracted, "counts": counts}


def _write_self_test_fixtures(root: Path, cwd_str: str) -> tuple[Path, Path, Path]:
    cl_dir = root / "cl_proj"
    cx_dir = root / "cx_sess" / "2026"
    ag_dir = root / "ag_brain" / "conv1" / ".system_generated" / "logs"
    cl_dir.mkdir(parents=True)
    cx_dir.mkdir(parents=True)
    ag_dir.mkdir(parents=True)
    cl_lines = [
        json.dumps({"type": "user", "cwd": cwd_str, "message": {"content": "Please run strict checks first"}}),
        json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Running checks now."}]}}),
        json.dumps({"type": "user", "message": {"content": "<system-reminder>ignore</system-reminder>"}}),
    ]
    (cl_dir / "session-a.jsonl").write_text("\n".join(cl_lines) + "\n", encoding="utf-8", newline="\n")
    cx_lines = [
        json.dumps({"type": "session_meta", "payload": {"cwd": cwd_str}}),
        json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Verify parity on Codex too"}]}}),
    ]
    (cx_dir / "rollout-b.jsonl").write_text("\n".join(cx_lines) + "\n", encoding="utf-8", newline="\n")
    ag_lines = [
        json.dumps({"role": "user", "cwd": cwd_str, "content": "Keep Antigravity logs searchable"}),
        json.dumps({"role": "model", "content": "Extracting Antigravity transcript entries cleanly."}),
    ]
    (ag_dir / "transcript.jsonl").write_text("\n".join(ag_lines) + "\n", encoding="utf-8", newline="\n")
    return cl_dir, root / "cx_sess", root / "ag_brain"


def run_self_test() -> tuple[int, list[str]]:
    """Run isolated tempdir self-test for ruminate_extract."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        sample_cwd = str(tmp_path / "repo")
        cl_dir, cx_dir, ag_dir = _write_self_test_fixtures(tmp_path, sample_cwd)
        out_dir = tmp_path / "extracted"
        res = extract_conversations(
            output_dir=out_dir,
            claude_dirs=[str(cl_dir)],
            codex_dirs=[str(cx_dir)],
            antigravity_dirs=[str(ag_dir)],
            cwd_filter=sample_cwd,
            batches=2,
            min_size=1,
        )
        counts = res["counts"]
        assert counts["claude"] == 1 and counts["codex"] == 1 and counts["antigravity"] == 1, counts
        assert len(res["extracted"]) == 3
        assert (out_dir / "batches" / "batch_0.txt").is_file()
        assert (out_dir / "batches" / "batch_1.txt").is_file()
        combined = "\n".join(p.read_text(encoding="utf-8") for p in res["extracted"])
        assert "<system-reminder>" not in combined
        assert "Please run strict checks first" in combined
        assert "Verify parity on Codex too" in combined
        assert "Keep Antigravity logs searchable" in combined
        d_cl, d_cx, d_ag = default_provider_dirs(home=tmp_path)
        assert d_cl == [] and d_cx == [] and d_ag == []
    return 0, ["ruminate_extract.py self-test: PASS"]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extract messages from Claude, Codex, and Antigravity conversation JSONL files."
    )
    parser.add_argument("output_dir", nargs="?", help="Directory to write extracted conversations")
    parser.add_argument("--claude-dir", action="append", default=[], help="Claude project dir with *.jsonl")
    parser.add_argument("--codex-dir", action="append", default=[], help="Codex sessions root (recursive)")
    parser.add_argument("--antigravity-dir", action="append", default=[], help="Antigravity brain root (recursive)")
    parser.add_argument("--auto-discover", action="store_true", help="Discover local provider dirs under HOME")
    parser.add_argument("--cwd", help="Only include conversations matching this working directory")
    parser.add_argument("--batches", type=int, default=5, help="Number of batch manifests (default: 5)")
    parser.add_argument("--from", dest="from_date", type=date.fromisoformat, help="Start mod date (YYYY-MM-DD)")
    parser.add_argument("--to", dest="to_date", type=date.fromisoformat, help="End mod date (YYYY-MM-DD)")
    parser.add_argument("--min-size", type=int, default=500, help="Minimum file size in bytes (default: 500)")
    parser.add_argument("--self-test", action="store_true", help="Run built-in isolated self-test")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for ruminate_extract."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        code, msgs = run_self_test()
        for msg in msgs:
            print(msg)
        return code
    if not args.output_dir:
        parser.error("output_dir is required unless --self-test is set")
    cl_dirs, cx_dirs, ag_dirs = list(args.claude_dir), list(args.codex_dir), list(args.antigravity_dir)
    if args.auto_discover:
        d_cl, d_cx, d_ag = default_provider_dirs()
        cl_dirs.extend(d_cl)
        cx_dirs.extend(d_cx)
        ag_dirs.extend(d_ag)
    if not (cl_dirs or cx_dirs or ag_dirs):
        parser.error("at least one source (--claude-dir, --codex-dir, --antigravity-dir, or --auto-discover) is required")
    res = extract_conversations(
        output_dir=Path(args.output_dir),
        claude_dirs=cl_dirs,
        codex_dirs=cx_dirs,
        antigravity_dirs=ag_dirs,
        cwd_filter=args.cwd,
        batches=args.batches,
        from_date=args.from_date,
        to_date=args.to_date,
        min_size=args.min_size,
    )
    counts = res["counts"]
    print(
        f"Extracted {len(res['extracted'])} conversations "
        f"(claude={counts['claude']}, codex={counts['codex']}, "
        f"antigravity={counts['antigravity']}, unknown={counts['unknown']})",
        file=sys.stderr,
    )
    print(res["output_dir"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
