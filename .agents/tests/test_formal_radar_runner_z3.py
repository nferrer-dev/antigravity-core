"""Pytest suite exercising formal Z3 safety proofs over harness_core/radar_runner.py."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from formal import radar_runner_safety_z3 as z3_radar  # noqa: E402
from harness_core import radar_runner  # noqa: E402


class TestFormalRadarRunnerZ3(unittest.TestCase):
    """Verify Z3 safety invariants match live harness_core.radar_runner behavior."""

    def test_z3_secret_and_env_template_fail_closed_refusal(self) -> None:
        report = z3_radar.prove_secret_and_env_template_refusal()
        self.assertEqual(report["non_vacuity_classes"], [0, 1, 2])
        self.assertIn("secret_dir_dominates_walk", report["z3_laws"])
        self.assertGreaterEqual(report["live_refused_checked"], 22)
        self.assertEqual(report["live_safe_checked"], 4)
        self.assertTrue(radar_runner.is_secret_path(Path("secrets/.env.example")))
        self.assertFalse(radar_runner.is_env_template_path(Path("secrets/.env.example")))

    def test_z3_root_containment_and_symlink_escape_prevention(self) -> None:
        report = z3_radar.prove_root_containment_and_symlink_safety()
        self.assertIn("escape_excluded_from_within", report["z3_laws"])
        self.assertIn("sibling_prefix", report["witnesses"])
        self.assertGreaterEqual(report["live_relpaths_checked"], 7)

    def test_z3_readonly_env_and_python_argv_guarantees(self) -> None:
        report = z3_radar.prove_readonly_env_and_python_argv()
        self.assertEqual(report["env_laws"], ["dont_write_bytecode", "git_terminal_prompt"])
        self.assertEqual(report["checked_ns"], [1, 2, 3, 4, 5])
        self.assertGreaterEqual(report["live_cases_checked"], 8)

    def test_z3_interpreter_probe_selection_and_fallback_determinism(self) -> None:
        report = z3_radar.prove_interpreter_probe_selection_determinism()
        self.assertEqual(report["checked_ks"], [1, 2, 3, 4, 5, 6])
        self.assertEqual(report["truth_table_cases"], 30)
        self.assertTrue(Path(report["fallback_python"]).name.lower().startswith("python"))

    def test_z3_head_tail_truncation_preservation_and_live_constant_binding(self) -> None:
        report = z3_radar.prove_head_tail_truncation_preservation()
        self.assertEqual(report["max_chars"], radar_runner.MAX_OUTPUT_CHARS)
        self.assertEqual(report["head_chars"], radar_runner.TRUNCATE_HEAD_CHARS)
        self.assertEqual(report["tail_chars"], radar_runner.TRUNCATE_TAIL_CHARS)
        self.assertGreaterEqual(report["live_cases_checked"], 10)

        with mock.patch.object(radar_runner, "TRUNCATE_HEAD_CHARS", 2500):
            with self.assertRaisesRegex(AssertionError, "constant_bounds"):
                z3_radar.prove_head_tail_truncation_preservation()

    def test_z3_tla_engine_and_tool_probe_safety(self) -> None:
        report = z3_radar.prove_tla_engine_and_tool_probe_safety()
        self.assertEqual(report["allowed_engines"], ["lean", "quint", "tla", "z3"])
        self.assertIn("unsafe_tla_cmd_rejected", report["z3_laws"])
        self.assertIn("unallowlisted_entrypoint_rejected", report["z3_laws"])
        self.assertIn("argfile_at_token_rejected", report["z3_laws"])
        self.assertIn("jvm_prop_or_log_flag_rejected", report["z3_laws"])
        self.assertIn("tla_probe_secret_refused", report["witnesses"])
        self.assertGreaterEqual(report["b1_b2_live_vectors_checked"], 14)

    def test_z3_end_to_end_runner_summary_and_manifest_registration(self) -> None:
        summary = z3_radar.run_all_proofs()
        self.assertEqual(summary["status"], "PROVED")
        self.assertGreater(len(json.dumps(summary)), 0)

        manifest_path = REPO_ROOT / "formal" / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(radar_runner.validate_formal_manifest(manifest, REPO_ROOT), [])
        specs = {spec["id"]: spec for spec in manifest["specs"]}
        self.assertIn("radar-runner-safety-z3", specs)
        spec = specs["radar-runner-safety-z3"]
        self.assertEqual(spec["engine"], "z3")
        self.assertEqual(spec["watched_sources"], ["harness_core/radar_runner.py"])
        triggered, matched = radar_runner.should_trigger_spec(spec, ["harness_core/radar_runner.py"], False)
        self.assertTrue(triggered)
        self.assertEqual(matched, ["harness_core/radar_runner.py"])


if __name__ == "__main__":
    unittest.main()
