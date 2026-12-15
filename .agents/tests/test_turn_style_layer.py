"""Batch 4 Agentic TDD suite for the cross-harness per-turn plain-direct clarity layer."""

import ast
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
TURN_STYLE_PY = REPO_ROOT / "harness_core" / "turn_style.py"
AG_HOOK_PY = REPO_ROOT / ".agents" / "hooks" / "turn_style_hook.py"
CL_DIR = REPO_ROOT / ("." + "claude")
CL_HOOK_PY = CL_DIR / "hooks" / "turn_style_hook.py"
CL_STYLE_MD = CL_DIR / "output-styles" / "plain-direct.md"
CX_DIR = REPO_ROOT / ("." + "codex")
CX_HOOK_PY = CX_DIR / "hooks" / "turn_style_hook.py"
CX_HOOKS_JSON = CX_DIR / "hooks.json"
CX_CFG_TOML = CX_DIR / "config.toml"

RUBRIC_OPEN = "<" + "RUBRIC_SCORE>"
REJECTION_OPEN = "<" + "REJECTION_EVIDENCE>"
VERDICT_PFX = "[VERDICT" + ":"


def _load_mod(name: str, path: Path):
    """Load a Python module cleanly from file path."""
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_py_s(script_path: Path, args: tuple[str, ...], stdin_text: str, cwd=None, env=None):
    """Invoke a script under python -S with optional stdin, cwd, and env."""
    return subprocess.run(
        [sys.executable, "-S", str(script_path), *args],
        input=stdin_text,
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )


def _mccabe(node: ast.AST) -> int:
    """Compute McCabe cyclomatic complexity matching harness_core.validate_core."""
    score = 1
    branch_types = (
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
        if isinstance(child, branch_types):
            score += 1
        elif isinstance(child, ast.BoolOp):
            score += max(0, len(child.values) - 1)
    return score


class TestTurnStyleLayer(unittest.TestCase):
    """Contracts for harness_core/turn_style.py, hook shims, configs, sync, packaging, and docs."""

    def test_turn_style_module_constraints_and_cold_start_latency(self):
        self.assertTrue(TURN_STYLE_PY.is_file(), f"Missing {TURN_STYLE_PY}")
        raw = TURN_STYLE_PY.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "UTF-8 BOM forbidden")
        self.assertNotIn(b"\r", raw, "CRLF forbidden")
        src = raw.decode("utf-8")
        for line_no, line in enumerate(src.splitlines(), start=1):
            self.assertLessEqual(len(line), 120, f"turn_style.py:{line_no} exceeds 120 chars ({len(line)})")

        tree = ast.parse(src, filename=str(TURN_STYLE_PY))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = (
                    [alias.name for alias in node.names]
                    if isinstance(node, ast.Import)
                    else [node.module or ""]
                )
                self.assertNotIn("argparse", names, "turn_style.py must not import argparse on hot path")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.assertLessEqual(_mccabe(node), 7, f"turn_style.{node.name} McCabe > 7")

        mod = _load_mod("b4_turn_style_mod", TURN_STYLE_PY)
        contract_lines = [ln for ln in mod.PLAIN_DIRECT_CONTRACT.splitlines() if ln.strip()]
        self.assertEqual(len(contract_lines), 5, f"Expected 5-line contract, got {len(contract_lines)}")

        with tempfile.TemporaryDirectory() as tmp:
            payload = json.dumps(
                {
                    "conversationId": "conv-bench",
                    "artifactDirectoryPath": tmp,
                    "initialNumSteps": 1,
                    "invocationNum": 1,
                    "lastUserInput": "Summarize the test result.",
                }
            )
            warm = _run_py_s(AG_HOOK_PY, ("--harness", "antigravity"), payload, cwd=tmp)
            self.assertEqual(warm.returncode, 0, warm.stderr)
            self.assertIn("injectSteps", warm.stdout)

            timings_ms = []
            for step in range(2, 7):
                p_step = json.dumps(
                    {
                        "conversationId": "conv-bench",
                        "artifactDirectoryPath": tmp,
                        "initialNumSteps": step,
                        "invocationNum": 1,
                        "lastUserInput": "Summarize the test result.",
                    }
                )
                t0 = time.perf_counter()
                res = _run_py_s(AG_HOOK_PY, ("--harness", "antigravity"), p_step, cwd=tmp)
                timings_ms.append((time.perf_counter() - t0) * 1000.0)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("injectSteps", res.stdout)

            avg_ms = sum(timings_ms) / len(timings_ms)
            cap_ms = 120.0 if os.environ.get("CI") else (100.0 if os.name == "nt" else 50.0)
            self.assertLessEqual(avg_ms, cap_ms, f"Avg cold-start {avg_ms:.1f}ms > {cap_ms}ms: {timings_ms}")

    def test_antigravity_per_turn_dedup_repeated_prompts_and_mid_turn_loops(self):
        self.assertTrue(AG_HOOK_PY.is_file(), f"Missing {AG_HOOK_PY}")
        mod = _load_mod("b4_ts_dedup", TURN_STYLE_PY)
        with tempfile.TemporaryDirectory() as tmp:
            art_dir = Path(tmp) / "art"
            cwd_dir = Path(tmp) / "repo_cwd"
            art_dir.mkdir()
            cwd_dir.mkdir()

            # 1. initialNumSteps mode: inject once on turn 1, skip mid-turn loops, inject again on repeated prompt.
            turn1_inv1 = {
                "conversationId": "c-steps",
                "artifactDirectoryPath": str(art_dir),
                "initialNumSteps": 4,
                "invocationNum": 1,
                "lastUserInput": "yes",
            }
            r1 = _run_py_s(AG_HOOK_PY, ("--harness", "antigravity"), json.dumps(turn1_inv1), cwd=cwd_dir)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            out1 = json.loads(r1.stdout)
            self.assertEqual(out1["injectSteps"][0]["systemMessage"]["systemMessage"], mod.PLAIN_DIRECT_CONTRACT)

            turn1_inv2 = dict(turn1_inv1, invocationNum=2)
            r2 = _run_py_s(AG_HOOK_PY, ("--harness", "antigravity"), json.dumps(turn1_inv2), cwd=cwd_dir)
            self.assertEqual(json.loads(r2.stdout), {})

            turn1_step_adv = dict(turn1_inv1, initialNumSteps=13, invocationNum=2)
            r2_adv = _run_py_s(AG_HOOK_PY, ("--harness", "antigravity"), json.dumps(turn1_step_adv), cwd=cwd_dir)
            self.assertEqual(json.loads(r2_adv.stdout), {})

            r_retry = _run_py_s(AG_HOOK_PY, ("--harness", "antigravity"), json.dumps(turn1_inv1), cwd=cwd_dir)
            self.assertEqual(json.loads(r_retry.stdout), {})

            turn2_repeat = dict(turn1_inv1, initialNumSteps=9, invocationNum=1)
            r3 = _run_py_s(AG_HOOK_PY, ("--harness", "antigravity"), json.dumps(turn2_repeat), cwd=cwd_dir)
            self.assertEqual(
                json.loads(r3.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"],
                mod.PLAIN_DIRECT_CONTRACT,
            )

            # 2. invocationNum fallback when initialNumSteps is absent or boolean.
            inv_base = {
                "conversationId": "c-inv",
                "artifactDirectoryPath": str(art_dir),
                "initialNumSteps": True,
                "invocationNum": 1,
                "lastUserInput": "continue",
            }
            ri1 = _run_py_s(AG_HOOK_PY, ("--harness", "antigravity"), json.dumps(inv_base), cwd=cwd_dir)
            self.assertIn("injectSteps", json.loads(ri1.stdout))
            ri2 = _run_py_s(
                AG_HOOK_PY,
                ("--harness", "antigravity"),
                json.dumps(dict(inv_base, invocationNum=2)),
                cwd=cwd_dir,
            )
            self.assertEqual(json.loads(ri2.stdout), {})
            ri3 = _run_py_s(
                AG_HOOK_PY,
                ("--harness", "antigravity"),
                json.dumps(dict(inv_base, invocationNum=1)),
                cwd=cwd_dir,
            )
            self.assertIn("injectSteps", json.loads(ri3.stdout))
            ri4 = _run_py_s(
                AG_HOOK_PY,
                ("--harness", "antigravity"),
                json.dumps(dict(inv_base, invocationNum=2, lastUserInput="new prompt")),
                cwd=cwd_dir,
            )
            self.assertIn("injectSteps", json.loads(ri4.stdout))

            # 3. input_hash-only fallback when neither initialNumSteps nor invocationNum is int.
            hash_base = {
                "conversationId": "c-hash",
                "artifactDirectoryPath": str(art_dir),
                "invocationNum": False,
                "lastUserInput": "alpha",
            }
            rh1 = _run_py_s(AG_HOOK_PY, ("--harness", "antigravity"), json.dumps(hash_base), cwd=cwd_dir)
            self.assertIn("injectSteps", json.loads(rh1.stdout))
            rh2 = _run_py_s(AG_HOOK_PY, ("--harness", "antigravity"), json.dumps(hash_base), cwd=cwd_dir)
            self.assertEqual(json.loads(rh2.stdout), {})
            rh3 = _run_py_s(
                AG_HOOK_PY,
                ("--harness", "antigravity"),
                json.dumps(dict(hash_base, lastUserInput="beta")),
                cwd=cwd_dir,
            )
            self.assertIn("injectSteps", json.loads(rh3.stdout))
            self.assertFalse((cwd_dir / "scratch").exists(), "Must never write under <cwd>/scratch")

    def test_subagent_opt_out_kill_switch_and_human_repo_questions(self):
        with tempfile.TemporaryDirectory() as tmp:
            subagent_prompts = (
                "",
                "   \n\t ",
                "[NO_PLAIN_TURN_STYLE] Keep verbose.",
                "You are acting as Idea Skeptic.",
                "You are the Stage 3 reviewer.",
                "Report to Parent Orchestrator.",
                "Adjudicate as Hostile Adjudicator.",
                "Run as Codebase Explorer.",
                "Run as Code Health Agent.",
                "Run as Performance Profiler.",
                "Brainstorm as Radical Innovator.",
                "Brainstorm as Enterprise Minimalist.",
                "Brainstorm as Security Paranoiac.",
                "Execute Stage 3 Design-Validate now.",
                "Execute Stage 4 Iterative-Implement now.",
                "Update file_coverage_ledger and survivors.md.",
                "This role is strictly read-only.",
                "Please reply via send_message.",
                "Please report back via send_message.",
                "Return traces via send_message only.",
                f"Emit {RUBRIC_OPEN} JSON.",
                f"Include {REJECTION_OPEN} details.",
                f"Conclude with {VERDICT_PFX} APPROVE]",
            )
            for idx, prompt_txt in enumerate(subagent_prompts):
                payload = json.dumps(
                    {
                        "conversationId": f"sub-{idx}",
                        "artifactDirectoryPath": tmp,
                        "initialNumSteps": 1,
                        "lastUserInput": prompt_txt,
                    }
                )
                res = _run_py_s(AG_HOOK_PY, ("--harness", "antigravity"), payload, cwd=tmp)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(json.loads(res.stdout), {}, f"Expected skip for {prompt_txt!r}")

            env_off = dict(os.environ, AG_PLAIN_TURN_STYLE="0")
            res_off = _run_py_s(
                AG_HOOK_PY,
                ("--harness", "antigravity"),
                json.dumps(
                    {
                        "conversationId": "kill-1",
                        "artifactDirectoryPath": tmp,
                        "initialNumSteps": 1,
                        "lastUserInput": "Explain what changed.",
                    }
                ),
                cwd=tmp,
                env=env_off,
            )
            self.assertEqual(json.loads(res_off.stdout), {})

            human_prompts = (
                "Fix rubric_grade_gate.py and run Stage 3",
                "Why did Stage 4 fail on style_python?",
                "Explain how send_message works in validate_core.py",
            )
            for idx, h_txt in enumerate(human_prompts):
                res_h = _run_py_s(
                    AG_HOOK_PY,
                    ("--harness", "antigravity"),
                    json.dumps(
                        {
                            "conversationId": f"human-{idx}",
                            "artifactDirectoryPath": tmp,
                            "initialNumSteps": 1,
                            "lastUserInput": h_txt,
                        }
                    ),
                    cwd=tmp,
                )
                self.assertEqual(res_h.returncode, 0, res_h.stderr)
                self.assertIn("injectSteps", json.loads(res_h.stdout), f"False-positive skip on {h_txt!r}")

    def test_state_isolation_tempdir_fallback_and_fail_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd_dir = Path(tmp) / "clean_repo"
            cwd_dir.mkdir()
            conv_id = "../../traversal-conv-check"
            conv_hash = hashlib.sha256(conv_id.encode("utf-8")).hexdigest()[:16]
            expected_tmp_state = Path(tempfile.gettempdir()) / f"ag_turn_style_{conv_hash}.json"
            if expected_tmp_state.exists():
                expected_tmp_state.unlink()

            try:
                res = _run_py_s(
                    AG_HOOK_PY,
                    ("--harness", "antigravity"),
                    json.dumps(
                        {
                            "conversationId": conv_id,
                            "initialNumSteps": 2,
                            "lastUserInput": "Check status.",
                        }
                    ),
                    cwd=cwd_dir,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("injectSteps", json.loads(res.stdout))
                self.assertTrue(expected_tmp_state.is_file(), f"Expected tempdir state at {expected_tmp_state}")
                self.assertFalse((cwd_dir / "scratch").exists(), "Must never create <cwd>/scratch")
            finally:
                if expected_tmp_state.exists():
                    expected_tmp_state.unlink()

            for bad_in in ("", "{not-json", "[]"):
                bad_res = _run_py_s(AG_HOOK_PY, ("--harness", "antigravity"), bad_in, cwd=cwd_dir)
                self.assertEqual(bad_res.returncode, 0)
                self.assertEqual(json.loads(bad_res.stdout), {})

            mod = _load_mod("b4_ts_io", TURN_STYLE_PY)
            with mock.patch("os.replace", side_effect=OSError("ro")):
                out = mod.evaluate_payload(
                    {
                        "conversationId": "io-err",
                        "artifactDirectoryPath": str(cwd_dir),
                        "initialNumSteps": 1,
                        "lastUserInput": "Check status.",
                    },
                    "antigravity",
                )
                self.assertEqual(out, {})

    def test_claude_user_prompt_submit_output_style_and_hook_shim(self):
        self.assertTrue(CL_HOOK_PY.is_file(), f"Missing {CL_HOOK_PY}")
        mod = _load_mod("b4_ts_cl", TURN_STYLE_PY)

        with tempfile.TemporaryDirectory() as tmp:
            ok_pay = json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": "Explain the diff."})
            res_ok = _run_py_s(CL_HOOK_PY, ("--harness", "claude"), ok_pay, cwd=tmp)
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
            parsed = json.loads(res_ok.stdout)
            self.assertEqual(
                parsed,
                {
                    "hookSpecificOutput": {
                        "hookEventName": "UserPromptSubmit",
                        "additionalContext": mod.PLAIN_DIRECT_CONTRACT,
                    }
                },
            )

            for skip_pay in (
                json.dumps({"prompt": ""}),
                json.dumps({"prompt": "[NO_PLAIN_TURN_STYLE] Skip."}),
                json.dumps({"prompt": "You are acting as Security Auditor."}),
                "{bad json",
            ):
                r_skip = _run_py_s(CL_HOOK_PY, ("--harness", "claude"), skip_pay, cwd=tmp)
                self.assertEqual(r_skip.returncode, 0)
                self.assertEqual(json.loads(r_skip.stdout), {})

            env_off = dict(os.environ, AG_PLAIN_TURN_STYLE="0")
            r_off = _run_py_s(CL_HOOK_PY, ("--harness", "claude"), ok_pay, cwd=tmp, env=env_off)
            self.assertEqual(json.loads(r_off.stdout), {})

            # Isolated hook shim without harness_core must fail-open with {} and exit 0
            iso_hooks = Path(tmp) / "iso" / "hooks"
            iso_hooks.mkdir(parents=True)
            shutil.copy2(AG_HOOK_PY, iso_hooks / "turn_style_hook.py")
            r_iso = _run_py_s(iso_hooks / "turn_style_hook.py", ("--harness", "antigravity"), ok_pay, cwd=tmp)
            self.assertEqual(r_iso.returncode, 0)
            self.assertEqual(json.loads(r_iso.stdout), {})

        self.assertTrue(CL_STYLE_MD.is_file(), f"Missing {CL_STYLE_MD}")
        style_raw = CL_STYLE_MD.read_bytes()
        self.assertFalse(style_raw.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", style_raw)
        style_txt = style_raw.decode("utf-8")
        self.assertIn("name: Plain Direct", style_txt)
        self.assertIn("keep-coding-instructions: true", style_txt)
        self.assertNotIn("." + "agents/", style_txt)
        self.assertNotIn("." + "codex/", style_txt)

    def test_codex_user_prompt_submit_hook_shim(self):
        self.assertTrue(CX_HOOK_PY.is_file(), f"Missing {CX_HOOK_PY}")
        mod = _load_mod("b4_ts_cx", TURN_STYLE_PY)
        with tempfile.TemporaryDirectory() as tmp:
            ok_pay = json.dumps(
                {
                    "hook_event_name": "UserPromptSubmit",
                    "prompt": "Explain the diff.",
                    "cwd": tmp,
                    "session_id": "s-1",
                    "turn_id": "t-1",
                }
            )
            res_ok = _run_py_s(CX_HOOK_PY, ("--harness", "codex"), ok_pay, cwd=tmp)
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
            self.assertEqual(
                json.loads(res_ok.stdout),
                {
                    "hookSpecificOutput": {
                        "hookEventName": "UserPromptSubmit",
                        "additionalContext": mod.PLAIN_DIRECT_CONTRACT,
                    }
                },
            )

            for skip_pay in (
                json.dumps({"prompt": ""}),
                json.dumps({"prompt": "[NO_PLAIN_TURN_STYLE] Skip."}),
                json.dumps({"prompt": "Summarize.", "agent_type": "stage4-code-auditor"}),
                json.dumps({"prompt": "Summarize.", "agent_id": "sub-1"}),
                "{bad json",
            ):
                r_skip = _run_py_s(CX_HOOK_PY, ("--harness", "codex"), skip_pay, cwd=tmp)
                self.assertEqual(r_skip.returncode, 0)
                self.assertEqual(json.loads(r_skip.stdout), {}, skip_pay)

            env_off = dict(os.environ, AG_PLAIN_TURN_STYLE="0")
            r_off = _run_py_s(CX_HOOK_PY, ("--harness", "codex"), ok_pay, cwd=tmp, env=env_off)
            self.assertEqual(json.loads(r_off.stdout), {})

            iso_hooks = Path(tmp) / "iso_cx" / "hooks"
            iso_hooks.mkdir(parents=True)
            shutil.copy2(CX_HOOK_PY, iso_hooks / "turn_style_hook.py")
            r_iso = _run_py_s(iso_hooks / "turn_style_hook.py", ("--harness", "codex"), ok_pay, cwd=tmp)
            self.assertEqual(r_iso.returncode, 0)
            self.assertEqual(json.loads(r_iso.stdout), {})

    def test_configs_sync_packaging_docs_and_selftest(self):
        ag_hooks = json.loads((REPO_ROOT / ".agents" / "hooks.json").read_text(encoding="utf-8"))
        self.assertIn("plain-direct-turn-style", ag_hooks)
        grp = ag_hooks["plain-direct-turn-style"]
        self.assertIs(grp.get("enabled"), True)
        self.assertEqual(grp["PreInvocation"][0]["timeout"], 2)
        self.assertIn("turn_style_hook.py", grp["PreInvocation"][0]["command"])
        self.assertEqual(ag_hooks["brc-and-secret-guard"]["PostToolUse"][0]["hooks"][0]["timeout"], 3)

        cl_settings = json.loads((CL_DIR / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(cl_settings.get("outputStyle"), "Plain Direct")
        ups = cl_settings["hooks"]["UserPromptSubmit"]
        self.assertEqual(ups[0]["hooks"][0]["timeout"], 2)
        ups_cmd = ups[0]["hooks"][0]["command"]
        self.assertIn("turn_style_hook.py", ups_cmd)
        self.assertIn("--harness claude", ups_cmd)

        cx_raw = CX_CFG_TOML.read_text(encoding="utf-8")
        parsed_cx = tomllib.loads(cx_raw)
        self.assertEqual(parsed_cx.get("personality"), "none")
        self.assertEqual(parsed_cx.get("model_verbosity"), "low")
        self.assertEqual(parsed_cx.get("features"), {"hooks": True})
        self.assertLess(cx_raw.index("personality"), cx_raw.index("[features]"))
        self.assertLess(cx_raw.index("model_verbosity"), cx_raw.index("[features]"))

        cx_hooks = json.loads(CX_HOOKS_JSON.read_text(encoding="utf-8"))
        cx_ups = cx_hooks["hooks"]["UserPromptSubmit"]
        self.assertEqual(cx_ups[0]["hooks"][0]["timeout"], 2)
        self.assertIn("turn_style_hook.py", cx_ups[0]["hooks"][0]["command"])
        self.assertIn("--harness codex", cx_ups[0]["hooks"][0]["command"])

        # Preserve existing non-default Codex personality/model_verbosity during sync, reject empty strings
        sgc = _load_mod("b4_sgc", REPO_ROOT / ".agents" / "scripts" / "sync_global_config.py")
        pp = _load_mod("b4_pp", REPO_ROOT / ".agents" / "scripts" / "package_plugin.py")
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            fake_global = tp / "gemini" / "config"
            fake_global.mkdir(parents=True)
            (fake_global / "mcp_config.json").write_bytes(
                (REPO_ROOT / ".agents" / "mcp_config.json").read_bytes()
            )
            fake_cl_default = tp / "cl_default"
            fake_cl_default.mkdir(parents=True)
            (fake_cl_default / "settings.json").write_text('{"hooks": {}}\n', encoding="utf-8")
            cl_errs, cl_msgs = sgc.verify_or_sync_claude(
                REPO_ROOT, fake_global, fake_cl_default, apply_changes=True
            )
            self.assertEqual(cl_errs, [], cl_msgs)
            synced_cl = json.loads((fake_cl_default / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(synced_cl.get("outputStyle"), "Plain Direct")

            fake_cl_custom = tp / "cl_custom"
            fake_cl_custom.mkdir(parents=True)
            (fake_cl_custom / "settings.json").write_text(
                '{"outputStyle": "Explanatory", "hooks": {}}\n', encoding="utf-8"
            )
            cl_c_errs, cl_c_msgs = sgc.verify_or_sync_claude(
                REPO_ROOT, fake_global, fake_cl_custom, apply_changes=True
            )
            self.assertEqual(cl_c_errs, [], cl_c_msgs)
            kept_cl = json.loads((fake_cl_custom / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(kept_cl.get("outputStyle"), "Explanatory")

            fake_cx = tp / "codex"
            fake_cx.mkdir(parents=True)
            (fake_cx / "config.toml").write_text(
                'personality = "friendly"\nmodel_verbosity = "high"\n[features]\ncodex_hooks = true\n',
                encoding="utf-8",
            )
            errs, msgs = sgc.verify_or_sync_codex(
                REPO_ROOT, fake_global, fake_cx, apply_changes=True
            )
            self.assertEqual(errs, [], msgs)
            custom_cx = tomllib.loads((fake_cx / "config.toml").read_text(encoding="utf-8"))
            self.assertEqual(custom_cx.get("personality"), "friendly")
            self.assertEqual(custom_cx.get("model_verbosity"), "high")
            self.assertEqual(custom_cx.get("features"), {"hooks": True})
            empty_errs = sgc._check_codex_toml_root_and_features(
                fake_cx / "config.toml",
                {
                    "project_doc_fallback_filenames": ["CODEX.md"],
                    "project_doc_max_bytes": 65536,
                    "personality": "",
                    "model_verbosity": "low",
                    "features": {"hooks": True},
                },
            )
            self.assertTrue(any("personality" in e for e in empty_errs), empty_errs)
            legacy_errs = sgc._check_codex_toml_root_and_features(
                fake_cx / "config.toml",
                {
                    "project_doc_fallback_filenames": ["CODEX.md"],
                    "project_doc_max_bytes": 65536,
                    "personality": "none",
                    "model_verbosity": "low",
                    "features": {"codex_hooks": True},
                },
            )
            self.assertTrue(any("hooks" in e for e in legacy_errs), legacy_errs)

            bundle_dir = tp / "bundle"
            b_code, b_msgs = pp.build_plugin_bundle(REPO_ROOT, bundle_dir, enable=True)
            self.assertEqual(b_code, 0, b_msgs)
            self.assertTrue((bundle_dir / "hooks" / "turn_style_hook.py").is_file())
            self.assertTrue((bundle_dir / "harness_core" / "turn_style.py").is_file())
            b_res = _run_py_s(
                bundle_dir / "hooks" / "turn_style_hook.py",
                ("--harness", "antigravity"),
                json.dumps({"conversationId": "b1", "artifactDirectoryPath": str(tp), "lastUserInput": "Hello"}),
                cwd=tmp,
            )
            self.assertEqual(b_res.returncode, 0, b_res.stderr)
            self.assertIn("injectSteps", json.loads(b_res.stdout))

        for cmd in (
            [sys.executable, str(TURN_STYLE_PY), "--self-test"],
            [sys.executable, str(REPO_ROOT / ".agents" / "scripts" / "sync_global_config.py"), "--self-test"],
            [sys.executable, str(REPO_ROOT / ".agents" / "scripts" / "package_plugin.py"), "--self-test"],
        ):
            proc = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=45)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

        doc03 = (
            REPO_ROOT / "docs" / "best-practices" / "03-lifecycle-hooks-and-deterministic-guards.md"
        ).read_text(encoding="utf-8")
        for tok in (
            "PreInvocation",
            "UserPromptSubmit",
            "turn_style.py",
            "turn_style_hook.py",
            "plain-direct.md",
            "outputStyle",
            "Plain Direct",
            "personality",
            "model_verbosity",
            "codex-cli 0.174.0",
        ):
            self.assertIn(tok, doc03, f"Guide 03 missing {tok!r}")


    def _assert_plain_skill_tree_parity(self, skill_name: str, expected_files: tuple[str, ...]) -> None:
        trees = (REPO_ROOT / ".agents", CL_DIR, CX_DIR, REPO_ROOT / ("." + "opencode"))
        base_dir = trees[0] / "skills" / skill_name
        for rel in expected_files:
            base_bytes = (base_dir / rel).read_bytes()
            self.assertFalse(base_bytes.startswith(b"\xef\xbb\xbf"), f"BOM in {skill_name}/{rel}")
            self.assertNotIn(b"\r", base_bytes, f"CRLF in {skill_name}/{rel}")
            for tree_dir in trees[1:]:
                peer = tree_dir / "skills" / skill_name / rel
                self.assertTrue(peer.is_file(), f"Missing {peer}")
                self.assertEqual(peer.read_bytes(), base_bytes, f"Drift in {peer}")
        for tree_dir in trees:
            skill_md = (tree_dir / "skills" / skill_name / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("license: MIT", skill_md, f"Missing license: MIT in {tree_dir}/{skill_name}")

    def _assert_constitutions_and_turn_style_shims(self) -> None:
        constitutions = (
            REPO_ROOT / ".agents" / ("AGE" + "NTS.md"),
            REPO_ROOT / ("CLAU" + "DE.md"),
            REPO_ROOT / ("COD" + "EX.md"),
            REPO_ROOT / ("OPEN" + "CODE.md"),
        )
        required_tokens = (
            "Plain-Language Communication Protocol",
            "plain-writing",
            "iso-24495",
            "Lead with a 2\u20134 Sentence Plain-English Takeaway",
            "No Invented Shorthand",
            "Keep Harness Terms Backstage",
            "Explain Numbers & Ask Concrete Questions",
        )
        for doc_path in constitutions:
            doc_txt = doc_path.read_text(encoding="utf-8")
            for tok in required_tokens:
                self.assertIn(tok, doc_txt, f"{doc_path.name} missing {tok!r}")

        for hook_path, harness in ((AG_HOOK_PY, "antigravity"), (CL_HOOK_PY, "claude"), (CX_HOOK_PY, "codex")):
            raw = hook_path.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"BOM in {hook_path}")
            self.assertNotIn(b"\r", raw, f"CRLF in {hook_path}")
            src = raw.decode("utf-8")
            self.assertLessEqual(len(src.splitlines()), 30, f"{hook_path} > 30 lines")
            self.assertIn(f'_DEFAULT_HARNESS = "{harness}"', src)

        mod = _load_mod("b4_ts_parity", TURN_STYLE_PY)
        style_txt = CL_STYLE_MD.read_text(encoding="utf-8")
        for label, body in (("PLAIN_DIRECT_CONTRACT", mod.PLAIN_DIRECT_CONTRACT), ("plain-direct.md", style_txt)):
            self.assertIn("plain-writing", body, label)
            self.assertIn("iso-24495", body, label)

    def test_four_harness_plain_writing_iso_and_constitution_parity(self):
        self._assert_plain_skill_tree_parity(
            "plain-writing",
            ("SKILL.md", "LICENSE", "plain-writing-edge-cases.md"),
        )
        self._assert_plain_skill_tree_parity(
            "iso-24495",
            (
                "SKILL.md",
                "LICENSE",
                "iso-24495-edge-cases.md",
                "examples/before-after-en.md",
                "examples/before-after-zh.md",
                "references/principles.md",
                "references/english-techniques.md",
                "references/chinese-techniques.md",
            ),
        )
        self._assert_constitutions_and_turn_style_shims()


if __name__ == "__main__":
    unittest.main()
