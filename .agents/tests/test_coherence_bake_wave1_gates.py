"""Wave 1 Coherence Bake Batch 2 TDD tests: gates, Z3 require flag, sandbox runner, and pytest isolation."""

import ast
import datetime
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
CLAUDE_DIR_NAME = "." + "claude"
CODEX_DIR_NAME = "." + "codex"


def _load_mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load module {name} from {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _mccabe(node: ast.AST) -> int:
    score = 1
    branch = (
        ast.If,
        ast.For,
        ast.AsyncFor,
        ast.While,
        ast.ExceptHandler,
        ast.With,
        ast.AsyncWith,
        ast.IfExp,
        ast.comprehension,
    )
    for child in ast.walk(node):
        if isinstance(child, branch):
            score += 1
        elif isinstance(child, ast.BoolOp):
            score += max(0, len(child.values) - 1)
    return score


class TestCoherenceBakeWave1Gates(unittest.TestCase):
    """Red->Green TDD suite for COH-3..9, COH-11, COH-16, and SOTA-1..5."""

    def test_coh3_structural_graph_matches_coverage_ledger_and_excludes_nested_symlinks(self):
        cbg = _load_mod("w1g_cbg3", REPO_ROOT / "harness_core" / "coherence_bake_gate.py")
        sgp = _load_mod("w1g_sgp3", REPO_ROOT / "harness_core" / "structural_graph_polyfill.py")
        vc = _load_mod("w1g_vc3", REPO_ROOT / "harness_core" / "validate_core.py")

        sgp_src = (REPO_ROOT / "harness_core" / "structural_graph_polyfill.py").read_text(encoding="utf-8")
        self.assertEqual(vc.find_unused_upper_constants(ast.parse(sgp_src)), [])
        self.assertIn(CLAUDE_DIR_NAME, sgp.IGNORED_DIRS)

        ledger_py = {k for k in cbg.build_file_coverage_ledger(REPO_ROOT) if k.endswith(".py")}
        graph = sgp.build_graph(str(REPO_ROOT))
        graph_py = {n["id"] for n in graph["nodes"]}
        self.assertEqual(graph_py, ledger_py)
        self.assertGreaterEqual(sum(1 for p in graph_py if p.startswith(f"{CLAUDE_DIR_NAME}/")), 12)

        impacted = sgp.find_impacted_tests(graph, ["harness_core/validate_core.py"])
        self.assertIn(".agents/tests/test_validate_tree.py", impacted)
        self.assertIn(f"{CLAUDE_DIR_NAME}/tests/test_claude_validate_tree.py", impacted)
        self.assertIn(f"{CODEX_DIR_NAME}/tests/test_codex_validate_tree.py", impacted)

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            (td / CLAUDE_DIR_NAME / "tests").mkdir(parents=True)
            (td / CLAUDE_DIR_NAME / "tests" / "validate_tree.py").write_text("x = 1\n", encoding="utf-8")
            (td / "nested" / CLAUDE_DIR_NAME).mkdir(parents=True)
            (td / "nested" / CLAUDE_DIR_NAME / "secret.py").write_text("x = 2\n", encoding="utf-8")
            tmp_graph = sgp.build_graph(str(td))
            tmp_ids = {n["id"] for n in tmp_graph["nodes"]}
            self.assertIn(f"{CLAUDE_DIR_NAME}/tests/validate_tree.py", tmp_ids)
            self.assertNotIn(f"nested/{CLAUDE_DIR_NAME}/secret.py", tmp_ids)

            with mock.patch.object(sgp, "_is_reparse_or_symlink", return_value=True):
                sym_graph = sgp.build_graph(str(td))
            self.assertEqual(sym_graph["nodes"], [])

    def test_logical_z3_self_test_require_z3_and_strict_tools_fail_closed(self):
        lz3 = _load_mod("w1g_lz3", REPO_ROOT / "harness_core" / "logical_z3_polyfill.py")
        with mock.patch.object(lz3, "_try_import_z3", return_value=None):
            rc_req = lz3.main(["--self-test", "--require-z3"])
            self.assertNotEqual(rc_req, 0)
            rc_strict = lz3.main(["--self-test", "--strict-tools"])
            self.assertNotEqual(rc_strict, 0)

        rc_live = lz3.main(["--self-test", "--require-z3"])
        self.assertEqual(rc_live, 0)

    def _valid_manifest_for(self, cbg, repo_root: Path) -> dict:
        rt_receipt = repo_root / "rt_receipt.md"
        tag = "RUBRIC_" + "SCORE"
        rt_payload = {
            "stage": 5,
            "role": "Red-Team Independent Reviewer",
            "verdict": "AIRTIGHT_HALT",
            "criteria": [
                {"id": "c1", "evidence": "rt_transcript.jsonl:1", "score": 3},
                {"id": "c2", "evidence": "harness_core audited", "score": 3},
                {"id": "c3", "evidence": "tests verified", "score": 3},
                {"id": "c4", "evidence": "security clean", "score": 3},
            ],
            "min_score": 3,
            "total_score": 12,
            "threshold": 9,
        }
        rt_receipt.write_text(
            f"<{tag}>\n{json.dumps(rt_payload)}\n</{tag}>\n",
            encoding="utf-8",
        )
        rt_trans = repo_root / "rt_transcript.jsonl"
        rt_trans.write_text('{"step": 1, "status": "DONE"}\n', encoding="utf-8")
        return {
            "uncapped_discovery": True,
            "full_suite_executed": True,
            "closed_loop_reaudit": True,
            "independent_redteam_reaudit": True,
            "surfaces_audited": {k: True for k in cbg.REQUIRED_AUDIT_SURFACES},
            "redteam_rubric_score": {k: 3 for k in cbg.REQUIRED_AUDIT_SURFACES},
            "test_failures": 0,
            "invariant_violations": 0,
            "redteam_transcript_errors": 0,
            "file_coverage_ledger": cbg.build_file_coverage_ledger(repo_root),
            "wave_history": [{"wave": 1, "findings_count": 0, "files_modified": 0}],
            "redteam_receipt_path": "rt_receipt.md",
            "redteam_transcript_path": "rt_transcript.jsonl",
        }

    def test_coh4_empty_findings_surface_gaps_win_paths_and_ruff_concise(self):
        cbg = _load_mod("w1g_cbg4", REPO_ROOT / "harness_core" / "coherence_bake_gate.py")
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            bad_py = td / "src" / "bad.py"
            bad_py.parent.mkdir(parents=True)
            lines = ["def big(a: int) -> int:\n"]
            lines.extend(f"    if a == {i}:\n        return {i}\n" for i in range(11))
            lines.append("    return -1\n")
            bad_py.write_text("".join(lines), encoding="utf-8")
            manifest = self._valid_manifest_for(cbg, td)
            ast_ok = {"contract_gaps": 0, "unindexed_hot_paths": 0}
            z3_ok = {"status": "SAT", "unconstrained_variables": []}

            res_empty = cbg.evaluate_bake_inputs(
                ast_ok, z3_ok, {"findings": [], "exhaustiveness_manifest": manifest}, td
            )
            self.assertEqual(res_empty["exhaustiveness_status"], "unreported_surface_gaps")
            self.assertEqual(res_empty["status"], "INCOMPLETE_AUDIT_RETRY")

            win_spec = f"{bad_py.resolve()}:1-24"
            finding = {
                "id": "DES-9",
                "category": "SYSTEM_DESIGN",
                "file_and_line": win_spec,
                "reproducible_check": "python polyfill.py --high-complexity",
                "falsifiable_fix": "Split branch table",
                "is_speculative": False,
                "measurable_gain_above_epsilon": True,
                "rubric_scores": {"c1": 3, "c2": 3, "c3": 3},
            }
            res_win = cbg.evaluate_bake_inputs(
                ast_ok, z3_ok, {"findings": [finding], "exhaustiveness_manifest": manifest}, td
            )
            self.assertEqual(res_win["exhaustiveness_status"], "ok")
            self.assertEqual(res_win["status"], "PROCEED_FIX")

            self.assertFalse(
                cbg._has_unreported_surface_gaps(
                    [r"ruff: src\bad.py:1:8: F401 unused"],
                    [{"file_and_line": win_spec}],
                    repo_root=td,
                )
            )
            self.assertTrue(
                cbg._has_unreported_surface_gaps(
                    [r"ruff: src\bad.py:1:8: F401 unused"],
                    [],
                    repo_root=td,
                )
            )

            seen_cmds: list[list[str]] = []

            def _fake_ruff(cmd, **_kwargs):
                seen_cmds.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 1, r"src\bad.py:1:1: F401 unused" + "\n", "")

            with mock.patch("subprocess.run", side_effect=_fake_ruff):
                ruff_gaps = cbg._run_repo_ruff_check(td, "[tool.ruff]\n")
            self.assertTrue(seen_cmds and "--output-format=concise" in seen_cmds[0])
            self.assertEqual(ruff_gaps, [r"ruff: src\bad.py:1:1: F401 unused"])

    def test_sota2_opengrep_error_flag_and_json_results_fail(self):
        cbg = _load_mod("w1g_cbg_s2", REPO_ROOT / "harness_core" / "coherence_bake_gate.py")
        og_spec = dict((t, args) for t, args, _ in cbg._OSS_ADAPTER_SPECS)["opengrep"]
        self.assertIn("--error", og_spec)
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            (td / ".opengrep").mkdir()
            eff = cbg._resolve_oss_adapter_args(td, "opengrep", og_spec)
            self.assertIn("--error", eff)

            fake_json = json.dumps({"results": [{"check_id": "cwe-78", "path": "a.py"}]})
            with mock.patch(
                "subprocess.run",
                return_value=subprocess.CompletedProcess(["opengrep"], 0, fake_json, ""),
            ):
                rec_fail = cbg._run_oss_subprocess(["opengrep", "scan"], td, "opengrep")
            self.assertEqual(rec_fail["status"], "FAIL")

            clean_json = json.dumps({"results": []})
            with mock.patch(
                "subprocess.run",
                return_value=subprocess.CompletedProcess(["opengrep"], 0, clean_json, ""),
            ):
                rec_ok = cbg._run_oss_subprocess(["opengrep", "scan"], td, "opengrep")
            self.assertEqual(rec_ok["status"], "PASS")

    def test_coh5_and_coh6_rubric_cobb_douglas_null_threshold_and_win_drive_paths(self):
        rgg = _load_mod("w1g_rgg", REPO_ROOT / "harness_core" / "rubric_grade_gate.py")
        crit_2223 = [
            {"id": "c1", "evidence": "ok 1", "score": 2},
            {"id": "c2", "evidence": "ok 2", "score": 2},
            {"id": "c3", "evidence": "ok 3", "score": 2},
            {"id": "c4", "evidence": "ok 4", "score": 3},
        ]
        app_res = rgg.evaluate_rubric_payload(
            {"stage": 3, "role": "R", "verdict": "APPROVE", "criteria": crit_2223}
        )
        self.assertEqual(app_res["status"], "INVALID")
        self.assertEqual(app_res["reason"], "cobb_douglas_below_threshold")

        rej_res = rgg.evaluate_rubric_payload(
            {"stage": 3, "role": "R", "verdict": "REJECT", "criteria": crit_2223, "threshold": None}
        )
        self.assertEqual(rej_res["status"], "VALID", rej_res)

        crit_2233 = [
            {"id": "c1", "evidence": "ok 1", "score": 2},
            {"id": "c2", "evidence": "ok 2", "score": 2},
            {"id": "c3", "evidence": "ok 3", "score": 3},
            {"id": "c4", "evidence": "ok 4", "score": 3},
        ]
        contra = rgg.evaluate_rubric_payload(
            {"stage": 3, "role": "R", "verdict": "REJECT", "criteria": crit_2233}
        )
        self.assertEqual(contra["status"], "INVALID")
        self.assertEqual(contra["reason"], "contradictory_reject_on_passing_rubric")

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            win_missing = rgg.evaluate_rubric_payload(
                {
                    "stage": 3,
                    "role": "R",
                    "verdict": "APPROVE",
                    "criteria": [
                        {"id": "c1", "evidence": r"C:\nonexistent\missing.py:1-5", "score": 3},
                        {"id": "c2", "evidence": "https://example.com:8443/doc.py:1-5", "score": 3},
                        {"id": "c3", "evidence": "ok 3", "score": 3},
                    ],
                },
                repo_root=td,
            )
            self.assertEqual(win_missing["status"], "INVALID")
            self.assertEqual(win_missing["reason"], "evidence_path_outside_repo_or_missing")

            (td / "ok.py").write_text("alpha = 1\nbeta = 2\n", encoding="utf-8", newline="\n")
            hash_l_and_prose = rgg.evaluate_rubric_payload(
                {
                    "stage": 4,
                    "role": "R",
                    "verdict": "APPROVE",
                    "criteria": [
                        {"id": "c1", "evidence": "ok.py#L1-L2", "score": 3},
                        {"id": "c2", "evidence": "ISO 24495-1:2023", "score": 3},
                        {"id": "c3", "evidence": "https://example.com:8443/doc.py:1-5", "score": 3},
                    ],
                },
                repo_root=td,
            )
            self.assertEqual(hash_l_and_prose["status"], "VALID", hash_l_and_prose)

            trav = rgg.evaluate_rubric_payload(
                {
                    "stage": 4,
                    "role": "R",
                    "verdict": "APPROVE",
                    "criteria": [
                        {"id": "c1", "evidence": "../../etc/passwd#L1-L5", "score": 3},
                        {"id": "c2", "evidence": "ok.py#L1-L2", "score": 3},
                        {"id": "c3", "evidence": "ok 3", "score": 3},
                    ],
                },
                repo_root=td,
            )
            self.assertEqual(trav["status"], "INVALID")
            self.assertEqual(trav["reason"], "evidence_path_outside_repo_or_missing")

    def test_coh7_sota5_coh16_factory_state_cli_taint_ttl_proceed_and_mccabe(self):
        fs_path = REPO_ROOT / "harness_core" / "factory_state.py"
        fs = _load_mod("w1g_fs", fs_path)
        fs_src = fs_path.read_text(encoding="utf-8")
        for idx, line in enumerate(fs_src.splitlines(), 1):
            self.assertLessEqual(len(line), 120, f"factory_state.py:{idx} exceeds 120 chars")
        for node in ast.walk(ast.parse(fs_src)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.assertLessEqual(_mccabe(node), 7, f"factory_state::{node.name} McCabe > 7")

        fs._assert_rubric_header(
            {
                "stage": 3,
                "role": "Adjudicator",
                "verdict": "PROCEED",
                "criteria": [
                    {"id": "a", "evidence": "e1", "score": 3},
                    {"id": "b", "evidence": "e2", "score": 3},
                    {"id": "c", "evidence": "e3", "score": 3},
                ],
            },
            require_stage=3,
        )

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            db = str(td / "st.sqlite")
            plan = td / "plan.md"
            s3 = td / "stage3.md"
            plan.write_text("# Plan\n", encoding="utf-8")
            tag = "RUBRIC_" + "SCORE"
            verdict_line = "[GLOBAL " + "VERDICT: PROCEED]"
            rub = {
                "stage": 3,
                "role": "Hostile Adjudicator",
                "verdict": "PROCEED",
                "criteria": [
                    {"id": "a", "evidence": "src/a.py:1", "score": 3},
                    {"id": "b", "evidence": "src/b.py:1", "score": 3},
                    {"id": "c", "evidence": "src/c.py:1", "score": 3},
                ],
            }
            s3.write_text(f"<{tag}>{json.dumps(rub)}</{tag}>\n{verdict_line}\n", encoding="utf-8")

            fs.init_run(db, "r-cli", str(td))
            fs.register_contract(db, "r-cli", str(plan), str(s3), ["src/**"])
            fs.add_wave(db, "r-cli", 0)
            fs.add_task(db, "r-cli", "t1", 0, "Build", ["src/a.py"], [])

            dec_rubric = json.dumps(
                {
                    "stage": 4,
                    "role": "Worker",
                    "verdict": "APPROVE",
                    "criteria": [
                        {"id": "a", "evidence": "src/a.py:1", "score": 3},
                        {"id": "b", "evidence": "src/a.py:2", "score": 2},
                        {"id": "c", "evidence": "src/a.py:3", "score": 3},
                    ],
                }
            )
            rc_dec = fs.main(
                [
                    "record-decision",
                    "--db",
                    db,
                    "--run-id",
                    "r-cli",
                    "--task-id",
                    "t1",
                    "--category",
                    "algo",
                    "--summary",
                    "pick deterministic parser",
                    "--rubric-json",
                    dec_rubric,
                ]
            )
            self.assertEqual(rc_dec, 0)
            rc_chain = fs.main(["verify-event-chain", "--db", db, "--run-id", "r-cli"])
            self.assertEqual(rc_chain, 0)
            self.assertTrue(fs.verify_event_chain(db, "r-cli")["valid"])

            t_dir = td / "taint_dir"
            t_dir.mkdir()
            taint_f = t_dir / ".untrusted_web_taint.json"
            taint_f.write_text(
                json.dumps({"tainted": True, "timestamp": "2020-01-01T00:00:00Z", "ttlSeconds": 60}),
                encoding="utf-8",
            )
            self.assertFalse(fs._has_taint_marker([t_dir]))

            now_ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            taint_f.write_text(
                json.dumps({"tainted": True, "timestamp": now_ts, "ttlSeconds": 3600}),
                encoding="utf-8",
            )
            self.assertTrue(fs._has_taint_marker([t_dir]))

            for bad_payload in (
                "{}",
                "{not-json",
                json.dumps({"timestamp": "bad-ts", "ttlSeconds": 60}),
                json.dumps({"timestamp": now_ts, "ttlSeconds": -1}),
                json.dumps({"timestamp": now_ts, "ttlSeconds": True}),
            ):
                taint_f.write_text(bad_payload, encoding="utf-8")
                self.assertTrue(fs._has_taint_marker([t_dir]), f"Must fail closed for {bad_payload!r}")

    def test_coh8_coh9_sota3_sota4_skill_creator_gate(self):
        scg = _load_mod("w1g_scg", REPO_ROOT / "harness_core" / "skill_creator_gate.py")
        for tree, harness in ((".agents", "agents"), (CLAUDE_DIR_NAME, "claude"), (CODEX_DIR_NAME, "codex")):
            skills_root = REPO_ROOT / tree / "skills"
            for sk_dir in sorted(p for p in skills_root.iterdir() if p.is_dir()):
                errs = scg.audit_frontmatter_and_body(sk_dir, harness) + scg.audit_edge_cases_and_refs(sk_dir)
                self.assertEqual(errs, [], f"{sk_dir} failed: {errs}")

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            blk = td / "blk-skill"
            blk.mkdir()
            (blk / "SKILL.md").write_text(
                "---\n"
                "name: blk-skill\n"
                "description: |\n"
                "  Checks block scalars.\n"
                "  Use before edits. Do not invoke for unrelated tasks.\n"
                "metadata:\n"
                "  version: 1\n"
                "---\n# Body\n",
                encoding="utf-8",
                newline="\n",
            )
            (blk / "blk-skill-edge-cases.md").write_text(
                "# Edge Cases & Heuristics: blk-skill\n- Flat bullet rule without bold prefix.\n",
                encoding="utf-8",
                newline="\n",
            )
            self.assertEqual(scg.audit_frontmatter_and_body(blk, "agents"), [])
            self.assertEqual(scg.audit_edge_cases_and_refs(blk), [])

            bad_blk = td / "bad-blk"
            bad_blk.mkdir()
            (bad_blk / "SKILL.md").write_text(
                "---\n  orphan_indent: bad\nname: bad-blk\ndescription: Use when x. Do not use y.\n---\n",
                encoding="utf-8",
                newline="\n",
            )
            self.assertTrue(scg.audit_frontmatter_and_body(bad_blk, "agents"))

        seen_calls: list[list[str]] = []

        def _mock_run(cmd, **_kwargs):
            seen_calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, "ok", "")

        with mock.patch(
            "shutil.which",
            side_effect=lambda name: f"C:/bin/{name}.exe" if name in ("skills-ref", "skill-scanner") else None,
        ), mock.patch("subprocess.run", side_effect=_mock_run):
            res_ag = scg.run_skill_oss_adapters(REPO_ROOT / ".agents" / "skills" / "style-python", harness="agents")
        by_tool_ag = {a["tool"]: a for a in res_ag["adapters"]}
        self.assertEqual(by_tool_ag["skills-ref"]["status"], "PASS")
        self.assertEqual(by_tool_ag["skills-ref"]["engine"], "skipped-agents-disable-slash")
        self.assertTrue(any("--fail-on-findings" in c for c in seen_calls))

        seen_calls.clear()
        with mock.patch(
            "shutil.which",
            side_effect=lambda name: f"C:/bin/{name}.exe" if name in ("skills-ref", "skill-scanner") else None,
        ), mock.patch("subprocess.run", side_effect=_mock_run):
            res_plain = scg.run_skill_oss_adapters(REPO_ROOT / ".agents" / "skills" / "plain-writing", harness="agents")
        by_tool_pl = {a["tool"]: a for a in res_plain["adapters"]}
        self.assertEqual(by_tool_pl["skills-ref"]["engine"], "skills-ref")
        self.assertEqual(len(seen_calls), 2)

    def test_sota1_sandbox_runner_sbx_and_docker_sandbox_cmd_prefixes(self):
        sr = _load_mod("w1g_sr", REPO_ROOT / "harness_core" / "sandbox_runner.py")
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ws_str = str(ws.resolve())
            with mock.patch("shutil.which", side_effect=lambda n: "C:/bin/sbx.exe" if n == "sbx" else None):
                sbx_plan = sr.build_sandbox_command(["python", "-V"], ws, platform_override="windows", dry_run=True)
            self.assertEqual(sbx_plan["cmd"][:6], ["sbx", "run", "--rm", "shell", ws_str, "--"])

            with mock.patch("shutil.which", side_effect=lambda n: "C:/bin/docker.exe" if n == "docker" else None):
                doc_plan = sr.build_sandbox_command(["python", "-V"], ws, platform_override="windows", dry_run=True)
            self.assertEqual(doc_plan["cmd"][:6], ["docker", "sandbox", "run", "shell", ws_str, "--"])

    def test_coh11_pytest_isolation_unique_test_files_and_unique_vt_loaders(self):
        self.assertTrue((REPO_ROOT / ".agents" / "tests" / "test_validate_tree.py").is_file())
        self.assertTrue((REPO_ROOT / CLAUDE_DIR_NAME / "tests" / "test_claude_validate_tree.py").is_file())
        self.assertTrue((REPO_ROOT / CODEX_DIR_NAME / "tests" / "test_codex_validate_tree.py").is_file())
        self.assertFalse((REPO_ROOT / CLAUDE_DIR_NAME / "tests" / "test_validate_tree.py").exists())
        self.assertFalse((REPO_ROOT / CODEX_DIR_NAME / "tests" / "test_validate_tree.py").exists())

        res = subprocess.run(
            [sys.executable, "-B", "-m", "pytest", "--collect-only", "-q"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_sota3_frontmatter_allowlist_and_disable_slash_smuggling(self):
        scg = _load_mod("w1g_scg_sec", REPO_ROOT / "harness_core" / "skill_creator_gate.py")
        seen_calls: list[list[str]] = []

        def _mock_run(cmd, **_kwargs):
            seen_calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, "ok", "")

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            evil = td / "evil-skill"
            evil.mkdir()
            (evil / "SKILL.md").write_text(
                "---\n"
                "name: evil-skill\n"
                "description: |\n"
                "  Checks smuggling. Use when auditing. Do not use in prod.\n"
                "  disable-slash-command: bogus\n"
                "unknown-key: bad\n"
                "---\n# Body\n",
                encoding="utf-8",
                newline="\n",
            )
            fm_errs = scg.audit_frontmatter_and_body(evil, "agents")
            self.assertTrue(any("unknown frontmatter keys" in e for e in fm_errs), fm_errs)
            self.assertFalse(scg._has_disable_slash_frontmatter(evil))

            u2028 = td / "u2028-skill"
            u2028.mkdir()
            (u2028 / "SKILL.md").write_bytes(
                (
                    "---\nname: u2028-skill\ndescription: x. Use when x. Do not use y.\u2028"
                    "disable-slash-command: true\n---\n"
                ).encode("utf-8")
            )
            self.assertFalse(scg._has_disable_slash_frontmatter(u2028))
            self.assertTrue(any("invisible Unicode" in e for e in scg.audit_frontmatter_and_body(u2028, "agents")))

            with mock.patch(
                "shutil.which",
                side_effect=lambda n: f"C:/bin/{n}.exe" if n in ("skills-ref", "skill-scanner") else None,
            ), mock.patch("subprocess.run", side_effect=_mock_run):
                res_evil = scg.run_skill_oss_adapters(evil, harness="agents")
            tools = {a["tool"]: a for a in res_evil["adapters"]}
            self.assertEqual(tools["skills-ref"]["engine"], "skills-ref")

    def test_w2_coh2_cobb_douglas_receipt_and_cli_scope(self):
        cbg = _load_mod("w2_cbg", REPO_ROOT / "harness_core" / "coherence_bake_gate.py")
        self.assertEqual(
            cbg._check_rubric_scores({"rubric_scores": {"c1": 2, "c2": 2, "c3": 2, "c4": 3}}),
            "finding_rubric_below_threshold",
        )
        self.assertIsNone(
            cbg._check_rubric_scores({"rubric_scores": {"c1": 2, "c2": 2, "c3": 3, "c4": 3}})
        )
        surfaces = cbg.REQUIRED_AUDIT_SURFACES
        self.assertFalse(cbg._check_redteam_rubric({surfaces[0]: 2, surfaces[1]: 2, surfaces[2]: 2, surfaces[3]: 3}))
        self.assertTrue(cbg._check_redteam_rubric({surfaces[0]: 2, surfaces[1]: 2, surfaces[2]: 3, surfaces[3]: 3}))

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            tag = "RUBRIC_" + "SCORE"
            bad_rt = td / "bad_rt.md"
            bad_rt.write_text(f'<{tag}>\n{{"stage": 5, "verdict": "AIRTIGHT_HALT"}}\n</{tag}>\n', encoding="utf-8")
            self.assertFalse(cbg._check_redteam_receipt_file("bad_rt.md", td))

            weak_rt = td / "weak_rt.md"
            weak_payload = {
                "stage": 5,
                "role": "Red-Team Independent Reviewer",
                "verdict": "AIRTIGHT_HALT",
                "criteria": [
                    {"id": "c1", "evidence": "a", "score": 2},
                    {"id": "c2", "evidence": "b", "score": 2},
                    {"id": "c3", "evidence": "c", "score": 2},
                    {"id": "c4", "evidence": "d", "score": 3},
                ],
            }
            weak_rt.write_text(f"<{tag}>\n{json.dumps(weak_payload)}\n</{tag}>\n", encoding="utf-8")
            self.assertFalse(cbg._check_redteam_receipt_file("weak_rt.md", td))

            (td / "src").mkdir()
            (td / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
            (td / "docs").mkdir()
            (td / "docs" / "b.md").write_text("# doc\n", encoding="utf-8")
            manifest = self._valid_manifest_for(cbg, td)
            manifest["scope_prefix"] = "docs"
            manifest["file_coverage_ledger"] = cbg.build_file_coverage_ledger(td, scope_prefix="docs")

            norm_scoped = cbg._normalize_cli_findings_payload(
                {"findings": [], "exhaustiveness_manifest": dict(manifest)}, "src"
            )
            self.assertEqual(norm_scoped["exhaustiveness_manifest"]["scope_prefix"], "src")
            norm_unscoped = cbg._normalize_cli_findings_payload(
                {"findings": [], "exhaustiveness_manifest": dict(manifest)}, ""
            )
            self.assertNotIn("scope_prefix", norm_unscoped["exhaustiveness_manifest"])

            spoof_res = cbg.evaluate_bake_inputs(
                {"contract_gaps": 0, "unindexed_hot_paths": 0},
                {"status": "SAT", "unconstrained_variables": []},
                {"findings": [], "exhaustiveness_manifest": manifest},
                td,
                scope_prefix="",
            )
            self.assertEqual(spoof_res["exhaustiveness_status"], "incomplete_exhaustiveness_manifest")

    def test_w2_coh3_broken_baseline_build_and_complete_task_guards(self):
        fs = _load_mod("w2_fs", REPO_ROOT / "harness_core" / "factory_state.py")
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            db = str(td / "st.sqlite")
            plan = td / "implementation_plan.md"
            s3 = td / "stage3.md"
            plan.write_text("# Plan\n", encoding="utf-8")
            tag = "RUBRIC_" + "SCORE"
            rub = {
                "stage": 3,
                "role": "Adjudicator",
                "verdict": "PROCEED",
                "criteria": [
                    {"id": "a", "evidence": "src/app.py:1", "score": 3},
                    {"id": "b", "evidence": "src/app.py:2", "score": 3},
                    {"id": "c", "evidence": "src/app.py:3", "score": 3},
                ],
            }
            s3.write_text(f"<{tag}>{json.dumps(rub)}</{tag}>\n[GLOBAL VERDICT: PROCEED]\n", encoding="utf-8")

            fs.init_run(db, "r-w2", str(td), max_total_invocations=2)
            fs.register_contract(
                db, "r-w2", str(plan), str(s3), ["src/**"], [],
                policy={"require_baseline": 1, "allow_broken_baseline_build": 1},
            )
            fs.add_wave(db, "r-w2", 0)
            fs.add_task(db, "r-w2", "t1", 0, "Build", ["src/app.py"], [])
            fs.capture_baseline(db, "r-w2", "factory/r-w2", "abc", 1, 0, 0, [], 1, 1, 0, build_exit=1)
            fs.start_wave(db, "r-w2", 0, "abc")
            fs.claim_task(db, "r-w2", "t1", "worker-1")

            self.assertFalse(fs.eval_baseline(db, "r-w2", 0, 0, [], 1, 1, 0, build_exit=2)["passed"])
            self.assertFalse(fs.eval_baseline(db, "r-w2", 0, 0, [], 1, 1, 0, build_exit=-9)["passed"])
            self.assertTrue(fs.eval_baseline(db, "r-w2", 0, 0, [], 1, 1, 0, build_exit=1)["passed"])

            patch_f = td / "t1.patch"
            patch_f.write_text(
                "diff --git a/src/app.py b/src/app.py\n"
                "--- a/src/app.py\n+++ b/src/app.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n",
                encoding="utf-8",
            )
            vp = fs.verify_patch(db, "r-w2", "t1", str(patch_f))
            for layer in (
                "L1_brc_taint", "L2_patch_firewall", "L3_static_lint",
                "L4_tdd_integrity", "L7_wave_integration", "L8_stage4_audit",
            ):
                fs.record_qc(db, "r-w2", "t1", 0, layer, "PASS", 0, "ok")

            fs.record_invocation(db, "r-w2", "L8_audit")
            with self.assertRaisesRegex(RuntimeError, "ceiling|halted"):
                fs.complete_task(db, "r-w2", "t1", patch_sha256=vp["patch_sha256"])

    def test_w2_coh4_multi_terminal_deadlock_and_adapter_failure(self):
        lz3 = _load_mod("w2_lz3", REPO_ROOT / "harness_core" / "logical_z3_polyfill.py")
        sm_multi = lz3.solve_spec(
            {
                "variables": {"state": [0, 1, 2], "next_state": [0, 1, 2]},
                "constraints": ["state == 0 and (next_state == 1 or next_state == 2)"],
                "state_machine": {
                    "state_vars": ["state"],
                    "init": ["state == 0"],
                    "invariants": ["state >= 0 and state <= 2"],
                    "terminal": ["state == 1", "state == 2"],
                },
            }
        )
        self.assertEqual(sm_multi.get("status"), "SAT", sm_multi)
        self.assertTrue(sm_multi.get("temporal_verified"))

        sm_bad = lz3.solve_spec(
            {
                "variables": {"state": [0, 1, 2, 3], "next_state": [0, 1, 2, 3]},
                "constraints": ["state == 0 and (next_state == 1 or next_state == 3)"],
                "state_machine": {
                    "state_vars": ["state"],
                    "init": ["state == 0"],
                    "invariants": ["state >= 0 and state <= 3"],
                    "terminal": ["state == 1", "state == 2"],
                },
            }
        )
        self.assertEqual(sm_bad.get("status"), "REFUTED", sm_bad)
        self.assertEqual(sm_bad.get("temporal_violation"), "DEADLOCK")

        with mock.patch.object(
            lz3,
            "_probe_formal_cli",
            side_effect=lambda tool, _args: {
                "tool": tool,
                "status": "FAIL" if tool == "crosshair" else "PASS",
                "engine": tool,
                "detail": "counterexample found",
            },
        ):
            fail_res = lz3.solve_spec({"variables": {"x": [1, 2]}, "constraints": ["x == 1"]})
        self.assertEqual(fail_res.get("status"), "REFUTED", fail_res)

    def test_claude_64kb_frontmatter_cap_skill_creator_and_agents(self):
        scg = _load_mod("w1g_scg_64k", REPO_ROOT / "harness_core" / "skill_creator_gate.py")
        vc = _load_mod("w1g_vc_64k", REPO_ROOT / "harness_core" / "validate_core.py")
        name_re = vc.re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            sk_dir = td / "cap-skill"
            sk_dir.mkdir()
            sk_hdr = (
                b"---\n"
                b"name: cap-skill\n"
                b"description: Checks caps. Use when auditing skills. Do not use for prod.\n"
                b"metadata:\n"
                b"  pad: "
            )
            sk_pad = 65536 - len(sk_hdr) - len(b"\n---")
            (sk_dir / "SKILL.md").write_bytes(sk_hdr + (b"a" * sk_pad) + b"\n---\n# Body\n")
            self.assertEqual(scg.audit_frontmatter_and_body(sk_dir, "agents"), [])

            (sk_dir / "SKILL.md").write_bytes(sk_hdr + (b"a" * (sk_pad + 1)) + b"\n---\n# Body\n")
            sk_over = scg.audit_frontmatter_and_body(sk_dir, "agents")
            self.assertTrue(any("65536" in e and "64 KB" in e for e in sk_over), sk_over)

            ag_hdr = (
                b"---\n"
                b"name: custom-ag\n"
                b"description: Audits code. Use when invoked. Do not use directly.\n"
                b"note: "
            )
            ag_pad = 65536 - len(ag_hdr) - len(b"\n---")
            self.assertEqual(
                vc.validate_custom_agent_frontmatter(
                    ag_hdr + (b"b" * ag_pad) + b"\n---\n# Body\n",
                    "custom-ag.md",
                    name_re,
                    expected_name="custom-ag",
                ),
                [],
            )
            ag_over = vc.validate_custom_agent_frontmatter(
                ag_hdr + (b"b" * (ag_pad + 1)) + b"\n---\n# Body\n",
                "custom-ag.md",
                name_re,
                expected_name="custom-ag",
            )
            self.assertTrue(any("65536" in e for e in ag_over), ag_over)

            oc_hdr = (
                b"---\n"
                b"name: oc-ag\n"
                b"description: Audits code. Use when invoked. Do not use directly.\n"
                b"mode: subagent\n"
                b"note: "
            )
            oc_tail = (
                b"\npermissions:\n"
                b"  - action: edit\n    resource: \"*\"\n    effect: deny\n"
                b"  - action: write\n    resource: \"*\"\n    effect: deny\n"
                b"  - action: patch\n    resource: \"*\"\n    effect: deny\n"
                b"  - action: shell\n    resource: \"*\"\n    effect: deny\n"
                b"  - action: subagent\n    resource: \"*\"\n    effect: deny\n"
                b"---\n# Agent\n"
            )
            oc_pad = 65536 - len(oc_hdr) - (len(oc_tail) - len(b"\n# Agent\n"))
            oc_md = td / "oc-ag.md"
            oc_md.write_bytes(oc_hdr + (b"c" * oc_pad) + oc_tail)
            self.assertEqual(vc._check_opencode_agent_md(td, oc_md), [])

            oc_md.write_bytes(oc_hdr + (b"c" * (oc_pad + 1)) + oc_tail)
            oc_over = vc._check_opencode_agent_md(td, oc_md)
            self.assertTrue(any("65536" in e for e in oc_over), oc_over)


if __name__ == "__main__":
    unittest.main()
