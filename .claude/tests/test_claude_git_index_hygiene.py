"""Git index hygiene checks in the coherence bake gate.

On git 2.32+, ``git ls-files -i --exclude-standard`` without ``-c`` exits 128,
causing ``_get_git_tracked_files`` to return an empty list and letting
``_audit_git_index_hygiene`` silently miss tracked files that match
``.gitignore``. These tests verify that tracked-but-ignored files and scratch
artifacts are flagged while clean repositories and untracked ignored files pass.
"""

from __future__ import annotations

import importlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

bake = importlib.import_module("harness_core.coherence_bake_gate")


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run git in ``repo`` and return the completed process without raising."""
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )


def _init_repo(repo: Path, gitignore: str | None = None) -> Path:
    """Initialize a git repository at ``repo`` and optionally write ``.gitignore``."""
    repo.mkdir(parents=True, exist_ok=True)
    res = _git(repo, "init", "-q")
    if res.returncode != 0:
        raise RuntimeError(f"git init failed: {res.stderr}")
    if gitignore is not None:
        (repo / ".gitignore").write_text(gitignore, encoding="utf-8", newline="\n")
        add_res = _git(repo, "add", "--", ".gitignore")
        if add_res.returncode != 0:
            raise RuntimeError(f"git add .gitignore failed: {add_res.stderr}")
    return repo


class GitIndexHygieneTests(unittest.TestCase):
    """Tracked-but-ignored files must fail index hygiene while clean repos pass."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_tracked_ignored_file_is_flagged(self) -> None:
        repo = _init_repo(self.tmp / "tracked_ignored", "*.log\n__pycache__/\n*.pyc\n")
        (repo / "README.md").write_text("# Demo\n", encoding="utf-8", newline="\n")
        self.assertEqual(_git(repo, "add", "--", "README.md").returncode, 0)
        (repo / "runtime.log").write_text("line\n", encoding="utf-8", newline="\n")
        self.assertEqual(_git(repo, "check-ignore", "-q", "--", "runtime.log").returncode, 0)
        self.assertEqual(_git(repo, "add", "-f", "--", "runtime.log").returncode, 0)
        self.assertEqual(_git(repo, "ls-files", "--", "runtime.log").stdout.strip(), "runtime.log")

        gaps = bake._audit_git_index_hygiene(repo)
        expected = "runtime.log: scratch or runtime artifact tracked in git index"
        self.assertIn(expected, gaps)
        self.assertFalse(any("README.md" in g for g in gaps), gaps)
        self.assertIn(expected, bake._audit_all_git_tracked_files(repo))

    def test_nested_tracked_ignored_file_is_flagged(self) -> None:
        repo = _init_repo(self.tmp / "nested_ignored", "__pycache__/\n*.pyc\n")
        cache_file = repo / "pkg" / "scripts" / "__pycache__" / "stale.pyc"
        cache_file.parent.mkdir(parents=True)
        cache_file.write_bytes(b"pyc-stub")
        rel = "pkg/scripts/__pycache__/stale.pyc"
        self.assertEqual(_git(repo, "check-ignore", "-q", "--", rel).returncode, 0)
        self.assertEqual(_git(repo, "add", "-f", "--", rel).returncode, 0)

        gaps = bake._audit_git_index_hygiene(repo)
        self.assertIn(f"{rel}: scratch or runtime artifact tracked in git index", gaps)

    def test_clean_repo_and_untracked_ignored_files_pass(self) -> None:
        repo = _init_repo(self.tmp / "clean_repo", "*.log\n*.pyc\n")
        (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8", newline="\n")
        self.assertEqual(_git(repo, "add", "--", "app.py").returncode, 0)
        (repo / "debug.log").write_text("untracked\n", encoding="utf-8", newline="\n")
        self.assertEqual(_git(repo, "check-ignore", "-q", "--", "debug.log").returncode, 0)
        self.assertEqual(_git(repo, "ls-files", "--", "debug.log").stdout.strip(), "")

        self.assertEqual(bake._audit_git_index_hygiene(repo), [])

    def test_root_scratch_and_scratch_dir_still_flagged(self) -> None:
        repo = _init_repo(self.tmp / "scratch_repo")
        (repo / "diff.txt").write_text("diff\n", encoding="utf-8", newline="\n")
        (repo / "scratch").mkdir()
        (repo / "scratch" / "notes.md").write_text("note\n", encoding="utf-8", newline="\n")
        self.assertEqual(_git(repo, "add", "--", "diff.txt", "scratch/notes.md").returncode, 0)

        gaps = bake._audit_git_index_hygiene(repo)
        self.assertIn("diff.txt: scratch or runtime artifact tracked in git index", gaps)
        self.assertIn("scratch/notes.md: scratch or runtime artifact tracked in git index", gaps)

    def test_non_git_directory_returns_no_gaps(self) -> None:
        plain = self.tmp / "not_a_repo"
        plain.mkdir()
        self.assertEqual(bake._audit_git_index_hygiene(plain), [])


if __name__ == "__main__":
    unittest.main()
