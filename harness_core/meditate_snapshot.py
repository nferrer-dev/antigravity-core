"""Cross-platform Markdown vault & skills directory snapshot generator.

Replaces POSIX snapshot.sh for Windows and POSIX hosts. Stdlib-only,
zero third-party dependencies, UTF-8 LF canonical output.

MIT License attribution (upstream concept from poteto/noodle meditate skill):
Copyright (c) 2026 Lauren Tan — https://github.com/poteto/noodle
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path
from typing import Sequence

DEFAULT_EXCLUDES: frozenset[str] = frozenset(
    {".git", "node_modules", "slides", "__pycache__", ".venv", ".pytest_cache"}
)


def _is_within_root(candidate: Path, root: Path) -> bool:
    """Return True when candidate resolves inside root."""
    return candidate == root or root in candidate.parents


def collect_markdown_files(
    source_dir: Path,
    excludes: frozenset[str] = DEFAULT_EXCLUDES,
) -> list[tuple[str, Path]]:
    """Collect regular Markdown files under source_dir sorted by POSIX relpath."""
    resolved_root = source_dir.resolve()
    collected: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(resolved_root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in excludes)
        for fname in sorted(filenames):
            if not fname.endswith(".md"):
                continue
            fpath = Path(dirpath) / fname
            if fpath.is_symlink():
                continue
            resolved_file = fpath.resolve()
            if not _is_within_root(resolved_file, resolved_root) or not resolved_file.is_file():
                continue
            rel_posix = resolved_file.relative_to(resolved_root).as_posix()
            collected.append((rel_posix, resolved_file))
    collected.sort(key=lambda item: item[0])
    return collected


def build_snapshot(
    source_dir: Path,
    output_file: Path,
    extra_excludes: Sequence[str] = (),
) -> int:
    """Concatenate Markdown files under source_dir into output_file."""
    if not source_dir.is_dir():
        raise FileNotFoundError(f"Source directory does not exist: {source_dir}")
    excludes = DEFAULT_EXCLUDES | frozenset(extra_excludes)
    entries = collect_markdown_files(source_dir, excludes=excludes)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    parts: list[str] = []
    for rel_posix, fpath in entries:
        content = fpath.read_text(encoding="utf-8", errors="replace")
        norm = content.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
        parts.append(f"=== {rel_posix} ===\n{norm}\n\n")
    output_file.write_text("".join(parts), encoding="utf-8", newline="\n")
    return len(entries)


def run_self_test() -> tuple[int, list[str]]:
    """Run isolated tempdir self-test for meditate_snapshot."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        src = tmp_path / "notes"
        (src / "sub").mkdir(parents=True)
        (src / "node_modules").mkdir()
        (src / "slides").mkdir()
        (src / "custom_skip").mkdir()
        (src / "index.md").write_text("# Index\r\nline2\r\n", encoding="utf-8")
        (src / "sub" / "topic.md").write_text("# Topic\nbody\n", encoding="utf-8")
        (src / "node_modules" / "ignored.md").write_text("bad\n", encoding="utf-8")
        (src / "slides" / "deck.md").write_text("bad\n", encoding="utf-8")
        (src / "custom_skip" / "skip.md").write_text("bad\n", encoding="utf-8")
        out = tmp_path / "out" / "snapshot.md"
        count = build_snapshot(src, out, extra_excludes=["custom_skip"])
        raw = out.read_bytes()
        text = raw.decode("utf-8")
        assert count == 2, f"Expected 2 files, got {count}"
        assert b"\r" not in raw, "CR bytes leaked into snapshot output"
        assert "=== index.md ===" in text and "=== sub/topic.md ===" in text
        assert text.index("=== index.md ===") < text.index("=== sub/topic.md ===")
        assert "ignored.md" not in text and "deck.md" not in text and "skip.md" not in text
    return 0, ["meditate_snapshot.py self-test: PASS"]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Concatenate Markdown files into a single snapshot file."
    )
    parser.add_argument(
        "paths",
        nargs="*",
        help="<source_dir> <output_file> (omit when passing --self-test)",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Additional directory name to exclude (repeatable)",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run built-in isolated self-test",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for meditate_snapshot."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        code, msgs = run_self_test()
        for msg in msgs:
            print(msg)
        return code
    if len(args.paths) != 2:
        parser.error("Usage: snapshot.py <source_dir> <output_file> [--exclude DIR ...]")
    src_dir, out_file = Path(args.paths[0]), Path(args.paths[1])
    try:
        build_snapshot(src_dir, out_file, extra_excludes=args.exclude)
    except OSError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(str(out_file))
    return 0


if __name__ == "__main__":
    sys.exit(main())
