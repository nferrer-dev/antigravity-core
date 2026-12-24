"""Unit tests and synthetic multi-repo fixtures for Radar 1 & Radar 2 runner."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness_core import radar_runner  # noqa: E402

RADAR_PY = REPO_ROOT / "harness_core" / "radar_runner.py"
RADARS_DIR = REPO_ROOT / "harness_core" / "radars"
GIT_TEST_ID = ["git", "-c", "user.name=Radar Test", "-c", "user.email=radar@example.invalid"]


_FAKE_TOOL_VERSIONS = {
    "python": ("5.5.0.0", ""),
    "dcg": ("0.18.1\n", "banner box\n"),
    "cgc": ("", "CodeGraphContext 0.6.15\n"),
    "ast-grep": ("ast-grep 0.51.4\n", ""),
    "noodle": ("v0.1.5\n", ""),
    "uv": ("uv 0.13.14", ""),
    "betterleaks": ("betterleaks version 1.10.1", ""),
}


def _fake_probe_tool_result(argv: list[str]) -> dict[str, object]:
    tool = argv[0]
    if tool == "java":
        if argv[1] == "-version":
            return {"status": "passed", "returncode": 0, "command": list(argv), "stdout": "", "stderr": 'openjdk version "21.0.1"'}
        return {"status": "failed", "returncode": 1, "command": list(argv), "stdout": "Version 2.19 of 08 August 2024\n", "stderr": ""}
    if tool == "agnix":
        return {"status": "unavailable", "returncode": None, "command": [], "stdout": "", "stderr": "not found"}
    stdout, stderr = _FAKE_TOOL_VERSIONS.get(tool, ("1.2.3", ""))
    return {"status": "passed", "returncode": 0, "command": list(argv), "stdout": stdout, "stderr": stderr}


def _git_run(root: Path, *args: str) -> None:
    subprocess.run(GIT_TEST_ID + list(args), cwd=str(root), check=True, capture_output=True)


def _write_sample_manifests(root: Path) -> None:
    (root / "pyproject.toml").write_text(
        '[project]\nname = "sample"\nrequires-python = ">=3.11"\n'
        'dependencies = ["httpx>=0.27"]\n[tool.ruff]\nline-length = 120\n',
        encoding="utf-8",
    )
    (root / "package.json").write_text(
        json.dumps({"name": "web", "dependencies": {"zod": "^3.23.0"}, "scripts": {"test": "vitest"}}),
        encoding="utf-8",
    )
    cred_url = "https://" + "demo_user" + ":" + "demo_tok" + "@example.com/pkg.whl"
    (root / "requirements.txt").write_text(f"# comment\n{cred_url}\npytest>=9.0\n", encoding="utf-8")
    (root / ".pre-commit-config.yaml").write_text(
        "repos:\n- repo: https://github.com/astral-sh/ruff-pre-commit\n  rev: v0.9.0\n  hooks:\n  - id: ruff\n",
        encoding="utf-8",
    )
    (root / "Cargo.toml").write_text(
        '[package]\nname = "crate"\nedition = "2021"\n[dependencies]\nserde = "1.0"\n', encoding="utf-8"
    )
    (root / "go.mod").write_text(
        "module example.com/app\ngo 1.23\nrequire (\n\tgithub.com/pkg/errors v0.9.1\n)\n", encoding="utf-8"
    )
    (root / "Dockerfile").write_text("FROM python:3.12-slim\nENV API_KEY=should_not_appear\n", encoding="utf-8")
    (root / "docker-compose.yml").write_text("services:\n  api:\n    image: redis:7\n", encoding="utf-8")
    (root / "Makefile").write_text(".PHONY: test\ntest:\n\tpytest\n", encoding="utf-8")
    (root / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.24)\nproject(core)\n", encoding="utf-8")


def _write_monorepo_manifests(root: Path) -> None:
    svc = root / "services" / "a" / "b" / "c" / "d"
    svc.mkdir(parents=True)
    (svc / "pyproject.toml").write_text('[project]\nname = "svc-a"\ndependencies = ["anyio>=4.0"]\n', encoding="utf-8")
    (svc / "uv.lock").write_text('version = 1\n[[package]]\nname = "anyio"\nversion = "4.8.0"\n', encoding="utf-8")
    deep = root / "too" / "deep" / "a" / "b" / "c" / "d" / "e"
    deep.mkdir(parents=True)
    (deep / "pyproject.toml").write_text('[project]\nname = "too-deep"\n', encoding="utf-8")
    (root / "pytest.ini").write_text("[pytest]\nminversion = 8.0\ntestpaths = tests\n", encoding="utf-8")
    (root / "ruff.toml").write_text('target-version = "py311"\nline-length = 120\n', encoding="utf-8")
    (root / "setup.cfg").write_text(
        "[metadata]\nname = legacy-pkg\n[options]\npython_requires = >=3.11\ninstall_requires =\n    attrs>=24.0\n",
        encoding="utf-8",
    )
    (root / "setup.py").write_text(
        'from setuptools import setup\nsetup(name="setup-pkg", install_requires=["click>=8.1"])\n',
        encoding="utf-8",
    )
    (root / "poetry.lock").write_text('[[package]]\nname = "click"\nversion = "8.1.8"\n', encoding="utf-8")
    (root / "package-lock.json").write_text(
        json.dumps({"name": "web", "lockfileVersion": 3, "packages": {"node_modules/zod": {"version": "3.24.1"}}}),
        encoding="utf-8",
    )
    (root / "systemd").mkdir()
    (root / "systemd" / "worker.service").write_text(
        "[Unit]\nDescription=Worker Daemon\n[Service]\nType=simple\nRestart=always\n"
        "Environment=API_TOKEN=super_secret_env_val\nExecStart=/usr/bin/python3 -m worker\n",
        encoding="utf-8",
    )


class RadarRunnerTests(unittest.TestCase):
    def test_self_test_cli_stdlib_isolated(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-B", "-S", str(RADAR_PY), "--self-test"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("radar_runner.py --self-test: OK", proc.stdout)

    def test_formal_manifest_schema_and_playbooks_exist(self) -> None:
        schema_path = RADARS_DIR / "formal_manifest.schema.json"
        self.assertTrue(schema_path.is_file())
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema["required"], ["schema_version", "specs"])
        self.assertEqual(schema["properties"]["schema_version"]["const"], 1)
        spec_props = schema["$defs"]["formalSpec"]["properties"]
        self.assertEqual(spec_props["engine"]["enum"], ["quint", "z3", "lean", "tla"])
        for field in ("id", "engine", "spec_path", "verify_command", "watched_sources"):
            self.assertIn(field, schema["$defs"]["formalSpec"]["required"])
        for optional_field in ("trace_replay_test", "invariants"):
            self.assertIn(optional_field, spec_props)

        r1 = (RADARS_DIR / "RADAR_1_SOTA.md").read_text(encoding="utf-8")
        r2 = (RADARS_DIR / "RADAR_2_QUALITY_FORMAL.md").read_text(encoding="utf-8")
        self.assertIn("python -B -S", r1)
        self.assertIn("sota-radar (<project>)", r1)
        self.assertIn("Radar Self-Upgrade Track", r1)
        self.assertIn("--include-local-tools", r1)
        self.assertIn("30-day deduplication", r1)
        self.assertIn("python -B -S", r2)
        self.assertIn("quality-formal-radar (<project>)", r2)
        self.assertIn("--fail-on-layer1", r2)
        self.assertIn("Local Run-Outcome Telemetry", r2)
        self.assertIn("formal/manifest.json", r2)
        r3_path = RADARS_DIR / "RADAR_3_REHABILITATION.md"
        self.assertTrue(r3_path.is_file())
        r3 = r3_path.read_text(encoding="utf-8")
        self.assertIn("python -B -S", r3)
        self.assertIn("rehab --repo <path>", r3)
        self.assertIn("rehab-radar (<project>)", r3)
        self.assertIn("radar_runs", r3)
        self.assertIn("routine_no_update", r3)
        self.assertIn("C901", r3)
        self.assertIn("1 to 3", r3)

    def test_inventory_collects_manifests_and_refuses_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _write_sample_manifests(root)
            (root / "scripts").mkdir()
            (root / "scripts" / "lint_helper.py").write_text("print('ok')\n", encoding="utf-8")
            (root / "src").mkdir()
            (root / "src" / "main.py").write_text("x = 1\n", encoding="utf-8")
            secret_files = [
                root / ".env",
                root / ".env.local",
                root / "cert.pem",
                root / "tls.key",
                root / "id_rsa",
                root / "id_ed25519",
                root / "secrets.json",
                root / "bundle.p12",
                root / "store.pfx",
            ]
            for sf in secret_files:
                sf.write_text("SECRET_VALUE=1\n", encoding="utf-8")
                self.assertTrue(radar_runner.is_secret_path(sf), str(sf))
                with self.assertRaises(PermissionError):
                    radar_runner.safe_read_bytes(sf)
            self.assertFalse(radar_runner.is_secret_path(Path("scripts/lint_helper.py")))
            inv = radar_runner.collect_inventory(root)
            self.assertEqual(inv["status"], "ok")
            self.assertFalse(inv["has_formal_manifest"])
            self.assertEqual(inv["skipped_secret_count"], len(secret_files))
            self.assertEqual(inv["skipped_env_template_count"], 0)
            self.assertIn("scripts/lint_helper.py", inv["top_level_scripts"])
            self.assertIn("src", inv["top_level_dirs"])
            by_path = {m["path"]: m for m in inv["manifests"]}
            self.assertEqual(by_path["pyproject.toml"]["deps_truncated"], False)
            self.assertIn("https://[REDACTED]@example.com/pkg.whl", by_path["requirements.txt"]["deps"])
            self.assertNotIn("API_KEY=should_not_appear", json.dumps(by_path["Dockerfile"]))

    def test_formal_manifest_validation_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self.assertTrue(radar_runner.validate_formal_manifest(["not-dict"], root))
            self.assertTrue(radar_runner.validate_formal_manifest({"schema_version": True, "specs": []}, root))
            self.assertTrue(radar_runner.validate_formal_manifest({"schema_version": 2, "specs": []}, root))
            self.assertTrue(radar_runner.validate_formal_manifest({"schema_version": 1, "specs": [], "extra": 1}, root))
            base = {
                "id": "state-machine",
                "engine": "quint",
                "spec_path": "formal/model.qnt",
                "verify_command": "quint run --max-samples 100 formal/model.qnt",
                "trace_replay_test": "tests/test_formal_model.py::test_replay",
                "watched_sources": ["src/core.py"],
                "invariants": ["Safety holds"],
            }
            self.assertEqual(radar_runner.validate_formal_manifest({"schema_version": 1, "specs": [base]}, root), [])
            bad_cases = [
                {**base, "id": "bad id!"},
                {**base, "engine": "coq"},
                {**base, "spec_path": "../secret.qnt"},
                {**base, "spec_path": "/etc/passwd"},
                {**base, "spec_path": "C:/Windows/win.ini"},
                {**base, "watched_sources": ["src/../../etc/shadow"]},
                {**base, "watched_sources": [".env"]},
                {**base, "verify_command": "python -m pytest; whoami"},
                {**base, "verify_command": "bash -c 'pytest'"},
                {**base, "verify_command": "powershell -Command Get-Date"},
                {**base, "trace_replay_test": "tests/foo.py; id"},
                {**base, "trace_replay_test": "tests/foo.py::"},
                {**base, "unknown": "x"},
            ]
            for bad in bad_cases:
                self.assertTrue(radar_runner.validate_formal_manifest({"schema_version": 1, "specs": [bad]}, root))
            dup_errs = radar_runner.validate_formal_manifest({"schema_version": 1, "specs": [base, base]}, root)
            self.assertTrue(any("duplicate" in e for e in dup_errs))

    def test_diff_trigger_matching_exact_prefix_manifest_and_force(self) -> None:
        spec = {
            "id": "guard-z3",
            "engine": "z3",
            "spec_path": "formal/guard_z3.py",
            "verify_command": "python -m pytest -q tests/test_formal_guard.py",
            "trace_replay_test": "tests/test_formal_guard.py::test_invariants",
            "watched_sources": ["harness_core/guard.py", "src/core"],
        }
        self.assertEqual(radar_runner.should_trigger_spec(spec, ["README.md"], False), (False, []))
        self.assertEqual(radar_runner.should_trigger_spec(spec, ["src/core_extra/file.py"], False), (False, []))
        self.assertTrue(radar_runner.should_trigger_spec(spec, ["src/core/sub/file.py"], False)[0])
        self.assertTrue(radar_runner.should_trigger_spec(spec, ["harness_core/guard.py"], False)[0])
        self.assertTrue(radar_runner.should_trigger_spec(spec, ["formal/guard_z3.py"], False)[0])
        self.assertTrue(radar_runner.should_trigger_spec(spec, ["tests/test_formal_guard.py"], False)[0])
        self.assertTrue(radar_runner.should_trigger_spec(spec, ["formal/manifest.json"], False)[0])
        self.assertEqual(radar_runner.should_trigger_spec(spec, [], True), (True, ["force_formal"]))

    def test_rotating_subsystem_deterministic_by_iso_week(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for name in (".git", ".github", "node_modules", "dist", "docs", "alpha", "beta", "gamma"):
                (root / name).mkdir()
            (root / "docs" / "guide.md").write_text("# Doc\n", encoding="utf-8")
            (root / "alpha" / "a.py").write_text("A = 1\n", encoding="utf-8")
            (root / "beta" / "b.ts").write_text("export const x = 1;\n", encoding="utf-8")
            (root / "gamma" / "c.go").write_text("package main\n", encoding="utf-8")

            r0 = radar_runner.select_rotating_subsystem(root, iso_week=3)
            r1 = radar_runner.select_rotating_subsystem(root, iso_week=4)
            self.assertEqual(r0["candidates"], ["alpha", "beta", "gamma"])
            self.assertEqual(r0["selected"], "alpha")
            self.assertEqual(r1["selected"], "beta")

    def test_encoding_check_detects_bom_crlf_and_skips_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "clean.py").write_bytes(b"print('ok')\n")
            (root / "bom.py").write_bytes(b"\xef\xbb\xbfprint('bom')\n")
            (root / "crlf.md").write_bytes(b"# Hi\r\n")
            (root / ".env").write_bytes(b"BAD=\r\n\x00")
            res = radar_runner.check_changed_files_encoding(root, ["clean.py", "bom.py", "crlf.md", ".env"])
            self.assertEqual(res["status"], "failed")
            self.assertEqual(res["checked_files"], 3)
            by_path = {v["path"]: v["issues"] for v in res["violations"]}
            self.assertIn("utf8_bom", by_path["bom.py"])
            self.assertIn("crlf_or_cr", by_path["crlf.md"])
            self.assertNotIn(".env", by_path)

    def test_verify_git_diff_no_manifest_and_zero_pyc_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "pkg").mkdir()
            (root / "pkg" / "mod.py").write_text("VALUE = 1\n", encoding="utf-8")
            _git_run(root, "init")
            _git_run(root, "add", "pkg/mod.py")
            _git_run(root, "commit", "-m", "init")
            (root / "pkg" / "dirty.py").write_text("VALUE = 2\n", encoding="utf-8")

            with mock.patch("harness_core.radar_runner.run_layer1_checks", return_value={"ruff": {"status": "passed"}}):
                report = radar_runner.verify_repo(root, rotate_subsystem=True, timeout_sec=15)

            self.assertEqual(report["status"], "ok")
            self.assertEqual(report["git_status"], "ok")
            self.assertIn("pkg/mod.py", report["changed_files"])
            self.assertIn("pkg/dirty.py", report["changed_files"])
            self.assertEqual(report["deleted_files"], [])
            self.assertFalse(report["commit_cap_hit"])
            self.assertEqual(report["rotating_subsystem"]["selected"], "pkg")
            self.assertEqual(report["formal"]["status"], "no_manifest")
            self.assertFalse((root / "pkg" / "__pycache__").exists())

    def test_formal_execution_quint_typecheck_replay_and_z3_dedupe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for sub in ("formal", "tests", "src"):
                (root / sub).mkdir()
            (root / "formal" / "model.qnt").write_text("module m {}\n", encoding="utf-8")
            (root / "formal" / "guard_z3.py").write_text("assert True\n", encoding="utf-8")
            manifest = {
                "schema_version": 1,
                "specs": [
                    {
                        "id": "quint-spec",
                        "engine": "quint",
                        "spec_path": "formal/model.qnt",
                        "verify_command": "quint run --max-samples 100 formal/model.qnt",
                        "trace_replay_test": "tests/test_replay.py::test_itf",
                        "watched_sources": ["src/state.py"],
                    },
                    {
                        "id": "z3-spec",
                        "engine": "z3",
                        "spec_path": "formal/guard_z3.py",
                        "verify_command": "python -m pytest -q tests/test_z3.py",
                        "trace_replay_test": "tests/test_z3.py",
                        "watched_sources": ["src/guard.py"],
                    },
                ],
            }
            (root / "formal" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            calls: list[list[str]] = []

            def fake_run(argv, _repo_root, _timeout, **_kwargs):
                calls.append(list(argv))
                cmd = [sys.executable if argv[0] == "python" else argv[0], *argv[1:]]
                return {"status": "passed", "returncode": 0, "command": cmd, "stdout": "ok", "stderr": ""}

            with mock.patch("harness_core.radar_runner._run_readonly_cmd", side_effect=fake_run):
                res = radar_runner.run_formal_verification(root, ["src/state.py", "src/guard.py"], False, 30)

            self.assertEqual(res["status"], "passed")
            self.assertEqual(res["specs"][0]["resolved_python"], sys.executable)
            self.assertEqual(res["specs"][1]["resolved_python"], sys.executable)
            self.assertEqual(
                calls,
                [
                    ["quint", "typecheck", "formal/model.qnt"],
                    ["quint", "run", "--max-samples", "100", "formal/model.qnt"],
                    ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_replay.py::test_itf"],
                    ["python", "-m", "pytest", "-q", "tests/test_z3.py"],
                ],
            )
            calls.clear()

            def fail_typecheck(argv, _repo_root, _timeout, **_kwargs):
                calls.append(list(argv))
                return {"status": "failed", "returncode": 1, "command": list(argv), "stdout": "", "stderr": "type error"}

            with mock.patch("harness_core.radar_runner._run_readonly_cmd", side_effect=fail_typecheck):
                failed_res = radar_runner.run_formal_verification(root, ["src/state.py"], False, 30)
            self.assertEqual(failed_res["status"], "failed")
            self.assertEqual(calls, [["quint", "typecheck", "formal/model.qnt"]])

            (root / "formal" / "model.qnt").unlink()
            missing_res = radar_runner.run_formal_verification(root, ["src/state.py"], False, 30)
            self.assertEqual(missing_res["status"], "failed")
            self.assertIn("Missing spec_path", missing_res["specs"][0]["error"])

            (root / "formal" / "manifest.json").write_text('["bad"]', encoding="utf-8")
            bad_res = radar_runner.run_formal_verification(root, [], True, 30)
            self.assertEqual(bad_res["status"], "invalid_manifest")

    def test_timeout_oserror_and_venv_python_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            venv_py = root / ".venv" / "Scripts" / "python.exe"
            venv_py.parent.mkdir(parents=True)
            venv_py.write_text("stub", encoding="utf-8")

            script_cmd, serr = radar_runner._prepare_argv(["python", "tests/t.py"], root)
            self.assertIsNone(serr)
            self.assertEqual(script_cmd, [str(venv_py), "-B", "tests/t.py"])

            with mock.patch("harness_core.radar_runner._python_has_modules", return_value=True):
                prepared, err = radar_runner._prepare_argv(["python", "-m", "pytest", "-q", "tests/t.py"], root)
            self.assertIsNone(err)
            self.assertEqual(prepared, [str(venv_py), "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q", "tests/t.py"])

            bare_pytest, perr = radar_runner._prepare_argv(["pytest", "-q", "tests/t.py"], root)
            if shutil_path := radar_runner.shutil.which("pytest"):
                self.assertIsNone(perr)
                self.assertEqual(bare_pytest, [shutil_path, "-p", "no:cacheprovider", "-q", "tests/t.py"])
            else:
                self.assertIsNone(bare_pytest)
                self.assertIn("Executable not found", perr or "")

            with mock.patch("harness_core.radar_runner.shutil.which", return_value="fake_bin"):
                with mock.patch("harness_core.radar_runner.subprocess.run", side_effect=OSError("boom")):
                    os_res = radar_runner._run_readonly_cmd(["fake_bin"], root, 5)
                self.assertEqual(os_res["status"], "error")
                with mock.patch(
                    "harness_core.radar_runner.subprocess.run",
                    side_effect=subprocess.TimeoutExpired(["fake_bin"], 5),
                ):
                    to_res = radar_runner._run_readonly_cmd(["fake_bin"], root, 5)
                self.assertEqual(to_res["status"], "timeout")

    def test_cli_inventory_and_verify_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "pyproject.toml").write_text('[project]\nname = "cli-demo"\n', encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_inv = radar_runner.main(["inventory", "--repo", str(root), "--json"])
            self.assertEqual(rc_inv, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["command"], "inventory")
            self.assertEqual(payload["repos"][0]["status"], "ok")
            self.assertEqual(radar_runner.main(["inventory", "--repo", str(root / "missing")]), 1)

            (root / "formal").mkdir()
            (root / "formal" / "manifest.json").write_text('{"schema_version": 99}', encoding="utf-8")
            with mock.patch("harness_core.radar_runner.run_layer1_checks", return_value={}):
                with contextlib.redirect_stdout(io.StringIO()):
                    rc_bad = radar_runner.main(["verify", "--repo", str(root), "--json"])
            self.assertEqual(rc_bad, 1)

    def test_cli_rehab_exit_codes_and_output_shape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "src").mkdir()
            (root / "src" / "main.py").write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
            fake = {"status": "passed", "returncode": 0, "command": ["fake"], "stdout": "", "stderr": ""}
            buf = io.StringIO()
            responses = [dict(fake, stdout="true"), fake, fake, fake]
            with mock.patch.object(radar_runner, "_run_readonly_cmd", side_effect=responses):
                with contextlib.redirect_stdout(buf):
                    rc = radar_runner.main(["rehab", "--repo", str(root), "--rotate-subsystem", "--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["command"], "rehab")
            repo = payload["repos"][0]
            self.assertEqual(repo["status"], "ok")
            self.assertEqual(repo["summary"]["code_files"], 1)
            self.assertEqual(repo["rotating_subsystem"]["selected"], "src")
            self.assertIn("style_gate", repo)
            self.assertEqual(radar_runner.main(["rehab", "--repo", str(root / "missing")]), 1)

    def _assert_partial(self, tool: str, failure: str, code: int = 0) -> None:
        section = {"ruff": "complexity", "ty": "ty", "vulture": "dead_code"}[tool]

        def which(name):
            return None if name == tool and failure == "unavailable" else name

        def invoke(argv, **kwargs):
            if argv[0] != tool:
                return subprocess.CompletedProcess(argv, 0, "true" if argv[0] == "git" else "", "")
            if failure == "timeout":
                raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
            if failure == "error":
                raise OSError("cannot start")
            return subprocess.CompletedProcess(argv, code, "unparsed" if failure == "invalid_output" else "f.py:1: bad", "")

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "f.py").write_text("x = 1\n", encoding="utf-8")
            buf = io.StringIO()
            with mock.patch.object(shutil, "which", side_effect=which), \
                    mock.patch.object(subprocess, "run", side_effect=invoke), contextlib.redirect_stdout(buf):
                rc = radar_runner.main(["rehab", "--repo", tmp, "--json"])
        self.assertNotEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["status"], "partial")
        self.assertFalse(payload["silent_allowed"])
        repo = payload["repos"][0]
        self.assertEqual(repo["status"], "partial")
        self.assertEqual(repo["incomplete_checks"], [section])
        self.assertEqual(repo[section]["status"], failure)
        self.assertIsNone(repo[section]["total_findings"])
        self.assertIsNone(repo["summary"][section + "_findings"])

    def test_rehab_missing_tool(self) -> None:
        self._assert_partial("ruff", "unavailable")

    def test_rehab_timeout(self) -> None:
        self._assert_partial("ty", "timeout")

    def test_rehab_os_error(self) -> None:
        self._assert_partial("vulture", "error")

    def test_rehab_crash_and_invalid_exits(self) -> None:
        for tool, code in (("ruff", 2), ("ty", 2), ("ty", 101), ("vulture", 1), ("vulture", 2), ("ruff", -9)):
            with self.subTest(tool=tool, code=code):
                self._assert_partial(tool, "tool_error", code)

    def test_rehab_unparsed_findings_are_not_clean(self) -> None:
        for tool, code in (("ruff", 1), ("ty", 1), ("vulture", 3), ("ty", 0)):
            with self.subTest(tool=tool):
                self._assert_partial(tool, "invalid_output", code)

    def test_rehab_style_read_error_keeps_healthy_peer(self) -> None:
        for name in ("ruff.toml", ".ruff.toml", "pyproject.toml", ".pre-commit-config.yaml"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                self.assertTrue(self._check_style_failure(Path(tmp).resolve(), name))

    def _check_style_failure(self, root: Path, name: str) -> bool:
        bad, good = root / "bad", root / "good"
        bad.mkdir()
        good.mkdir()
        (bad / name).write_text("# ruff C901\n", encoding="utf-8")
        git_ok = {"status": "passed", "returncode": 0, "stdout": "true", "stderr": "", "command": ["git"]}
        args = ["rehab", "--repo", str(bad), "--repo", str(good)]
        output, plain = io.StringIO(), io.StringIO()
        with mock.patch.object(radar_runner, "_run_readonly_cmd", return_value=git_ok), \
                mock.patch.object(radar_runner, "safe_read_text", side_effect=PermissionError("denied")):
            with contextlib.redirect_stdout(output):
                self.assertNotEqual(radar_runner.main(args + ["--json"]), 0)
            with contextlib.redirect_stdout(plain):
                self.assertNotEqual(radar_runner.main(args), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["status"], "partial")
        self.assertFalse(result["silent_allowed"])
        failed, healthy = result["repos"]
        self.assertEqual(failed["status"], "partial")
        self.assertEqual(failed["incomplete_checks"], ["style_gate"])
        style = failed["style_gate"]
        self.assertEqual(style["read_status"][name], "unreadable")
        if name.endswith(".yaml"):
            self.assertIsNone(style["pre_commit_ruff"])
            self.assertIsNone(style["pre_commit_c901"])
        else:
            self.assertIsNone(style["c901_mentioned_in"])
            self.assertIsNone(style["c901_by_file"][name])
        self.assertEqual(healthy["status"], "ok")
        self.assertEqual(healthy["style_gate"]["read_status"][name], "absent")
        self.assertIn(f"{bad}: status=partial", plain.getvalue())
        self.assertIn("incomplete: style_gate", plain.getvalue())
        self.assertIn(f"{good}: status=ok", plain.getvalue())
        return True

    def test_rehab_truncated_style_and_invalid_encoding_are_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "ruff.toml").write_bytes(b" " * radar_runner.MAX_READ_BYTES + b"C901")
            (root / ".pre-commit-config.yaml").write_bytes(b"\xff")
            style = radar_runner._rehab_style_gate(root)
            self.assertEqual(style["status"], "partial")
            self.assertIsNone(style["c901_mentioned_in"])
            self.assertIsNone(style["pre_commit_ruff"])

    def test_rehab_unexpected_stderr_is_not_clean(self) -> None:
        raw = {"status": "passed", "returncode": 0, "stdout": "", "stderr": "could not read", "command": ["ty"]}
        self.assertIsNone(radar_runner._rehab_command_summary(raw, 1)["total_findings"])

    def test_rehab_read_error_on_stderr_or_stdout_not_counted_as_finding(self) -> None:
        cases = (
            ("ruff", "complexity", "", "module.py:1: could not read file"),
            ("ruff", "complexity", "module.py:1: could not read file\n", ""),
            ("ty", "ty", "", "module.py:1: could not read file"),
            ("ty", "ty", "module.py:1: could not read file\n", ""),
            ("vulture", "dead_code", "", "module.py:1: could not read file"),
            ("vulture", "dead_code", "module.py:1: could not read file\n", ""),
        )
        for tool, section, stdout, stderr in cases:
            with self.subTest(tool=tool, stdout=bool(stdout), stderr=bool(stderr)):
                def invoke(argv, **kwargs):
                    if argv[0] == tool:
                        return subprocess.CompletedProcess(argv, 0, stdout, stderr)
                    return subprocess.CompletedProcess(argv, 0, "true" if argv[0] == "git" else "", "")

                with tempfile.TemporaryDirectory() as tmp:
                    (Path(tmp) / "f.py").write_text("x = 1\n", encoding="utf-8")
                    buf = io.StringIO()
                    with mock.patch.object(shutil, "which", side_effect=lambda name: name), \
                            mock.patch.object(subprocess, "run", side_effect=invoke), \
                            contextlib.redirect_stdout(buf):
                        rc = radar_runner.main(["rehab", "--repo", tmp, "--json"])
                self.assertNotEqual(rc, 0)
                payload = json.loads(buf.getvalue())
                self.assertEqual(payload["status"], "partial")
                self.assertFalse(payload["silent_allowed"])
                repo = payload["repos"][0]
                self.assertEqual(repo["incomplete_checks"], [section])
                self.assertEqual(repo[section]["status"], "invalid_output")
                self.assertIsNone(repo[section]["total_findings"])
                self.assertEqual(repo[section]["findings"], [])

    def test_rehab_directory_read_failure_is_not_no_python(self) -> None:
        def denied(_root, *, onerror, **_kwargs):
            onerror(PermissionError("denied"))
            return iter(())

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(os, "walk", side_effect=denied), \
                mock.patch.object(radar_runner, "_git_lines", return_value=(0, ["true"])):
            report = radar_runner.rehab_repo(Path(tmp), rotate_subsystem=True)
        self.assertEqual(report["status"], "partial")
        self.assertIn("file_inventory", report["incomplete_checks"])
        for key in ("complexity", "ty", "dead_code"):
            self.assertIsNone(report["summary"][key + "_findings"])

    def test_rehab_truncated_sample_cannot_be_silent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "main.py").write_text("x = 1\n", encoding="utf-8")
            ok = {"status": "passed", "returncode": 0, "command": ["fake"], "stdout": "", "stderr": ""}
            many = "main.py:1:1: C901 example\n" * (radar_runner.REHAB_MAX_FINDINGS + 1)
            responses = [dict(ok, stdout="true"), dict(ok, stdout=many), ok, ok]
            output = io.StringIO()
            with mock.patch.object(radar_runner, "_run_readonly_cmd", side_effect=responses), \
                    contextlib.redirect_stdout(output):
                self.assertEqual(radar_runner.main(["rehab", "--repo", tmp, "--json"]), 0)
            result = json.loads(output.getvalue())
            self.assertTrue(result["repos"][0]["truncated"])
            self.assertFalse(result["silent_allowed"])

    def test_rehab_all_tools_missing_text_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(shutil, "which", return_value=None):
            (Path(tmp) / "main.py").write_text("x = 1\n", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertNotEqual(radar_runner.main(["rehab", "--repo", tmp, "--json"]), 0)
            repo = json.loads(buf.getvalue())["repos"][0]
            for key in ("complexity", "ty", "dead_code"):
                self.assertIsNone(repo["summary"][key + "_findings"])
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertNotEqual(radar_runner.main(["rehab", "--repo", tmp]), 0)
            self.assertIn("status=partial", buf.getvalue())
            self.assertIn("ty", buf.getvalue())

    def test_rehab_skips_external_link_during_line_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            outside = root.parent / "outside.py"
            outside.write_text("not_for_scan = 1\n", encoding="utf-8")
            link = root / "link.py"
            try:
                link.symlink_to(outside)
                with mock.patch.object(radar_runner, "_count_file_lines") as read:
                    scan = radar_runner._scan_rehab_files(root)
                read.assert_not_called()
            except (OSError, NotImplementedError):
                link.write_text("not_for_scan = 1\n", encoding="utf-8")
                fake_stat = os.stat_result((radar_runner.stat.S_IFLNK | 0o777, 0, 0, 0, 0, 0, 0, 0, 0, 0))
                with mock.patch.object(Path, "lstat", return_value=fake_stat), \
                        mock.patch.object(radar_runner, "_count_file_lines") as read:
                    scan = radar_runner._scan_rehab_files(root)
                read.assert_not_called()
            self.assertEqual(scan["skipped_links"], 1)

    def test_rehab_real_tools_preserve_worktree_and_git_index(self) -> None:
        for tool in ("git", "ruff", "ty", "vulture"):
            self.assertIsNotNone(shutil.which(tool), f"Real integration requires {tool}")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "main.py"
            source.write_text("import math\n", encoding="utf-8")
            (root / "secrets.py").write_text("not valid python !\n", encoding="utf-8")
            _git_run(root, "init")
            _git_run(root, "add", "main.py")
            _git_run(root, "commit", "-m", "fixture")
            changed = source.stat().st_mtime - 60
            os.utime(source, (changed, changed))
            index = root / ".git" / "index"

            def snapshot():
                return {p.relative_to(root): (p.read_bytes(), p.stat().st_mtime_ns)
                        for p in root.rglob("*") if p.is_file() and (p == index or ".git" not in p.parts)}

            before = snapshot()
            self.assertIn(Path(".git/index"), before)
            repo = radar_runner.rehab_repo(root)
            self.assertEqual(before, snapshot())
            self.assertEqual(repo["status"], "ok", repo)
            self.assertEqual(repo["complexity"]["status"], "passed")
            self.assertIn(repo["ty"]["status"], ("passed", "findings"))
            self.assertEqual(repo["dead_code"]["returncode"], 3)
            self.assertIn("math", " ".join(repo["dead_code"]["findings"]))
            for key in ("complexity", "ty", "dead_code"):
                self.assertNotIn("secrets.py", " ".join(repo[key]["findings"]))

    def test_rehab_counts_hotspots_and_passes_exclusions_to_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "src").mkdir()
            (root / "src" / "big.py").write_text("".join(f"V{i} = {i}\n" for i in range(505)), encoding="utf-8")
            (root / "src" / "test_big.py").write_text(
                "".join(f"T{i} = {i}\n" for i in range(501)), encoding="utf-8"
            )
            (root / "src" / "logic.py").write_text("def f(x):\n    return x\n", encoding="utf-8")
            (root / "secrets.py").write_text("protected = 1\n", encoding="utf-8")
            (root / "credentials").mkdir()
            (root / "credentials" / "config.py").write_text("protected = 2\n", encoding="utf-8")
            (root / ".env").write_text("SECRET_VALUE=1\n", encoding="utf-8")
            (root / "ruff.toml").write_text('[lint]\nselect = ["C901"]\n', encoding="utf-8")
            (root / ".pre-commit-config.yaml").write_text(
                "repos:\n- repo: ruff\n  hooks:\n  - id: ruff\n", encoding="utf-8"
            )
            before = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
            calls: list[list[str]] = []

            def fake_run(argv, repo_root, timeout_sec, truncate=True, required_modules=()):
                calls.append(list(argv))
                if argv[0] == "git":
                    return {"status": "passed", "returncode": 0, "stdout": "true", "stderr": "", "command": argv}
                if argv[0] == "ruff":
                    return {
                        "status": "failed",
                        "returncode": 1,
                        "command": list(argv),
                        "stdout": "src/logic.py:1:5: C901 `f` is too complex (13 > 9)\n",
                        "stderr": "",
                    }
                if argv[0] == "ty":
                    return {
                        "status": "failed",
                        "returncode": 1,
                        "command": list(argv),
                        "stdout": "src/logic.py:1:1: warning[unused]\n",
                        "stderr": "",
                    }
                return {
                    "status": "failed",
                    "returncode": 3,
                    "command": list(argv),
                    "stdout": "src/logic.py:1: unused function 'f'\n",
                    "stderr": "",
                }

            with mock.patch.object(radar_runner, "_run_readonly_cmd", side_effect=fake_run), \
                    mock.patch.object(radar_runner, "_count_file_lines", wraps=radar_runner._count_file_lines) as read:
                res = radar_runner.rehab_repo(root, rotate_subsystem=True, timeout_sec=5)

            self.assertEqual({call.args[0].name for call in read.call_args_list}, {"big.py", "test_big.py", "logic.py"})
            self.assertEqual(res["summary"]["skipped_secret_files"], 2)
            self.assertEqual(res["summary"]["skipped_secret_dirs"], 1)
            git_calls = [c for c in calls if c[0] == "git"]
            self.assertEqual(len(git_calls), 1)
            self.assertEqual(git_calls[0][-2:], ["rev-parse", "--is-inside-work-tree"])
            self.assertIn("diff.autoRefreshIndex=false", git_calls[0])
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["thresholds"], {"max_mccabe": 9, "max_file_lines": 500})
            self.assertEqual(res["god_files"]["total"], 2)
            self.assertEqual(res["god_files"]["prod_count"], 1)
            self.assertEqual(res["god_files"]["test_count"], 1)
            self.assertEqual(res["summary"]["complexity_findings"], 1)
            self.assertEqual(res["summary"]["ty_findings"], 1)
            self.assertEqual(res["summary"]["dead_code_findings"], 1)
            self.assertEqual(res["style_gate"]["ruff_config_files"], ["ruff.toml"])
            self.assertEqual(res["style_gate"]["c901_mentioned_in"], ["ruff.toml"])
            self.assertTrue(res["style_gate"]["pre_commit_config"])
            self.assertTrue(res["style_gate"]["pre_commit_ruff"])
            self.assertFalse(res["style_gate"]["pre_commit_c901"])
            tool_calls = [c for c in calls if c[0] != "git"]
            self.assertEqual([c[0] for c in tool_calls], ["ruff", "ty", "vulture"])
            for cmd in tool_calls:
                self.assertIn("secret", " ".join(cmd))
                self.assertIn("credential", " ".join(cmd))
            self.assertIn("--no-fix", tool_calls[0])
            self.assertIn("--select", tool_calls[0])
            self.assertIn("C901", tool_calls[0])
            self.assertIn("lint.mccabe.max-complexity = 9", tool_calls[0])
            after = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
            self.assertEqual(before, after)

    def test_collect_changed_files_large_git_log_not_truncated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            large_paths = [f"pkg/sub_{idx:03d}/module_{idx:03d}.py" for idx in range(260)] + [
                "watched/tail_target.py"
            ]
            large_stdout = "\n".join(large_paths) + "\n"
            self.assertGreater(len(large_stdout), radar_runner.MAX_OUTPUT_CHARS)

            def fake_subproc(cmd, **_kwargs):
                if "rev-parse" in cmd:
                    out = "true\n"
                elif "log" in cmd and "--diff-filter=D" not in cmd:
                    out = large_stdout
                elif "diff" in cmd or "ls-files" in cmd or "--diff-filter=D" in cmd or "rev-list" in cmd:
                    out = ""
                else:
                    out = "HEAD_" + ("X" * (radar_runner.MAX_OUTPUT_CHARS + 500)) + "_TAIL"
                return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

            with mock.patch("harness_core.radar_runner.shutil.which", return_value="git"):
                with mock.patch("harness_core.radar_runner.subprocess.run", side_effect=fake_subproc):
                    git_status, changed = radar_runner.collect_changed_files(root, 7, 15, 30)
                    trunc_res = radar_runner._run_readonly_cmd(["git", "status"], root, 10)

            self.assertEqual(git_status, "ok")
            self.assertEqual(len(changed), 261)
            self.assertIn("watched/tail_target.py", changed)
            self.assertTrue(all("truncated" not in p for p in changed))
            self.assertTrue(trunc_res["stdout"].startswith("HEAD_"))
            self.assertTrue(trunc_res["stdout"].endswith("_TAIL"))
            self.assertIn("...[truncated ", trunc_res["stdout"])

    def test_formal_manifest_symlink_escape_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "formal").mkdir()
            (root / "formal" / "manifest.json").write_text('{"schema_version": 1, "specs": []}', encoding="utf-8")
            with mock.patch("harness_core.radar_runner._is_within_root", return_value=False):
                with mock.patch(
                    "harness_core.radar_runner.safe_read_text",
                    side_effect=AssertionError("must not read escaping manifest"),
                ):
                    res = radar_runner.run_formal_verification(root, [], True, 10)
            self.assertEqual(res["status"], "invalid_manifest")
            self.assertIn("escapes repository root", res["errors"][0])

    def test_p0_1_broken_venv_probe_no_dash_s_tool_resolution_and_b_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            broken_venv = root / ".venv" / "Scripts" / "python.exe"
            broken_venv.parent.mkdir(parents=True)
            broken_venv.write_text("broken", encoding="utf-8")
            venv_ruff = root / ".venv" / "Scripts" / "ruff.exe"
            venv_ruff.write_text("stub", encoding="utf-8")
            venv_ruff.chmod(0o755)
            fallback_venv = root / "venv" / "bin" / "python"
            fallback_venv.parent.mkdir(parents=True)
            fallback_venv.write_text("stub", encoding="utf-8")

            cands = radar_runner._python_candidates(root)
            self.assertEqual(cands[0], str(broken_venv))
            self.assertIn(str(fallback_venv), cands)
            self.assertIn(sys.executable, cands)

            self.assertTrue(radar_runner._python_has_modules(sys.executable, ("json",)))
            self.assertFalse(radar_runner._python_has_modules(sys.executable, ("nonexistent_radar_mod_xyz",)))

            seen_probe_cmds: list[list[str]] = []

            def fake_probe(cmd, **_kwargs):
                seen_probe_cmds.append(list(cmd))
                ok = cmd[0] == sys.executable and "z3" in cmd
                return subprocess.CompletedProcess(cmd, 0 if ok else 1, stdout="", stderr="")

            with mock.patch("harness_core.radar_runner.subprocess.run", side_effect=fake_probe):
                resolved = radar_runner._resolve_python(root, ("z3",))
            self.assertEqual(resolved, sys.executable)
            self.assertTrue(seen_probe_cmds)
            self.assertTrue(all("-S" not in cmd and "-B" in cmd for cmd in seen_probe_cmds))

            # -B in script arguments must not bypass interpreter -B injection
            prepared_script, _ = radar_runner._prepare_argv(["python", "formal/s.py", "-B"], root)
            self.assertEqual(prepared_script, [str(broken_venv), "-B", "formal/s.py", "-B"])
            prepared_bundled, _ = radar_runner._prepare_argv(["python", "-uB", "formal/s.py"], root)
            self.assertEqual(prepared_bundled, [str(broken_venv), "-uB", "formal/s.py"])

            ruff_cmd, ruff_err = radar_runner._prepare_argv(["ruff", "check", "."], root)
            self.assertIsNone(ruff_err)
            self.assertEqual(ruff_cmd, [str(venv_ruff), "check", "."])

            # Formal spec passes required_modules=('z3',) and records resolved_python
            (root / "formal").mkdir()
            (root / "formal" / "z3_spec.py").write_text("print('z3 ok')\n", encoding="utf-8")
            spec = {
                "id": "z3-mod",
                "engine": "z3",
                "spec_path": "formal/z3_spec.py",
                "verify_command": "python formal/z3_spec.py",
                "watched_sources": ["src/app.py"],
            }
            with mock.patch("harness_core.radar_runner._python_has_modules", side_effect=lambda exe, mods: exe == sys.executable):
                with mock.patch("harness_core.radar_runner.subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout="ok", stderr="")):
                    spec_res = radar_runner._execute_formal_spec(spec, root, ["src/app.py"], 15)
            self.assertEqual(spec_res["status"], "passed")
            self.assertEqual(spec_res["resolved_python"], sys.executable)

    def test_p0_2_deep_monorepo_lockfiles_pip_flags_vendor_and_local_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _write_monorepo_manifests(root)
            (root / "vendor" / "pkg").mkdir(parents=True)
            (root / "vendor" / "pkg" / "pyproject.toml").write_text('[project]\nname = "vendored"\n', encoding="utf-8")
            (root / "third_party" / "lib").mkdir(parents=True)
            (root / "third_party" / "lib" / "package.json").write_text('{"name":"tp"}', encoding="utf-8")
            (root / "requirements-extra.txt").write_text(
                "--extra-index-url https://pypi.example.invalid/simple\n"
                "-r base.txt\n-e ./local_pkg\n"
                "httpx>=0.27 --no-binary :all:\n"
                "numpy==2.1.0 \\\n    --hash=sha256:deadbeef \\\n",
                encoding="utf-8",
            )
            many_deps = "\n".join(f"pkg-{i:03d}==1.0.0" for i in range(85))
            (root / "requirements-many.txt").write_text(many_deps + "\n", encoding="utf-8")
            (root / "scripts").mkdir()
            for idx in range(105):
                (root / "scripts" / f"task_{idx:03d}.py").write_text("pass\n", encoding="utf-8")

            inv_default = radar_runner.collect_inventory(root)
            by_path = {m["path"]: m for m in inv_default["manifests"]}
            self.assertIn("services/a/b/c/d/pyproject.toml", by_path)
            self.assertIn("services/a/b/c/d/uv.lock", by_path)
            self.assertNotIn("too/deep/a/b/c/d/e/pyproject.toml", by_path)
            self.assertIn("pytest.ini", by_path)
            self.assertIn("ruff.toml", by_path)
            self.assertIn("setup.cfg", by_path)
            self.assertEqual(by_path["setup.py"]["deps"], ["click>=8.1"])
            self.assertEqual(by_path["poetry.lock"]["deps"], ["click==8.1.8"])
            self.assertEqual(by_path["package-lock.json"]["deps"], ["zod@3.24.1"])
            self.assertEqual(by_path["systemd/worker.service"]["exec_bin"], "python3")
            self.assertNotIn("super_secret_env_val", json.dumps(by_path["systemd/worker.service"]))
            self.assertEqual(by_path["requirements-extra.txt"]["deps"], ["httpx>=0.27", "numpy==2.1.0"])
            self.assertEqual(by_path["requirements-many.txt"]["deps_total"], 85)
            self.assertTrue(by_path["requirements-many.txt"]["deps_truncated"])
            self.assertEqual(len(by_path["requirements-many.txt"]["deps"]), 80)
            self.assertEqual(inv_default["scripts_total"], 105)
            self.assertTrue(inv_default["scripts_truncated"])
            self.assertEqual(len(inv_default["top_level_scripts"]), 100)
            self.assertEqual(
                inv_default["vendored_manifests"],
                ["third_party/lib/package.json", "vendor/pkg/pyproject.toml"],
            )
            self.assertNotIn("vendor/pkg/pyproject.toml", by_path)

            inv_vendor = radar_runner.collect_inventory(root, max_depth=8, include_vendor=True)
            vendor_paths = {m["path"] for m in inv_vendor["manifests"]}
            self.assertIn("vendor/pkg/pyproject.toml", vendor_paths)
            self.assertIn("too/deep/a/b/c/d/e/pyproject.toml", vendor_paths)

            dummy_jar = root / "tools" / "tla2tools.jar"
            dummy_jar.parent.mkdir()
            dummy_jar.write_bytes(b"jar")

            seen_probe_calls: list[tuple[list[str], int]] = []

            def recording_tool(argv, _root, timeout_sec, **_kwargs):
                seen_probe_calls.append((list(argv), timeout_sec))
                return _fake_probe_tool_result(list(argv))

            with mock.patch.dict(os.environ, {"TLA2TOOLS": str(dummy_jar), "JAVA": ""}, clear=False):
                with mock.patch("harness_core.radar_runner._run_readonly_cmd", side_effect=recording_tool):
                    inv_tools = radar_runner.collect_inventory(root, include_local_tools=True)
            expected_cli = {"ruff", "ty", "vulture", "opengrep", "zizmor", "quint", "pytest", "uv", "agnix", "dcg", "betterleaks", "cgc", "ast-grep", "noodle"}
            self.assertTrue(expected_cli.issubset(set(radar_runner.LOCAL_PROBE_CLI_TOOLS)))
            self.assertEqual(set(inv_tools["local_tools"]), set(radar_runner.LOCAL_PROBE_CLI_TOOLS) | {"z3", "tla2tools"})
            self.assertEqual(inv_tools["local_tools"]["ruff"]["version"], "1.2.3")
            self.assertEqual(inv_tools["local_tools"]["uv"]["version"], "uv 0.13.14")
            self.assertEqual(inv_tools["local_tools"]["dcg"]["version"], "0.18.1")
            self.assertEqual(inv_tools["local_tools"]["betterleaks"]["version"], "betterleaks version 1.10.1")
            self.assertEqual(inv_tools["local_tools"]["cgc"]["version"], "CodeGraphContext 0.6.15")
            self.assertEqual(inv_tools["local_tools"]["ast-grep"]["version"], "ast-grep 0.51.4")
            self.assertEqual(inv_tools["local_tools"]["noodle"]["version"], "v0.1.5")
            self.assertEqual(inv_tools["local_tools"]["agnix"], {"status": "unavailable", "version": "", "path": None})
            self.assertEqual(inv_tools["local_tools"]["z3"]["version"], "5.5.0.0")
            self.assertEqual(inv_tools["local_tools"]["tla2tools"]["status"], "available")
            self.assertEqual(inv_tools["local_tools"]["tla2tools"]["version"], "Version 2.19 of 08 August 2024")
            cli_calls = [call for call in seen_probe_calls if call[0][0] not in ("python", "java")]
            self.assertEqual(sorted(c[0][0] for c in cli_calls), sorted(radar_runner.LOCAL_PROBE_CLI_TOOLS))
            self.assertTrue(all(cmd == [cmd[0], "--version"] and t <= 10 for cmd, t in cli_calls))

    def test_p1_1_head_tail_truncation_concise_layer1_and_opengrep_summary(self) -> None:
        long_trace = "[State 0] init\n" + ("middle_line\n" * 800) + "[ok] No violation found\n--seed=0xdeadbeef"
        trunc = radar_runner._truncate_text(long_trace)
        self.assertTrue(trunc.startswith("[State 0] init"))
        self.assertIn("[ok] No violation found", trunc)
        self.assertIn("--seed=0xdeadbeef", trunc)
        self.assertIn("...[truncated ", trunc)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "src").mkdir()
            (root / "src" / "changed.py").write_text("x = 1\n", encoding="utf-8")
            (root / ".opengrep").mkdir()
            noisy_lines = [f"legacy/old_{i:03d}.py:1:1: F401 unused" for i in range(200)]
            noisy_lines.append("src/changed.py:12:5: F401 unused import")
            ruff_stdout = "\n".join(noisy_lines) + "\nFound 201 errors."
            og_payload = {
                "results": [
                    {"check_id": "rule.a", "path": "src/changed.py", "start": {"line": 12}, "extra": {"severity": "WARNING", "message": "bad call"}}
                ],
                "errors": [],
                "paths": {"scanned": [f"src/f_{i:03d}.py" for i in range(70)]},
            }
            seen_cmds: list[list[str]] = []

            def fake_run(argv, _root, _timeout, **_kwargs):
                seen_cmds.append(list(argv))
                if argv[0] == "ruff":
                    return {"status": "failed", "returncode": 1, "command": list(argv), "stdout": ruff_stdout, "stderr": ""}
                if argv[0] == "ty":
                    return {"status": "failed", "returncode": 1, "command": list(argv), "stdout": "legacy/old.py:1:1: error[bad]\nFound 1 diagnostic", "stderr": ""}
                if argv[0] == "opengrep":
                    return {"status": "failed", "returncode": 1, "command": list(argv), "stdout": json.dumps(og_payload), "stderr": ""}
                return {"status": "passed", "returncode": 0, "command": list(argv), "stdout": "", "stderr": ""}

            with mock.patch("harness_core.radar_runner._run_readonly_cmd", side_effect=fake_run):
                layer1 = radar_runner.run_layer1_checks(root, ["src/changed.py"], 30)

            self.assertEqual(layer1["ruff"]["total_findings"], 201)
            self.assertEqual(layer1["ruff"]["changed_files_status"], "failed")
            self.assertEqual(layer1["ruff"]["changed_files_findings"], ["src/changed.py:12:5: F401 unused import"])
            self.assertEqual(layer1["ty"]["total_findings"], 1)
            self.assertEqual(layer1["ty"]["changed_files_status"], "passed")
            self.assertEqual(layer1["opengrep"]["results_count"], 1)
            self.assertEqual(layer1["opengrep"]["scanned_count"], 70)
            self.assertNotIn("stdout", layer1["opengrep"])
            ruff_cmd = next(c for c in seen_cmds if c[0] == "ruff")
            ty_cmd = next(c for c in seen_cmds if c[0] == "ty")
            vulture_cmd = next(c for c in seen_cmds if c[0] == "vulture")
            self.assertIn("--output-format", ruff_cmd)
            self.assertIn("concise", ruff_cmd)
            self.assertIn("--output-format", ty_cmd)
            self.assertIn("concise", ty_cmd)
            self.assertIn("--ignore-names", vulture_cmd)
            self.assertIn("exc_type,exc_val,exc_tb", vulture_cmd)

    def test_p1_2_secret_filter_env_templates_and_secret_dirs(self) -> None:
        secret_paths = [
            "probe.env",
            "prod.env",
            "app_secrets.json",
            "credentials.json",
            "api_tokens.yaml",
            "private_key.txt",
            "cert.p8",
            "store.jks",
            "vault.kdbx",
        ]
        for sp in secret_paths:
            self.assertTrue(radar_runner.is_secret_path(Path(sp)), sp)
        for safe in ("tokenizer.py", "environment.yaml", "dotenv_helper.py", "src/metadata.py"):
            self.assertFalse(radar_runner.is_secret_path(Path(safe)), safe)
        for tpl in (".env.example", "prod.env.sample", ".env.local.template"):
            self.assertTrue(radar_runner.is_env_template_path(Path(tpl)), tpl)
        self.assertFalse(radar_runner.is_env_template_path(Path("config.example")))
        self.assertFalse(radar_runner.is_env_template_path(Path("secrets/.env.example")))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / ".env.example").write_text("SAMPLE=1\n", encoding="utf-8")
            (root / "prod.env.sample").write_text("SAMPLE=2\n", encoding="utf-8")
            (root / "probe.env").write_text("REAL=secret\n", encoding="utf-8")
            (root / "secrets").mkdir()
            (root / "secrets" / "vault.txt").write_text("HIDDEN=1\n", encoding="utf-8")
            with self.assertRaises(PermissionError):
                radar_runner.safe_read_bytes(root / ".env.example")
            with self.assertRaises(PermissionError):
                radar_runner.safe_read_bytes(root / "probe.env")
            inv = radar_runner.collect_inventory(root)
            self.assertEqual(inv["skipped_env_template_count"], 2)
            self.assertEqual(inv["skipped_secret_count"], 1)
            self.assertEqual(inv["skipped_secret_dirs"], 1)

    def test_p1_3_skip_dirs_dot_dir_rotation_and_scripts_gitignore(self) -> None:
        for skipped in ("vendor", "third_party", ".corpus", "data", ".hypothesis", ".uv_cache", "htmlcov", "locks", "logs", "tmp", "demo.egg-info", "demo.dist-info"):
            self.assertTrue(radar_runner._is_skipped_dir(skipped), skipped)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for sub in (".agents/scripts", ".claude/hooks", ".github/workflows", ".opengrep", ".vscode", "harness_core", "vendor/x", "pkg.egg-info", "docs", "scripts"):
                (root / sub).mkdir(parents=True)
            (root / ".agents" / "scripts" / "lint.py").write_text("x = 1\n", encoding="utf-8")
            (root / ".claude" / "hooks" / "h.py").write_text("y = 2\n", encoding="utf-8")
            (root / ".github" / "workflows" / "ci.yml").write_text("on: push\n", encoding="utf-8")
            (root / ".opengrep" / "r.yaml").write_text("rules: []\n", encoding="utf-8")
            (root / "harness_core" / "main.py").write_text("z = 3\n", encoding="utf-8")
            (root / "vendor" / "x" / "v.py").write_text("v = 4\n", encoding="utf-8")
            (root / "pkg.egg-info" / "e.py").write_text("e = 5\n", encoding="utf-8")
            (root / "docs" / "guide.md").write_text("# Doc\n", encoding="utf-8")
            (root / "scripts" / "build.ps1").write_text("Write-Output 'ok'\n", encoding="utf-8")
            (root / "run.py").write_text("print(1)\n", encoding="utf-8")
            (root / "ignored_run.py").write_text("print(2)\n", encoding="utf-8")
            (root / "runtime.log").write_text("log\n", encoding="utf-8")
            (root / "README.md").write_text("# Readme\n", encoding="utf-8")
            (root / ".gitignore").write_text("ignored_run.py\nruntime.log\n", encoding="utf-8")
            _git_run(root, "init")
            _git_run(root, "add", ".gitignore", "README.md", "run.py")
            _git_run(root, "commit", "-m", "init")

            rot = radar_runner.select_rotating_subsystem(root, iso_week=1)
            self.assertEqual(rot["candidates"], [".agents", ".claude", "harness_core", "scripts"])
            inv = radar_runner.collect_inventory(root)
            self.assertIn("run.py", inv["top_level_scripts"])
            self.assertIn("scripts/build.ps1", inv["top_level_scripts"])
            self.assertIn(".agents/scripts/lint.py", inv["top_level_scripts"])
            self.assertNotIn("ignored_run.py", inv["top_level_scripts"])
            self.assertNotIn("README.md", inv["top_level_scripts"])
            self.assertIn("README.md", inv["root_files"])
            self.assertNotIn("runtime.log", inv["root_files"])

    def test_p1_4_streaming_utf8_extra_types_and_autocrlf_git_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            # 3-byte UTF-8 euro sign straddling the 65536 and 262144 byte chunk boundaries
            pad = b"a" * (radar_runner.MAX_READ_BYTES - 1)
            (root / "large.jsonl").write_bytes(pad + "€\n".encode("utf-8"))
            (root / "bad_tail.jsonl").write_bytes((b"a" * (radar_runner.MAX_READ_BYTES + 100)) + b"\xff\n")
            ext_files = ["Dockerfile", "Makefile", "LICENSE", ".gitattributes", ".gitignore", ".semgrepignore", ".cgcignore"]
            for ef in ext_files:
                (root / ef).write_bytes(b"ok\n")
            res = radar_runner.check_changed_files_encoding(root, ["large.jsonl", "bad_tail.jsonl", *ext_files])
            self.assertEqual(res["checked_files"], 9)
            by_path = {v["path"]: v["issues"] for v in res["violations"]}
            self.assertNotIn("large.jsonl", by_path)
            self.assertEqual(by_path["bad_tail.jsonl"], ["invalid_utf8"])

            # Git repo with core.autocrlf=true and .gitattributes eol=crlf
            git_root = Path(tmp) / "autocrlf_repo"
            git_root.mkdir()
            git_root = git_root.resolve()
            _git_run(git_root, "init")
            _git_run(git_root, "config", "core.autocrlf", "true")
            (git_root / ".gitattributes").write_bytes(b"*.ps1 text eol=crlf\n")
            (git_root / "unix.py").write_bytes(b"x = 1\n")
            (git_root / "bom.py").write_bytes(b"\xef\xbb\xbfy = 2\n")
            (git_root / "win.ps1").write_bytes(b"Write-Host 1\r\n")
            _git_run(git_root, "add", ".gitattributes", "unix.py", "bom.py", "win.ps1")
            _git_run(git_root, "commit", "-m", "init")
            (git_root / "unix.py").write_bytes(b"x = 1\r\n")
            (git_root / "bom.py").write_bytes(b"\xef\xbb\xbfy = 2\r\n")
            (git_root / "untracked.py").write_bytes(b"z = 3\r\n")

            idx = git_root / ".git" / "index"
            idx_before = idx.read_bytes()
            git_res = radar_runner.check_changed_files_encoding(
                git_root, ["unix.py", "bom.py", "win.ps1", "untracked.py"]
            )
            self.assertEqual(idx.read_bytes(), idx_before)
            self.assertEqual(git_res["status"], "failed")
            git_by_path = {v["path"]: v["issues"] for v in git_res["violations"]}
            self.assertNotIn("unix.py", git_by_path)
            self.assertNotIn("win.ps1", git_by_path)
            self.assertEqual(git_by_path["bom.py"], ["utf8_bom"])
            self.assertEqual(git_by_path["untracked.py"], ["crlf_or_cr"])

    def test_p2_1_git_deleted_files_commit_cap_and_fail_on_layer1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _git_run(root, "init")
            (root / "old.py").write_text("OLD = 1\n", encoding="utf-8")
            _git_run(root, "add", "old.py")
            _git_run(root, "commit", "-m", "c1")
            for idx in (2, 3):
                (root / f"step_{idx}.py").write_text(f"S = {idx}\n", encoding="utf-8")
                _git_run(root, "add", f"step_{idx}.py")
                _git_run(root, "commit", "-m", f"c{idx}")
            (root / "old.py").unlink()
            (root / "new.py").write_text("NEW = 4\n", encoding="utf-8")
            (root / "caf\u00e9.py").write_text("U = 1\n", encoding="utf-8")
            _git_run(root, "add", "-A")
            _git_run(root, "commit", "-m", "c4")

            capped = radar_runner.collect_git_diff_info(root, since_days=7, last_commits=2, timeout_sec=15)
            self.assertTrue(capped["commit_cap_hit"])
            self.assertIn("old.py", capped["deleted_files"])
            self.assertNotIn("old.py", capped["changed_files"])
            self.assertIn("new.py", capped["changed_files"])
            self.assertIn("caf\u00e9.py", capped["changed_files"])

            uncapped = radar_runner.collect_git_diff_info(root, since_days=7, last_commits=10, timeout_sec=15)
            self.assertFalse(uncapped["commit_cap_hit"])

            fake_layer1 = {"ruff": {"status": "failed"}, "encoding": {"status": "passed"}}
            with mock.patch("harness_core.radar_runner.run_layer1_checks", return_value=fake_layer1):
                with contextlib.redirect_stdout(io.StringIO()):
                    rc_default = radar_runner.main(["verify", "--repo", str(root), "--json"])
                    rc_strict = radar_runner.main(["verify", "--repo", str(root), "--fail-on-layer1", "--json"])
            self.assertEqual(rc_default, 0)
            self.assertEqual(rc_strict, 1)


    def test_tla_manifest_validation_and_readonly_command_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "formal").mkdir()
            (root / "formal" / "Model.tla").write_text("---- MODULE Model ----\n====\n", encoding="utf-8")
            (root / "formal" / "Model.cfg").write_text("INIT Init\n", encoding="utf-8")
            valid_java = {
                "id": "tla-tlc",
                "engine": "tla",
                "spec_path": "formal/Model.tla",
                "verify_command": "java tlc2.TLC -config formal/Model.cfg formal/Model.tla",
                "watched_sources": ["src/state.py"],
            }
            valid_sc = {
                "id": "tla-statechart",
                "engine": "tla",
                "spec_path": "formal/Model.tla",
                "verify_command": "python .agents/skills/statechart/scripts/statechart_runner.py formal/Model.tla --config formal/Model.cfg",
                "watched_sources": ["src/state.py"],
            }
            valid_sany = {
                "id": "tla-sany",
                "engine": "tla",
                "spec_path": "formal/Model.tla",
                "verify_command": "java tla2sany.SANY formal/Model.tla",
                "watched_sources": ["src/state.py"],
            }
            valid_jvm_flags = {
                "id": "tla-jvm",
                "engine": "tla",
                "spec_path": "formal/Model.tla",
                "verify_command": (
                    "java -Xmx512m -XX:+UseParallelGC --class-path=tla2tools.jar "
                    "tlc2.TLC -workers auto -deadlock -config formal/Model.cfg formal/Model.tla"
                ),
                "watched_sources": ["src/state.py"],
            }
            self.assertEqual(
                radar_runner.validate_formal_manifest(
                    {"schema_version": 1, "specs": [valid_java, valid_sc, valid_sany, valid_jvm_flags]}, root
                ),
                [],
            )
            bad_cmds = (
                "java tlc2.TLC -metadir states formal/Model.tla",
                "java tlc2.TLC -dump dot out.dot formal/Model.tla",
                "java tlc2.TLC -o out.txt formal/Model.tla",
                "java tlc2.TLC -recover prev formal/Model.tla",
                "java tlc2.TLC -simulate file=simtrace,num=1 -config formal/Model.cfg formal/Model.tla",
                "java -Djava.io.tmpdir=. tlc2.TLC -config formal/Model.cfg formal/Model.tla",
                "java -DTLA-Library=../../secret tlc2.TLC -config formal/Model.cfg formal/Model.tla",
                "java -Xlog:gc=info:file=leaked.log tlc2.TLC -config formal/Model.cfg formal/Model.tla",
                "java -XX:+UnlockDiagnosticVMOptions -XX:+LogVMOutput -XX:LogFile=vm_leaked.log tlc2.TLC -config formal/Model.cfg formal/Model.tla",
                "java -javaagent:evil.jar tlc2.TLC formal/Model.tla",
                "java @.env tlc2.TLC -config formal/Model.cfg formal/Model.tla",
                "java --class-path .env tlc2.TLC formal/Model.tla",
                "java --class-path=.env tlc2.TLC formal/Model.tla",
                "java -cp ok.jar:.env tlc2.TLC formal/Model.tla",
                "java -cp ok.jar;.env tlc2.TLC formal/Model.tla",
                "java -jar .env formal/Model.tla",
                "java -cp $TLA2TOOLS tlc2.TLC formal/Model.tla",
                "java -cp .env tlc2.TLC formal/Model.tla",
                "java -cp ../secret.jar tlc2.TLC formal/Model.tla",
                "java tlc2.TLC -config .env formal/Model.tla",
                "java tlc2.TLC formal/Model.tla::$DATA",
                "java -cp tla2tools.jar -cp .env tlc2.TLC formal/Model.tla",
                "node harness_core/statechart/statechart.ts formal/Model.tla",
                "python .agents/skills/statechart/scripts/statechart_runner.py .env",
                "python .agents/skills/statechart/scripts/statechart_runner.py formal/Model.tla --out repo_out",
                "python .agents/skills/statechart/scripts/statechart_runner.py formal/Model.tla --java /bin/sh",
                "python -c 'print(1)' formal/Model.tla",
            )
            for bad in bad_cmds:
                errs = radar_runner.validate_formal_manifest(
                    {"schema_version": 1, "specs": [{**valid_java, "verify_command": bad}]},
                    root,
                )
                self.assertTrue(errs, f"Expected TLA command rejection for: {bad}")

            for bad_java in (root / ".env", root / ".env.example"):
                with mock.patch.dict(os.environ, {"JAVA": str(bad_java)}, clear=False):
                    self.assertEqual(radar_runner._resolve_java_bin("java"), "java")

            self.assertIn(".tla", radar_runner.TEXT_CHECK_EXTS)
            self.assertIn(".tla", radar_runner.CODE_EXTS)
            (root / "formal" / "Model.tla").write_bytes(b"---- MODULE Model ----\r\n====\r\n")
            enc_res = radar_runner.check_changed_files_encoding(root, ["formal/Model.tla"])
            self.assertEqual(enc_res["status"], "failed")
            self.assertEqual(enc_res["violations"][0]["issues"], ["crlf_or_cr"])

    def test_tla_b1_b2_live_isolation_and_direct_argv_defense(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "formal").mkdir()
            (root / "src").mkdir()
            (root / "src" / "state.py").write_text("X = 1\n", encoding="utf-8")
            (root / ".env").write_text("MY_SUPER_SECRET_TOKEN=leaked_value_12345\n", encoding="utf-8")
            (root / "formal" / "Toy.tla").write_text(
                "---- MODULE Toy ----\n"
                "VARIABLE x\n"
                "Init == x = 0\n"
                "Next == x' = x\n"
                "Inv == x = 0\n"
                "====\n",
                encoding="utf-8",
            )
            (root / "formal" / "Toy.cfg").write_text("INIT Init\nNEXT Next\nINVARIANT Inv\n", encoding="utf-8")
            unsafe_cmds = (
                "java -Djava.io.tmpdir=. tlc2.TLC -config formal/Toy.cfg formal/Toy.tla",
                "java -DTLA-Library=../../secret tlc2.TLC -config formal/Toy.cfg formal/Toy.tla",
                "java tlc2.TLC -simulate file=simtrace,num=1 -config formal/Toy.cfg formal/Toy.tla",
                "java tlc2.TLC -recover prev -config formal/Toy.cfg formal/Toy.tla",
                "java -Xlog:gc=info:file=leaked.log tlc2.TLC -config formal/Toy.cfg formal/Toy.tla",
                "java -XX:+UnlockDiagnosticVMOptions -XX:+LogVMOutput -XX:LogFile=vm_leaked.log tlc2.TLC -config formal/Toy.cfg formal/Toy.tla",
                "java -javaagent:evil.jar tlc2.TLC -config formal/Toy.cfg formal/Toy.tla",
                "java -agentpath:evil.so tlc2.TLC -config formal/Toy.cfg formal/Toy.tla",
                "java -agentlib:jdwp tlc2.TLC -config formal/Toy.cfg formal/Toy.tla",
                "node harness_core/statechart/statechart.ts formal/Toy.tla",
                "java @.env tlc2.TLC -config formal/Toy.cfg formal/Toy.tla",
                "java --class-path .env tlc2.TLC formal/Toy.tla",
                "java --class-path=.env tlc2.TLC formal/Toy.tla",
                "java -jar .env formal/Toy.tla",
                "python .agents/skills/statechart/scripts/statechart_runner.py .env",
            )
            for bad_cmd in unsafe_cmds:
                spec = {
                    "id": "toy-bad",
                    "engine": "tla",
                    "spec_path": "formal/Toy.tla",
                    "verify_command": bad_cmd,
                    "watched_sources": ["src/state.py"],
                }
                (root / "formal" / "manifest.json").write_text(
                    json.dumps({"schema_version": 1, "specs": [spec]}), encoding="utf-8"
                )
                before_files = sorted(str(p.relative_to(root)) for p in root.rglob("*"))
                man_res = radar_runner.run_formal_verification(root, ["src/state.py"], False, 15)
                self.assertEqual(man_res["status"], "invalid_manifest", bad_cmd)

                prep_argv, prep_err = radar_runner._prepare_tla_verify_argv(
                    shlex.split(bad_cmd, posix=True), root, root / "tla_tmp", spec_rel="formal/Toy.tla"
                )
                self.assertIsNone(prep_argv, bad_cmd)
                self.assertIsNotNone(prep_err, bad_cmd)

                direct_res = radar_runner._execute_formal_spec(spec, root, ["src/state.py"], 15)
                self.assertEqual(direct_res["status"], "failed", bad_cmd)
                self.assertNotIn("MY_SUPER_SECRET_TOKEN", json.dumps(direct_res), bad_cmd)
                after_files = sorted(str(p.relative_to(root)) for p in root.rglob("*"))
                self.assertEqual(after_files, before_files, bad_cmd)

    def test_tla_formal_execution_temp_isolation_and_live_tlc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "formal").mkdir()
            (root / "src").mkdir()
            (root / "src" / "state.py").write_text("X = 1\n", encoding="utf-8")
            (root / "formal" / "Toy.tla").write_text(
                "---- MODULE Toy ----\n"
                "VARIABLE x\n"
                "Init == x = 0\n"
                "Next == x' = x\n"
                "Inv == x = 0\n"
                "====\n",
                encoding="utf-8",
            )
            (root / "formal" / "Toy.cfg").write_text("INIT Init\nNEXT Next\nINVARIANT Inv\n", encoding="utf-8")
            jar = root / "lib" / "tla2tools.jar"
            jar.parent.mkdir()
            jar.write_bytes(b"jar")
            manifest = {
                "schema_version": 1,
                "specs": [
                    {
                        "id": "toy-tlc",
                        "engine": "tla",
                        "spec_path": "formal/Toy.tla",
                        "verify_command": "java tlc2.TLC -config formal/Toy.cfg formal/Toy.tla",
                        "watched_sources": ["src/state.py"],
                    },
                    {
                        "id": "toy-sc",
                        "engine": "tla",
                        "spec_path": "formal/Toy.tla",
                        "verify_command": "python .agents/skills/statechart/scripts/statechart_runner.py formal/Toy.tla --config formal/Toy.cfg",
                        "watched_sources": ["src/state.py"],
                    },
                ],
            }
            (root / "formal" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            seen_calls: list[list[str]] = []

            def fake_run(argv, _repo_root, _timeout, **_kwargs):
                seen_calls.append(list(argv))
                return {"status": "passed", "returncode": 0, "command": list(argv), "stdout": "ok", "stderr": ""}

            with mock.patch.dict(os.environ, {"TLA2TOOLS": str(jar), "JAVA": "java"}):
                with mock.patch("harness_core.radar_runner._run_readonly_cmd", side_effect=fake_run):
                    res = radar_runner.run_formal_verification(root, ["src/state.py"], False, 30)
            self.assertEqual(res["status"], "passed")
            tlc_cmd, sc_cmd = seen_calls
            self.assertIn("-cp", tlc_cmd)
            self.assertIn(str(jar), tlc_cmd)
            self.assertIn("-metadir", tlc_cmd)
            self.assertIn("-cleanup", tlc_cmd)
            self.assertIn("--out", sc_cmd)

            with mock.patch.dict(os.environ, {"TLA2TOOLS": ""}, clear=False):
                unavail_res = radar_runner.run_formal_verification(
                    root,
                    ["src/state.py"],
                    False,
                    30,
                )
            self.assertEqual(unavail_res["status"], "failed")
            self.assertEqual(unavail_res["specs"][0]["status"], "unavailable")

            real_jar = os.environ.get("TLA2TOOLS", "").strip()
            if not real_jar or not Path(real_jar).is_file() or shutil.which("java") is None:
                return
            manifest["specs"] = [manifest["specs"][0]]
            (root / "formal" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            live_res = radar_runner.run_formal_verification(root, ["src/state.py"], False, 60)
            self.assertEqual(live_res["status"], "passed", live_res)
            self.assertFalse((root / "states").exists())
            self.assertFalse((root / "formal" / "states").exists())

    def test_tla2tools_probe_states_and_secret_refusal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            jar = root / "tla2tools.jar"
            jar.write_bytes(b"jar")
            with mock.patch.dict(os.environ, {"TLA2TOOLS": str(root / ".env")}, clear=False):
                with mock.patch.object(radar_runner, "_probe_java_runtime", return_value=(True, "21", "java", "java")):
                    sec = radar_runner._probe_tla2tools_tool(root, 5)
            self.assertEqual(sec["status"], "refused_secret")
            self.assertFalse(sec["tla2tools_exists"])

            with mock.patch.dict(os.environ, {"TLA2TOOLS": str(jar)}, clear=False):
                with mock.patch.object(radar_runner, "_probe_java_runtime", return_value=(False, "", None, "java")):
                    no_java = radar_runner._probe_tla2tools_tool(root, 5)
            self.assertEqual(no_java["status"], "unavailable")
            self.assertTrue(no_java["tla2tools_exists"])

            with mock.patch.dict(os.environ, {"TLA2TOOLS": ""}, clear=False):
                with mock.patch.object(radar_runner, "_probe_java_runtime", return_value=(True, "21", "java", "java")):
                    no_jar = radar_runner._probe_tla2tools_tool(root, 5)
            self.assertEqual(no_jar["status"], "unavailable")
            self.assertFalse(no_jar["tla2tools_exists"])

    def test_sync_global_config_doctor_json_and_zero_writes(self) -> None:
        script = REPO_ROOT / ".agents" / "scripts" / "sync_global_config.py"
        scripts_pyc_before = set((REPO_ROOT / ".agents" / "scripts").rglob("*.pyc"))
        core_pyc_before = set((REPO_ROOT / "harness_core").rglob("*.pyc"))
        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}
        proc = subprocess.run(
            [sys.executable, str(script), "--doctor", "--json"],
            cwd=tempfile.gettempdir(),
            env=clean_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["status"], "ok")
        for key in ("ast-grep", "noodle", "quint", "z3", "tla2tools"):
            self.assertIn(key, payload["local_tools"])
        self.assertIn("ready", payload["statechart"])
        self.assertEqual(
            set((REPO_ROOT / ".agents" / "scripts").rglob("*.pyc")),
            scripts_pyc_before,
        )
        self.assertEqual(
            set((REPO_ROOT / "harness_core").rglob("*.pyc")),
            core_pyc_before,
        )


if __name__ == "__main__":
    unittest.main()
