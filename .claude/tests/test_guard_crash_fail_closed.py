"""Red-team tests proving hook crashes, deep JSON nesting, and errors fail closed across all 4 hooks."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness_core import guard  # noqa: E402

_AG_DIR = "." + "agents"
_CX_DIR = "." + "codex"
_OC_DIR = "." + "opencode"
HOOKS = {
    "antigravity": REPO_ROOT / _AG_DIR / "hooks" / "ag_guard.py",
    "claude": REPO_ROOT / ".claude" / "hooks" / "ag_guard.py",
    "codex": REPO_ROOT / _CX_DIR / "hooks" / "ag_guard.py",
    "opencode": REPO_ROOT / _OC_DIR / "hooks" / "ag_guard.py",
}
HARNESSES = ("antigravity", "claude", "codex", "opencode")


def _nested_json(depth: int, path_val: str, extra: str = "") -> str:
    prefix = f'{{"tool_name": "Read", {extra}"tool_input": {{"file_path": {json.dumps(path_val)}, "x": '
    return prefix + ("[" * depth) + "0" + ("]" * depth) + "}}"


def _posttool_nested_json(depth: int) -> str:
    prefix = '{"tool_name": "WebFetch", "tool_input": {"url": "https://example.com"}, "tool_response": '
    return prefix + ("[" * depth) + '"ok"' + ("]" * depth) + "}"


def _run_hook_raw(
    harness: str, raw_stdin: str, cwd: str, event: str = "PreToolUse"
) -> subprocess.CompletedProcess[str]:
    args = [sys.executable, "-S", str(HOOKS[harness]), "--harness", harness]
    if event != "PreToolUse":
        args.extend(["--event", event])
    return subprocess.run(args, input=raw_stdin, cwd=cwd, capture_output=True, text=True, timeout=10)


def _assert_pretool_deny(tc: unittest.TestCase, harness: str, rc: int, out: str, err: str) -> None:
    if harness == "codex":
        tc.assertEqual(rc, 2, msg=f"codex rc={rc} out={out!r} err={err!r}")
        tc.assertIn("BLOCKED", err)
        return
    tc.assertEqual(rc, 0, msg=f"{harness} rc={rc} out={out!r} err={err!r}")
    data = json.loads(out.strip())
    if harness == "claude":
        hso = data["hookSpecificOutput"]
        tc.assertEqual(hso["permissionDecision"], "deny")
        tc.assertTrue(hso["permissionDecisionReason"])
    else:
        tc.assertEqual(data["decision"], "deny")
        tc.assertTrue(data.get("reason"))


def _assert_posttool_block(tc: unittest.TestCase, harness: str, rc: int, out: str, err: str) -> None:
    if harness == "codex":
        tc.assertEqual(rc, 2, msg=f"codex rc={rc} out={out!r} err={err!r}")
        tc.assertIn("BLOCKED", err)
        return
    tc.assertEqual(rc, 0, msg=f"{harness} rc={rc} out={out!r} err={err!r}")
    data = json.loads(out.strip())
    tc.assertEqual(data["decision"], "block")
    tc.assertTrue(data.get("reason"))


def _run_inproc_cli(harness: str, argv: list[str], stdin_text: str) -> tuple[int, str, str]:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    with (
        mock.patch.object(guard, "_read_stdin_text", return_value=stdin_text),
        redirect_stdout(out_buf),
        redirect_stderr(err_buf),
    ):
        rc = guard.run_cli(["--harness", harness, *argv], default_harness=harness)
    return rc, out_buf.getvalue(), err_buf.getvalue()


class _BrokenStrError(Exception):
    def __str__(self) -> str:
        raise RuntimeError("unprintable exception")


class TestGuardCrashFailClosed(unittest.TestCase):
    """Verify deep nesting, parse ValueErrors, and internal crashes always fail closed."""

    def test_deep_json_nesting_3000_fails_closed_all_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            secret = str(Path(tmp) / ".env")
            depth = 3000 if sys.platform == "win32" else 10000
            pre_raw = _nested_json(depth, secret)
            routed_raw = _nested_json(depth, secret, extra='"hook_event_name": "PostToolUse", ')
            post_raw = _posttool_nested_json(depth)
            for harness in HARNESSES:
                res_pre = _run_hook_raw(harness, pre_raw, tmp, "PreToolUse")
                _assert_pretool_deny(self, harness, res_pre.returncode, res_pre.stdout, res_pre.stderr)
                res_routed = _run_hook_raw(harness, routed_raw, tmp, "PreToolUse")
                _assert_pretool_deny(self, harness, res_routed.returncode, res_routed.stdout, res_routed.stderr)
                res_post = _run_hook_raw(harness, post_raw, tmp, "PostToolUse")
                _assert_posttool_block(self, harness, res_post.returncode, res_post.stdout, res_post.stderr)

    def test_int_max_str_digits_valueerror_fails_closed_all_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            big_num = "9" * 5000
            pre_raw = f'{{"tool_name": "Read", "tool_input": {{"file_path": "notes.txt", "n": {big_num}}}}}'
            post_raw = (
                f'{{"tool_name": "WebFetch", '
                f'"tool_input": {{"url": "https://example.com"}}, "tool_response": {big_num}}}'
            )
            for harness in HARNESSES:
                res_pre = _run_hook_raw(harness, pre_raw, tmp, "PreToolUse")
                _assert_pretool_deny(self, harness, res_pre.returncode, res_pre.stdout, res_pre.stderr)
                res_post = _run_hook_raw(harness, post_raw, tmp, "PostToolUse")
                _assert_posttool_block(self, harness, res_post.returncode, res_post.stdout, res_post.stderr)

    def test_forced_stage_exceptions_fail_closed_all_harnesses(self) -> None:
        valid_pre = json.dumps({"tool_name": "Read", "tool_input": {"file_path": "notes.txt"}})
        for harness in HARNESSES:
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with (
                mock.patch.object(guard, "_read_stdin_text", side_effect=RuntimeError("thread error")),
                redirect_stdout(out_buf),
                redirect_stderr(err_buf),
            ):
                rc = guard.run_cli(["--harness", harness], default_harness=harness)
            _assert_pretool_deny(self, harness, rc, out_buf.getvalue(), err_buf.getvalue())

            for target in ("_parse_pretool_payload", "_extract_ctx", "_evaluate_pretool"):
                exc = RecursionError("deep") if target == "_evaluate_pretool" else RuntimeError("boom")
                with mock.patch.object(guard, target, side_effect=exc):
                    rc2, out2, err2 = _run_inproc_cli(harness, [], valid_pre)
                _assert_pretool_deny(self, harness, rc2, out2, err2)

    def test_forced_telemetry_and_cli_parse_exceptions_fail_closed(self) -> None:
        deny_pre = json.dumps({"tool_name": "Read", "tool_input": {"file_path": ".env"}})
        for harness in HARNESSES:
            with mock.patch.object(guard, "_resolve_blocked_tel_path", side_effect=OSError("stalled share")):
                rc, out, err = _run_inproc_cli(harness, [], deny_pre)
            _assert_pretool_deny(self, harness, rc, out, err)

            out_buf, err_buf = io.StringIO(), io.StringIO()
            with (
                mock.patch.object(guard, "_parse_cli_flags", side_effect=RuntimeError("flag crash")),
                redirect_stdout(out_buf),
                redirect_stderr(err_buf),
            ):
                rc2 = guard.run_cli(["--harness", harness], default_harness=harness)
            _assert_pretool_deny(self, harness, rc2, out_buf.getvalue(), err_buf.getvalue())

    def test_posttool_forced_exceptions_and_bad_responses_fail_closed(self) -> None:
        valid_post = json.dumps({"tool_name": "WebFetch", "tool_input": {"url": "x"}, "tool_response": "clean text"})
        circular: dict = {"decision": "block", "reason": "BLOCKED: circular"}
        circular["self"] = circular
        bad_returns = (
            "not-a-dict",
            {"decision": "mystery"},
            {"decision": "block", "reason": float("nan")},
            circular,
            {"decision": "block", "reason": 123},
        )
        for harness in HARNESSES:
            rc_empty, out_e, err_e = _run_inproc_cli(harness, ["--event", "PostToolUse"], "   ")
            _assert_posttool_block(self, harness, rc_empty, out_e, err_e)

            with mock.patch.object(guard, "_load_prompt_injection_scan", side_effect=RuntimeError("load fail")):
                rc_ld, out_ld, err_ld = _run_inproc_cli(harness, ["--event", "PostToolUse"], valid_post)
            _assert_posttool_block(self, harness, rc_ld, out_ld, err_ld)

            for bad_val in bad_returns:
                fake_pis = mock.Mock()
                fake_pis.handle_hook_stdin.return_value = bad_val
                with mock.patch.object(guard, "_load_prompt_injection_scan", return_value=fake_pis):
                    rc_b, out_b, err_b = _run_inproc_cli(harness, ["--event", "PostToolUse"], valid_post)
                _assert_posttool_block(self, harness, rc_b, out_b, err_b)

    def test_unprintable_and_surrogate_exceptions_do_not_crash_emitter(self) -> None:
        valid_pre = json.dumps({"tool_name": "Read", "tool_input": {"file_path": "notes.txt"}})
        valid_post = json.dumps({"tool_name": "WebFetch", "tool_input": {"url": "x"}, "tool_response": "clean text"})
        for harness in HARNESSES:
            for exc in (_BrokenStrError(), ValueError("lone-\ud800-surrogate")):
                with mock.patch.object(guard, "_extract_ctx", side_effect=exc):
                    rc, out, err = _run_inproc_cli(harness, [], valid_pre)
                _assert_pretool_deny(self, harness, rc, out, err)
                fake_pis = mock.Mock()
                fake_pis.handle_hook_stdin.side_effect = exc
                with mock.patch.object(guard, "_load_prompt_injection_scan", return_value=fake_pis):
                    rc_p, out_p, err_p = _run_inproc_cli(harness, ["--event", "PostToolUse"], valid_post)
                _assert_posttool_block(self, harness, rc_p, out_p, err_p)

    def test_benign_calls_allow_with_zero_false_denials(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            benign = str(Path(tmp) / "notes.txt")
            pre_raw = json.dumps({"tool_name": "Read", "tool_input": {"file_path": benign}, "cwd": tmp})
            post_raw = json.dumps(
                {"tool_name": "Read", "tool_input": {"file_path": benign}, "tool_response": "hello world"}
            )
            for harness in HARNESSES:
                res_pre = _run_hook_raw(harness, pre_raw, tmp, "PreToolUse")
                if harness in ("claude", "codex"):
                    self.assertEqual(res_pre.returncode, 0, msg=res_pre.stderr)
                    self.assertEqual(res_pre.stdout.strip(), "")
                else:
                    self.assertEqual(res_pre.returncode, 0, msg=res_pre.stderr)
                    self.assertEqual(json.loads(res_pre.stdout.strip())["decision"], "allow")
                res_post = _run_hook_raw(harness, post_raw, tmp, "PostToolUse")
                self.assertEqual(res_post.returncode, 0, msg=res_post.stderr)
                if harness == "codex":
                    self.assertEqual(res_post.stdout.strip(), "")
                else:
                    self.assertEqual(json.loads(res_post.stdout.strip()), {})


if __name__ == "__main__":
    unittest.main()
