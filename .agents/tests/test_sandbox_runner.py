"""Unit tests for harness_core/sandbox_runner.py (MXC, srt-mxc, sbx, docker-sandbox, srt)."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_sandbox_runner():
    """Load harness_core/sandbox_runner.py under a unique test module name."""
    sr_path = REPO_ROOT / "harness_core" / "sandbox_runner.py"
    spec = importlib.util.spec_from_file_location("test_sr_mod", sr_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fake_which(available: set[str]):
    """Build deterministic shutil.which stub for Windows/POSIX backend tests."""
    return lambda name: f"C:/tools/{name}.exe" if name in available else None


class SandboxRunnerTests(unittest.TestCase):
    """Hermetic tests for cross-OS sandbox detection, policy generation, and execution."""

    def test_windows_fallback_prefers_mxc_then_srt_mxc(self):
        sr = _load_sandbox_runner()
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            with mock.patch("shutil.which", side_effect=_fake_which({"wxc-exec", "srt", "sbx", "docker"})):
                mxc_plan = sr.build_sandbox_command(["python", "-V"], ws, platform_override="windows", dry_run=True)
            self.assertEqual(mxc_plan["backend"], "mxc")
            self.assertEqual(mxc_plan["tool_status"], "PASS")
            self.assertEqual(mxc_plan["cmd"], ["wxc-exec", "<mxc-policy.json>", "--", "python", "-V"])
            self.assertIn("mxc_policy", mxc_plan)

            with mock.patch("shutil.which", side_effect=_fake_which({"srt", "sbx", "docker"})):
                srt_plan = sr.build_sandbox_command(["python", "-V"], ws, platform_override="windows", dry_run=True)
            self.assertEqual(srt_plan["backend"], "srt-mxc")
            self.assertEqual(srt_plan["cmd"], ["srt", "--", "python", "-V"])
            self.assertEqual(srt_plan["mxc_settings"]["windows"]["backend"], "mxc")

    def test_windows_fallback_sbx_docker_and_unavailable(self):
        sr = _load_sandbox_runner()
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ws_str = str(ws.resolve())
            with mock.patch("shutil.which", side_effect=_fake_which({"sbx", "docker"})):
                sbx_plan = sr.build_sandbox_command(["python", "-V"], ws, platform_override="windows", dry_run=True)
            self.assertEqual(sbx_plan["backend"], "sbx")
            self.assertEqual(sbx_plan["cmd"][:6], ["sbx", "run", "--rm", "shell", ws_str, "--"])

            with mock.patch("shutil.which", side_effect=_fake_which({"docker"})):
                doc_plan = sr.build_sandbox_command(["python", "-V"], ws, platform_override="windows", dry_run=True)
            self.assertEqual(doc_plan["backend"], "docker-sandbox")
            self.assertEqual(doc_plan["cmd"][:6], ["docker", "sandbox", "run", "shell", ws_str, "--"])

            with mock.patch("shutil.which", return_value=None):
                none_plan = sr.build_sandbox_command(["python", "-V"], ws, platform_override="windows", dry_run=True)
            self.assertEqual(none_plan["backend"], "mxc")
            self.assertEqual(none_plan["tool_status"], "TOOL_UNAVAILABLE")

    def test_backend_override_and_platform_validation(self):
        sr = _load_sandbox_runner()
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            with mock.patch(
                "shutil.which",
                side_effect=lambda n: f"C:/tools/{n}.exe" if n in {"wxc-exec", "srt", "docker"} else None,
            ):
                forced = sr.build_sandbox_command(
                    ["python", "-V"],
                    ws,
                    platform_override="windows",
                    backend_override="srt-mxc",
                    dry_run=True,
                )
            self.assertEqual(forced["backend"], "srt-mxc")
            self.assertEqual(forced["tool_status"], "PASS")

            with self.assertRaises(ValueError):
                sr.build_sandbox_command(
                    ["python", "-V"],
                    ws,
                    platform_override="windows",
                    backend_override="srt",
                    dry_run=True,
                )
            with self.assertRaises(ValueError):
                sr.build_sandbox_command(
                    ["python3", "-V"],
                    ws,
                    platform_override="linux",
                    backend_override="mxc",
                    dry_run=True,
                )
            with self.assertRaises(ValueError):
                sr.build_sandbox_command(
                    ["python", "-V"],
                    ws,
                    platform_override="windows",
                    backend_override="bogus",
                    dry_run=True,
                )

    def test_build_wxc_policy_and_windows_mxc_settings_invariants(self):
        sr = _load_sandbox_runner()
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ws_res = str(ws.resolve())
            with mock.patch.dict(os.environ, {"USERPROFILE": "C:\\Users\\example", "SystemRoot": "C:\\Windows"}):
                pol = sr.build_wxc_policy(ws, ["python", "-c", "print('ok')"])
            self.assertEqual(pol["version"], "1.0.0")
            self.assertEqual(pol["containment"], "processcontainer")
            self.assertTrue(pol["lifecycle"]["destroyOnExit"])
            self.assertEqual(pol["process"]["cwd"], ws_res)
            self.assertNotIn("inheritDefaultEnv", pol["process"])
            self.assertEqual(pol["filesystem"]["readwritePaths"], [ws_res])
            self.assertNotIn(ws_res, pol["filesystem"]["readonlyPaths"])
            self.assertEqual(len(pol["filesystem"]["deniedPaths"]), 3)
            self.assertEqual(pol["network"]["egress"], {"default": "deny"})
            self.assertEqual(pol["network"]["ingress"], {"default": "deny", "hostLoopback": "deny"})
            self.assertEqual(pol["ui"], {"disable": False, "clipboard": "none", "injection": False})

            cfg = sr.build_windows_mxc_settings(ws)
            self.assertEqual(cfg["windows"], {"backend": "mxc"})
            self.assertEqual(cfg["filesystem"]["allowWrite"], [ws_res])
            self.assertEqual(cfg["network"]["allowedDomains"], [])

    def test_mxc_run_enforces_probe_gate_and_executes_when_base_container(self):
        sr = _load_sandbox_runner()
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            seen: list[list[str]] = []

            def _mock_fail_probe(cmd, **_kwargs):
                seen.append(list(cmd))
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    json.dumps({"tier": "appcontainer", "error": None}),
                    "",
                )

            with (
                mock.patch("shutil.which", side_effect=lambda n: "C:/tools/wxc-exec.exe" if n == "wxc-exec" else None),
                mock.patch("subprocess.run", side_effect=_mock_fail_probe),
            ):
                blocked = sr.run_sandbox_command(["python", "--version"], ws, platform_override="windows")
            self.assertEqual(blocked["exit_code"], 1)
            self.assertFalse(blocked["executed"])
            self.assertIn("BaseContainer unavailable", blocked["stderr"])
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0][1], "--probe")

            seen.clear()

            def _mock_ok(cmd, **_kwargs):
                seen.append(list(cmd))
                if cmd[1] == "--probe":
                    return subprocess.CompletedProcess(cmd, 0, json.dumps({"tier": "base-container"}), "")
                return subprocess.CompletedProcess(cmd, 0, "Python 3.13.3\n", "")

            with (
                mock.patch("shutil.which", side_effect=lambda n: "C:/tools/wxc-exec.exe" if n == "wxc-exec" else None),
                mock.patch("subprocess.run", side_effect=_mock_ok),
            ):
                passed = sr.run_sandbox_command(["python", "--version"], ws, platform_override="windows")
            self.assertEqual(passed["exit_code"], 0)
            self.assertTrue(passed["executed"])
            self.assertEqual(len(seen), 2)
            self.assertEqual(seen[1][0], "C:/tools/wxc-exec.exe")
            self.assertEqual(seen[1][2:], ["--", "python", "--version"])

    def test_srt_mxc_materializes_settings_file_on_run(self):
        sr = _load_sandbox_runner()
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            captured_settings: list[dict] = []

            def _mock_srt(cmd, **_kwargs):
                cfg_idx = cmd.index("--settings") + 1
                captured_settings.append(json.loads(Path(cmd[cfg_idx]).read_text(encoding="utf-8")))
                return subprocess.CompletedProcess(cmd, 0, "ok\n", "")

            with (
                mock.patch("shutil.which", side_effect=lambda n: "C:/npm/srt.cmd" if n == "srt" else None),
                mock.patch("subprocess.run", side_effect=_mock_srt),
            ):
                res = sr.run_sandbox_command(["python", "--version"], ws, platform_override="windows")
            self.assertEqual(res["exit_code"], 0)
            self.assertTrue(res["executed"])
            self.assertEqual(len(captured_settings), 1)
            self.assertEqual(captured_settings[0]["windows"], {"backend": "mxc"})
            self.assertEqual(captured_settings[0]["filesystem"]["allowWrite"], [str(ws.resolve())])

    def test_python_dash_s_self_test_and_cli_backend_flag(self):
        sr_path = REPO_ROOT / "harness_core" / "sandbox_runner.py"
        st = subprocess.run([sys.executable, "-S", str(sr_path), "--self-test"], capture_output=True, text=True, timeout=15)
        self.assertEqual(st.returncode, 0, st.stdout + st.stderr)
        with tempfile.TemporaryDirectory() as tmp:
            cli = subprocess.run(
                [
                    sys.executable,
                    "-S",
                    str(sr_path),
                    "--dry-run",
                    "--workspace",
                    tmp,
                    "--platform",
                    "windows",
                    "--backend",
                    "mxc",
                    "--json",
                    "--",
                    "python",
                    "--version",
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(cli.returncode, 0, cli.stdout + cli.stderr)
            payload = json.loads(cli.stdout)
            self.assertEqual(payload["backend"], "mxc")
            self.assertEqual(payload["mxc_sdk_package"], "@microsoft/mxc-sdk@1.2.0")

    def test_mxc_probe_rejects_non_dict_json(self):
        sr = _load_sandbox_runner()
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            for raw_stdout, expected_type in (("null", "NoneType"), ("[]", "list")):
                calls: list[tuple[list[str], object]] = []

                def _mock_probe(cmd, raw_out=raw_stdout, seen=calls, **kwargs):
                    seen.append((list(cmd), kwargs.get("timeout")))
                    return subprocess.CompletedProcess(cmd, 0, raw_out, "")

                with (
                    mock.patch("shutil.which", side_effect=_fake_which({"wxc-exec"})),
                    mock.patch("subprocess.run", side_effect=_mock_probe),
                ):
                    res = sr.run_sandbox_command(["python", "--version"], ws, platform_override="windows")
                self.assertEqual(res["exit_code"], 1)
                self.assertFalse(res["executed"])
                self.assertIn(f"MXC probe emitted non-object JSON: {expected_type}", res["stderr"])
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][0][1], "--probe")
                self.assertEqual(calls[0][1], 15)

    def test_mxc_probe_handles_timeout_and_oserror(self):
        sr = _load_sandbox_runner()
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            cases = (
                (subprocess.TimeoutExpired(cmd=["C:/tools/wxc-exec.exe", "--probe", "p"], timeout=15), "timed out"),
                (OSError("Access is denied"), "Access is denied"),
            )
            for exc, expected_msg in cases:
                timeouts: list[object] = []

                def _mock_fail(cmd, err=exc, seen_timeouts=timeouts, **kwargs):
                    seen_timeouts.append(kwargs.get("timeout"))
                    raise err

                with (
                    mock.patch("shutil.which", side_effect=_fake_which({"wxc-exec"})),
                    mock.patch("subprocess.run", side_effect=_mock_fail),
                ):
                    res = sr.run_sandbox_command(["python", "--version"], ws, platform_override="windows")
                self.assertEqual(res["exit_code"], 1)
                self.assertFalse(res["executed"])
                self.assertIn("MXC probe execution failed", res["stderr"])
                self.assertIn(expected_msg, res["stderr"])
                self.assertEqual(timeouts, [15])

    def test_build_wxc_policy_cross_drive_and_dedup_readonly_paths(self):
        sr = _load_sandbox_runner()
        cross_ws = PureWindowsPath("D:\\projects\\repo")
        with (
            mock.patch.object(sr, "_validate_workspace", return_value=cross_ws),
            mock.patch.dict(os.environ, {"SystemDrive": "C:"}),
        ):
            cross_pol = sr.build_wxc_policy(cross_ws, ["python", "--version"])
        self.assertEqual(cross_pol["filesystem"]["readonlyPaths"], ["C:\\", "D:\\"])
        self.assertEqual(cross_pol["filesystem"]["readwritePaths"], ["D:\\projects\\repo"])

        same_ws = PureWindowsPath("C:\\projects\\repo")
        with (
            mock.patch.object(sr, "_validate_workspace", return_value=same_ws),
            mock.patch.dict(os.environ, {"SystemDrive": "c:\\"}),
        ):
            same_pol = sr.build_wxc_policy(same_ws, ["python", "--version"])
        self.assertEqual(same_pol["filesystem"]["readonlyPaths"], ["C:\\"])

        env_without_sysdrive = {k: v for k, v in os.environ.items() if k.casefold() != "systemdrive"}
        with (
            mock.patch.object(sr, "_validate_workspace", return_value=cross_ws),
            mock.patch.dict(os.environ, env_without_sysdrive, clear=True),
        ):
            fallback_pol = sr.build_wxc_policy(cross_ws, ["python", "--version"])
        self.assertEqual(fallback_pol["filesystem"]["readonlyPaths"], ["C:\\", "D:\\"])


if __name__ == "__main__":
    unittest.main()
