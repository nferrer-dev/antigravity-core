"""Append-only TSV decision trail logger with CSV/formula-injection sanitization.

Replaces POSIX log.sh for Windows and POSIX hosts. Stdlib-only, UTF-8 LF.

MIT License attribution (upstream script from cursor/plugins show-me-your-work skill):
Copyright (c) 2026 Lauren Tan — https://github.com/cursor/plugins/tree/main/pstack/skills/show-me-your-work
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

TSV_HEADER = "ts\tphase\tdecision\twhy\tevidence\tresult\n"
_FORMULA_PREFIXES = ("=", "+", "-", "@")


def sanitize_cell(value: str) -> str:
    """Flatten tabs/newlines/control chars and guard against spreadsheet formulas."""
    chars = [" " if (ch in "\t\r\n" or ord(ch) < 0x20) else ch for ch in value if ch != "\x00"]
    cleaned = "".join(chars)
    if cleaned.lstrip().startswith(_FORMULA_PREFIXES):
        return "'" + cleaned
    return cleaned


def append_row(
    logfile: Path,
    phase: str,
    decision: str,
    why: str,
    evidence: str,
    result: str,
    timestamp: str | None = None,
) -> str:
    """Append one sanitized TSV decision row to logfile, writing header if empty."""
    logfile.parent.mkdir(parents=True, exist_ok=True)
    ts = (
        sanitize_cell(timestamp)
        if timestamp is not None
        else datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    fields = [ts] + [sanitize_cell(v) for v in (phase, decision, why, evidence, result)]
    row = "\t".join(fields) + "\n"
    needs_header = not logfile.exists() or logfile.stat().st_size == 0
    with logfile.open("a", encoding="utf-8", newline="\n") as handle:
        if needs_header:
            handle.write(TSV_HEADER)
        handle.write(row)
    return row


def run_self_test() -> tuple[int, list[str]]:
    """Run isolated tempdir self-test for decision_log."""
    with tempfile.TemporaryDirectory() as tmp:
        tsv = Path(tmp) / "nested" / "decisions.tsv"
        append_row(tsv, "start", "normal\tcell\nline2", "plain reason", "commit abc123", "tests green")
        append_row(tsv, "=SUM(A1)", "+cmd", "-flag", "@evil", "  =padded")
        raw = tsv.read_bytes()
        assert b"\r" not in raw, "CR bytes leaked into TSV"
        lines = raw.decode("utf-8").splitlines()
        assert len(lines) == 3, f"Expected header + 2 rows, got {len(lines)}"
        assert lines[0] == "ts\tphase\tdecision\twhy\tevidence\tresult"
        row1 = lines[1].split("\t")
        assert len(row1) == 6 and row1[2] == "normal cell line2", row1
        row2 = lines[2].split("\t")
        assert len(row2) == 6
        assert row2[1] == "'=SUM(A1)" and row2[2] == "'+cmd"
        assert row2[3] == "'-flag" and row2[4] == "'@evil" and row2[5] == "'  =padded"
    return 0, ["decision_log.py self-test: PASS"]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Append a sanitized row to a show-me-your-work decision log (TSV)."
    )
    parser.add_argument(
        "fields",
        nargs="*",
        help="<logfile> <phase> <decision> <why> <evidence> <result> (omit with --self-test)",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run built-in isolated self-test",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for decision_log."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        code, msgs = run_self_test()
        for msg in msgs:
            print(msg)
        return code
    if len(args.fields) != 6:
        parser.error("Usage: log.py <logfile> <phase> <decision> <why> <evidence> <result>")
    logfile, phase, decision, why, evidence, result = args.fields
    append_row(Path(logfile), phase, decision, why, evidence, result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
