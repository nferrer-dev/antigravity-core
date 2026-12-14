#!/usr/bin/env python3
"""Unit tests for the OpenCode (.opencode/) harness tree validator."""

import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
_VT_SPEC = importlib.util.spec_from_file_location("opencode_validate_tree", TESTS_DIR / "validate_tree.py")
if _VT_SPEC is None or _VT_SPEC.loader is None:
    raise ImportError("Unable to load opencode_validate_tree")
vt = importlib.util.module_from_spec(_VT_SPEC)
_VT_SPEC.loader.exec_module(vt)


class TestOpenCodeValidateTreePureParsers(unittest.TestCase):
    """Pure parser and tokenizer unit checks."""

    def test_parse_frontmatter_accepts_valid_skill_with_optional_metadata(self):
        payload = (
            b"---\n"
            b"name: sample-skill\n"
            b"description: Checks things cleanly. Use when auditing code. Do not use for trivial typos.\n"
            b"metadata:\n"
            b'  version: "1"\n'
            b"---\n"
            b"# Sample Skill\n"
        )
        mapping, viols = vt.parse_frontmatter(payload, "sample/SKILL.md")
        self.assertEqual(viols, [])
        self.assertEqual(mapping["name"], "sample-skill")

    def test_scan_tokens_catches_split_foreign_harness_vocab(self):
        foreign = "Use " + "grep" + "_search and " + "." + "claude/" + "rules."
        hits = vt.scan_tokens(foreign)
        self.assertIn("grep" + "_search", hits)
        self.assertIn("." + "cla" + "ude/", hits)


class TestOpenCodeValidateTreeLiveTree(unittest.TestCase):
    """Live repository tree checks and negative mutation tests."""

    def test_live_tree_passes_all_invariants(self):
        viols = vt.run_checks(REPO_ROOT)
        self.assertEqual(viols, [], "Live .opencode tree violations: %s" % viols)

    def test_inv9_short_circuits_when_anchor_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            viols = vt.run_checks(root)
            self.assertEqual(len(viols), 1)
            self.assertIn("INV-9", viols[0])

    def test_inv2_catches_missing_deny_permission_and_user_path_mcp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy(REPO_ROOT / "OPENCODE.md", root / "OPENCODE.md")
            shutil.copytree(REPO_ROOT / ".opencode", root / ".opencode")
            (root / ".opencode" / "opencode.json").write_text(
                '{"mcp": {"servers": {"bad": {"type": "local", "command": ["C:/Users/alice/bin/x"]}}}}\n',
                encoding="utf-8",
            )
            reviewer = root / ".opencode" / "agents" / "stage3-design-reviewer.md"
            reviewer.write_text(
                reviewer.read_text(encoding="utf-8").replace("action: shell", "action: noop"),
                encoding="utf-8",
            )
            viols = vt.check_inv2_json_agents_rules(root)
            self.assertTrue(any("hardcoded user path" in v for v in viols), viols)
            self.assertTrue(any("missing deny permissions" in v and "shell" in v for v in viols), viols)

    def test_inv3_catches_missing_plugin_execute_before_or_harness_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(REPO_ROOT / ".opencode", root / ".opencode")
            idx_js = root / ".opencode" / "plugins" / "antigravity-guard" / "index.js"
            idx_js.write_text("// broken stub\n", encoding="utf-8")
            hook_py = root / ".opencode" / "hooks" / "ag_guard.py"
            hook_py.write_text(
                hook_py.read_text(encoding="utf-8").replace('_DEFAULT_HARNESS = "opencode"', '_DEFAULT_HARNESS = "x"'),
                encoding="utf-8",
            )
            viols = vt.check_inv3_hooks(root)
            self.assertTrue(any("execute.before" in v for v in viols), viols)
            self.assertTrue(any("_DEFAULT_HARNESS" in v for v in viols), viols)

    def test_skill_creator_gate_opencode_audit(self):
        gate = REPO_ROOT / "harness_core" / "skill_creator_gate.py"
        skill_dir = REPO_ROOT / ".opencode" / "skills" / "comprehend-problem"
        res = subprocess.run(
            [sys.executable, "-B", str(gate), "--audit-skill", str(skill_dir), "--harness", "opencode"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestOpenCodeValidateTreeMeta(unittest.TestCase):
    """Meta checks on expected skill & agent inventory."""

    def test_expected_39_skills_present(self):
        skills_dir = REPO_ROOT / ".opencode" / "skills"
        found = sorted(p.name for p in skills_dir.iterdir() if p.is_dir())
        self.assertEqual(len(vt.EXPECTED_OPENCODE_SKILLS), 39)
        self.assertEqual(found, sorted(vt.EXPECTED_OPENCODE_SKILLS))

    def test_expected_agents_present(self):
        agents_dir = REPO_ROOT / ".opencode" / "agents"
        found = sorted(p.stem for p in agents_dir.glob("*.md"))
        self.assertEqual(found, sorted(vt.EXPECTED_OPENCODE_AGENTS))


if __name__ == "__main__":
    unittest.main()
