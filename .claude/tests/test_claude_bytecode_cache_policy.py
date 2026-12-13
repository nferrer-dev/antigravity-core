"""Bytecode caches in skill folders and the local skill scan.

Several tests load skill scripts by file path. Without a guard, CPython then
writes ``__pycache__/*.pyc`` files into the skill folders, and the local
``skill-scanner`` run fails on bytecode it cannot verify. The repository-wide
``conftest.py`` stops those writes during pytest runs, and the non-``.agents``
test modules disable bytecode writes in-module for plain ``unittest`` runs.
The scan itself must keep flagging bytecode in a skill folder whether git
ignores it or tracks it, because Python can still load an ignored, stale cache.
"""

from __future__ import annotations

import importlib
import os
import py_compile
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

skill_gate = importlib.import_module("harness_core.skill_creator_gate")

SKILL_MD = (
    "---\n"
    "name: probe-skill\n"
    "description: Probe skill used to check that the scanner flags bytecode caches. Use only in tests.\n"
    "---\n\n"
    "# Probe Skill\n\n"
    "Run `scripts/tool.py` to print a greeting.\n"
)
TOOL_PY = (
    '"""Print a greeting."""\n'
    "\n"
    "\n"
    "def greet() -> str:\n"
    '    return "hello"\n'
    "\n"
    "\n"
    'if __name__ == "__main__":\n'
    "    print(greet())\n"
)
OTHER_PY = '"""Print a farewell."""\n\n\ndef greet() -> str:\n    return "goodbye"\n'
PROBE_TEST = (
    "import importlib.util\n"
    "from pathlib import Path\n"
    "\n"
    "\n"
    "def test_probe_tool_greets():\n"
    "    path = Path(__file__).resolve().parents[1] / 'skills' / 'probe-skill' / 'scripts' / 'tool.py'\n"
    "    spec = importlib.util.spec_from_file_location('probe_tool', path)\n"
    "    module = importlib.util.module_from_spec(spec)\n"
    "    spec.loader.exec_module(module)\n"
    "    assert module.greet() == 'hello'\n"
)
UNITTEST_PROBE_HEADER = "import importlib.util\nimport sys\nimport unittest\nfrom pathlib import Path\n\n"
UNITTEST_PROBE_BODY = (
    "class ProbeTests(unittest.TestCase):\n"
    "    def test_probe_tool_greets(self):\n"
    "        path = Path(__file__).resolve().parents[1] / 'skills' / 'probe-skill' / 'scripts' / 'tool.py'\n"
    "        spec = importlib.util.spec_from_file_location('probe_tool', path)\n"
    "        module = importlib.util.module_from_spec(spec)\n"
    "        spec.loader.exec_module(module)\n"
    "        self.assertEqual(module.greet(), 'hello')\n"
)
# The child must be able to write bytecode, so it gets none of the settings
# that would hide the writes (a developer shell may export them).
DROP_ENV = ("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX", "PYTEST_ADDOPTS")
SCAN_CASES = ("clean", "ignored", "tracked", "orphan")
LIVE_UNITTEST_SKILL_TARGETS = (
    (".claude", "test_claude_validate_tree.LiveTree.test_veriharness_proof_carrying_verification"),
    ("." + "codex", "test_codex_validate_tree.LiveTree.test_veriharness_proof_carrying_verification"),
    (
        "." + "opencode",
        "test_opencode_validate_tree.TestOpenCodeValidateTreeLiveTree.test_skill_creator_gate_opencode_audit",
    ),
)


def _write_probe_skill(skill: Path) -> Path:
    """Write a minimal skill with one script and return its folder."""
    (skill / "scripts").mkdir(parents=True)
    (skill / "SKILL.md").write_text(SKILL_MD, encoding="utf-8", newline="\n")
    (skill / "scripts" / "tool.py").write_text(TOOL_PY, encoding="utf-8", newline="\n")
    return skill


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run git in ``repo`` and return the finished process without raising."""
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )


def _child_env() -> dict[str, str]:
    """Return this environment without bytecode settings and without plugin autoload."""
    env = {key: value for key, value in os.environ.items() if key not in DROP_ENV}
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    return env


def _run_pytest(tree: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    """Run pytest on the probe tree in a child process that is free to write bytecode."""
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *extra, "tests"],
        cwd=tree,
        env=_child_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )


def _run_plain_unittest(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run ``python -m unittest`` in a child process free to write bytecode."""
    return subprocess.run(
        [sys.executable, "-m", "unittest", *args],
        cwd=cwd,
        env=_child_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )


def _skill_pyc_snapshot(tree: str) -> dict[str, tuple[int, int]]:
    """Snapshot relative paths and file metadata of ``*.pyc`` under ``tree/skills``."""
    skills_dir = REPO_ROOT / tree / "skills"
    return {
        path.relative_to(skills_dir).as_posix(): (path.stat().st_mtime_ns, path.stat().st_size)
        for path in sorted(skills_dir.rglob("*.pyc"))
    }


def _skill_caches(tree: Path) -> list[str]:
    """Return the names of all bytecode files under the tree's skill folders."""
    return sorted(path.name for path in (tree / "skills").rglob("*.pyc"))


def _plant_bytecode(skill: Path, name: str, source: Path) -> Path:
    """Compile ``source`` into ``scripts/__pycache__/<name>`` of the skill and return the file."""
    pyc = skill / "scripts" / "__pycache__" / name
    py_compile.compile(str(source), cfile=str(pyc), doraise=True)
    return pyc


def _scanner_row(skill: Path) -> dict:
    """Return the skill-scanner row of the harness adapter report for one skill."""
    report = skill_gate.run_skill_oss_adapters(skill, harness="claude")
    return next(row for row in report["adapters"] if row.get("tool") == "skill-scanner")


class BytecodeCachePolicyTests(unittest.TestCase):
    """Pytest runs keep skill folders free of bytecode, and the scan still flags any that appear."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_pytest_runs_leave_no_bytecode_in_skill_folders(self) -> None:
        conftest = REPO_ROOT / "conftest.py"
        self.assertTrue(conftest.is_file(), "the repository root needs a conftest.py that stops bytecode writes")
        tree = self.tmp / "tree"
        _write_probe_skill(tree / "skills" / "probe-skill")
        (tree / "tests").mkdir()
        (tree / "tests" / "test_probe.py").write_text(PROBE_TEST, encoding="utf-8", newline="\n")
        (tree / "conftest.py").write_bytes(conftest.read_bytes())
        (tree / "pytest.ini").write_text("[pytest]\n", encoding="utf-8", newline="\n")

        guarded = _run_pytest(tree)
        self.assertEqual(guarded.returncode, 0, guarded.stdout + guarded.stderr)
        self.assertEqual(_skill_caches(tree), [])

        # Control: the same run without the conftest must write the cache, so
        # the empty result above comes from the conftest and not from the setup.
        control = _run_pytest(tree, "--noconftest")
        self.assertEqual(control.returncode, 0, control.stdout + control.stderr)
        self.assertEqual(_skill_caches(tree), [f"tool.{sys.implementation.cache_tag}.pyc"])

    def test_skill_scan_flags_bytecode_whether_git_ignores_or_tracks_it(self) -> None:
        repo = self.tmp / "repo"
        repo.mkdir()
        self.assertEqual(_git(repo, "init", "-q").returncode, 0)
        (repo / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8", newline="\n")
        other = self.tmp / "other_tool.py"
        other.write_text(OTHER_PY, encoding="utf-8", newline="\n")
        skills = {case: _write_probe_skill(repo / case / "probe-skill") for case in SCAN_CASES}
        # A cache built from other source code: stale for this interpreter and
        # unreadable for any other, so the result does not depend on the scanner's Python.
        stale = f"tool.{sys.implementation.cache_tag}.pyc"
        ignored = _plant_bytecode(skills["ignored"], stale, other).relative_to(repo).as_posix()
        tracked = _plant_bytecode(skills["tracked"], stale, other).relative_to(repo).as_posix()
        _plant_bytecode(skills["orphan"], "ghost.cpython-311.pyc", other)
        self.assertEqual(_git(repo, "check-ignore", "-q", "--", ignored).returncode, 0)
        self.assertEqual(_git(repo, "add", "-f", "--", tracked).returncode, 0)
        self.assertEqual(_git(repo, "ls-files", "--", tracked).stdout.strip(), tracked)

        rows = {case: _scanner_row(skills[case]) for case in SCAN_CASES}
        if rows["clean"]["status"] == "TOOL_UNAVAILABLE":
            self.assertEqual({row["status"] for row in rows.values()}, {"TOOL_UNAVAILABLE"})
            return
        self.assertEqual(rows["clean"]["status"], "PASS", rows["clean"])
        for case in SCAN_CASES[1:]:
            with self.subTest(case=case):
                self.assertEqual(rows[case]["status"], "FAIL", rows[case])
                # A timeout or a crash is also FAIL, so require the scanner's own verdict.
                self.assertIn("ISSUES FOUND", rows[case].get("detail", ""), rows[case])

    def test_plain_unittest_discover_guard_stops_skill_bytecode(self) -> None:
        tree = self.tmp / "unittest_tree"
        _write_probe_skill(tree / "skills" / "probe-skill")
        (tree / "tests").mkdir()
        test_file = tree / "tests" / "test_probe.py"
        test_file.write_text(
            f"{UNITTEST_PROBE_HEADER}sys.dont_write_bytecode = True\n\n\n{UNITTEST_PROBE_BODY}",
            encoding="utf-8",
            newline="\n",
        )

        guarded = _run_plain_unittest(tree, "discover", "-s", "tests", "-p", "test_*.py")
        self.assertEqual(guarded.returncode, 0, guarded.stdout + guarded.stderr)
        self.assertEqual(_skill_caches(tree), [])

        # Control: the same plain unittest run without the in-module guard must
        # write the skill bytecode cache, proving the guard above prevented it.
        test_file.write_text(f"{UNITTEST_PROBE_HEADER}\n{UNITTEST_PROBE_BODY}", encoding="utf-8", newline="\n")
        control = _run_plain_unittest(tree, "discover", "-s", "tests", "-p", "test_*.py")
        self.assertEqual(control.returncode, 0, control.stdout + control.stderr)
        self.assertEqual(_skill_caches(tree), [f"tool.{sys.implementation.cache_tag}.pyc"])

    def test_live_non_agents_unittest_skill_tests_leave_no_skill_bytecode(self) -> None:
        for tree, target in LIVE_UNITTEST_SKILL_TARGETS:
            with self.subTest(tree=tree, target=target):
                before = _skill_pyc_snapshot(tree)
                res = _run_plain_unittest(REPO_ROOT / tree / "tests", target)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertEqual(_skill_pyc_snapshot(tree), before)


if __name__ == "__main__":
    unittest.main()
