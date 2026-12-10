"""Unit tests for the strictly read-only central Radar 1 & Radar 2 runner."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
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
        self.assertEqual(spec_props["engine"]["enum"], ["quint", "z3", "lean"])
        for field in ("id", "engine", "spec_path", "verify_command", "watched_sources"):
            self.assertIn(field, schema["$defs"]["formalSpec"]["required"])
        for optional_field in ("trace_replay_test", "invariants"):
            self.assertIn(optional_field, spec_props)

        r1 = (RADARS_DIR / "RADAR_1_SOTA.md").read_text(encoding="utf-8")
        r2 = (RADARS_DIR / "RADAR_2_QUALITY_FORMAL.md").read_text(encoding="utf-8")
        self.assertIn("sota-radar", r1)
        self.assertIn("routine_no_update", r1)
        self.assertIn("quality-formal-radar", r2)
        self.assertIn("formal/manifest.json", r2)

    def test_inventory_collects_manifests_and_refuses_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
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
            (root / "requirements.txt").write_text(
                f"# comment\n{cred_url}\npytest>=9.0\n",
                encoding="utf-8",
            )
            (root / ".pre-commit-config.yaml").write_text(
                "repos:\n- repo: https://github.com/astral-sh/ruff-pre-commit\n  rev: v0.9.0\n  hooks:\n  - id: ruff\n",
                encoding="utf-8",
            )
            (root / "Cargo.toml").write_text('[package]\nname = "crate"\nedition = "2021"\n[dependencies]\nserde = "1.0"\n', encoding="utf-8")
            (root / "go.mod").write_text("module example.com/app\ngo 1.23\nrequire (\n\tgithub.com/pkg/errors v0.9.1\n)\n", encoding="utf-8")
            (root / "Dockerfile").write_text("FROM python:3.12-slim\nENV API_KEY=should_not_appear\n", encoding="utf-8")
            (root / "docker-compose.yml").write_text("services:\n  api:\n    image: redis:7\n", encoding="utf-8")
            (root / "Makefile").write_text(".PHONY: test\ntest:\n\tpytest\n", encoding="utf-8")
            (root / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.24)\nproject(core)\n", encoding="utf-8")
            (root / "scripts").mkdir()
            (root / "scripts" / "secret_scan.py").write_text("print('ok')\n", encoding="utf-8")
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

            self.assertFalse(radar_runner.is_secret_path(Path("scripts/secret_scan.py")))
            inv = radar_runner.collect_inventory(root)
            self.assertEqual(inv["status"], "ok")
            self.assertFalse(inv["has_formal_manifest"])
            self.assertEqual(inv["skipped_secret_count"], len(secret_files))
            self.assertIn("scripts/secret_scan.py", inv["top_level_scripts"])
            self.assertIn("src", inv["top_level_dirs"])

            by_path = {m["path"]: m for m in inv["manifests"]}
            self.assertIn("pyproject.toml", by_path)
            self.assertIn("package.json", by_path)
            self.assertIn("Cargo.toml", by_path)
            self.assertIn("go.mod", by_path)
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
                errs = radar_runner.validate_formal_manifest({"schema_version": 1, "specs": [bad]}, root)
                self.assertTrue(errs, f"Expected validation error for {bad}")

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
            for name in (".git", ".agents", "node_modules", "dist", "docs", "alpha", "beta", "gamma"):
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
            git_base = ["git", "-c", "user.name=Radar Test", "-c", "user.email=radar@example.invalid"]
            subprocess.run(git_base + ["init"], cwd=str(root), check=True, capture_output=True)
            subprocess.run(git_base + ["add", "pkg/mod.py"], cwd=str(root), check=True, capture_output=True)
            subprocess.run(git_base + ["commit", "-m", "init"], cwd=str(root), check=True, capture_output=True)
            (root / "pkg" / "dirty.py").write_text("VALUE = 2\n", encoding="utf-8")

            with mock.patch("harness_core.radar_runner.run_layer1_checks", return_value={"ruff": {"status": "passed"}}):
                report = radar_runner.verify_repo(root, rotate_subsystem=True, timeout_sec=15)

            self.assertEqual(report["status"], "ok")
            self.assertEqual(report["git_status"], "ok")
            self.assertIn("pkg/mod.py", report["changed_files"])
            self.assertIn("pkg/dirty.py", report["changed_files"])
            self.assertEqual(report["rotating_subsystem"]["selected"], "pkg")
            self.assertEqual(report["formal"]["status"], "no_manifest")
            self.assertFalse((root / "pkg" / "__pycache__").exists())

    def test_formal_execution_quint_typecheck_replay_and_z3_dedupe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "formal").mkdir()
            (root / "tests").mkdir()
            (root / "src").mkdir()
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

            def fake_run(argv, _repo_root, _timeout):
                calls.append(list(argv))
                return {"status": "passed", "returncode": 0, "command": list(argv), "stdout": "ok", "stderr": ""}

            with mock.patch("harness_core.radar_runner._run_readonly_cmd", side_effect=fake_run):
                res = radar_runner.run_formal_verification(root, ["src/state.py", "src/guard.py"], False, 30)

            self.assertEqual(res["status"], "passed")
            self.assertEqual(
                calls,
                [
                    ["quint", "typecheck", "formal/model.qnt"],
                    ["quint", "run", "--max-samples", "100", "formal/model.qnt"],
                    ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_replay.py::test_itf"],
                    ["python", "-m", "pytest", "-q", "tests/test_z3.py"],
                ],
            )

            # Quint typecheck failure halts spec before verify_command
            calls.clear()

            def fail_typecheck(argv, _repo_root, _timeout):
                calls.append(list(argv))
                return {"status": "failed", "returncode": 1, "command": list(argv), "stdout": "", "stderr": "type error"}

            with mock.patch("harness_core.radar_runner._run_readonly_cmd", side_effect=fail_typecheck):
                failed_res = radar_runner.run_formal_verification(root, ["src/state.py"], False, 30)
            self.assertEqual(failed_res["status"], "failed")
            self.assertEqual(calls, [["quint", "typecheck", "formal/model.qnt"]])

            # Missing spec_path fails closed
            (root / "formal" / "model.qnt").unlink()
            missing_res = radar_runner.run_formal_verification(root, ["src/state.py"], False, 30)
            self.assertEqual(missing_res["status"], "failed")
            self.assertIn("Missing spec_path", missing_res["specs"][0]["error"])

            # Non-dict JSON fails closed
            (root / "formal" / "manifest.json").write_text('["bad"]', encoding="utf-8")
            bad_res = radar_runner.run_formal_verification(root, [], True, 30)
            self.assertEqual(bad_res["status"], "invalid_manifest")

    def test_timeout_oserror_and_venv_python_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            venv_py = root / ".venv" / "Scripts" / "python.exe"
            venv_py.parent.mkdir(parents=True)
            venv_py.write_text("stub", encoding="utf-8")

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
                elif "log" in cmd:
                    out = large_stdout
                elif "diff" in cmd or "ls-files" in cmd:
                    out = ""
                else:
                    out = "X" * (radar_runner.MAX_OUTPUT_CHARS + 500)
                return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

            with mock.patch("harness_core.radar_runner.shutil.which", return_value="git"):
                with mock.patch("harness_core.radar_runner.subprocess.run", side_effect=fake_subproc):
                    git_status, changed = radar_runner.collect_changed_files(root, 7, 15, 30)
                    trunc_res = radar_runner._run_readonly_cmd(["git", "status"], root, 10)

            self.assertEqual(git_status, "ok")
            self.assertEqual(len(changed), 261)
            self.assertIn("watched/tail_target.py", changed)
            self.assertNotIn("...[truncated]", changed)
            self.assertTrue(all("truncated" not in p for p in changed))
            self.assertTrue(trunc_res["stdout"].endswith("...[truncated]"))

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


if __name__ == "__main__":
    unittest.main()
