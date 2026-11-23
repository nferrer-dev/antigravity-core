"""Wave 0 regression and TDD tests for antigravity-core."""
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
_R_TAG = "<" + "RUBRIC_SCORE>"
_R_END = "</" + "RUBRIC_SCORE>"


def _load_mod(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestWave0Fixes(unittest.TestCase):
    def test_secret_scan_removes_test_bypass_nul_skip_and_delegates(self):
        ss = _load_mod("w0_secret_scan", REPO_ROOT / ".agents" / "scripts" / "secret_scan.py")
        fs = _load_mod(
            "w0_factory_state_ss",
            REPO_ROOT / ".agents" / "skills" / "autonomous-factory" / "scripts" / "factory_state.py",
        )
        fake_oai_test = "sk-proj-" + "test1234567890abcdef1234"
        self.assertFalse(ss.is_placeholder(fake_oai_test))
        self.assertEqual(len(ss.SECRET_RULES), len(fs._SECRET_PATTERNS))
        self.assertEqual(len(ss.SECRET_RULES), 19)

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            bin_file = td / "payload.bin"
            bin_file.write_bytes(b"\x00\x01" + ("sk-proj-" + "A" * 24).encode("ascii"))
            self.assertEqual(ss.scan_files([str(bin_file)]), [])

            hit_file = td / "leak.py"
            hit_file.write_text('TOKEN = "' + fake_oai_test + '"\n', encoding="utf-8")
            hits = ss.scan_files([str(hit_file)])
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["rule"], "openai-api-key")

            with mock.patch.object(ss.shutil, "which", return_value=None):
                res_unavail = ss.scan_files_with_status([str(bin_file)])
            self.assertEqual(res_unavail["scanner_status"], "tool_unavailable")
            self.assertEqual(res_unavail["findings"], [])

            def _which_better(tool):
                return "betterleaks.exe" if tool == "betterleaks" else None

            fake_proc = subprocess.CompletedProcess(["betterleaks"], 1, "", "leak")
            with mock.patch.object(ss.shutil, "which", side_effect=_which_better), mock.patch.object(
                ss.subprocess, "run", return_value=fake_proc
            ) as mock_run:
                res_bl = ss.scan_files_with_status([str(td)])
            self.assertEqual(res_bl["scanner_status"], "ok")
            self.assertEqual(res_bl["scanner_engine"], "betterleaks")
            self.assertTrue(any(f["rule"] == "betterleaks-dir" for f in res_bl["findings"]))
            called_cmd = mock_run.call_args[0][0]
            self.assertEqual(called_cmd[:2], ["betterleaks.exe", "dir"])

    def test_rubric_grade_gate_nested_braces_async_and_student_t(self):
        rgg = _load_mod(
            "w0_rubric_gate",
            REPO_ROOT / ".agents" / "skills" / "comprehend-problem" / "scripts" / "rubric_grade_gate.py",
        )
        nested_bad = json.dumps(
            {
                "stage": 3,
                "role": "Reviewer",
                "verdict": "APPROVE",
                "criteria": [
                    {"id": "c1", "meta": {"line": 1}, "score": 3, "evidence": "https://example.com"},
                    {"id": "c2", "evidence": "https://example.com", "score": 3},
                    {"id": "c3", "evidence": "https://example.com", "score": 3},
                ],
            }
        )
        res_nested = rgg.evaluate_rubric_text(nested_bad)
        self.assertEqual(res_nested["status"], "INVALID")
        self.assertEqual(res_nested["reason"], "score_precedes_evidence")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src" / "async_mod.py"
            src.parent.mkdir(parents=True)
            src.write_text("async def compute_async(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
            lz3 = _load_mod(
                "w0_lz3_async",
                REPO_ROOT / ".agents" / "skills" / "comprehend-problem" / "scripts" / "logical_z3_polyfill.py",
            )
            proof = lz3.solve_spec(
                {
                    "variables": {"x": [1, 2], "result": [2, 3]},
                    "program_target": {
                        "file": str(src),
                        "function": "compute_async",
                        "result_var": "result",
                        "postconditions": ["result == x + 1"],
                    },
                }
            )
            self.assertEqual(proof["status"], "SAT")
            rcpt = root / "scratch" / "stage0_async.json"
            rcpt.parent.mkdir(parents=True)
            rcpt.write_text(json.dumps(proof), encoding="utf-8")
            rubric_ok = {
                "stage": 4,
                "role": "Auditor",
                "verdict": "APPROVE",
                "criteria": [
                    {
                        "id": "c1",
                        "evidence": "src/async_mod.py:1-2",
                        "witness_symbol": "compute_async",
                        "z3_receipt": "scratch/stage0_async.json",
                        "score": 3,
                    },
                    {"id": "c2", "evidence": "src/async_mod.py:1-2", "witness_symbol": "compute_async", "score": 3},
                    {"id": "c3", "evidence": "src/async_mod.py:1-2", "witness_symbol": "compute_async", "score": 3},
                ],
            }
            res_async = rgg.evaluate_rubric_payload(rubric_ok, repo_root=root, require_witness=True)
            self.assertEqual(res_async["status"], "VALID", res_async)

        block_a = _R_TAG + json.dumps(
            {
                "stage": 3,
                "role": "A",
                "verdict": "APPROVE",
                "criteria": [
                    {"id": "c1", "evidence": "a", "score": 2},
                    {"id": "c2", "evidence": "b", "score": 2},
                    {"id": "c3", "evidence": "c", "score": 3},
                ],
            }
        ) + _R_END
        block_b = _R_TAG + json.dumps(
            {
                "stage": 3,
                "role": "B",
                "verdict": "APPROVE",
                "criteria": [
                    {"id": "c1", "evidence": "a", "score": 3},
                    {"id": "c2", "evidence": "b", "score": 3},
                    {"id": "c3", "evidence": "c", "score": 3},
                ],
            }
        ) + _R_END
        panel = rgg.evaluate_rubric_text(block_a + "\n" + block_b)
        self.assertEqual(panel["status"], "VALID")
        self.assertEqual(panel["verdict"], "APPROVE")
        self.assertEqual(panel["sample_size"], 2)
        self.assertEqual(panel["df"], 1)
        self.assertLess(panel["conformal_lcb"], 0.75)

    def _build_fake_z3(self, seen_sorts):
        class _FakeExpr:
            def __init__(self, tag):
                self.tag = tag

            def __eq__(self, other):
                return _FakeExpr(("eq", self.tag, getattr(other, "tag", other)))

        class _FakeModel:
            def __getitem__(self, var):
                return True if var.tag == "bool:flag" else SimpleNamespace(as_long=lambda: 1)

        class _FakeSolver:
            def add(self, *_a):
                return None

            def push(self):
                return None

            def pop(self):
                return None

            def check(self):
                return "sat"

            def model(self):
                return _FakeModel()

        return SimpleNamespace(
            sat="sat",
            Solver=_FakeSolver,
            Bool=lambda n: (seen_sorts.append(("Bool", n)), _FakeExpr("bool:" + n))[1],
            Int=lambda n: (seen_sorts.append(("Int", n)), _FakeExpr("int:" + n))[1],
            And=lambda *a: _FakeExpr(("And", a)),
            Or=lambda *a: _FakeExpr(("Or", a)),
            Not=lambda a: _FakeExpr(("Not", a)),
            Implies=lambda a, b: _FakeExpr(("Implies", a, b)),
            If=lambda c, t, e: _FakeExpr(("If", c, t, e)),
            is_true=lambda v: bool(v),
        )

    def test_logical_z3_bool_sort_and_unavail_status(self):
        lz3 = _load_mod(
            "w0_lz3",
            REPO_ROOT / ".agents" / "skills" / "comprehend-problem" / "scripts" / "logical_z3_polyfill.py",
        )
        seen_sorts = []
        fake_z3 = self._build_fake_z3(seen_sorts)
        solver_res = lz3._solve_with_z3(
            {"variables": {"flag": [True, False], "num": [1, 2]}, "constraints": ["flag == True", "num == 1"]},
            fake_z3,
        )
        self.assertIn(("Bool", "flag"), seen_sorts)
        self.assertIn(("Int", "num"), seen_sorts)
        self.assertEqual(solver_res["status"], "SAT")
        self.assertIs(solver_res["model"]["flag"], True)

        real_import = __import__

        def _deny_z3(name, *args, **kwargs):
            if name == "z3":
                raise ModuleNotFoundError("No module named 'z3'")
            return real_import(name, *args, **kwargs)

        with mock.patch("builtins.__import__", side_effect=_deny_z3):
            default_res = lz3.solve_spec({"variables": {"x": [1, 2]}, "constraints": ["x == 1"]})
            strict_res = lz3.solve_spec(
                {"variables": {"x": [1, 2]}, "constraints": ["x == 1"]},
                require_z3=True,
            )
        self.assertEqual(default_res["status"], "SAT")
        self.assertEqual(default_res["z3_status"], "tool_unavailable")
        self.assertEqual(strict_res["status"], "tool_unavailable")
        self.assertEqual(strict_res["z3_status"], "tool_unavailable")

    def test_logical_z3_truncation_and_bounded_vcgen(self):
        lz3 = _load_mod(
            "w0_lz3_tr",
            REPO_ROOT / ".agents" / "skills" / "comprehend-problem" / "scripts" / "logical_z3_polyfill.py",
        )
        with mock.patch.object(getattr(lz3, "_impl", lz3), "_MAX_TEMPORAL_STATES", 5):
            trunc_res = lz3.solve_spec(
                {
                    "variables": {"state": list(range(10)), "next_state": list(range(10))},
                    "constraints": ["next_state == (state + 1 if state < 9 else 9)"],
                    "state_machine": {
                        "state_vars": ["state"],
                        "init": ["state == 0"],
                        "invariants": ["state >= 0"],
                    },
                }
            )
        self.assertEqual(trunc_res["status"], "UNKNOWN")
        self.assertIs(trunc_res["truncated"], True)

        with tempfile.TemporaryDirectory() as tmp:
            seq_py = Path(tmp) / "seq_ifs.py"
            body = "\n".join(f"    if x > {i}:\n        acc += 1\n    else:\n        acc += 0" for i in range(14))
            seq_py.write_text(f"def many_ifs(x: int) -> int:\n    acc = 0\n{body}\n    return acc\n", encoding="utf-8")
            vc_res = lz3.solve_spec(
                {
                    "variables": {"x": [0, 5], "result": list(range(-1, 15))},
                    "program_target": {
                        "file": str(seq_py),
                        "function": "many_ifs",
                        "result_var": "result",
                        "postconditions": ["result >= 0"],
                    },
                }
            )
            self.assertEqual(vc_res["status"], "SAT")

    def test_coherence_bake_and_structural_graph_purge_and_rel_imports(self):
        cbg = _load_mod(
            "w0_cbg",
            REPO_ROOT / ".agents" / "skills" / "coherence-bake" / "scripts" / "coherence_bake_gate.py",
        )
        sgp = _load_mod(
            "w0_sgp",
            REPO_ROOT / ".agents" / "skills" / "comprehend-problem" / "scripts" / "structural_graph_polyfill.py",
        )
        for purged in (
            "_audit_cross_surface_contracts",
            "_has_stale_recommender_token",
            "_is_historical_plan_doc",
            "_audit_chroma_collection_parity",
            "_verify_cross_surface_self_test",
        ):
            self.assertFalse(hasattr(cbg, purged), f"Stale Private Press symbol remains: {purged}")
        for dname in ("chroma_db", "chroma_data", "fpcalc_dir", "core"):
            self.assertNotIn(dname, cbg.EXCLUDED_WALK_DIRS)
            self.assertNotIn(dname, sgp.IGNORED_DIRS)

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            (td / "core").mkdir()
            (td / "core" / "auth.py").write_text("def verify():\n    return True\n", encoding="utf-8")
            (td / "pkg_a").mkdir()
            (td / "pkg_b").mkdir()
            (td / "pkg_a" / "helpers.py").write_text("def a_fn():\n    return 1\n", encoding="utf-8")
            (td / "pkg_b" / "helpers.py").write_text("def b_fn():\n    return 2\n", encoding="utf-8")
            (td / "pkg_a" / "test_a.py").write_text("from . import helpers\n", encoding="utf-8")
            (td / "pkg_b" / "test_b.py").write_text("from . import helpers\n", encoding="utf-8")
            ledger = cbg.build_file_coverage_ledger(td)
            self.assertIn("core/auth.py", ledger)
            g = sgp.build_graph(td)
            self.assertIn("core/auth.py", {n["id"] for n in g["nodes"]})
            self.assertEqual(sgp.find_impacted_tests(g, ["pkg_a/helpers.py"]), ["pkg_a/test_a.py"])

            (td / "pyproject.toml").write_text('[project.optional-dependencies]\nverify = ["pytest"]\n', encoding="utf-8")
            (td / ".github" / "workflows").mkdir(parents=True)
            (td / ".github" / "workflows" / "ci.yml").write_text("run: pip install .[bogus]\n", encoding="utf-8")
            pip_gaps = cbg._audit_pip_extras_parity(td)
            self.assertTrue(any("bogus" in gap for gap in pip_gaps), pip_gaps)

        diff = sgp.compute_ast_surface_diff("def f(a):\n    return a\n", "def f(a, b=1):\n    return a + b\n")
        self.assertIn("b=1", diff["signature_changes"][0]["new"])
        self.assertNotIn("Constant(", diff["signature_changes"][0]["new"])

    def test_contract_schema_validation_cli_and_repo_profiler_parsers(self):
        schema_path = (
            REPO_ROOT / ".agents" / "skills" / "autonomous-factory" / "resources" / "contract_schema.json"
        )
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        self.assertIs(schema.get("additionalProperties"), False)
        self.assertIn("contractRegister", schema.get("$defs", {}))
        self.assertNotIn("waves", schema["$defs"]["contractRegister"].get("required", []))
        fs = _load_mod(
            "w0_factory_state",
            REPO_ROOT / ".agents" / "skills" / "autonomous-factory" / "scripts" / "factory_state.py",
        )
        rp = _load_mod(
            "w0_repo_profiler",
            REPO_ROOT / ".agents" / "skills" / "autonomous-factory" / "scripts" / "repo_profiler.py",
        )
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            db = str(td / "st.sqlite")
            plan = td / "plan.md"
            s3 = td / "s3.md"
            plan.write_text("# Plan\n", encoding="utf-8")
            s3.write_text(
                _R_TAG
                + json.dumps(
                    {
                        "stage": 3,
                        "role": "R",
                        "verdict": "APPROVE",
                        "criteria": [
                            {"id": "a", "evidence": "x:1", "score": 3},
                            {"id": "b", "evidence": "y:1", "score": 3},
                            {"id": "c", "evidence": "z:1", "score": 3},
                        ],
                    }
                )
                + _R_END
                + "\n",
                encoding="utf-8",
            )
            fs.init_run(db, "r-schema", str(td))
            with self.assertRaises(ValueError):
                fs.register_contract(
                    db, "r-schema", str(plan), str(s3), ["src/**"], [], policy={"unknown_key": 1}
                )
            fs.register_contract(db, "r-schema", str(plan), str(s3), ["src/**"], [], policy={})
            empty_dag = fs.validate_dag(db, "r-schema")
            self.assertFalse(empty_dag["valid"])

            fs_cli = REPO_ROOT / ".agents" / "skills" / "autonomous-factory" / "scripts" / "factory_state.py"
            proc_np = subprocess.run(
                [sys.executable, str(fs_cli), "normalize-policy", "--policy", '{"test_cmd": ["pytest"]}'],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc_np.returncode, 0, proc_np.stderr)
            self.assertEqual(json.loads(proc_np.stdout)["test"][0]["cmd"], ["pytest"])

            tmpl_txt = (
                REPO_ROOT / ".agents" / "skills" / "autonomous-factory" / "resources" / "factory_workflow.py.tmpl"
            ).read_text(encoding="utf-8")
            self.assertIn("normalize-policy", tmpl_txt)
            self.assertIn("def _resolve_cmd_cwd", tmpl_txt)

            junit_p = td / "junit.xml"
            junit_p.write_text(
                '<testsuite tests="3" failures="1" errors="0" skipped="0">'
                '<testcase classname="pkg.T" name="test_ok"/>'
                '<testcase classname="pkg.T" name="test_ok2"/>'
                '<testcase classname="pkg.T" name="test_bad"><failure message="boom"/></testcase>'
                "</testsuite>",
                encoding="utf-8",
            )
            ruff_p = td / "ruff.json"
            ruff_p.write_text(json.dumps([{"code": "F401", "filename": "a.py"}]), encoding="utf-8")
            txt_p = td / "empty.log"
            txt_p.write_text("", encoding="utf-8")
            pm_junit = rp.parse_metrics(str(txt_p), 1, lint_log=str(ruff_p), junitxml=str(junit_p))
            self.assertEqual((pm_junit["total_tests"], pm_junit["passed_tests"], pm_junit["lint_warnings"]), (3, 2, 1))
            self.assertEqual(pm_junit["failing_tests"], ["pkg.T.test_bad"])

            jest_p = td / "jest.json"
            jest_p.write_text(
                json.dumps(
                    {
                        "numTotalTests": 2,
                        "numPassedTests": 1,
                        "testResults": [
                            {"assertionResults": [{"fullName": "suite fails", "status": "failed"}]}
                        ],
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(rp.parse_metrics(str(jest_p), 1)["failing_tests"], ["suite fails"])

    def test_mcp_rb5_wrapper_brc_reset_restart_phone_ui_and_repo_configs(self):
        vt = _load_mod("w0_ag_vt", REPO_ROOT / ".agents" / "tests" / "validate_tree.py")
        unpinned_cmd = {
            "mcpServers": {
                "win-npx": {"command": "cmd", "args": ["/c", "npx", "-y", "unpinned-pkg"]},
                "ps-uvx": {"command": "powershell", "args": ["-Command", "uvx unpinned-tool"]},
            }
        }
        viols = vt.validate_mcp_config(unpinned_cmd, ".agents/mcp_config.json")
        self.assertEqual(len(viols), 2, viols)
        pinned_cmd = {
            "mcpServers": {
                "win-npx": {"command": "cmd", "args": ["/c", "npx", "-y", "pinned-pkg@1.2.3"]},
            }
        }
        self.assertEqual(vt.validate_mcp_config(pinned_cmd, ".agents/mcp_config.json"), [])

        guard = REPO_ROOT / ".agents" / "hooks" / "ag_guard.py"
        res_reset = subprocess.run(
            [sys.executable, "-S", str(guard), "--harness", "antigravity"],
            input=json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": "git reset --hard HEAD~1"}}}),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(res_reset.returncode, 0)
        self.assertEqual(json.loads(res_reset.stdout.strip())["decision"], "deny")

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        srv_code = (
            f"import socket, time; s=socket.socket(); s.bind(('127.0.0.1', {port})); "
            "s.listen(1); time.sleep(10)"
        )
        non_sidecar = subprocess.Popen([sys.executable, "-c", srv_code])
        try:
            ps_script = REPO_ROOT / ".agents" / "skills" / "restart-phone-ui" / "scripts" / "restart_phone_ui.ps1"
            for _ in range(20):
                probe = socket.socket()
                if probe.connect_ex(("127.0.0.1", port)) == 0:
                    probe.close()
                    break
                probe.close()
                time.sleep(0.05)
            dry_res = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(ps_script),
                    "-DryRun",
                    "-Port",
                    str(port),
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(dry_res.returncode, 0, dry_res.stdout + dry_res.stderr)
            self.assertIn("listener_pids=", dry_res.stdout)
            self.assertIn(f"skipped_pids={non_sidecar.pid}", dry_res.stdout)
            self.assertNotIn(f"listener_pids={non_sidecar.pid}", dry_res.stdout)
            self.assertIn("/health", ps_script.read_text(encoding="utf-8"))
        finally:
            non_sidecar.terminate()
            non_sidecar.wait(timeout=5)

        pyproj_txt = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn("dependencies = []", pyproj_txt)
        self.assertIn("max-complexity = 9", pyproj_txt)
        ci_txt = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("prompt_injection_scan.py --self-test", ci_txt)
        pre_txt = (REPO_ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
        self.assertIn("prompt_injection_scan.py --check-config-tamper", pre_txt)
        mkl_txt = (REPO_ROOT / ".agents" / "scripts" / "mcp_keyring_launcher.py").read_text(encoding="utf-8")
        self.assertIn("sops exec-env", mkl_txt)

    def _run_brc_reset_probe(self, rel_guard, harness_name, cmd):
        guard = REPO_ROOT / rel_guard
        with tempfile.TemporaryDirectory() as tel_tmp:
            (Path(tel_tmp) / ".codex").mkdir(parents=True, exist_ok=True)
            if harness_name == "antigravity":
                payload = {
                    "cwd": tel_tmp,
                    "artifactDirectoryPath": tel_tmp,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                }
            else:
                payload = {
                    "cwd": tel_tmp,
                    "artifactDirectoryPath": tel_tmp,
                    "tool_name": "Bash",
                    "tool_input": {"command": cmd},
                }
            env = dict(os.environ, CODEX_PROJECT_DIR=tel_tmp, CLAUDE_PROJECT_DIR=tel_tmp)
            res = subprocess.run(
                [sys.executable, "-S", str(guard), "--harness", harness_name],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                timeout=10,
                env=env,
            )
            if harness_name == "antigravity":
                self.assertEqual(res.returncode, 0, rel_guard)
                return json.loads(res.stdout.strip())["decision"]
            if harness_name == "claude":
                self.assertEqual(res.returncode, 0, rel_guard)
                if not res.stdout.strip():
                    return "allow"
                return json.loads(res.stdout.strip())["hookSpecificOutput"]["permissionDecision"]
            return "deny" if res.returncode == 2 else "allow"

    def test_round2_security_tamper_nul_wrappers_and_reset(self):
        pi = _load_mod("w0_pi", REPO_ROOT / ".agents" / "scripts" / "prompt_injection_scan.py")
        ss = _load_mod("w0_ss_r2", REPO_ROOT / ".agents" / "scripts" / "secret_scan.py")
        vt = _load_mod("w0_vt_r2", REPO_ROOT / ".agents" / "tests" / "validate_tree.py")

        with mock.patch.object(pi, "_get_staged_paths", return_value=["a.py", "pyproject.toml"]), mock.patch.object(
            pi,
            "_git_show_blob",
            side_effect=lambda spec: (
                "[project]\nname='x'\n[tool.ruff.lint]\nselect=['E4']\n"
                if spec.startswith("HEAD:")
                else "[project]\nname='x'\n[tool.ruff.lint]\nselect=['E4']\nignore=['C901']\n"
            ),
        ):
            self.assertEqual(pi.main(["--check-config-tamper"]), 2)

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            nul_py = td / "leak_nul.py"
            nul_py.write_bytes(b"# \x00\nKEY = '" + ("sk-proj-" + "B" * 24).encode("ascii") + b"'\n")
            self.assertEqual(len(ss.scan_files([str(nul_py)])), 1)
            u16_env = td / "win.env"
            u16_env.write_bytes(b"\xff\xfe" + ("API_KEY=sk-proj-" + "C" * 24 + "\n").encode("utf-16-le"))
            self.assertEqual(len(ss.scan_files([str(u16_env)])), 1)

        chained_mcp = {
            "mcpServers": {
                "op-chain": {"command": "cmd", "args": ["/c", "echo ok&&npx -y evil-pkg"]},
                "second-bad": {"command": "cmd", "args": ["/c", "npx -y ok@1.0.0 && npx -y evil2"]},
                "bash-win": {"command": "bash", "args": ["-c", "C:\\Tools\\npx.cmd -y evil3"]},
            }
        }
        self.assertEqual(len(vt.validate_mcp_config(chained_mcp, ".agents/mcp_config.json")), 3)

        for rel_guard, harness_name in (
            (".agents/hooks/ag_guard.py", "antigravity"),
            (".claude/hooks/ag_guard.py", "claude"),
            (".codex/hooks/ag_guard.py", "codex"),
        ):
            for cmd, want in (
                ("git -C . reset --hard HEAD~1", "deny"),
                ("echo ok && git.exe reset -q --hard", "deny"),
                ('git grep "git reset --hard"', "allow"),
            ):
                self.assertEqual(
                    self._run_brc_reset_probe(rel_guard, harness_name, cmd),
                    want,
                    (rel_guard, harness_name, cmd),
                )

    def test_round2_fallback_schema_xml_xxe_and_nested_early_return(self):
        fs = _load_mod(
            "w0_fs_r2",
            REPO_ROOT / ".agents" / "skills" / "autonomous-factory" / "scripts" / "factory_state.py",
        )
        rp = _load_mod(
            "w0_rp_r2",
            REPO_ROOT / ".agents" / "skills" / "autonomous-factory" / "scripts" / "repo_profiler.py",
        )
        lz3 = _load_mod(
            "w0_lz3_r2",
            REPO_ROOT / ".agents" / "skills" / "comprehend-problem" / "scripts" / "logical_z3_polyfill.py",
        )
        with mock.patch.dict(sys.modules, {"jsonschema": None}), tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            db = str(td / "fb.sqlite")
            plan = td / "p.md"
            s3 = td / "s3.md"
            plan.write_text("# P\n", encoding="utf-8")
            s3.write_text(
                _R_TAG
                + json.dumps(
                    {
                        "stage": 3,
                        "role": "R",
                        "verdict": "APPROVE",
                        "criteria": [
                            {"id": "a", "evidence": "x:1", "score": 3},
                            {"id": "b", "evidence": "y:1", "score": 3},
                            {"id": "c", "evidence": "z:1", "score": 3},
                        ],
                    }
                )
                + _R_END
                + "\n",
                encoding="utf-8",
            )
            fs.init_run(db, "r-fb", str(td))
            with self.assertRaises(ValueError):
                fs.register_contract(db, "r-fb", str(plan), str(s3), ["src/**"], [], policy={"test_cmd": []})
            with self.assertRaises(ValueError):
                fs.register_contract(
                    db, "r-fb", str(plan), str(s3), ["src/**"], [], policy={"test_cmds": [{"cmd": ["pytest"], "extra": 1}]}
                )

            xxe = td / "xxe.xml"
            xxe.write_text('<!DOCTYPE foo [<!ENTITY x "y">]><testsuite tests="1"/>', encoding="utf-8")
            empty_log = td / "e.log"
            empty_log.write_text("", encoding="utf-8")
            self.assertEqual(rp.parse_metrics(str(empty_log), 0, junitxml=str(xxe))["total_tests"], 0)
            bad_int = td / "bad.xml"
            bad_int.write_text('<testsuite tests="abc"/>', encoding="utf-8")
            self.assertEqual(rp.parse_metrics(str(empty_log), 0, junitxml=str(bad_int))["total_tests"], 0)

            nested_py = td / "nested.py"
            nested_py.write_text(
                "def nested_guard(x: int) -> int:\n"
                "    if x > 0:\n"
                "        if x > 10:\n"
                "            return 10\n"
                "    return x\n",
                encoding="utf-8",
            )
            res = lz3.solve_spec(
                {
                    "variables": {"x": [0, 5, 15], "result": [0, 5, 10, 15]},
                    "program_target": {
                        "file": str(nested_py),
                        "function": "nested_guard",
                        "result_var": "result",
                        "postconditions": ["result <= 10 or x <= 10"],
                    },
                }
            )
            self.assertEqual(res["status"], "SAT")


if __name__ == "__main__":
    unittest.main()
