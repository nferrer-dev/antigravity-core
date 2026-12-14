"""Regression tests for P1 .claude validator hardening in harness_core/validate_core.py."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness_core import validate_core as vc  # noqa: E402

CL_DIR_NAME = "." + "claude"
CL_VALIDATOR_PATH = REPO_ROOT / CL_DIR_NAME / "tests" / "validate_tree.py"
AGENT_DESC = "Audits code diffs. Use when reviewing. Do not use for edits."


def _load_claude_validator():
    spec = importlib.util.spec_from_file_location("cl_validate_tree_hardening", CL_VALIDATOR_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CL_VT = _load_claude_validator()


def _write_mock_hook(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# mock\n", encoding="utf-8", newline="\n")


def _hook_entry(script_rel: str, matcher: str | None = None, timeout: int = 5) -> dict:
    entry: dict = {
        "hooks": [
            {
                "type": "command",
                "command": f'python -S "$CLAUDE_PROJECT_DIR/{script_rel}" --harness claude',
                "timeout": timeout,
            }
        ]
    }
    if matcher is not None:
        entry["matcher"] = matcher
    return entry


def _build_settings(events: list[str], script_rel: str | None = None) -> dict:
    target = script_rel or f"{CL_DIR_NAME}/hooks/ag_guard.py"
    hooks: dict = {}
    for ev in events:
        matcher = "Bash|Read|mcp__.*" if ev == "PreToolUse" else None
        hooks[ev] = [_hook_entry(target, matcher=matcher)]
    return {"hooks": hooks}


def _write_agent_md(path: Path, body_fm: str) -> Path:
    path.write_text(f"---\n{body_fm}---\n# Agent\n", encoding="utf-8", newline="\n")
    return path


class TestClaudeHookContainment(unittest.TestCase):
    """Gap 1: _check_claude_hook_targets and check_inv3_claude path containment."""

    def test_valid_hook_targets_and_real_repo_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _write_mock_hook(root / CL_DIR_NAME / "hooks" / "ag_guard.py")
            _write_mock_hook(root / CL_DIR_NAME / "hooks" / "telemetry_append.py")
            _write_mock_hook(root / CL_DIR_NAME / "hooks" / "turn_style_hook.py")
            cfg = _build_settings(["PreToolUse", "PostToolUse", "UserPromptSubmit", "Stop", "SubagentStop"])
            (root / CL_DIR_NAME / "settings.json").write_text(json.dumps(cfg), encoding="utf-8", newline="\n")
            self.assertEqual(vc.check_inv3_claude(root, CL_VT.HOOK_CANDIDATE_RE, CL_VT.HOOK_REF_GATE_RE), [])

        real_errs = vc.check_inv3_claude(
            REPO_ROOT,
            CL_VT.HOOK_CANDIDATE_RE,
            CL_VT.HOOK_REF_GATE_RE,
            CL_VT.REQUIRED_BRC_GUARD_RULES,
            CL_VT.REQUIRED_TELEMETRY_MARKERS,
        )
        self.assertEqual(real_errs, [])

    def test_sibling_prefix_and_traversal_hook_targets_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / CL_DIR_NAME / "hooks").mkdir(parents=True)
            _write_mock_hook(root / CL_DIR_NAME / "hooks_evil" / "ag_guard.py")

            for bad_ref in (
                f"{CL_DIR_NAME}/hooks_evil/ag_guard.py",
                f"{CL_DIR_NAME}/hooks/../hooks_evil/ag_guard.py",
            ):
                refs = {bad_ref: [f'python -S "$CLAUDE_PROJECT_DIR/{bad_ref}"']}
                errs = vc._check_claude_hook_targets(
                    root,
                    refs,
                    CL_VT.REQUIRED_BRC_GUARD_RULES,
                    CL_VT.REQUIRED_TELEMETRY_MARKERS,
                    f"{CL_DIR_NAME}/settings.json",
                )
                self.assertTrue(any("resolves outside" in e for e in errs), (bad_ref, errs))

    def test_symlink_resolution_into_sibling_prefix_rejected_by_check_inv3_claude(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            hook_target = root / CL_DIR_NAME / "hooks" / "ag_guard.py"
            evil_target = root / CL_DIR_NAME / "hooks_evil" / "ag_guard.py"
            _write_mock_hook(hook_target)
            _write_mock_hook(evil_target)
            cfg = _build_settings(["PreToolUse", "PostToolUse", "UserPromptSubmit", "Stop", "SubagentStop"])
            (root / CL_DIR_NAME / "settings.json").write_text(json.dumps(cfg), encoding="utf-8", newline="\n")

            orig_resolve = Path.resolve

            def fake_resolve(self_path: Path, *args, **kwargs) -> Path:
                if self_path == hook_target:
                    return orig_resolve(evil_target, *args, **kwargs)
                return orig_resolve(self_path, *args, **kwargs)

            with mock.patch.object(Path, "resolve", new=fake_resolve):
                errs = vc.check_inv3_claude(root, CL_VT.HOOK_CANDIDATE_RE, CL_VT.HOOK_REF_GATE_RE)
            self.assertTrue(any("resolves outside" in e for e in errs), errs)

    def test_unresolvable_hook_target_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            hook_target = root / CL_DIR_NAME / "hooks" / "ag_guard.py"
            _write_mock_hook(hook_target)

            orig_resolve = Path.resolve

            def broken_resolve(self_path: Path, *args, **kwargs) -> Path:
                if self_path == hook_target:
                    raise OSError("symlink loop")
                return orig_resolve(self_path, *args, **kwargs)

            ref_key = f"{CL_DIR_NAME}/hooks/ag_guard.py"
            refs = {ref_key: [f'python -S "$CLAUDE_PROJECT_DIR/{ref_key}"']}
            with mock.patch.object(Path, "resolve", new=broken_resolve):
                errs = vc._check_claude_hook_targets(
                    root,
                    refs,
                    CL_VT.REQUIRED_BRC_GUARD_RULES,
                    CL_VT.REQUIRED_TELEMETRY_MARKERS,
                    f"{CL_DIR_NAME}/settings.json",
                )
            self.assertTrue(any("resolves outside" in e for e in errs), errs)


class TestClaudeReadonlyAgentTools(unittest.TestCase):
    """Gap 2: _check_claude_agent_md strict read-only tools allowlist."""

    def test_valid_real_and_synthetic_readonly_agents_pass(self) -> None:
        for agent_name in ("stage3-design-reviewer.md", "stage4-code-auditor.md"):
            ag_path = REPO_ROOT / CL_DIR_NAME / "agents" / agent_name
            self.assertEqual(vc._check_claude_agent_md(REPO_ROOT, ag_path, CL_VT.FM_LINE_RE), [], agent_name)

        valid_tool_specs = (
            "tools: Read\n",
            "tools: Read, Grep, Glob, LS\n",
            "tools: [Read, Grep, Glob, LS]\n",
            "tools: [\"Read\", 'Grep', Glob]\n",
            "tools:\n  - Read\n  - Grep\n  - LS\n",
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for idx, tools_spec in enumerate(valid_tool_specs):
                ag = _write_agent_md(
                    root / f"ro-agent-{idx}.md",
                    f"name: ro-agent-{idx}\ndescription: {AGENT_DESC}\n{tools_spec}",
                )
                self.assertEqual(vc._check_claude_agent_md(root, ag, CL_VT.FM_LINE_RE), [], tools_spec)

    def test_non_allowlisted_tools_rejected(self) -> None:
        bad_tools = (
            "NotebookEdit",
            "Agent",
            "WebFetch",
            "Bash",
            "Write",
            "Edit",
            "MultiEdit",
            "mcp__*",
            "mcp__filesystem__read_file",
            "Read*",
            "read",
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for idx, tool in enumerate(bad_tools):
                variants = (
                    f"tools: {tool}\n",
                    f"tools: Read, {tool}\n",
                    f"tools: [Read, {tool}]\n",
                    f"tools:\n  - Read\n  - {tool}\n",
                )
                for v_idx, spec in enumerate(variants):
                    ag = _write_agent_md(
                        root / f"bad-{idx}-{v_idx}.md",
                        f"name: bad-{idx}-{v_idx}\ndescription: {AGENT_DESC}\n{spec}",
                    )
                    errs = vc._check_claude_agent_md(root, ag, CL_VT.FM_LINE_RE)
                    self.assertTrue(any("INV-2:" in e for e in errs), (tool, spec, errs))

    def test_malformed_empty_and_duplicate_tools_rejected(self) -> None:
        bad_specs = (
            "",
            "tools:\n",
            "tools: []\n",
            "tools: [Read, Grep\n",
            "tools: Read, , Grep\n",
            "tools:\n  -\n  - Read\n",
            "tools: Read\n  Bash\n",
            "tools: Bash\ntools: Read\n",
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for idx, spec in enumerate(bad_specs):
                ag = _write_agent_md(
                    root / f"malformed-{idx}.md",
                    f"name: malformed-{idx}\ndescription: {AGENT_DESC}\n{spec}",
                )
                errs = vc._check_claude_agent_md(root, ag, CL_VT.FM_LINE_RE)
                self.assertTrue(errs, f"Expected violation for spec {spec!r}")


class TestClaudeRequiredHookEvents(unittest.TestCase):
    """Gap 3: check_inv3_claude requires PostToolUse and UserPromptSubmit."""

    def test_all_five_events_required_and_non_empty(self) -> None:
        all_events = ["PreToolUse", "PostToolUse", "UserPromptSubmit", "Stop", "SubagentStop"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _write_mock_hook(root / CL_DIR_NAME / "hooks" / "ag_guard.py")
            settings_path = root / CL_DIR_NAME / "settings.json"

            for missing_ev in ("PostToolUse", "UserPromptSubmit"):
                partial = [ev for ev in all_events if ev != missing_ev]
                settings_path.write_text(json.dumps(_build_settings(partial)), encoding="utf-8", newline="\n")
                errs = vc.check_inv3_claude(root, CL_VT.HOOK_CANDIDATE_RE, CL_VT.HOOK_REF_GATE_RE)
                self.assertTrue(
                    any(f"missing required event {missing_ev!r}" in e for e in errs),
                    (missing_ev, errs),
                )

            for empty_ev in ("PostToolUse", "UserPromptSubmit"):
                cfg = _build_settings(all_events)
                cfg["hooks"][empty_ev] = []
                settings_path.write_text(json.dumps(cfg), encoding="utf-8", newline="\n")
                errs = vc.check_inv3_claude(root, CL_VT.HOOK_CANDIDATE_RE, CL_VT.HOOK_REF_GATE_RE)
                self.assertTrue(
                    any(f"event {empty_ev!r} must map to a non-empty list" in e for e in errs),
                    (empty_ev, errs),
                )

            settings_path.write_text(json.dumps({"hooks": None}), encoding="utf-8", newline="\n")
            null_errs = vc.check_inv3_claude(root, CL_VT.HOOK_CANDIDATE_RE, CL_VT.HOOK_REF_GATE_RE)
            self.assertTrue(any("missing top-level 'hooks' object" in e for e in null_errs), null_errs)

    def test_real_claude_settings_defines_all_five_required_events(self) -> None:
        cfg = json.loads((REPO_ROOT / CL_DIR_NAME / "settings.json").read_text(encoding="utf-8"))
        hooks = cfg.get("hooks", {})
        for ev in ("PreToolUse", "PostToolUse", "UserPromptSubmit", "Stop", "SubagentStop"):
            self.assertIn(ev, hooks)
            self.assertTrue(hooks[ev])


if __name__ == "__main__":
    unittest.main()
