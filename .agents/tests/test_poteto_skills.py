"""Tests for the 17 adopted MIT-licensed skills, runtime helpers, and 4-tree parity."""

from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TREES = (".agents", "." + "claude", "." + "codex", "." + "opencode")
ADOPTED_SKILLS = (
    "create-verification-skill",
    "maintain-verification-skill",
    "create-formal-verification-skill",
    "maintain-formal-verification-skill",
    "statechart",
    "meditate",
    "ruminate",
    "benchmark-checklist",
    "show-me-your-work",
    "correct",
    "no-prose",
    "how",
    "why",
    "teach",
    "make-interfaces-feel-better",
    "interaction-design",
    "ast-grep",
)
EXCLUDED_SKILLS = ("frontend-design", "benny", "comment-sicko", "no-comments")
SHIM_RELPATHS = (
    "skills/meditate/scripts/snapshot.py",
    "skills/ruminate/scripts/extract-conversations.py",
    "skills/show-me-your-work/scripts/log.py",
    "skills/statechart/scripts/statechart_runner.py",
)
EXPECTED_REFS = (
    "create-verification-skill/references/feature-map-example/README.md",
    "create-verification-skill/references/feature-map-example/create-note.md",
    "create-verification-skill/references/feature-map-example/search.md",
    "statechart/references/render.md",
    "meditate/references/agents.md",
    "show-me-your-work/references/decision-log-template.tsv",
    "how/references/explorer-prompt.md",
    "how/references/explainer-prompt.md",
    "how/references/critic-prompt.md",
    "how/references/critique-rubric.md",
    "make-interfaces-feel-better/references/animations.md",
    "make-interfaces-feel-better/references/performance.md",
    "make-interfaces-feel-better/references/surfaces.md",
    "make-interfaces-feel-better/references/typography.md",
    "interaction-design/references/animation-libraries.md",
    "interaction-design/references/microinteraction-patterns.md",
    "interaction-design/references/scroll-animations.md",
    "ast-grep/references/rule_reference.md",
)


def _h2_headings(md_path: Path) -> list[str]:
    text = re.sub(r"```[\s\S]*?```", "", md_path.read_text(encoding="utf-8"))
    return [ln.strip() for ln in text.splitlines() if ln.startswith("## ")]


class TestAdoptedSkillsParityAndSafety(unittest.TestCase):
    """Verify 4-tree parity, MIT attribution, exclusions, and zero PII across all 17 skills."""

    def test_exclusions_absent_and_adopted_skills_present(self) -> None:
        for tree in TREES:
            s_root = REPO_ROOT / tree / "skills"
            for excluded in EXCLUDED_SKILLS:
                self.assertFalse((s_root / excluded).exists(), f"Excluded skill present: {tree}/{excluded}")
            for skill in ADOPTED_SKILLS:
                s_dir = s_root / skill
                self.assertTrue((s_dir / "SKILL.md").is_file(), f"Missing SKILL.md: {tree}/{skill}")
                self.assertTrue((s_dir / f"{skill}-edge-cases.md").is_file(), f"Missing edge-cases: {tree}/{skill}")
                lic_txt = (s_dir / "LICENSE").read_text(encoding="utf-8")
                self.assertIn("Copyright (c) 2026 Lauren Tan", lic_txt)
            for ref_rel in EXPECTED_REFS:
                self.assertTrue((s_root / ref_rel).is_file(), f"Missing ref: {tree}/{ref_rel}")

    def test_h2_headings_attribution_and_shim_parity(self) -> None:
        for skill in ADOPTED_SKILLS:
            base_h2 = _h2_headings(REPO_ROOT / ".agents" / "skills" / skill / "SKILL.md")
            self.assertEqual(base_h2[-1], "## Attribution", f"Missing Attribution H2 in {skill}")
            for tree in TREES:
                md_path = REPO_ROOT / tree / "skills" / skill / "SKILL.md"
                text = md_path.read_text(encoding="utf-8")
                self.assertEqual(_h2_headings(md_path), base_h2, f"H2 drift in {tree}/{skill}")
                self.assertIn("license: MIT", text)
                self.assertIn("https://github.com/", text)
                self.assertIn("Copyright (c) 2026 Lauren Tan", text)
        for rel in SHIM_RELPATHS:
            base = REPO_ROOT / ".agents" / rel
            base_bytes = base.read_bytes()
            base_txt = base_bytes.decode("utf-8")
            self.assertLessEqual(len(base_txt.splitlines()), 13)
            self.assertIn("parents[3:5]", base_txt)
            for tree in TREES[1:]:
                self.assertEqual((REPO_ROOT / tree / rel).read_bytes(), base_bytes, f"Shim drift {tree}/{rel}")

    def test_zero_pii_and_zero_forbidden_paths(self) -> None:
        pii_re = re.compile(
            r"(?:[A-Za-z]:\\Users\\|/Users/[A-Za-z0-9._-]+/|/home/[A-Za-z0-9._-]+/"
            r"|\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}"
            r"|192\.168\.\d{1,3}\.\d{1,3})\b)"
        )
        targets = [
            REPO_ROOT / "harness_core" / "meditate_snapshot.py",
            REPO_ROOT / "harness_core" / "ruminate_extract.py",
            REPO_ROOT / "harness_core" / "decision_log.py",
            REPO_ROOT / "harness_core" / "statechart_runner.py",
        ]
        targets.extend(sorted((REPO_ROOT / "harness_core" / "statechart").rglob("*")))
        for tree in TREES:
            for skill in ADOPTED_SKILLS:
                targets.extend(sorted((REPO_ROOT / tree / "skills" / skill).rglob("*")))
        for path in targets:
            if not path.is_file():
                continue
            txt = path.read_text(encoding="utf-8", errors="replace")
            self.assertIsNone(pii_re.search(txt), f"PII/private token found in {path}")


class TestAdoptedScriptRuntimeSmoke(unittest.TestCase):
    """Cross-platform subprocess smoke tests via .agents/skills/*/scripts/ shims."""

    def test_snapshot_shim_cli(self) -> None:
        shim = REPO_ROOT / ".agents" / "skills" / "meditate" / "scripts" / "snapshot.py"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            src = tmp_p / "vault"
            (src / "node_modules").mkdir(parents=True)
            (src / "a.md").write_text("# Alpha\n", encoding="utf-8")
            (src / "node_modules" / "skip.md").write_text("skip\n", encoding="utf-8")
            out = tmp_p / "snap.md"
            res = subprocess.run(
                [sys.executable, "-B", str(shim), str(src), str(out)],
                cwd=tmp,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            snap_txt = out.read_text(encoding="utf-8")
            self.assertIn("=== a.md ===", snap_txt)
            self.assertNotIn("skip.md", snap_txt)

    def test_extract_conversations_shim_cli(self) -> None:
        shim = REPO_ROOT / ".agents" / "skills" / "ruminate" / "scripts" / "extract-conversations.py"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            cl_dir = tmp_p / "cl"
            cl_dir.mkdir()
            (cl_dir / "s1.jsonl").write_text(
                json.dumps({"type": "user", "cwd": tmp, "message": {"content": "Check ruminate extraction CLI"}}) + "\n",
                encoding="utf-8",
            )
            out = tmp_p / "out"
            res = subprocess.run(
                [sys.executable, "-B", str(shim), str(out), "--claude-dir", str(cl_dir), "--min-size", "1", "--batches", "1"],
                cwd=tmp,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue((out / "batches" / "batch_0.txt").is_file())
            files = list(out.glob("000_claude_*.txt"))
            self.assertEqual(len(files), 1)
            self.assertIn("Check ruminate extraction CLI", files[0].read_text(encoding="utf-8"))

    def test_decision_log_shim_cli_and_formula_guard(self) -> None:
        shim = REPO_ROOT / ".agents" / "skills" / "show-me-your-work" / "scripts" / "log.py"
        with tempfile.TemporaryDirectory() as tmp:
            tsv = Path(tmp) / "decisions.tsv"
            res = subprocess.run(
                [sys.executable, "-B", str(shim), str(tsv), "=EVIL", "step\t1", "why", "@ref", "+ok"],
                cwd=tmp,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            lines = tsv.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            cols = lines[1].split("\t")
            self.assertEqual(cols[1], "'=EVIL")
            self.assertEqual(cols[2], "step 1")
            self.assertEqual(cols[4], "'@ref")
            self.assertEqual(cols[5], "'+ok")

    def test_statechart_runner_doctor_and_self_test(self) -> None:
        shim = REPO_ROOT / ".agents" / "skills" / "statechart" / "scripts" / "statechart_runner.py"
        doc_res = subprocess.run(
            [sys.executable, "-B", str(shim), "--doctor"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(doc_res.returncode, 0, doc_res.stderr)
        payload = json.loads(doc_res.stdout)
        self.assertTrue(payload["ready"], payload)
        self_res = subprocess.run(
            [sys.executable, "-B", str(shim), "--self-test"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(self_res.returncode, 0, self_res.stdout + self_res.stderr)

    def test_extract_conversations_bracketed_claude_dir(self) -> None:
        shim = REPO_ROOT / ".agents" / "skills" / "ruminate" / "scripts" / "extract-conversations.py"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            cl_dir = tmp_p / "proj[1]"
            cl_dir.mkdir()
            (cl_dir / "s1.jsonl").write_text(
                json.dumps({"type": "user", "cwd": tmp, "message": {"content": "Bracketed claude dir transcript"}})
                + "\n",
                encoding="utf-8",
            )
            out = tmp_p / "out"
            res = subprocess.run(
                [sys.executable, "-B", str(shim), str(out), "--claude-dir", str(cl_dir), "--min-size", "1", "--batches", "1"],
                cwd=tmp,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            files = list(out.glob("000_claude_*.txt"))
            self.assertEqual(len(files), 1)
            self.assertIn("Bracketed claude dir transcript", files[0].read_text(encoding="utf-8"))

    def test_decision_log_explicit_timestamp_sanitized(self) -> None:
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        dlog = importlib.import_module("harness_core.decision_log")
        with tempfile.TemporaryDirectory() as tmp:
            tsv2 = Path(tmp) / "decisions.tsv"
            dlog.append_row(tsv2, "p", "d", "w", "e", "r", timestamp="=BAD\t1")
            lines = tsv2.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            self.assertEqual(lines[1].split("\t")[0], "'=BAD 1")

    def test_statechart_runner_existing_empty_out_dir_and_nonempty_rejected(self) -> None:
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        sr = importlib.import_module("harness_core.statechart_runner")
        shim = REPO_ROOT / ".agents" / "skills" / "statechart" / "scripts" / "statechart_runner.py"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            fp = tmp_p / "facts.json"
            fp.write_text(json.dumps(sr._build_lean_replay_fixture()), encoding="utf-8")
            env = {**os.environ, "STATECHART_LEAN_REPLAY": str(fp)}

            out_empty = tmp_p / "existing_empty"
            out_empty.mkdir()
            res_empty = subprocess.run(
                [sys.executable, "-B", str(shim), "Demo.lean", "Demo.main", "--out", str(out_empty)],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(res_empty.returncode, 0, res_empty.stdout + res_empty.stderr)
            self.assertTrue((out_empty / "lemmas.mmd").is_file())
            self.assertTrue((out_empty / "report.md").is_file())

            out_nonempty = tmp_p / "nonempty"
            out_nonempty.mkdir()
            keep = out_nonempty / "keep.txt"
            keep.write_text("keep\n", encoding="utf-8")
            res_nonempty = subprocess.run(
                [sys.executable, "-B", str(shim), "Demo.lean", "Demo.main", "--out", str(out_nonempty)],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(res_nonempty.returncode, 2, res_nonempty.stdout + res_nonempty.stderr)
            self.assertEqual(keep.read_text(encoding="utf-8"), "keep\n")

    def test_ast_grep_cli_stdin_smoke(self) -> None:
        skill_text = (REPO_ROOT / ".agents" / "skills" / "ast-grep" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("stopBy: end", skill_text)
        self.assertIn("@'", skill_text)
        self.assertIn("`sg` is deprecated", skill_text)
        ast_grep = shutil.which("ast-grep")
        if ast_grep is None:
            return
        snippet = "async function test() { await fetch(); }\n"
        run_res = subprocess.run(
            [ast_grep, "run", "--pattern", "await $EXPR", "--lang", "javascript", "--stdin"],
            input=snippet,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        self.assertEqual(run_res.returncode, 0, run_res.stderr)
        self.assertIn("await fetch()", run_res.stdout)
        rule = (
            "id: test\n"
            "language: javascript\n"
            "rule:\n"
            "  kind: function_declaration\n"
            "  has:\n"
            "    pattern: await $EXPR\n"
            "    stopBy: end\n"
        )
        scan_res = subprocess.run(
            [ast_grep, "scan", "--inline-rules", rule, "--stdin"],
            input=snippet,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        self.assertEqual(scan_res.returncode, 0, scan_res.stderr)
        self.assertIn("await fetch()", scan_res.stdout)


if __name__ == "__main__":
    unittest.main()
