"""Wave 3 Agentic TDD tests: 3-OS CI supply chain, LSP, sandboxes, evals, mutation, and OTel."""

import ast
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
SHA40_USE_RE = re.compile(r"uses:\s*([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?)@([^\s#]+)")
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")


def _load_mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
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
        ast.With,
        ast.AsyncWith,
        ast.ExceptHandler,
        ast.IfExp,
        ast.comprehension,
    )
    for child in ast.walk(node):
        if isinstance(child, branch):
            score += 1
        elif isinstance(child, ast.BoolOp):
            score += max(0, len(child.values) - 1)
    return score


class TestWave3SupplyChainAndHardening(unittest.TestCase):
    def test_ci_and_pr_agent_workflows_pinned_3os_and_strict_tools(self):
        ci_path = REPO_ROOT / ".github" / "workflows" / "ci.yml"
        pr_path = REPO_ROOT / ".github" / "workflows" / "pr-agent.yml"
        self.assertTrue(ci_path.is_file(), "Missing .github/workflows/ci.yml")
        self.assertTrue(pr_path.is_file(), "Missing .github/workflows/pr-agent.yml")

        for wf_path in (ci_path, pr_path):
            raw = wf_path.read_bytes()
            self.assertNotIn(b"\r", raw, f"CRLF detected in {wf_path}")
            txt = raw.decode("utf-8")
            uses_matches = SHA40_USE_RE.findall(txt)
            self.assertTrue(uses_matches, f"No uses: entries found in {wf_path}")
            for action_name, ref in uses_matches:
                self.assertRegex(
                    ref,
                    HEX40_RE,
                    f"{wf_path.name}: {action_name}@{ref} must be pinned to 40-char commit SHA",
                )

        ci_txt = ci_path.read_text(encoding="utf-8")
        for os_name in ("windows-latest", "ubuntu-latest", "macos-latest"):
            self.assertIn(os_name, ci_txt, f"ci.yml missing OS runner {os_name}")

        for req_token in (
            ".[verify,lint,security]",
            "opengrep",
            "knip",
            "lychee",
            "conftest",
            "quint",
            "java-version",
            "21",
            "betterleaks",
            "zizmor",
            "osv-scanner",
            "syft",
            "cosign",
            "trivy",
            "coherence_bake_gate.py --audit-repo . --strict-tools",
            "ty check",
            "skills-ref validate",
            "prek",
            "cyclonedx",
            "package_plugin.py",
            "sandbox_runner.py --self-test",
            "skill-scanner scan-all",
        ):
            self.assertIn(req_token, ci_txt, f"ci.yml missing {req_token!r}")
        self.assertNotIn(
            "--audit-repo . --allow-degraded",
            ci_txt,
            "ci.yml must switch from --allow-degraded to --strict-tools",
        )
        self.assertIn("opengrep_windows_x86.zip", ci_txt)
        self.assertIn('--repo betterleaks/betterleaks --pattern "*windows_x64.zip"', ci_txt)
        self.assertIn('--repo betterleaks/betterleaks --pattern "*linux_x64.tar.gz"', ci_txt)
        self.assertNotIn('--repo betterleaks/betterleaks --pattern "*linux_amd64.tar.gz"', ci_txt)
        self.assertNotIn("SKIP: antigravity-sync-global-config-check", ci_txt)
        self.assertIn("agentskills validate", ci_txt)
        self.assertNotIn("opengrep_windows_x86.exe", ci_txt)

        pr_txt = pr_path.read_text(encoding="utf-8")
        self.assertIn("qodo-ai/pr-agent@", pr_txt)
        self.assertIn("vars.ENABLE_PR_AGENT == 'true'", pr_txt)
        self.assertIn("workflow_dispatch", pr_txt)
        self.assertIn("permissions:", pr_txt)
        self.assertIn("contents: read", pr_txt)

        if shutil.which("zizmor"):
            z_res = subprocess.run(
                ["zizmor", ".github/workflows/"],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(z_res.returncode, 0, z_res.stdout + z_res.stderr)

    def test_deptry_and_live_coherence_bake_strict_tools(self):
        if shutil.which("deptry"):
            dep_res = subprocess.run(
                ["deptry", "."],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(dep_res.returncode, 0, dep_res.stdout + dep_res.stderr)

        required_oss = ("ruff", "opengrep", "deptry", "knip", "vulture", "lychee", "conftest")
        if all(shutil.which(t) for t in required_oss):
            cbg_res = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / ".agents" / "skills" / "coherence-bake" / "scripts" / "coherence_bake_gate.py"),
                    "--audit-repo",
                    ".",
                    "--strict-tools",
                    "--json",
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(cbg_res.returncode, 0, cbg_res.stdout + cbg_res.stderr)
            cbg_json = json.loads(cbg_res.stdout)
            self.assertEqual(cbg_json["status"], "PASS", cbg_json)

    def test_skill_creator_gate_agentskills_fallback_and_live(self):
        scg = _load_mod("w3_scg", REPO_ROOT / "harness_core" / "skill_creator_gate.py")
        skill_dir = REPO_ROOT / ".claude" / "skills" / "plain-writing"
        with mock.patch(
            "shutil.which",
            side_effect=lambda name: f"C:/bin/{name}.exe" if name in ("agentskills", "skill-scanner") else None,
        ), mock.patch(
            "subprocess.run",
            return_value=subprocess.CompletedProcess(["ok"], 0, "ok", ""),
        ):
            mocked = scg.run_skill_oss_adapters(skill_dir)
        self.assertEqual(mocked["adapter_status"], "PASS", mocked)
        by_tool = {a["tool"]: a for a in mocked["adapters"]}
        self.assertEqual(by_tool["skills-ref"]["status"], "PASS")
        self.assertEqual(by_tool["skills-ref"]["engine"], "agentskills")

        if shutil.which("agentskills"):
            ag_res = subprocess.run(
                ["agentskills", "validate", str(skill_dir)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(ag_res.returncode, 0, ag_res.stdout + ag_res.stderr)

        if (shutil.which("skills-ref") or shutil.which("agentskills")) and shutil.which("skill-scanner"):
            live = scg.run_skill_oss_adapters(skill_dir)
            self.assertEqual(live["adapter_status"], "PASS", live)

    def test_gitleaks_opengrep_and_prek_cross_os_configs(self):
        gl_path = REPO_ROOT / ".gitleaks.toml"
        self.assertTrue(gl_path.is_file(), "Missing .gitleaks.toml")
        gl_bytes = gl_path.read_bytes()
        self.assertNotIn(b"\r", gl_bytes)
        gl_cfg = tomllib.loads(gl_bytes.decode("utf-8"))
        self.assertTrue(gl_cfg.get("extend", {}).get("useDefault") is True)

        og_dir = REPO_ROOT / ".opengrep"
        self.assertTrue(og_dir.is_dir(), "Missing .opengrep/ directory")
        og_files = sorted(list(og_dir.glob("*.yml")) + list(og_dir.glob("*.yaml")))
        self.assertTrue(og_files, "No YAML rules found in .opengrep/")
        for rule_f in og_files:
            raw = rule_f.read_bytes()
            self.assertNotIn(b"\r", raw)
            txt = raw.decode("utf-8")
            self.assertIn("rules:", txt)
            self.assertIn("id:", txt)
            self.assertIn("languages:", txt)
            self.assertIn("severity:", txt)

        pre_path = REPO_ROOT / ".pre-commit-config.yaml"
        pre_raw = pre_path.read_bytes()
        self.assertNotIn(b"\r", pre_raw)
        pre_txt = pre_raw.decode("utf-8")
        for req_hook in (
            "antigravity-secret-scan",
            "antigravity-ty-check",
            "antigravity-validate-agents-tree",
            "antigravity-validate-claude-tree",
            "antigravity-validate-codex-tree",
            "antigravity-sync-global-config-check",
            "antigravity-prompt-injection-tamper",
            "language: system",
            "python ",
        ):
            self.assertIn(req_hook, pre_txt)

        sync_block = re.search(
            r"- id:\s*antigravity-sync-global-config-check[\s\S]*?(?=\n\s*- id:|\Z)",
            pre_txt,
        )
        self.assertIsNotNone(sync_block)
        sync_txt = sync_block.group(0) if sync_block else ""
        self.assertIn("stages: [manual]", sync_txt)
        self.assertNotIn("stages: [pre-commit]", sync_txt)

        if shutil.which("prek"):
            pk_res = subprocess.run(
                ["prek", "validate-config", str(pre_path)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(pk_res.returncode, 0, pk_res.stdout + pk_res.stderr)

    def test_pyproject_ty_and_pure_stdlib_core(self):
        pyproj_path = REPO_ROOT / "pyproject.toml"
        pyproj = tomllib.loads(pyproj_path.read_bytes().decode("utf-8"))
        self.assertEqual(pyproj["project"]["dependencies"], [])
        verify_deps = pyproj["project"]["optional-dependencies"]["verify"]
        self.assertTrue(any("ty>=1.0.0" in d for d in verify_deps))
        ty_cfg = pyproj.get("tool", {}).get("ty")
        self.assertIsInstance(ty_cfg, dict, "Missing [tool.ty] in pyproject.toml")
        self.assertIn("python-version", ty_cfg.get("environment", {}))
        self.assertIn("harness_core", ty_cfg.get("src", {}).get("include", []))

        if shutil.which("ty"):
            ty_res = subprocess.run(
                ["ty", "check"],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(ty_res.returncode, 0, ty_res.stdout + ty_res.stderr)

    def test_optional_mcp_servers_rb5_and_sync_global_config_omission_safe(self):
        mcp_path = REPO_ROOT / ".agents" / "mcp_config.json"
        mcp_data = json.loads(mcp_path.read_bytes().decode("utf-8"))
        self.assertIn("mcpServers", mcp_data)
        self.assertIn("optional_mcp_servers", mcp_data)

        opt = mcp_data["optional_mcp_servers"]
        self.assertIn("mcp-language-server", opt)
        self.assertIn("playwright-mcp", opt)
        self.assertIn("chrome-devtools-mcp", opt)
        serialized = json.dumps(mcp_data).lower()
        self.assertNotIn("serena", serialized)

        self.assertIn("@playwright/mcp@0.0.86", json.dumps(opt["playwright-mcp"]))
        self.assertIn("chrome-devtools-mcp@1.13.0", json.dumps(opt["chrome-devtools-mcp"]))
        self.assertEqual(opt["mcp-language-server"]["command"], "mcp-language-server")

        vt = _load_mod("w3_vt", REPO_ROOT / ".agents" / "tests" / "validate_tree.py")
        self.assertEqual(vt.validate_mcp_config(mcp_data, ".agents/mcp_config.json"), [])

        bad_opt = {
            "mcpServers": mcp_data["mcpServers"],
            "optional_mcp_servers": {
                "bad-pw": {"command": "cmd", "args": ["/c", "npx", "-y", "@playwright/mcp"]}
            },
        }
        v_bad = vt.validate_mcp_config(bad_opt, ".agents/mcp_config.json")
        self.assertTrue(any("mcp-unpinned-supply-chain" in e for e in v_bad), v_bad)

        sgc = _load_mod("w3_sgc", REPO_ROOT / ".agents" / "scripts" / "sync_global_config.py")
        with tempfile.TemporaryDirectory() as tmp:
            g_dir = Path(tmp)
            # 1. User global mcp_config.json omits optional_mcp_servers -> must PASS!
            user_min = {
                "mcpServers": {
                    "code-graph-context": {"command": "cgc", "args": ["mcp", "start"]}
                }
            }
            (g_dir / "mcp_config.json").write_bytes((json.dumps(user_min, indent=2) + "\n").encode("utf-8"))
            errs_min, msgs_min = sgc.check_global_mcp_config(REPO_ROOT, g_dir)
            self.assertEqual(errs_min, [], f"Omitted optional_mcp_servers must not fail: {errs_min}")
            self.assertTrue(any("OK" in m for m in msgs_min))

            # 2. Unpinned optional_mcp_servers entry in global mcp_config.json -> must FAIL RB-5!
            user_unpinned = {
                "mcpServers": user_min["mcpServers"],
                "optional_mcp_servers": {
                    "playwright-mcp": {"command": "cmd", "args": ["/c", "npx", "-y", "@playwright/mcp"]}
                },
            }
            (g_dir / "mcp_config.json").write_bytes((json.dumps(user_unpinned, indent=2) + "\n").encode("utf-8"))
            errs_unp, _ = sgc.check_global_mcp_config(REPO_ROOT, g_dir)
            self.assertTrue(any("mcp-unpinned-supply-chain" in e for e in errs_unp), errs_unp)

            # 3. Secret in optional_mcp_servers -> must FAIL!
            user_sec = {
                "mcpServers": user_min["mcpServers"],
                "optional_mcp_servers": {
                    "playwright-mcp": {
                        "command": "cmd",
                        "args": ["/c", "npx", "-y", "@playwright/mcp@0.0.86"],
                        "env": {"API_TOKEN": "sk-proj-" + "secret1234567890abcdef"},
                    }
                },
            }
            (g_dir / "mcp_config.json").write_bytes((json.dumps(user_sec, indent=2) + "\n").encode("utf-8"))
            errs_sec, _ = sgc.check_global_mcp_config(REPO_ROOT, g_dir)
            self.assertTrue(any("plaintext secret" in e for e in errs_sec), errs_sec)

    def test_sandbox_runner_self_test_and_cross_os_dry_run(self):
        sr_path = REPO_ROOT / "harness_core" / "sandbox_runner.py"
        self.assertTrue(sr_path.is_file(), "Missing harness_core/sandbox_runner.py")
        sr = _load_mod("w3_sr", sr_path)

        res_st = subprocess.run(
            [sys.executable, "-S", str(sr_path), "--self-test"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res_st.returncode, 0, res_st.stdout + res_st.stderr)

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            with mock.patch("shutil.which", side_effect=lambda name: "C:\\bin\\sbx.exe" if name == "sbx" else None):
                win_plan = sr.build_sandbox_command(
                    ["python", "-m", "unittest"],
                    ws,
                    platform_override="windows",
                    dry_run=True,
                )
            self.assertEqual(win_plan["backend"], "sbx")
            self.assertEqual(win_plan["cmd"][:6], ["sbx", "run", "--rm", "shell", str(ws.resolve()), "--"])
            self.assertTrue(win_plan["dry_run"])

            with mock.patch(
                "shutil.which",
                side_effect=lambda name: "C:\\bin\\docker.exe" if name == "docker" else None,
            ):
                doc_plan = sr.build_sandbox_command(
                    ["python", "-m", "unittest"],
                    ws,
                    platform_override="windows",
                    dry_run=True,
                )
            self.assertEqual(doc_plan["backend"], "docker-sandbox")
            self.assertEqual(doc_plan["cmd"][:6], ["docker", "sandbox", "run", "shell", str(ws.resolve()), "--"])

            with mock.patch("shutil.which", return_value=None):
                win_unavail = sr.build_sandbox_command(
                    ["python", "-m", "unittest"],
                    ws,
                    platform_override="windows",
                    dry_run=True,
                )
            self.assertEqual(win_unavail["tool_status"], "TOOL_UNAVAILABLE")

            for plat in ("linux", "darwin", "wsl2"):
                with mock.patch(
                    "shutil.which",
                    side_effect=lambda name: "/usr/local/bin/srt" if name == "srt" else None,
                ):
                    pos_plan = sr.build_sandbox_command(
                        ["python3", "-m", "unittest"],
                        ws,
                        platform_override=plat,
                        dry_run=True,
                    )
                self.assertEqual(pos_plan["backend"], "srt")
                self.assertEqual(pos_plan["cmd"][0], "srt")
                self.assertIn("--", pos_plan["cmd"])
                self.assertEqual(pos_plan["pinned_npm_package"], "@anthropic-ai/sandbox-runtime@0.0.83")

            with self.assertRaises(ValueError):
                sr.build_sandbox_command(
                    ["--settings", "/tmp/override.json", "id"],
                    ws,
                    platform_override="linux",
                    dry_run=True,
                )
            with mock.patch.object(Path, "is_symlink", return_value=True):
                with self.assertRaises(ValueError):
                    sr.build_sandbox_command(
                        ["python3", "--version"],
                        ws,
                        platform_override="linux",
                        settings_path="link-settings.json",
                        dry_run=True,
                    )

            cli_dry = subprocess.run(
                [
                    sys.executable,
                    "-S",
                    str(sr_path),
                    "--dry-run",
                    "--workspace",
                    str(ws),
                    "--platform",
                    "wsl2",
                    "--json",
                    "--",
                    "python3",
                    "--version",
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(cli_dry.returncode, 0, cli_dry.stdout + cli_dry.stderr)
            parsed = json.loads(cli_dry.stdout)
            self.assertEqual(parsed["backend"], "srt")
            self.assertTrue(parsed["dry_run"])

    def test_evals_cosmic_ray_l7_and_otel_compression_configs(self):
        pf_path = REPO_ROOT / "evals" / "promptfooconfig.yaml"
        self.assertTrue(pf_path.is_file(), "Missing evals/promptfooconfig.yaml")
        pf_bytes = pf_path.read_bytes()
        self.assertNotIn(b"\r", pf_bytes)
        pf_txt = pf_bytes.decode("utf-8")
        for key in ("description:", "prompts:", "providers:", "tests:", "assert:", "agentdojo"):
            self.assertIn(key, pf_txt, f"promptfooconfig.yaml missing {key!r}")

        ci_txt = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("schedule:", ci_txt)
        self.assertIn("workflow_dispatch:", ci_txt)
        self.assertIn("evals/promptfooconfig.yaml", ci_txt)

        fs_path = REPO_ROOT / "harness_core" / "factory_state.py"
        fs = _load_mod("w3_fs", fs_path)
        self.assertTrue(callable(getattr(fs, "run_diff_mutation_check", None)))

        tree = ast.parse(fs_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.assertLessEqual(_mccabe(node), 7, f"factory_state::{node.name} McCabe > 7")

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            target_py = td / "sample.py"
            target_py.write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
            db = str(td / "st.sqlite")
            plan = td / "plan.md"
            s3 = td / "s3.md"
            plan.write_text("# Plan\n", encoding="utf-8")
            tag = "RUBRIC_" + "SCORE"
            verdict_line = "[GLOBAL " + "VERDICT: APPROVE]"
            rub = json.dumps(
                {
                    "stage": 3,
                    "role": "R",
                    "verdict": "APPROVE",
                    "criteria": [
                        {"id": "a", "evidence": "sample.py:1", "score": 3},
                        {"id": "b", "evidence": "sample.py:2", "score": 3},
                        {"id": "c", "evidence": "sample.py:1", "score": 3},
                    ],
                }
            )
            s3.write_text(f"<{tag}>{rub}</{tag}>\n{verdict_line}\n", encoding="utf-8")
            fs.init_run(db, "mut-1", str(td))
            fs.register_contract(db, "mut-1", str(plan), str(s3), ["sample.py"])
            fs.add_wave(db, "mut-1", 0)
            fs.add_task(db, "mut-1", "t1", 0, "Mutate", ["sample.py"], [])

            with mock.patch("shutil.which", return_value=None):
                mut_res = fs.run_diff_mutation_check(
                    str(td),
                    ["sample.py"],
                    db_path=db,
                    run_id="mut-1",
                    task_id="t1",
                    wave_idx=0,
                    record_l7=True,
                )
            self.assertEqual(mut_res["status"], "TOOL_UNAVAILABLE")
            self.assertEqual(mut_res["layer"], "L7_wave_integration")
            self.assertTrue(mut_res["ok"])
            st = fs.get_status(db, "mut-1")
            self.assertTrue(any(q["layer_name"] == "L7_wave_integration" for q in st["qc_layers"]))

            with mock.patch.object(Path, "is_symlink", return_value=True):
                sym_res = fs.run_diff_mutation_check(str(td), ["sample.py"])
            self.assertEqual(sym_res["engine"], "skipped-no-targets")
            self.assertEqual(sym_res["targets"], [])

        doc07 = (
            REPO_ROOT / "docs" / "best-practices" / "07-sidecars-automations-and-generative-ui.md"
        ).read_text(encoding="utf-8")
        for tok in ("rtk", "--no-default-features", "ccusage", "5000", "6006"):
            self.assertIn(tok, doc07, f"Guide 07 missing {tok!r}")

        claude_otel = REPO_ROOT / ".claude" / "settings.otel.example.json"
        self.assertTrue(claude_otel.is_file(), "Missing .claude/settings.otel.example.json")
        otel_obj = json.loads(claude_otel.read_bytes().decode("utf-8"))
        otel_str = json.dumps(otel_obj)
        self.assertIn("CLAUDE_CODE_ENABLE_TELEMETRY", otel_str)
        self.assertIn("5000", otel_str)
        self.assertIn("6006", otel_str)
        self.assertNotIn("3000", otel_str)

        codex_toml = (REPO_ROOT / ".codex" / "config.toml").read_text(encoding="utf-8")
        self.assertIn("otel", codex_toml)
        self.assertIn("6006", codex_toml)
        self.assertIn("5000", codex_toml)


if __name__ == "__main__":
    unittest.main()
