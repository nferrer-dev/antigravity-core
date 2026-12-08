"""Pure-stdlib tests for guard.py CLI --help, TTY fast-path, and bounded stdin read timeout."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness_core import guard  # noqa: E402

AG_GUARD = REPO_ROOT / ".agents" / "hooks" / "ag_guard.py"
_HARNESS_DIR_VARS = ("CLAUDE_PROJECT_DIR", "CODEX_PROJECT_DIR", "OPENCODE_PROJECT_DIR")


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Return subprocess environment isolated from repo-level project telemetry dirs."""
    env = dict(os.environ)
    for key in _HARNESS_DIR_VARS:
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def _close_pipe(stream) -> None:
    """Close a subprocess pipe if still open."""
    if stream is not None and not stream.closed:
        stream.close()


def _terminate_hanging(proc: subprocess.Popen[str]) -> None:
    """Terminate or kill a timed-out subprocess before cleanup."""
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=1.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=1.0)


def _run_with_open_pipe(
    args: list[str],
    cwd: str,
    timeout_env: str | None = None,
    wait_limit: float = 1.5,
) -> tuple[int, str, str, float]:
    """Spawn ag_guard.py with an unclosed stdin pipe and wait up to wait_limit seconds."""
    extra = {"AG_GUARD_STDIN_TIMEOUT_S": timeout_env} if timeout_env is not None else None
    t0 = time.perf_counter()
    proc = subprocess.Popen(
        [sys.executable, "-S", str(AG_GUARD), *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=cwd,
        env=_clean_env(extra),
    )
    try:
        rc = proc.wait(timeout=wait_limit)
        elapsed = time.perf_counter() - t0
        out = proc.stdout.read() if proc.stdout is not None else ""
        err = proc.stderr.read() if proc.stderr is not None else ""
        return rc, out, err, elapsed
    except subprocess.TimeoutExpired:
        _terminate_hanging(proc)
        raise
    finally:
        _close_pipe(proc.stdin)
        _close_pipe(proc.stdout)
        _close_pipe(proc.stderr)


def _run_piped_json(harness: str, payload: dict, cwd: str) -> subprocess.CompletedProcess[str]:
    """Run ag_guard.py with a complete closed JSON payload on stdin."""
    return subprocess.run(
        [sys.executable, "-S", str(AG_GUARD), "--harness", harness],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        timeout=5.0,
        cwd=cwd,
        env=_clean_env(),
    )


def _extract_fail_closed(harness: str, rc: int, out: str, err: str) -> tuple[int, str, str, str]:
    """Normalize per-harness fail-closed output into (rc, decision, rule, detail)."""
    if harness == "codex":
        return rc, "deny", "BLOCKED" if "BLOCKED" in err else "", err
    data = json.loads(out)
    if harness == "claude":
        hs = data["hookSpecificOutput"]
        return rc, hs.get("permissionDecision", ""), "", hs.get("permissionDecisionReason", "")
    return rc, data.get("decision", ""), data.get("rule", ""), data.get("reason", "")


class _FakeTtyStdin:
    """Minimal stdin stub simulating an interactive TTY whose read must never run."""

    def __init__(self, is_tty: bool) -> None:
        self._is_tty = is_tty
        self.read = mock.MagicMock(side_effect=AssertionError("stdin.read should not be called"))

    def isatty(self) -> bool:
        return self._is_tty


class TestGuardStdinTimeout(unittest.TestCase):
    """Verify --help, TTY fast-path, and bounded open-pipe stdin timeouts."""

    def test_help_and_short_h_exit_zero_with_open_stdin_pipe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for flag in ("--help", "-h"):
                rc, out, err, elapsed = _run_with_open_pipe(
                    [flag],
                    cwd=tmp,
                    timeout_env="10.0",
                    wait_limit=1.5,
                )
                self.assertEqual(rc, 0, msg=f"{flag} stderr={err!r}")
                self.assertLess(elapsed, 1.5)
                self.assertIn("Usage:", out)
                self.assertIn("--harness", out)
                self.assertIn("AG_GUARD_STDIN_TIMEOUT_S", out)
                self.assertEqual(err, "")

    def test_help_in_process_does_not_read_stdin(self) -> None:
        for flag in ("--help", "-h"):
            fake_stdin = _FakeTtyStdin(is_tty=False)
            buf = io.StringIO()
            with mock.patch.object(sys, "stdin", fake_stdin), redirect_stdout(buf):
                rc = guard.run_cli([flag])
            self.assertEqual(rc, 0)
            self.assertIn("Usage:", buf.getvalue())
            fake_stdin.read.assert_not_called()

    def test_mocked_isatty_returns_fail_closed_immediately(self) -> None:
        fake_stdin = _FakeTtyStdin(is_tty=True)
        with mock.patch.object(sys, "stdin", fake_stdin):
            self.assertEqual(guard._read_stdin_text(), "")
            fake_stdin.read.assert_not_called()

            ag_out = io.StringIO()
            with redirect_stdout(ag_out):
                ag_rc = guard.run_cli([], default_harness="antigravity")
            self.assertEqual(ag_rc, 0)
            ag_data = json.loads(ag_out.getvalue())
            self.assertEqual(ag_data["decision"], "deny")
            self.assertIn("fail-closed-empty-stdin", ag_data["reason"])

            cx_err = io.StringIO()
            with redirect_stderr(cx_err):
                cx_rc = guard.run_cli([], default_harness="codex")
            self.assertEqual(cx_rc, 2)
            self.assertIn("fail-closed-empty-stdin", cx_err.getvalue())
            fake_stdin.read.assert_not_called()

    def test_stdin_timeout_env_parsing_and_clamping(self) -> None:
        cases = (
            (None, 2.0),
            ("", 2.0),
            ("   ", 2.0),
            ("not-a-number", 2.0),
            ("nan", 2.0),
            ("inf", 2.0),
            ("-inf", 2.0),
            ("0", 2.0),
            ("-3.5", 2.0),
            ("0.001", 0.05),
            ("0.2", 0.2),
            ("999", 30.0),
        )
        for raw, expected in cases:
            clean = _clean_env()
            if raw is not None:
                clean["AG_GUARD_STDIN_TIMEOUT_S"] = raw
            else:
                clean.pop("AG_GUARD_STDIN_TIMEOUT_S", None)
            with mock.patch.dict(os.environ, clean, clear=True):
                self.assertEqual(guard._stdin_timeout_seconds(), expected, msg=f"raw={raw!r}")

    def test_open_pipe_timeout_fails_closed_all_harnesses(self) -> None:
        specs = (
            ("antigravity", 0, ""),
            ("claude", 0, ""),
            ("codex", 2, "BLOCKED"),
            ("opencode", 0, "fail-closed-empty-stdin"),
        )
        with tempfile.TemporaryDirectory() as tmp:
            for harness, exp_rc, exp_rule in specs:
                rc, out, err, elapsed = _run_with_open_pipe(
                    ["--harness", harness],
                    cwd=tmp,
                    timeout_env="0.2",
                    wait_limit=1.5,
                )
                self.assertLess(elapsed, 1.5, msg=f"harness={harness} elapsed={elapsed}")
                got_rc, decision, rule, detail = _extract_fail_closed(harness, rc, out, err)
                self.assertEqual(got_rc, exp_rc, msg=f"harness={harness} out={out!r} err={err!r}")
                self.assertEqual(decision, "deny")
                self.assertIn("fail-closed-empty-stdin", detail)
                if exp_rule:
                    self.assertEqual(rule, exp_rule)

    def test_normal_piped_valid_json_allow_and_deny(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            safe_path = os.path.join(tmp, "notes.txt")
            secret_path = os.path.join(tmp, ".env")

            allow_res = _run_piped_json(
                "antigravity",
                {"toolCall": {"name": "read_file", "args": {"Path": safe_path}}},
                cwd=tmp,
            )
            self.assertEqual(allow_res.returncode, 0, msg=allow_res.stderr)
            self.assertEqual(json.loads(allow_res.stdout)["decision"], "allow")

            deny_res = _run_piped_json(
                "antigravity",
                {"toolCall": {"name": "read_file", "args": {"Path": secret_path}}},
                cwd=tmp,
            )
            self.assertEqual(deny_res.returncode, 0, msg=deny_res.stderr)
            deny_data = json.loads(deny_res.stdout)
            self.assertEqual(deny_data["decision"], "deny")
            self.assertIn("secret-file-access", deny_data["reason"])

            codex_res = _run_piped_json(
                "codex",
                {"tool_name": "read_file", "tool_input": {"file_path": secret_path}},
                cwd=tmp,
            )
            self.assertEqual(codex_res.returncode, 2)
            self.assertIn("secret-file-access", codex_res.stderr)


if __name__ == "__main__":
    unittest.main()
