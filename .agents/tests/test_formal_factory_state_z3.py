"""Pytest suite exercising formal Z3 safety proofs over harness_core/factory_state.py."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from formal import factory_state_safety_z3 as z3_fs  # noqa: E402
from harness_core import factory_state, radar_runner  # noqa: E402


class TestFormalFactoryStateZ3(unittest.TestCase):
    """Verify Z3 safety invariants match live harness_core.factory_state behavior."""

    def test_z3_monotonic_tier_escalation_and_live_binding(self) -> None:
        report = z3_fs.prove_monotonic_tier_escalation()
        self.assertIn("bounded_tier", report["z3_laws"])
        self.assertIn("escalates_at_max_attempts", report["z3_laws"])
        self.assertIn("saturates_at_top_tier_by_attempt4", report["z3_laws"])
        self.assertEqual(
            report["live_trajectories"],
            {0: [0, 1, 2, 3], 1: [1, 2, 3, 3], 2: [2, 3, 3, 3], 3: [3, 3, 3, 3]},
        )

        with mock.patch.object(factory_state, "_TIER_NAMES", ("flash_lite", "pro")):
            with self.assertRaises(AssertionError):
                z3_fs.prove_monotonic_tier_escalation()

    def test_z3_run_admission_taint_precedence_and_quota(self) -> None:
        report = z3_fs.prove_run_admission_taint_and_quota()
        self.assertIn("halted_absorbing", report["z3_laws"])
        self.assertIn("taint_precedes_quota", report["z3_laws"])
        self.assertIn("quota_ceiling_never_exceeded", report["z3_laws"])
        self.assertIn("dual_taint_and_quota_halts_taint", report["witnesses"])
        self.assertEqual(report["live_runs_checked"], 4)

    def test_z3_dag_acyclicity_and_wave_barrier(self) -> None:
        report = z3_fs.prove_dag_acyclicity_and_wave_barrier()
        self.assertEqual(report["checked_ns"], [2, 3, 4, 5])
        self.assertIn("dag_strict_wave_order_acyclic", report["z3_laws"])
        self.assertIn("wave1_blocked_while_wave0_incomplete", report["z3_laws"])
        self.assertEqual(report["live_checks"], 6)

    def test_z3_patch_firewall_scope_lattice(self) -> None:
        report = z3_fs.prove_patch_firewall_scope_lattice()
        self.assertIn("protected_dominates_globs", report["z3_laws"])
        self.assertIn("harness_script_protected_with_allow_app_scripts", report["z3_laws"])
        self.assertIn("refactor_never_bypasses_secret_or_protected", report["z3_laws"])
        self.assertGreaterEqual(report["live_vectors_checked"], 9)

    def test_z3_qc_completion_and_rollback_hygiene(self) -> None:
        report = z3_fs.prove_qc_completion_and_rollback_hygiene()
        self.assertIn("latest_qc_fail_overrides_prior_pass", report["z3_laws"])
        self.assertIn("baseline_policy_requires_l7_clean_and_eval", report["z3_laws"])
        self.assertIn("post_rollback_state_blocks_completion", report["z3_laws"])
        self.assertEqual(report["live_steps_checked"], 6)

        with mock.patch.object(factory_state, "_MANDATORY_QC_LAYERS", ("L1_brc_taint",)):
            with self.assertRaises(AssertionError):
                z3_fs.prove_qc_completion_and_rollback_hygiene()

    def test_z3_baseline_anti_gaming_and_event_chain(self) -> None:
        report = z3_fs.prove_baseline_anti_gaming_and_event_chain()
        self.assertIn("passed_tests_never_drop", report["z3_laws"])
        self.assertIn("no_test_deletion_without_refactor", report["z3_laws"])
        self.assertIn("no_build_regression_without_flag", report["z3_laws"])
        self.assertIn("no_negative_counts_or_exits", report["z3_laws"])
        self.assertEqual(report["live_cases_checked"], 12)

    def test_z3_end_to_end_manifest_and_cli_execution(self) -> None:
        summary = z3_fs.run_all_proofs()
        self.assertEqual(summary["status"], "PROVED")

        manifest_path = REPO_ROOT / "formal" / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(radar_runner.validate_formal_manifest(manifest, REPO_ROOT), [])
        specs = {spec["id"]: spec for spec in manifest["specs"]}
        self.assertIn("factory-state-safety-z3", specs)
        spec = specs["factory-state-safety-z3"]
        self.assertEqual(spec["engine"], "z3")
        self.assertEqual(spec["watched_sources"], ["harness_core/factory_state.py"])
        triggered, matched = radar_runner.should_trigger_spec(spec, ["harness_core/factory_state.py"], False)
        self.assertTrue(triggered)
        self.assertEqual(matched, ["harness_core/factory_state.py"])

        proc = subprocess.run(
            [sys.executable, "-B", str(REPO_ROOT / "formal" / "factory_state_safety_z3.py")],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        cli_out = json.loads(proc.stdout)
        self.assertEqual(cli_out["status"], "PROVED")


if __name__ == "__main__":
    unittest.main()
