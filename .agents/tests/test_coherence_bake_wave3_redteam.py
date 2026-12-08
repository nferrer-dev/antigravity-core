"""Red-team verification tests for Wave 3 security, gate, telemetry, skill, and doc fixes."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness_core import coherence_bake_gate, guard, rubric_grade_gate, telemetry, validate_core  # noqa: E402

AG_GUARD = REPO_ROOT / ".agents" / "hooks" / "ag_guard.py"
PIS_PATH = REPO_ROOT / ".agents" / "scripts" / "prompt_injection_scan.py"
FACTORY_TMPL = REPO_ROOT / ".agents" / "skills" / "autonomous-factory" / "resources" / "factory_workflow.py.tmpl"
CL_DIR_NAME = "." + "claude"
CX_DIR_NAME = "." + "codex"
MULTI_REPLACE_TOOL = "multi_replace_" + "file_content"
CLAUDE_REF = CL_DIR_NAME + "/"


def _load_pis():
    spec = importlib.util.spec_from_file_location("pis_w3_test", PIS_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _env_without_dcg() -> dict[str, str]:
    env = dict(os.environ)
    clean_parts: list[str] = []
    for part in env.get("PATH", "").split(os.pathsep):
        if part and not ((Path(part) / "dcg").is_file() or (Path(part) / "dcg.exe").is_file()):
            clean_parts.append(part)
    env["PATH"] = os.pathsep.join(clean_parts)
    return env


def _run_guard_cli(payload: dict, env: dict[str, str] | None = None) -> dict:
    proc = subprocess.run(
        [sys.executable, "-S", str(AG_GUARD), "--harness", "antigravity"],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"ag_guard exited {proc.returncode}: {proc.stderr}")
    return json.loads(proc.stdout.strip())


def _shell_payload(cmd: str) -> dict:
    return {"toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}}


class Wave3RedTeamTest(unittest.TestCase):
    def test_w3_sec_1_rm_force_per_target_validation(self):
        safe_cmds = (
            "rm -rf scratch/",
            "rm -rf ./node_modules",
            "rm -rf build/ scratch/",
            "Remove-Item -Recurse -Force -Path build, scratch",
            "Remove-Item -Recurse -Force .\\node_modules\\",
        )
        for cmd in safe_cmds:
            self.assertIsNone(guard._check_rm_force(cmd), cmd)

        unsafe_cmds = (
            "rm -rf",
            "rm -rf rebuild/",
            "rm -rf src/ build/",
            "rm -rf build/../src",
            "rm -rf ./scratch/../etc",
            "rm -rf /build",
            "rm -rf build/{a,../src}",
            "rm -rf scratch/{x,..}",
            "rm -rf build/*",
            "Remove-Item -Recurse -Force -LiteralPath src,scratch",
            "rmdir /s /q C:\\Temp\\evil",
            "del /s /q src\\app.py",
        )
        env = _env_without_dcg()
        for cmd in unsafe_cmds:
            res = guard._check_rm_force(cmd)
            self.assertIsNotNone(res, cmd)
            assert res is not None
            self.assertEqual(res[:2], ("deny", "recursive-force-delete"), cmd)
            cli_out = _run_guard_cli(_shell_payload(cmd), env=env)
            self.assertEqual(cli_out["decision"], "deny", cmd)

    def test_w3_sec_2_linter_subtrees_and_partial_pkg_manifest_guard(self):
        pis = _load_pis()
        for tool_name in ("basedpyright", "pyright", "deptry", "vulture"):
            blocked_toml = pis.check_config_tamper("pyproject.toml", f"[tool.{tool_name}]\nstrict = false\n")
            self.assertTrue(blocked_toml["blocked"], tool_name)
            blocked_ini = pis.check_config_tamper("setup.cfg", f"[{tool_name}]\nstrict = false\n")
            self.assertTrue(blocked_ini["blocked"], tool_name)
            blocked_tox = pis.check_config_tamper("tox.ini", f"[{tool_name}]\nstrict = false\n")
            self.assertTrue(blocked_tox["blocked"], tool_name)

        allowed_toml = pis.check_config_tamper("pyproject.toml", '[tool.uv.sources]\npkg = "1.0"\n')
        self.assertFalse(allowed_toml["blocked"])
        self.assertFalse(pis.check_config_tamper("pyproject.toml", "[tool]\nuv = { dev = true }\n")["blocked"])

        toml_bypasses = (
            '[ tool . basedpyright ]\ntypeCheckingMode = "off"\n',
            '[tool."basedpyright"]\nstrict = false\n',
            '[tool]\nbasedpyright.typeCheckingMode = "off"\n',
            'tool.basedpyright.typeCheckingMode = "off"\n',
        )
        for snippet in toml_bypasses:
            self.assertTrue(pis.check_config_tamper("pyproject.toml", snippet)["blocked"], snippet)

        for manifest in ("pyproject.toml", "setup.cfg", "tox.ini"):
            for tool in ("edit_file", "replace_file_content", MULTI_REPLACE_TOOL, "Edit", "MultiEdit"):
                for txt in ("reportMissingImports = false", 'typeCheckingMode = "off"\n[tool.uv]\n'):
                    ctx = {"tool": tool, "has_v4a": False, "paths": [manifest], "texts": [txt]}
                    hit = guard._check_self_tampering(ctx)
                    self.assertEqual(
                        hit[:2] if hit else None,
                        ("force_ask", "harness-config-self-tampering"),
                        (manifest, tool, txt),
                    )

        ok_partial = {
            "tool": "edit_file",
            "has_v4a": False,
            "paths": ["pyproject.toml"],
            "texts": ['[tool.uv.sources]\nfoo = "1.0"\n'],
        }
        self.assertIsNone(guard._check_self_tampering(ok_partial))
        ok_write = {
            "tool": "write_file",
            "has_v4a": False,
            "paths": ["pyproject.toml"],
            "texts": ['[project]\nname = "x"\n'],
        }
        self.assertIsNone(guard._check_self_tampering(ok_write))

        v4a_patch = "*** Begin Patch\n*** Update File: pyproject.toml\n@@\n-a = 1\n+ignore = ['E501']\n*** End Patch\n"
        cli_v4a = _run_guard_cli({"toolCall": {"name": "apply_patch", "args": {"patch": v4a_patch}}})
        self.assertEqual(cli_v4a["decision"], "force_ask")

        v4a_split = (
            "*** Begin Patch\n*** Update File: pyproject.toml\n"
            "@@\n [project]\n+[tool.uv]\n@@\n-a = 1\n+typeCheckingMode = \"off\"\n*** End Patch\n"
        )
        cli_split = _run_guard_cli({"toolCall": {"name": "apply_patch", "args": {"patch": v4a_split}}})
        self.assertEqual(cli_split["decision"], "force_ask")

        v4a_del = "*** Begin Patch\n*** Update File: pyproject.toml\n@@\n-strict = true\n*** End Patch\n"
        cli_del = _run_guard_cli({"toolCall": {"name": "apply_patch", "args": {"patch": v4a_del}}})
        self.assertEqual(cli_del["decision"], "force_ask")

        v4a_move = (
            "*** Begin Patch\n*** Update File: scratch/tmp.toml\n*** Move to: pyproject.toml\n"
            "@@\n-a = 1\n+typeCheckingMode = \"off\"\n*** End Patch\n"
        )
        cli_move = _run_guard_cli({"toolCall": {"name": "apply_patch", "args": {"patch": v4a_move}}})
        self.assertEqual(cli_move["decision"], "force_ask")

        v4a_rm_sec = (
            "*** Begin Patch\n*** Update File: pyproject.toml\n"
            "@@\n-[tool.basedpyright]\n-typeCheckingMode = \"basic\"\n+[tool.uv]\n*** End Patch\n"
        )
        cli_rm_sec = _run_guard_cli({"toolCall": {"name": "apply_patch", "args": {"patch": v4a_rm_sec}}})
        self.assertEqual(cli_rm_sec["decision"], "deny")

        v4a_ok = (
            "*** Begin Patch\n*** Update File: pyproject.toml\n"
            "@@\n+[tool.uv.sources]\n+foo = '1.0'\n*** End Patch\n"
        )
        cli_ok = _run_guard_cli({"toolCall": {"name": "apply_patch", "args": {"patch": v4a_ok}}})
        self.assertEqual(cli_ok["decision"], "allow")

    def test_w3_sec_3_force_push_variants_and_git_clean(self):
        env = _env_without_dcg()
        denied_pushes = (
            "git push --force-with-lease origin main",
            "git push --force-with-lease=refs/heads/main:000000 origin main",
            "git push --force-if-includes origin master",
            "git push origin +main",
            "git push origin +HEAD:main",
            "git push origin +refs/heads/main",
            "git push origin +HEAD:refs/heads/master",
        )
        for cmd in denied_pushes:
            cli_out = _run_guard_cli(_shell_payload(cmd), env=env)
            self.assertEqual(cli_out["decision"], "deny", cmd)
            self.assertIn("git-push-force-protected-branch", cli_out["reason"], cmd)

        allowed_pushes = (
            "git push --force-with-lease origin feature/x",
            "git push origin +HEAD:feature/x",
            "git push origin main",
        )
        for cmd in allowed_pushes:
            cli_out = _run_guard_cli(_shell_payload(cmd), env=env)
            self.assertEqual(cli_out["decision"], "allow", cmd)

        dirty_clean_cmds = (
            "git clean -f", "git clean -fd", "git clean -fx",
            "git clean -fxd", "git clean -df", "git clean --force",
            "git -c clean.requireForce=false clean -dx",
            "git -cclean.requireForce=false clean -dx",
        )
        for cmd in dirty_clean_cmds:
            cli_out = _run_guard_cli(_shell_payload(cmd), env=env)
            self.assertEqual(cli_out["decision"], "deny", cmd)
            self.assertIn("recursive-force-delete", cli_out["reason"], cmd)

        for cmd in ("git clean -n", "git clean --dry-run", "git clean -nd", "git -C subdir clean -n"):
            cli_out = _run_guard_cli(_shell_payload(cmd), env=env)
            self.assertEqual(cli_out["decision"], "allow", cmd)

    def test_w3_coh_1_telemetry_dedup_strips_chain_and_requires_suffix(self):
        with tempfile.TemporaryDirectory() as tmp:
            tel = Path(tmp) / "agentic_telemetry.md"
            self.assertTrue(telemetry.append_telemetry_record(tel, "BLOCKING: alpha beta", conv_id="conv-1"))
            self.assertFalse(telemetry.append_telemetry_record(tel, "BLOCKING: alpha beta", conv_id="conv-1"))
            self.assertTrue(telemetry.append_telemetry_record(tel, "BLOCKING: alpha", conv_id="conv-1"))
            text = tel.read_text(encoding="utf-8")
            trace_lines = [ln for ln in text.splitlines() if ln.strip().startswith("- [")]
            self.assertEqual(len(trace_lines), 2)
            self.assertEqual(validate_core.verify_telemetry_chain(text, str(tel)), [])
            self.assertTrue(telemetry._already_recorded(trace_lines[0], "conv-1", "BLOCKING", "BLOCKING: alpha beta"))
            self.assertFalse(telemetry._already_recorded(trace_lines[0], "conv-1", "BLOCKING", "BLOCKING: alpha"))

    def test_w3_sec_4_coherence_gate_trojan_source_bidi(self):
        for ch in ("\u2066", "\u2067", "\u2068", "\u2069", "\u202e"):
            self.assertTrue(coherence_bake_gate.contains_smuggled_content(f"safe{ch}text"), repr(ch))
        self.assertFalse(coherence_bake_gate.contains_smuggled_content("clean prose \u2014 no smuggling"))

    def test_w3_coh_2_factory_l3_timing_and_rubric_repo_root(self):
        tmpl_src = FACTORY_TMPL.read_text(encoding="utf-8")
        helper_src = tmpl_src.split('phase("Pre-Wave 0', 1)[0]
        helper_src = helper_src.replace("__RUN_ID__", '"r-coh2"').replace("__DB_PATH__", '"db.sqlite"')
        recorded: list[str] = []
        eval_ok = [False]

        def _fake_cli(subcmd: str, *args: str) -> dict:
            if subcmd == "record-qc":
                idx = args.index("--layer") + 1
                recorded.append(args[idx])
                return {"ok": True}
            if subcmd == "eval-baseline":
                return {"passed": eval_ok[0], "reasons": [] if eval_ok[0] else ["lint fail"]}
            return {"ok": True}

        ns: dict[str, object] = {"WORKSPACES": [str(REPO_ROOT)]}
        exec(compile(helper_src, "factory_helpers_w3", "exec"), ns, ns)
        ns["_cli"] = _fake_cli
        ns["_record_local_qc"]("t1", 0)
        self.assertEqual(recorded, ["L1_brc_taint", "L2_patch_firewall", "L4_tdd_integrity"])

        recorded.clear()
        ns["_run_sealed_metrics"] = lambda *_a: {"lint_broken": True, "collection_error": False}
        with self.assertRaises(RuntimeError):
            ns["_eval_wave_regression"]([{"task_id": "t1"}], 0, str(REPO_ROOT), str(REPO_ROOT), {}, False)
        self.assertEqual(recorded, [])

        ns["_run_sealed_metrics"] = lambda *_a: {
            "lint_broken": False, "collection_error": False, "test_exit": 0, "lint_exit": 0,
            "failing_tests": [], "total_tests": 1, "passed_tests": 1, "lint_warnings": 0,
            "build_exit": 0, "stack_metrics": {},
        }
        with self.assertRaises(RuntimeError):
            ns["_eval_wave_regression"]([{"task_id": "t1"}], 0, str(REPO_ROOT), str(REPO_ROOT), {}, False)
        self.assertEqual(recorded, [])

        eval_ok[0] = True
        ns["_eval_wave_regression"]([{"task_id": "t1"}], 0, str(REPO_ROOT), str(REPO_ROOT), {}, False)
        self.assertEqual(recorded, ["L3_static_lint", "L7_wave_integration"])

        seen_cmds: list[list[str]] = []
        with tempfile.TemporaryDirectory() as tmp:
            ok_out = json.dumps({"status": "VALID", "verdict": "APPROVE"})
            with unittest.mock.patch(
                "subprocess.run",
                side_effect=lambda cmd, **_kw: seen_cmds.append(cmd) or subprocess.CompletedProcess(cmd, 0, ok_out, ""),
            ):
                ns["_cli"] = _fake_cli
                ns["agent"] = self._async_ok
                import asyncio
                asyncio.run(ns["_run_wave_l8_audit"]([{"task_id": "t1"}], 0, str(REPO_ROOT), tmp))
        self.assertEqual(len(seen_cmds), 1)
        self.assertIn("--repo-root", seen_cmds[0])
        self.assertIn(str(REPO_ROOT), seen_cmds[0])

    @staticmethod
    async def _async_ok(*_args, **_kwargs) -> str:
        return "ok"

    def test_w3_sec_5_rubric_anti_loophole_paths(self):
        protected = (
            ".agents/rules/foo.md",
            f"{CL_DIR_NAME}/rules/foo.md",
            f"{CX_DIR_NAME}/agents/foo.toml",
            f"{CL_DIR_NAME}/output-styles/plain-direct.md",
            "custom.rules",
            "pyproject.toml",
            ".gitleaks.toml",
            ".agents/plugins/antigravity-core/plugin.json",
            ".agents/hooks/turn_style_hook.py",
        )
        for path in protected:
            self.assertIsNotNone(rubric_grade_gate.ANTI_LOOPHOLE_PATH_RE.search(path), path)
            self.assertEqual(rubric_grade_gate.classify_stage0_prompt_features(target_paths=[path]), "TIER_2", path)

        for safe_path in ("src/service.py", "tests/test_app.py"):
            self.assertIsNone(rubric_grade_gate.ANTI_LOOPHOLE_PATH_RE.search(safe_path), safe_path)

    def test_w3_coh_3_and_4_style_and_skill_creator_parity(self):
        langs = ("python", "go", "js", "cpp", "java", "rust")
        trees = (".agents", CL_DIR_NAME, CX_DIR_NAME)
        foreign = {
            ".agents": (CLAUDE_REF, "via `Read`", "Bash tool"),
            CL_DIR_NAME: ("view_file", "run_command"),
            CX_DIR_NAME: (CLAUDE_REF, "view_file", "run_command", "Bash tool"),
        }
        for lang in langs:
            h2_sets: list[list[str]] = []
            sec2_blocks: list[str] = []
            for tree in trees:
                text = (REPO_ROOT / tree / "skills" / f"style-{lang}" / "SKILL.md").read_text(encoding="utf-8")
                h2_sets.append([ln for ln in text.splitlines() if ln.startswith("## ")])
                sec2 = text.split("## 2. ", 1)[1].split("## 3. ", 1)[0]
                sec2_blocks.append(sec2)
                self.assertIn("Bounded Pre-Flight Gate", sec2)
                self.assertNotIn("install it", sec2.lower())
                if lang == "python":
                    self.assertIn("ruff", sec2)
                    self.assertIn("ty check", sec2)
                    self.assertIn("basedpyright", sec2)
                for bad_tok in foreign[tree]:
                    self.assertNotIn(bad_tok, sec2, (tree, lang, bad_tok))
            self.assertEqual(h2_sets[0], h2_sets[1], lang)
            self.assertEqual(h2_sets[0], h2_sets[2], lang)
            self.assertEqual(sec2_blocks[0], sec2_blocks[1], lang)
            self.assertEqual(sec2_blocks[0], sec2_blocks[2], lang)

        for tree in trees:
            sc_text = (REPO_ROOT / tree / "skills" / "skill-creator" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("1..10", sc_text)
            self.assertIn("--max-edge-bullets 5", sc_text)
            self.assertNotIn("1..5` flat", sc_text)

    def test_w3_coh_5_and_doc_1_telemetry_chain_and_guides(self):
        unhashed = "- [2026-08-14T00:00:00Z] | Role | Decision | Reason without chain tag\n"
        self.assertTrue(validate_core.verify_telemetry_chain(unhashed, "test.md"))

        for rel in (
            ".agents/agentic_telemetry.md",
            f"{CL_DIR_NAME}/telemetry/agentic_telemetry.md",
            f"{CX_DIR_NAME}/telemetry/agentic_telemetry.md",
        ):
            raw = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertEqual(validate_core.verify_telemetry_chain(raw, rel), [], rel)

        cl_tel = (REPO_ROOT / CL_DIR_NAME / "telemetry" / "agentic_telemetry.md").read_text(encoding="utf-8")
        self.assertIn("\u2014", cl_tel)
        self.assertNotIn("ΓÇö", cl_tel)

        g06 = (REPO_ROOT / "docs" / "best-practices" / "06-plugins-and-packaging.md").read_text(encoding="utf-8")
        for token in (
            "scripts/prompt_injection_scan.py",
            "hooks/turn_style_hook.py",
            "output-styles/plain-direct.md",
            "PostToolUse",
            "UserPromptSubmit",
            '"outputStyle": "Plain Direct"',
        ):
            self.assertIn(token, g06, token)

        g02 = (REPO_ROOT / "docs" / "best-practices" / "02-skills-and-progressive-disclosure.md").read_text(
            encoding="utf-8"
        )
        self.assertRegex(g02, re.compile(r"sibling\s+`?\[skillname\]-edge-cases\.md"))
        self.assertNotIn("references/[skillname]-edge-cases.md", g02)
        self.assertNotIn("references/*-edge-cases.md", g02)


if __name__ == "__main__":
    unittest.main()
