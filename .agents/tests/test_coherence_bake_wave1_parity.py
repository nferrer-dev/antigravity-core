"""Batch 3 Agentic TDD suite enforcing tri-harness parity, LF checks, secret_scan vendoring, and doc sync."""

import ast
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import harness_core.validate_core as _vc  # noqa: E402

RUBRIC_OPEN = "<RUBRIC_" + "SCORE>"
PROCEED_TAG = "[GLOBAL VERDICT: " + "PROCEED]"
REJECT_TAG = "[GLOBAL VERDICT: " + "REJECT]"
CODEX_FORBIDDEN_TUPLES = (
    ("Task", " tool"),
    ("Task", " call"),
    ("Task", " calls"),
    ("Task", " subagents"),
    ("Bash", " tool"),
    ("via", " Bash"),
    ("via", " Read"),
    ("Read", " tool"),
    ("Write", " tool"),
    ("Tool", "Search"),
    ("Web", "Fetch"),
    ("Web", "Search"),
)


def _load_module(name, path):
    """Load Python module from file path."""
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _collect_string_literals(py_path):
    """Return list of string constant literals extracted from Python AST."""
    tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            out.append(node.value)
    return out


def _max_mccabe(py_path):
    """Return max McCabe cyclomatic complexity across all functions in py_path."""
    tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
    scores = [
        _vc.compute_func_mccabe(node)
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    return max(scores, default=1)


class TestWave1Batch3Parity(unittest.TestCase):
    """Contract tests covering COH-12..COH-24, Stage 0-5 heading, and SOTA-7."""

    def test_pipeline_heading_stage_0_5_lockstep(self):
        """PIPELINE_HEADING, rules, CODEX.md, CLAUDE.md, and .claude/README.md use Stage 0-5."""
        self.assertEqual(_vc.PIPELINE_HEADING, "## Stage 0-5 Pipeline")
        self.assertNotIn("Stage 0-4", _vc.extract_pipeline_skills.__doc__ or "")

        heading_targets = (
            REPO_ROOT / "CLAUDE.md",
            REPO_ROOT / "CODEX.md",
        )
        for path in heading_targets:
            text = path.read_text(encoding="utf-8")
            self.assertIn("## Stage 0-5 Pipeline", text, str(path))
            self.assertNotIn("Stage 0-4", text, str(path))

        for path in (
            REPO_ROOT / ".claude" / "rules" / "pipeline.md",
            REPO_ROOT / ".codex" / "rules" / "pipeline.md",
        ):
            text = path.read_text(encoding="utf-8")
            self.assertIn("# Stage 0-5 Pipeline Routing", text, str(path))
            self.assertIn("## Stage 5:", text, str(path))
            self.assertNotIn("Stage 0-4", text, str(path))

        claude_md = (REPO_ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("Stage 0-5", claude_md)
        self.assertNotIn(".agents/", claude_md)
        self.assertNotIn(".codex/", claude_md)

        claude_readme = (REPO_ROOT / ".claude" / "README.md").read_text(encoding="utf-8")
        self.assertIn("Stage 5", claude_readme)
        self.assertNotIn("Stage 0-4", claude_readme)
        self.assertNotIn(".agents/", claude_readme)
        self.assertNotIn(".codex/", claude_readme)

    def test_coh12_stage3_single_pass_debate_adjudicator(self):
        """Stage 3 uses single-pass debate Hostile Adjudicator; 5-round consensus is Stage 4 only."""
        agents_md = REPO_ROOT / ".agents" / "AGENTS.md"
        raw = agents_md.read_bytes()
        self.assertLessEqual(len(raw), 17500)
        text = raw.decode("utf-8")
        self.assertIn('TimerCondition="never"', text)
        self.assertIn(RUBRIC_OPEN, text)
        self.assertIn(PROCEED_TAG, text)
        self.assertIn("Stage 4 Oscillation Control", text)

        dv_skill = (REPO_ROOT / ".agents" / "skills" / "design-validate" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        self.assertIn(PROCEED_TAG, dv_skill)
        self.assertIn("single-pass", dv_skill.lower())

        codex_md = (REPO_ROOT / "CODEX.md").read_text(encoding="utf-8")
        self.assertIn("Stage 0 Epistemic Comprehension Router (`comprehend-problem`)", codex_md)
        self.assertIn("single-pass", codex_md.lower())
        self.assertIn(PROCEED_TAG, codex_md)
        self.assertIn("Stage 4 Oscillation Control", codex_md)

        doc05 = (
            REPO_ROOT / "docs" / "best-practices" / "05-subagents-and-consensus-orchestration.md"
        ).read_text(encoding="utf-8")
        self.assertIn(PROCEED_TAG, doc05)
        self.assertIn("single-pass", doc05.lower())

    def test_coh13_codex_forbidden_tokens_and_clean_skills(self):
        """All 12 Claude-only tokens live in .codex FORBIDDEN_TOKENS and nowhere in .codex prose."""
        vt = _load_module("codex_vt", REPO_ROOT / ".codex" / "tests" / "validate_tree.py")
        tokens = [a + b for a, b in CODEX_FORBIDDEN_TUPLES]
        for tok in tokens:
            self.assertIn(tok, vt.FORBIDDEN_TOKENS, f"Missing forbidden token: {tok}")

        for md_path in (REPO_ROOT / ".codex").rglob("*.md"):
            if "tests" in md_path.parts:
                continue
            body = md_path.read_text(encoding="utf-8")
            for tok in tokens:
                self.assertNotIn(tok, body, f"{md_path} leaked {tok}")

        codex_md = (REPO_ROOT / "CODEX.md").read_text(encoding="utf-8")
        for tok in tokens:
            self.assertNotIn(tok, codex_md, f"CODEX.md leaked {tok}")

        for py_path in (
            REPO_ROOT / ".codex" / "tests" / "validate_tree.py",
            REPO_ROOT / ".codex" / "tests" / "test_codex_validate_tree.py",
        ):
            literals = _collect_string_literals(py_path)
            for lit in literals:
                for tok in tokens:
                    self.assertNotIn(tok, lit, f"Unsplit token {tok} in {py_path}")

    def test_coh14_15_20_no_stale_ps1_primary_gates(self):
        """No stale brc-guard.ps1 or telemetry-append.ps1 primary gate docs in harness trees."""
        stale = ("brc-guard.ps1", "telemetry-append.ps1")
        scan_globs = [
            REPO_ROOT / ".agents" / "AGENTS.md",
            *(REPO_ROOT / ".agents" / "agents").glob("*.md"),
            *(REPO_ROOT / ".agents" / "skills").rglob("*.md"),
            *(REPO_ROOT / ".claude").rglob("*.md"),
            *(REPO_ROOT / ".codex").rglob("*.md"),
            *(REPO_ROOT / ".codex").rglob("*.toml"),
        ]
        for path in scan_globs:
            if "tests" in path.parts:
                continue
            body = path.read_text(encoding="utf-8")
            for name in stale:
                self.assertNotIn(name, body, f"Stale primary gate {name} in {path}")

        agents_text = (REPO_ROOT / ".agents" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("ag_guard.py", agents_text)
        reviewer = (REPO_ROOT / ".agents" / "agents" / "stage3-design-reviewer.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("ag_guard.py", reviewer)
        scaffold = (
            REPO_ROOT / ".agents" / "skills" / "harness-scaffold" / "SKILL.md"
        ).read_text(encoding="utf-8")
        self.assertIn("telemetry_append.py", scaffold)

    def test_coh16_consensus_verdict_and_no_antigravity_ui_leaks(self):
        """Claude/Codex consensus files use APPROVE/REJECT + GLOBAL VERDICT and drop AG UI fields."""
        ag_only = ("RequestFeedback", "UserFacing", "Proceed button", "**Proceed**")
        targets = []
        for tree in (".claude", ".codex"):
            targets.append(REPO_ROOT / tree / "rules" / "consensus.md")
            for skill in ("design-validate", "technical-debate", "debate"):
                targets.append(REPO_ROOT / tree / "skills" / skill / "SKILL.md")

        for path in targets:
            body = path.read_text(encoding="utf-8")
            self.assertNotRegex(body, r"\bREVISE\b", f"Legacy REVISE token in {path}")
            for leak in ag_only:
                self.assertNotIn(leak, body, f"Antigravity UI leak {leak} in {path}")

        for tree in (".claude", ".codex"):
            dv = (REPO_ROOT / tree / "skills" / "design-validate" / "SKILL.md").read_text(
                encoding="utf-8"
            )
            self.assertIn(PROCEED_TAG, dv)
            self.assertIn(REJECT_TAG, dv)

    def test_coh17_secret_scan_hermetic_and_vendored(self):
        """secret_scan.py is McCabe <= 9, vendored cleanly, cwd-isolated, and fails closed."""
        ag_scan = REPO_ROOT / ".agents" / "scripts" / "secret_scan.py"
        cl_scan = REPO_ROOT / ".claude" / "skills" / "harness-scaffold" / "scripts" / "secret_scan.py"
        cx_scan = REPO_ROOT / ".codex" / "skills" / "harness-scaffold" / "scripts" / "secret_scan.py"

        ag_bytes = ag_scan.read_bytes()
        self.assertEqual(ag_bytes, cl_scan.read_bytes())
        self.assertEqual(ag_bytes, cx_scan.read_bytes())

        ag_text = ag_bytes.decode("utf-8")
        self.assertNotIn(".agents/", ag_text)
        self.assertNotIn(".claude/", ag_text)
        self.assertNotIn(".codex/", ag_text)
        self.assertNotIn("harness_core", ag_text)
        self.assertLessEqual(_max_mccabe(ag_scan), 9)

        for tree in (".claude", ".codex"):
            sk = (REPO_ROOT / tree / "skills" / "harness-scaffold" / "SKILL.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("scripts/secret_scan.py", sk)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_repo = tmp_path / "fake_repo"
            vendored = (
                fake_repo / ".claude" / "skills" / "harness-scaffold" / "scripts" / "secret_scan.py"
            )
            vendored.parent.mkdir(parents=True)
            (fake_repo / ".git").mkdir()
            vendored.write_bytes(ag_bytes)

            other_cwd = tmp_path / "other_cwd"
            other_cwd.mkdir()
            (other_cwd / ".gitleaks.toml").write_text('title = "trap"\n', encoding="utf-8")

            unconfigured = tmp_path / "unconfigured" / "x.py"
            unconfigured.parent.mkdir()
            mod = _load_module("vendored_scan", vendored)
            old_cwd = Path.cwd()
            try:
                os.chdir(other_cwd)
                self.assertIsNone(mod._resolve_gitleaks_config())
                self.assertIsNone(mod._resolve_gitleaks_config(unconfigured))
                cfg = fake_repo / ".gitleaks.toml"
                cfg.write_text('title = "fake"\n', encoding="utf-8")
                self.assertEqual(mod._resolve_gitleaks_config(), cfg.resolve())
                self.assertEqual(mod._resolve_gitleaks_config(unconfigured), cfg.resolve())
            finally:
                os.chdir(old_cwd)

            non_git = tmp_path / "non_git"
            non_git.mkdir()
            isolated = non_git / "secret_scan.py"
            isolated.write_bytes(ag_bytes)
            fail_res = subprocess.run(
                [sys.executable, str(isolated), "--staged", "--json"],
                cwd=str(non_git),
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertNotEqual(fail_res.returncode, 0)
            self.assertIn("git-diff-failed", fail_res.stdout)

            ext_repo = tmp_path / "ext_repo"
            ext_repo.mkdir()
            subprocess.run(["git", "init"], cwd=str(ext_repo), check=True, capture_output=True)
            subprocess.run(
                ["git", "config", "user.email", "t@example.com"],
                cwd=str(ext_repo),
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Test"],
                cwd=str(ext_repo),
                check=True,
                capture_output=True,
            )
            leak_val = "ghp_" + ("A" * 36)
            (ext_repo / "leak.txt").write_text(f"token = '{leak_val}'\n", encoding="utf-8")
            subprocess.run(
                ["git", "add", "leak.txt"], cwd=str(ext_repo), check=True, capture_output=True
            )
            staged_res = subprocess.run(
                [sys.executable, str(ag_scan), "--staged", "--json"],
                cwd=str(ext_repo),
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(staged_res.returncode, 1)
            payload = json.loads(staged_res.stdout)
            self.assertGreaterEqual(len(payload["findings"]), 1)

    def test_coh18_inv6_lf_root_configs_and_docs(self):
        """Root configs/docs and docs/**/*.md enforce LF no-BOM in validate_tree INV-6."""
        vt = _load_module("ag_vt", REPO_ROOT / ".agents" / "tests" / "validate_tree.py")
        self.assertEqual([], vt.check_inv6_encoding(REPO_ROOT))

        root_files = (
            ".gitattributes",
            ".gitignore",
            "README.md",
            ".pre-commit-config.yaml",
            "pyproject.toml",
            ".gitleaks.toml",
        )
        for rel in root_files:
            raw = (REPO_ROOT / rel).read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"BOM in {rel}")
            self.assertNotIn(b"\r", raw, f"CRLF in {rel}")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / ".agents").mkdir()
            (tmp_path / "docs").mkdir()
            (tmp_path / ".gitattributes").write_bytes(b"* text=auto\r\n")
            (tmp_path / "docs" / "sample.md").write_bytes(b"# Doc\r\n")
            errs = vt.check_inv6_encoding(tmp_path)
            joined = "\n".join(errs)
            self.assertIn(".gitattributes", joined)
            self.assertIn("sample.md", joined)

    def test_coh19_21_24_docs_and_readme_parity(self):
        """README.md and docs/best-practices reflect Stage 0-5, tri-harness, and live byte counts."""
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("Stage 5", readme)
        self.assertIn("structural_graph_polyfill.py", readme)
        self.assertIn("logical_z3_polyfill.py", readme)
        self.assertIn("Tri-Harness", readme)
        self.assertIn("Codex", readme)
        for skill in ("skill-creator", "plain-writing", "iso-24495"):
            self.assertIn(skill, readme)
            doc02 = (REPO_ROOT / "docs" / "best-practices" / "02-skills-and-progressive-disclosure.md").read_text(
                encoding="utf-8"
            )
            self.assertIn(skill, doc02)

        bp_dir = REPO_ROOT / "docs" / "best-practices"
        doc01 = (bp_dir / "01-rules-and-instructions.md").read_text(encoding="utf-8")
        ag_path = REPO_ROOT / ".agents" / "AGENTS.md"
        cl_path = REPO_ROOT / "CLAUDE.md"
        ag_bytes = len(ag_path.read_bytes())
        cl_bytes = len(cl_path.read_bytes())
        ag_lines = len(ag_path.read_text(encoding="utf-8").splitlines())
        cl_lines = len(cl_path.read_text(encoding="utf-8").splitlines())
        self.assertIn(f"`{ag_bytes:,}`", doc01)
        self.assertIn(f"`{ag_lines}` lines", doc01)
        self.assertIn(f"`{cl_bytes:,}`", doc01)
        self.assertIn(f"`{cl_lines}` lines", doc01)
        doc07 = (bp_dir / "07-sidecars-automations-and-generative-ui.md").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js",
            doc07,
        )

        stale_doc_tokens = (
            "chiasmus_poc",
            "Dual-Harness",
            "dual-harness",
            "20 skills",
            "Stage 0-4",
            "sidecars/sidecar.json",
            "antigravity/tailwindcss.min.js",
        )
        for name in (
            "README.md",
            "01-rules-and-instructions.md",
            "02-skills-and-progressive-disclosure.md",
            "04-mcp-servers-and-supply-chain-security.md",
            "05-subagents-and-consensus-orchestration.md",
            "06-plugins-and-packaging.md",
            "07-sidecars-automations-and-generative-ui.md",
        ):
            body = (bp_dir / name).read_text(encoding="utf-8")
            for tok in stale_doc_tokens:
                self.assertNotIn(tok, body, f"Stale doc token {tok} in {name}")

    def test_sota7_otel_example_and_doc_sync(self):
        """OTel example targets Phoenix :6006 traces + MLflow :5000 without port 3000."""
        otel_path = REPO_ROOT / ".claude" / "settings.otel.example.json"
        raw = otel_path.read_text(encoding="utf-8")
        self.assertNotIn("3000", raw)
        data = json.loads(raw)
        env = data["env"]
        self.assertEqual(env["CLAUDE_CODE_ENABLE_TELEMETRY"], "1")
        self.assertEqual(
            env["OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"],
            "http://127.0.0.1:6006/v1/traces",
        )
        self.assertEqual(env["OTEL_METRICS_EXPORTER"], "none")
        self.assertEqual(env["OTEL_LOGS_EXPORTER"], "none")
        self.assertIn("mlflow_alt=http://127.0.0.1:5000/v1/traces", env["OTEL_RESOURCE_ATTRIBUTES"])
        self.assertIn("_notes", data)
        notes_str = json.dumps(data["_notes"])
        self.assertNotIn(".agents/", notes_str)
        self.assertNotIn(".codex/", notes_str)

        doc07 = (
            REPO_ROOT / "docs" / "best-practices" / "07-sidecars-automations-and-generative-ui.md"
        ).read_text(encoding="utf-8")
        self.assertIn("http://127.0.0.1:6006/v1/traces", doc07)
        self.assertIn("http://127.0.0.1:5000/v1/traces", doc07)
        self.assertIn("OTEL_METRICS_EXPORTER", doc07)


if __name__ == "__main__":
    unittest.main()
