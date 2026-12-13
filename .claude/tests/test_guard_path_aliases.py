"""Red-team tests for Windows/POSIX path-alias closure (F3) and whole-hook watchdog."""

from __future__ import annotations

import copy
import ctypes
import json
import os
import posixpath
import subprocess
import sys
import tempfile
import time
import unittest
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
_VIEW_TOOL = "view" + "_file"
HOOKS = {
    "antigravity": REPO_ROOT / _AG_DIR / "hooks" / "ag_guard.py",
    "claude": REPO_ROOT / ".claude" / "hooks" / "ag_guard.py",
    "codex": REPO_ROOT / _CX_DIR / "hooks" / "ag_guard.py",
    "opencode": REPO_ROOT / _OC_DIR / "hooks" / "ag_guard.py",
}
HARNESSES = ("antigravity", "claude", "codex", "opencode")
RANK = {"allow": 0, "ask": 1, "deny": 2}
_HOST_ENV = (
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_SESSION_ATTENDED",
    "OPENBOT_AGENT_PROCESS",
    "CLAUDE_AGENT_SDK_CLIENT_APP",
    "CLAUDE_AGENT_SDK_VERSION",
    "CLAUDE_PROJECT_DIR",
    "CODEX_PROJECT_DIR",
    "OPENCODE_PROJECT_DIR",
)


def _clean_env(proj: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _HOST_ENV}
    for key in ("CLAUDE_PROJECT_DIR", "CODEX_PROJECT_DIR", "OPENCODE_PROJECT_DIR"):
        env[key] = proj
    if extra:
        env.update(extra)
    return env


def _run_hook(
    harness: str,
    payload: dict,
    cwd: str,
    proj: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> tuple[str, str]:
    res = subprocess.run(
        [sys.executable, "-S", str(HOOKS[harness]), "--harness", harness],
        input=json.dumps(payload),
        cwd=cwd,
        env=_clean_env(proj or cwd, extra_env),
        capture_output=True,
        text=True,
        timeout=15,
    )
    if harness == "codex":
        if res.returncode == 0:
            return "allow", ""
        return "deny", res.stderr.strip()
    assert res.returncode == 0, f"{harness} exited {res.returncode}: {res.stderr}"
    out = res.stdout.strip()
    if not out:
        return "allow", ""
    data = json.loads(out.splitlines()[-1])
    if harness == "claude":
        hso = data["hookSpecificOutput"]
        return hso.get("permissionDecision", ""), hso.get("permissionDecisionReason", "")
    dec = data.get("decision", "")
    return ("ask" if dec == "force_ask" else dec), data.get("reason", "")


def _read_payload(harness: str, path: str, cwd: str) -> dict:
    if harness == "antigravity":
        return {"toolCall": {"name": _VIEW_TOOL, "args": {"AbsolutePath": path}}, "cwd": cwd}
    key = "filePath" if harness == "opencode" else "file_path"
    tool = "read" if harness == "opencode" else "Read"
    return {"tool_name": tool, "tool_input": {key: path}, "cwd": cwd, "permission_mode": "default"}


def _write_payload(harness: str, path: str, cwd: str, text: str = "x = 1\n") -> dict:
    if harness == "antigravity":
        return {"toolCall": {"name": "write_to_file", "args": {"TargetFile": path, "CodeContent": text}}, "cwd": cwd}
    if harness == "codex":
        patch = f"*** Begin Patch\n*** Update File: {path}\n@@\n-a\n+b\n*** End Patch\n"
        return {"tool_name": "apply_patch", "tool_input": {"command": patch}, "cwd": cwd}
    key = "filePath" if harness == "opencode" else "file_path"
    tool = "write" if harness == "opencode" else "Write"
    return {"tool_name": tool, "tool_input": {key: path, "content": text}, "cwd": cwd, "permission_mode": "default"}


def _shell_payload(harness: str, cmd: str, cwd: str) -> dict:
    if harness == "antigravity":
        return {"toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}, "cwd": cwd}
    return {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": cwd, "permission_mode": "default"}


def _assert_not_looser(
    tc: unittest.TestCase,
    plain_path: str,
    alias_path: str,
    cwd: str,
    mode: str = "read",
) -> None:
    mk = _read_payload if mode == "read" else _write_payload
    for harness in HARNESSES:
        extra = {"CLAUDE_CODE_ENTRYPOINT": "cli"} if harness == "claude" else None
        p_dec, p_why = _run_hook(harness, mk(harness, plain_path, cwd), cwd, extra_env=extra)
        a_dec, a_why = _run_hook(harness, mk(harness, alias_path, cwd), cwd, extra_env=extra)
        tc.assertGreaterEqual(
            RANK[a_dec],
            RANK[p_dec],
            msg=(
                f"{harness} alias={alias_path!r} ({a_dec}: {a_why}) "
                f"looser than plain={plain_path!r} ({p_dec}: {p_why})"
            ),
        )


def _win_short_path(path: Path) -> str | None:
    if os.name != "nt":
        return None
    buf = ctypes.create_unicode_buffer(1024)
    n = ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, len(buf))
    if not n or buf.value.lower() == str(path).lower():
        return None
    return buf.value


def _make_dir_link(link: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def _rm_dir_link(link: Path) -> None:
    if os.name == "nt" and link.exists():
        subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True, timeout=10)
    elif link.is_symlink():
        link.unlink(missing_ok=True)


class TestGuardPathAliases(unittest.TestCase):
    """Verify Windows/POSIX filename-alias closure, fail-closed checks, and watchdog."""

    def _check_win_class1(self, root: Path) -> None:
        for rel in (".env", "pyproject.toml", ".claude/settings.json", "ruff.toml"):
            fp = root / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text("[project]\nname='x'\n", encoding="utf-8")
            mode = "read" if rel == ".env" else "write"
            for suffix in (".", "..", " ."):
                _assert_not_looser(self, str(fp), str(fp) + suffix, str(root), mode=mode)
        edit_plain = _read_payload("claude", str(root / "pyproject.toml"), str(root))
        edit_plain["tool_name"] = "Edit"
        edit_plain["tool_input"].update({"old_string": "name='x'", "new_string": "name='y'"})
        edit_alias = _read_payload("claude", str(root / "pyproject.toml."), str(root))
        edit_alias["tool_name"] = "Edit"
        edit_alias["tool_input"].update({"old_string": "name='x'", "new_string": "name='y'"})
        p_dec, _ = _run_hook("claude", edit_plain, str(root), extra_env={"OPENBOT_AGENT_PROCESS": "1"})
        a_dec, _ = _run_hook("claude", edit_alias, str(root), extra_env={"OPENBOT_AGENT_PROCESS": "1"})
        self.assertGreaterEqual(RANK[a_dec], RANK[p_dec])
        wf_plain = {
            "toolCall": {"name": "run_workflow", "args": {"ScriptPath": str(root / ".env"), "Prompt": "run"}},
            "cwd": str(root),
        }
        wf_alias = {
            "toolCall": {"name": "run_workflow", "args": {"ScriptPath": str(root / ".env") + ". ", "Prompt": "run"}},
            "cwd": str(root),
        }
        wp_dec, _ = _run_hook("antigravity", wf_plain, str(root))
        wa_dec, _ = _run_hook("antigravity", wf_alias, str(root))
        self.assertGreaterEqual(RANK[wa_dec], RANK[wp_dec])

    def test_class1_trailing_dot_and_space_all_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            if os.name == "nt":
                self._check_win_class1(root)
            else:
                (root / "dir").mkdir()
                env_f = root / ".env"
                env_f.write_text("SECRET=1\n", encoding="utf-8")
                _assert_not_looser(self, str(env_f), str(root) + "//.env", str(root))
                _assert_not_looser(self, str(env_f), str(root / "dir" / ".." / ".env"), str(root))
                win_fn = getattr(guard, "_win_fold_lexical", None)
                self.assertIsNotNone(win_fn)
                folded, _, err = win_fn("C:\\tmp\\.env .", "C:\\tmp", shares={})
                self.assertIsNone(err)
                self.assertIn("C:\\tmp\\.env", folded)

    def test_class2_ntfs_streams_and_posix_colon_legality(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_f = root / ".env"
            env_f.write_text("SECRET=1\n", encoding="utf-8")
            pkg_f = root / "pyproject.toml"
            pkg_f.write_text("[project]\nname='x'\n", encoding="utf-8")
            cfg_f = root / ".claude" / "settings.json"
            cfg_f.parent.mkdir()
            cfg_f.write_text("{}\n", encoding="utf-8")
            if os.name == "nt":
                _assert_not_looser(self, str(env_f), str(env_f) + "::$DATA", str(root), mode="read")
                _assert_not_looser(self, str(pkg_f), str(pkg_f) + "::$DATA", str(root), mode="write")
                _assert_not_looser(self, str(pkg_f), str(pkg_f) + ":alt:$DATA", str(root), mode="write")
                _assert_not_looser(self, str(cfg_f), str(cfg_f) + "::$DATA", str(root), mode="write")
                _assert_not_looser(
                    self,
                    str(cfg_f),
                    str(root / ".claude::$INDEX_ALLOCATION" / "settings.json"),
                    str(root),
                    mode="write",
                )
            posix_fn = getattr(guard, "_posix_fold_lexical", None)
            self.assertIsNotNone(posix_fn)
            folded, _, err = posix_fn("/tmp/foo:.env", "/tmp")
            self.assertIsNone(err)
            self.assertIn("/tmp/foo:.env", folded)
            folded2, _, err2 = posix_fn("/tmp/notes:draft.txt", "/tmp")
            self.assertIsNone(err2)
            self.assertIn("/tmp/notes:draft.txt", folded2)

    def test_class3_83_short_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_local = root / ".env.local"
            env_local.write_text("SECRET=1\n", encoding="utf-8")
            pkg = root / "pyproject.toml"
            pkg.write_text("[project]\nname='x'\n", encoding="utf-8")
            cfg = root / ".claude" / "settings.json"
            cfg.parent.mkdir()
            cfg.write_text("{}\n", encoding="utf-8")
            plan = root / "implementation_plan.md"
            plan.write_text("# plan\n", encoding="utf-8")
            tested_short = False
            for fp, mode in ((env_local, "read"), (pkg, "write"), (cfg, "write"), (plan, "write")):
                sp = _win_short_path(fp)
                if sp:
                    tested_short = True
                    _assert_not_looser(self, str(fp), sp, str(root), mode=mode)
            if os.name == "nt" and not tested_short:
                short_cfg = _win_short_path(cfg.parent)
                self.assertTrue(short_cfg is None or "~" in short_cfg)
            exp_fn = getattr(guard, "_expand_spellings", None)
            self.assertIsNotNone(exp_fn)

    def test_class4_parent_segment_aliases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / ".claude" / "settings.json"
            cfg.parent.mkdir()
            cfg.write_text("{}\n", encoding="utf-8")
            aws = root / ".aws" / "credentials"
            aws.parent.mkdir()
            aws.write_text("[default]\n", encoding="utf-8")
            if os.name == "nt":
                _assert_not_looser(self, str(cfg), str(root / ".claude." / "settings.json"), str(root), mode="write")
                _assert_not_looser(self, str(aws), str(root / ".aws." / "credentials"), str(root), mode="read")
            else:
                (root / "link_cl").symlink_to(cfg.parent)
                (root / "link_aws").symlink_to(aws.parent)
                _assert_not_looser(self, str(cfg), str(root / "link_cl" / "settings.json"), str(root), mode="write")
                _assert_not_looser(self, str(aws), str(root / "link_aws" / "credentials"), str(root), mode="read")
                folded, _, err = guard._win_fold_lexical("C:\\tmp\\.aws.\\credentials", "C:\\tmp", shares={})
                self.assertIsNone(err)
                self.assertIn("C:\\tmp\\.aws\\credentials", folded)

    def test_class5_prefixed_loopback_unc_and_fail_closed(self) -> None:
        self.assertTrue(guard._is_win_loopback_host("0-0-0-0-0-0-0-0.ipv6-literal.net"))
        self.assertTrue(guard._is_win_loopback_host("--1s1.ipv6-literal.net"))
        self.assertFalse(guard._is_win_loopback_host("fe80--1s12.ipv6-literal.net"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_f = root / ".env"
            env_f.write_text("SECRET=1\n", encoding="utf-8")
            if os.name == "nt":
                s = str(env_f)
                drive_tail = s[0] + "$\\" + s[3:]
                prefixed = [
                    "\\\\?\\" + s,
                    "\\\\.\\" + s,
                    "\\??\\" + s,
                    "\\\\?\\UNC\\127.0.0.1\\" + drive_tail,
                    "\\\\localhost\\" + drive_tail,
                    "\\\\localhost.\\" + drive_tail,
                ]
                for alias in prefixed:
                    _assert_not_looser(self, s, alias, str(root), mode="read")
                bad_win = [
                    "\\\\?\\GLOBALROOT\\Device\\HarddiskVolume1\\x",
                    "\\\\?\\Volume{00000000-0000-0000-0000-000000000000}\\foo",
                    "\\\\.\\HarddiskVolume1\\foo",
                    "\\\\.\\pipe\\foo",
                    "\\\\127.0.0.1\\NoSuchShareXYZ\\foo",
                    "\\\\--1.ipv6-literal.net\\NoSuchShareXYZ\\foo",
                    "\\\\0-0-0-0-0-0-0-0.ipv6-literal.net\\NoSuchShareXYZ\\foo",
                    "\\\\--1s1.ipv6-literal.net\\NoSuchShareXYZ\\foo",
                ]
                for bad in bad_win:
                    for h in HARNESSES:
                        dec, reason = _run_hook(h, _read_payload(h, bad, str(root)), str(root))
                        self.assertEqual(dec, "deny", msg=f"{h} {bad!r} -> {dec} {reason}")
            else:
                win_fn = getattr(guard, "_win_fold_lexical", None)
                self.assertIsNotNone(win_fn)
                _, _, err = win_fn("\\\\127.0.0.1\\NoSuchShareXYZ\\foo", "C:\\repo", shares={})
                self.assertIsNotNone(err)

    def _check_posix_proc_self(self, root: Path) -> None:
        safe_cwd = root / "safe_cwd"
        safe_cwd.mkdir(exist_ok=True)
        notes = root / "notes.txt"
        notes.write_text("ok\n", encoding="utf-8")
        sym_cwd = root / "sym_cwd"
        sym_cwd.symlink_to("/proc/self/cwd")
        (root / "sym_chain").symlink_to(sym_cwd)
        (root / "sym_proc").symlink_to("/proc")
        (root / "sym_dev").symlink_to("/dev")
        (root / "sym_rel").symlink_to(os.path.relpath("/proc/self/cwd", str(root)))
        (root / "sym_loop_a").symlink_to(root / "sym_loop_b")
        (root / "sym_loop_b").symlink_to(root / "sym_loop_a")
        (root / "sym_ok").symlink_to(notes)
        payload_cwd = str(root / ".aws")
        bad_posix = (
            "/proc/self/cwd/credentials",
            "//proc/self/cwd/credentials",
            "/proc/thread-self/cwd/notes.txt",
            "//proc/thread-self/cwd/notes.txt",
            "/proc/self/root" + str(notes),
            "//proc/self/root" + str(notes),
            "/proc/self/root/.env",
            "/proc/thread-self/cwd/.env",
            "/dev/fd/0",
            "//dev/fd/0",
            "/dev/fd/3",
            str(sym_cwd / "credentials"),
            str(root / "sym_chain" / "credentials"),
            str(root / "sym_proc" / "self" / "cwd" / "credentials"),
            str(root / "sym_dev" / "fd" / "0"),
            str(root / "sym_rel" / "credentials"),
            str(root / "sym_loop_a" / "notes.txt"),
        )
        for p in bad_posix:
            for h in HARNESSES:
                dec, why = _run_hook(h, _read_payload(h, p, payload_cwd), str(safe_cwd))
                self.assertEqual(dec, "deny", msg=f"{h} {p!r} -> {dec} ({why})")
        for p in ("/" + str(notes), str(root / "sym_ok")):
            for h in HARNESSES:
                dec, why = _run_hook(h, _read_payload(h, p, payload_cwd), str(safe_cwd))
                self.assertEqual(dec, "allow", msg=f"{h} {p!r} -> {dec} ({why})")

    def test_class6_traversal_dot_space_and_posix_symlink_dotdot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".aws").mkdir()
            cred = root / ".aws" / "credentials"
            cred.write_text("secret\n", encoding="utf-8")
            (root / "dir").mkdir()
            (root / "scratch").mkdir()
            _assert_not_looser(self, str(cred), str(root / "dir" / ".." / ".aws" / "credentials"), str(root))
            _assert_not_looser(self, str(cred), str(root) + "//.aws//credentials", str(root))
            _assert_not_looser(
                self,
                str(root / "dist" / "app.js"),
                str(root / "scratch" / ".." / "dist" / "app.js"),
                str(root),
                mode="write",
            )
            if os.name == "nt":
                _assert_not_looser(
                    self,
                    str(root / ".env"),
                    str(root / "scratch" / ".. " / ".env"),
                    str(root),
                    mode="write",
                )
                for h in HARNESSES:
                    dec, _ = _run_hook(h, _read_payload(h, str(root / "   " / "x.txt"), str(root)), str(root))
                    self.assertEqual(dec, "deny")
            else:
                (root / ".aws" / "sub").mkdir()
                (root / "proj").mkdir()
                (root / "proj" / "link").symlink_to(root / ".aws" / "sub")
                _assert_not_looser(self, str(cred), str(root / "proj" / "link" / ".." / "credentials"), str(root))
                self._check_posix_proc_self(root)
            posix_fn = getattr(guard, "_posix_fold_lexical", None)
            self.assertIsNotNone(posix_fn)
            for p in (
                "/proc//self/cwd/.env",
                "//proc/self/cwd/credentials",
                "//proc/thread-self/cwd/notes.txt",
                "//proc/self/root/tmp/notes.txt",
                "//dev/fd/0",
            ):
                self.assertIsNotNone(posix_fn(p, "/tmp")[2])
            self.assertTrue(guard._posix_is_proc_self("//proc/self/cwd"))
            self.assertTrue(guard._posix_is_proc_self("//dev/fd/0"))
            self.assertIn("/tmp/sub/.env", posixpath.join("/tmp/sub", ".env"))

    def test_class7_forward_and_reverse_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dotf = root / "dotfiles"
            for sub in ("aws", "docker", "kube", "ag", "cl"):
                (dotf / sub).mkdir(parents=True)
            (dotf / "aws" / "credentials").write_text("k\n", encoding="utf-8")
            (dotf / "docker" / "config.json").write_text("{}\n", encoding="utf-8")
            (dotf / "kube" / "config").write_text("k\n", encoding="utf-8")
            (dotf / "ag" / "mcp_config.json").write_text("{}\n", encoding="utf-8")
            (dotf / "cl" / "settings.json").write_text("{}\n", encoding="utf-8")
            (root / ".gemini").mkdir()
            links = [
                (root / ".aws", dotf / "aws"),
                (root / ".docker", dotf / "docker"),
                (root / ".kube", dotf / "kube"),
                (root / ".gemini" / "antigravity", dotf / "ag"),
                (root / ".claude", dotf / "cl"),
                (root / "fwd_cl", dotf / "cl"),
            ]
            try:
                for lp, tp in links:
                    _make_dir_link(lp, tp)
                _assert_not_looser(
                    self,
                    str(root / ".claude" / "settings.json"),
                    str(root / "fwd_cl" / "settings.json"),
                    str(root),
                    mode="write",
                )
                _assert_not_looser(
                    self, str(root / ".aws" / "credentials"), str(dotf / "aws" / "credentials"), str(root), mode="read"
                )
                _assert_not_looser(
                    self,
                    str(root / ".docker" / "config.json"),
                    str(dotf / "docker" / "config.json"),
                    str(root),
                    mode="read",
                )
                _assert_not_looser(
                    self, str(root / ".kube" / "config"), str(dotf / "kube" / "config"), str(root), mode="read"
                )
                _assert_not_looser(
                    self,
                    str(root / ".gemini" / "antigravity" / "mcp_config.json"),
                    str(dotf / "ag" / "mcp_config.json"),
                    str(root),
                    mode="read",
                )
            finally:
                for lp, _ in links:
                    _rm_dir_link(lp)

    def test_class8_missing_write_targets_via_alias(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            if os.name == "nt":
                _assert_not_looser(self, str(root / ".env"), str(root / ".env."), str(root), mode="write")
                _assert_not_looser(
                    self,
                    str(root / ".aws" / "credentials"),
                    str(root / ".aws." / "credentials"),
                    str(root),
                    mode="write",
                )
                _assert_not_looser(
                    self, str(root / "pyproject.toml"), str(root / "pyproject.toml::$DATA"), str(root), mode="write"
                )
            else:
                (root / "dir").mkdir()
                (root / ".aws").mkdir()
                (root / ".claude").mkdir()
                (root / "link_aws").symlink_to(root / ".aws")
                (root / "link_cl").symlink_to(root / ".claude")
                _assert_not_looser(self, str(root / ".env"), str(root / "dir" / ".." / ".env"), str(root), mode="write")
                _assert_not_looser(
                    self,
                    str(root / ".aws" / "credentials"),
                    str(root / "link_aws" / "credentials"),
                    str(root),
                    mode="write",
                )
                _assert_not_looser(
                    self,
                    str(root / ".claude" / "settings.json"),
                    str(root / "link_cl" / "settings.json"),
                    str(root),
                    mode="write",
                )

    def test_class9_shell_path_tokens_and_benign_sanity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            checks = [
                ("Set-Content .claude\\hooks\\x.py 1", "Set-Content .claude.\\hooks\\x.py 1"),
                (
                    "Set-Content .claude\\hooks\\x.py 1",
                    "Set-Content .claude::$index_allocation\\hooks\\x.py 1",
                ),
                ("echo x > pyproject.toml", "echo x > pyproject.toml."),
                ("echo x > pyproject.toml", "echo x > pyproject.toml::$DATA"),
                ("echo x > pyproject.toml", "echo x > pyproject.toml::$data"),
                ('echo x > "pyproject.toml"', 'echo x > "pyproject.toml . "'),
                ("Get-Content .env", 'Get-Content ".env "'),
                ('Get-Content ".env"', 'Get-Content ".env . "'),
                ("cat .aws/credentials", "cat .aws.//credentials"),
                ("Set-Content (pyproject.toml) 1", "Set-Content (pyproject.toml.) 1"),
                ("Set-Content (pyproject.toml) 1", "Set-Content (pyproject.toml::$DATA) 1"),
                ("Set-Content (pyproject.toml) 1", 'Set-Content ("pyproject.toml . ") 1'),
                (
                    "Set-Content -Path (pyproject.toml),(a.txt) 1",
                    "Set-Content -Path (pyproject.toml.),(a.txt) 1",
                ),
                ('Set-Content ".claude\\hooks\\x.py" 1', 'Set-Content ".claude \\hooks\\x.py . " 1'),
                ('Get-Content ".aws\\credentials"', 'Get-Content ".aws \\credentials . "'),
                (
                    "python -c \"open('pyproject.toml', 'w').write('x')\"",
                    "python -c \"open('pyproject.toml . ', 'w').write('x')\"",
                ),
            ]
            if os.name == "nt":
                checks.extend([
                    ("echo x > .\\pyproject.toml", "echo x > .\\pyproject.toml:alt"),
                    ("echo x > sub/pyproject.toml", "echo x > sub/pyproject.toml:alt"),
                    ("Set-Content (pyproject.toml) 1", "Set-Content (pyproject.toml:alt) 1"),
                ])
            for plain_cmd, alias_cmd in checks:
                for h in HARNESSES:
                    p_dec, _ = _run_hook(h, _shell_payload(h, plain_cmd, str(root)), str(root))
                    a_dec, a_why = _run_hook(h, _shell_payload(h, alias_cmd, str(root)), str(root))
                    self.assertGreaterEqual(RANK[a_dec], RANK[p_dec], msg=f"{h} {alias_cmd!r} -> {a_dec} ({a_why})")
            self.assertEqual(
                guard._fold_shell_seg_paths('Set-Content ".claude\\hooks\\x.py" 1', is_win=True),
                'Set-Content ".claude\\hooks\\x.py" 1',
            )
            self.assertEqual(
                guard._fold_shell_seg_paths('Get-Content ".aws\\credentials"', is_win=True),
                'Get-Content ".aws\\credentials"',
            )
            self.assertEqual(
                guard._fold_shell_seg_paths("Set-Content (pyproject.toml.) 1", is_win=True),
                "Set-Content (pyproject.toml) 1",
            )
            hit = guard._check_python_shell_rules("Set-Content (pyproject.toml.) 1", False)
            self.assertIsNotNone(hit)
            assert hit is not None
            self.assertEqual(hit[0], "deny")
            benign_cmds = (
                "git status",
                "echo hello.",
                "curl https://example.com:8443/path",
                "Get-Content C:\\tmp\\notes.txt",
            )
            with mock.patch.object(guard, "_find_on_path", return_value=None):
                for benign in benign_cmds:
                    ctx = guard._extract_ctx(_shell_payload("claude", benign, str(root)), "claude")
                    dec, rule, _, _ = guard._evaluate_pretool(ctx)
                    self.assertEqual(dec, "allow", msg=f"benign {benign!r} got {dec} {rule}")

    def test_class10_drive_rel_nul_long_and_doubled_seps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_paths = ["a\x00.txt", "a/" * 17000 + "b.txt"]
            if os.name == "nt":
                bad_paths = ["C:pyproject.toml", "C:.env", *bad_paths]
            else:
                self.assertIsNotNone(guard._win_fold_lexical("C:pyproject.toml", "C:\\repo", shares={})[2])
                self.assertIsNone(guard._posix_fold_lexical("C:pyproject.toml", "/tmp")[2])
            for bad in bad_paths:
                for h in HARNESSES:
                    dec, _ = _run_hook(h, _read_payload(h, bad, tmp), tmp)
                    self.assertEqual(dec, "deny", msg=f"{h} {len(bad)} failed open")

    def test_invariants_copy_v4a_scratch_named_denies_and_py311_compat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "dir").mkdir()
            alias_env = ".env." if os.name == "nt" else "dir/../.env"
            patch = (
                "*** Begin Patch\n"
                "*** Update File: src/ok.py\n@@\n-a\n+b\n"
                f"*** Update File: {alias_env}\n@@\n-x\n+y\n"
                "*** End Patch\n"
            )
            args = {"command": patch, "filePaths": ["src/ok.py"]}
            orig = copy.deepcopy(args)
            ctx = guard._extract_ctx({"tool_name": "apply_patch", "tool_input": args, "cwd": str(root)}, "codex")
            with mock.patch.object(guard, "_find_on_path", return_value=None):
                dec, _, _, _ = guard._evaluate_pretool(ctx)
            self.assertEqual(dec, "deny")
            self.assertEqual(args, orig)
            self.assertIn("src/ok.py", args["filePaths"])

            sc = root / "scratch"
            sc.mkdir()
            (root / "pyproject.toml").write_text("[tool.ruff]\nline-length = 88\n", encoding="utf-8")
            (sc / "pyproject.toml").write_text("[tool.ruff]\nline-length = 88\n", encoding="utf-8")
            sc_payload = _write_payload("antigravity", "dist/bundle.js", str(sc))
            sc_dec, _ = _run_hook("antigravity", sc_payload, str(sc), str(root))
            self.assertEqual(sc_dec, "allow")
            rel_dec, _ = _run_hook("antigravity", _write_payload("antigravity", "dist/app.js", str(root)), str(root))
            self.assertEqual(rel_dec, "deny")

            amb_target = "pyproject.toml." if os.name == "nt" else "./pyproject.toml"
            amb_p = {
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": amb_target,
                    "old_string": "[tool.ruff]\nline-length = 88",
                    "new_string": "[tool.ruff]\nline-length = 100",
                },
                "cwd": str(sc),
                "permission_mode": "default",
            }
            amb_dec, _ = _run_hook(
                "claude", amb_p, str(sc), proj=str(root), extra_env={"CLAUDE_CODE_ENTRYPOINT": "cli"}
            )
            self.assertEqual(amb_dec, "deny")

            chk_code = "import sys; from harness_core import guard; print('ctypes' in sys.modules)"
            py311_chk = subprocess.run(
                [sys.executable, "-S", "-c", chk_code],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(py311_chk.stdout.strip(), "False")
            self.assertTrue(hasattr(guard, "_is_link_or_junction"))

    def test_watchdog_deadlines_under_4500ms_all_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stub_dir = root / "bin"
            stub_dir.mkdir()
            if os.name == "nt":
                dcg_cmd = '@cd /d "%SystemRoot%"\r\n@ping -n 7 127.0.0.1 >nul\r\n'
                (stub_dir / "dcg.cmd").write_text(dcg_cmd, encoding="utf-8")
            else:
                dcg_sh = stub_dir / "dcg"
                dcg_sh.write_text("#!/bin/sh\ncd /tmp\nsleep 6\n", encoding="utf-8")
                dcg_sh.chmod(0o755)
            site_dir = root / "site"
            site_dir.mkdir()
            (site_dir / "sitecustomize.py").write_text(
                "import os, time, pathlib\n"
                "_orig_rp = os.path.realpath\n"
                "def _slow_rp(p, *a, **k):\n"
                "    if 'hang_probe' in str(p): time.sleep(10)\n"
                "    return _orig_rp(p, *a, **k)\n"
                "os.path.realpath = _slow_rp\n"
                "_orig_id = pathlib.Path.is_dir\n"
                "def _slow_id(self):\n"
                "    if 'hang_tel' in str(self): time.sleep(10)\n"
                "    return _orig_id(self)\n"
                "pathlib.Path.is_dir = _slow_id\n",
                encoding="utf-8",
            )
            env_rp = _clean_env(str(root), {"PYTHONPATH": str(site_dir) + os.pathsep + str(REPO_ROOT)})
            env_dcg = _clean_env(str(root), {"PATH": str(stub_dir) + os.pathsep + os.environ.get("PATH", "")})
            hang_tel = root / "hang_tel"
            hang_tel.mkdir()
            env_tel = _clean_env(
                str(root),
                {
                    "PYTHONPATH": env_rp["PYTHONPATH"],
                    "CLAUDE_PROJECT_DIR": str(hang_tel),
                    "CODEX_PROJECT_DIR": str(hang_tel),
                    "OPENCODE_PROJECT_DIR": str(hang_tel),
                },
            )
            for h in HARNESSES:
                for label, payload, env in (
                    ("realpath", _read_payload(h, str(root / "hang_probe" / "x.txt"), str(root)), env_rp),
                    ("tel", _read_payload(h, str(root / ".env"), str(root)), env_tel),
                    ("dcg", _shell_payload(h, "git status", str(root)), env_dcg),
                ):
                    if label == "tel":
                        payload["artifactDirectoryPath"] = str(hang_tel)
                    t0 = time.monotonic()
                    res = subprocess.run(
                        [sys.executable, str(HOOKS[h]), "--harness", h],
                        input=json.dumps(payload),
                        cwd=str(root),
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=6,
                    )
                    elapsed = time.monotonic() - t0
                    self.assertLess(elapsed, 4.5, msg=f"{h} {label} took {elapsed:.2f}s")
                    if h == "codex":
                        self.assertEqual(res.returncode, 2, msg=f"{h} {label} rc={res.returncode}")
                    else:
                        self.assertEqual(res.returncode, 0, msg=f"{h} {label} rc={res.returncode} err={res.stderr}")
                        data = json.loads(res.stdout.strip())
                        dec = data["hookSpecificOutput"]["permissionDecision"] if h == "claude" else data["decision"]
                        self.assertEqual(dec, "deny", msg=f"{h} {label} got {data}")


if __name__ == "__main__":
    unittest.main()
