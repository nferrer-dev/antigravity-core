"""Pytest suite exercising Z3 proofs over guard lattice and rubric Cobb-Douglas gate."""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import unittest
import unittest.mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from formal import guard_and_rubric_z3 as z3_proofs  # noqa: E402
from harness_core import guard, rubric_grade_gate  # noqa: E402


class TestFormalGuardAndRubricZ3(unittest.TestCase):
    """Verify Z3 mathematical proofs match live guard.py and rubric_grade_gate.py behavior."""

    def test_z3_guard_decision_lattice_and_live_merge_hit(self) -> None:
        report = z3_proofs.prove_guard_lattice_laws()
        self.assertEqual(report["live_pairs_checked"], 9)
        self.assertEqual(report["live_triples_checked"], 27)
        self.assertIn("strict_order", report["laws_proved"])
        self.assertIn("deny_absorbing", report["laws_proved"])
        self.assertIn("monotone_escalation", report["laws_proved"])

    def test_z3_guard_strict_order_binds_live_decision_rank(self) -> None:
        with unittest.mock.patch.dict(guard._DECISION_RANK, {"allow": 2, "force_ask": 1, "deny": 0}):
            with self.assertRaisesRegex(AssertionError, "strict_order"):
                z3_proofs._prove_guard_z3_laws()

    def test_z3_rubric_min_score_veto_across_one_to_six_criteria(self) -> None:
        report = z3_proofs.prove_rubric_min_score_veto(1, 6)
        self.assertTrue(report["veto_unsat"])
        self.assertEqual(report["checked_ns"], [1, 2, 3, 4, 5, 6])
        witnesses = report["non_redundant_witnesses"]
        self.assertEqual(sorted(witnesses.keys()), [4, 5, 6])
        self.assertEqual(z3_proofs._make_rubric_payload([3, 3, 3], "APPROVE")["role"], "Formal Verifier")

        for n, witness in witnesses.items():
            self.assertEqual(len(witness), n)
            self.assertEqual(min(witness), 1)
            self.assertGreaterEqual(sum(witness), z3_proofs._default_threshold(n))
            self.assertGreaterEqual((4**n) * math.prod(witness), 9**n)
            app_res = rubric_grade_gate.evaluate_rubric_payload(z3_proofs._make_rubric_payload(witness, "APPROVE"))
            rej_res = rubric_grade_gate.evaluate_rubric_payload(z3_proofs._make_rubric_payload(witness, "REJECT"))
            self.assertEqual(app_res["status"], "INVALID")
            self.assertEqual(app_res["reason"], "min_score_veto")
            self.assertEqual(rej_res["status"], "VALID")

        # Compensatory high total score cannot bypass min_score < 2 veto
        for n in range(2, 7):
            scores = [1] + [3] * (n - 1)
            payload = z3_proofs._make_rubric_payload(scores, "APPROVE")
            res = rubric_grade_gate.evaluate_rubric_payload(payload)
            self.assertEqual(res["status"], "INVALID")
            self.assertEqual(res["reason"], "min_score_veto")

    def test_z3_rubric_cobb_douglas_soundness_and_n4_boundary(self) -> None:
        report = z3_proofs.prove_rubric_cobb_douglas_soundness(1, 6)
        self.assertEqual(report["tuples_checked"], 126)
        self.assertEqual(sorted(report["n4_non_compensatory_witness"]), [2, 2, 2, 3])
        self.assertLess(report["n4_cobb_douglas"], 0.75)

        witness = report["n4_non_compensatory_witness"]
        approve_res = rubric_grade_gate.evaluate_rubric_payload(
            z3_proofs._make_rubric_payload(witness, "APPROVE")
        )
        self.assertEqual(approve_res["status"], "INVALID")
        self.assertEqual(approve_res["reason"], "cobb_douglas_below_threshold")

        reject_res = rubric_grade_gate.evaluate_rubric_payload(
            z3_proofs._make_rubric_payload(witness, "REJECT")
        )
        self.assertEqual(reject_res["status"], "VALID")

    def test_z3_rubric_verdict_mutual_exclusion_and_custom_thresholds(self) -> None:
        report = z3_proofs.prove_rubric_verdict_mutual_exclusion(1, 6)
        self.assertEqual(report["checked_ns"], [1, 2, 3, 4, 5, 6])
        self.assertGreaterEqual(report["live_exclusion_cases"], 36)
        non_vacuous = report["non_vacuous_witnesses"]
        self.assertEqual(sorted(non_vacuous.keys()), [1, 2, 3, 4, 5, 6])

        for n in range(1, 7):
            app_pair = non_vacuous[n]["approve"]
            rej_pair = non_vacuous[n]["reject"]
            app_pass = rubric_grade_gate.evaluate_rubric_payload(
                z3_proofs._make_rubric_payload(app_pair["scores"], "APPROVE", threshold=app_pair["threshold"])
            )
            rej_pass = rubric_grade_gate.evaluate_rubric_payload(
                z3_proofs._make_rubric_payload(rej_pair["scores"], "REJECT", threshold=rej_pair["threshold"])
            )
            self.assertEqual(app_pass["status"], "VALID")
            self.assertEqual(rej_pass["status"], "VALID")

        # Raised custom threshold forbids approval and permits rejection even at [2, 2, 3]
        scores = [2, 2, 3]
        app = rubric_grade_gate.evaluate_rubric_payload(
            z3_proofs._make_rubric_payload(scores, "PROCEED", threshold=8)
        )
        rej = rubric_grade_gate.evaluate_rubric_payload(
            z3_proofs._make_rubric_payload(scores, "REJECT", threshold=8)
        )
        self.assertEqual(app["status"], "INVALID")
        self.assertEqual(app["reason"], "rubric_threshold_not_met")
        self.assertEqual(rej["status"], "VALID")

    def test_z3_end_to_end_runner_summary(self) -> None:
        summary = z3_proofs.run_all_proofs()
        self.assertEqual(summary["status"], "PROVED")
        self.assertEqual(summary["guard_lattice"]["live_pairs_checked"], 9)
        self.assertEqual(summary["rubric_cobb_douglas_soundness"]["tuples_checked"], 126)
        self.assertEqual(
            sorted(summary["rubric_min_score_veto"]["non_redundant_witnesses"].keys()),
            [4, 5, 6],
        )
        self.assertGreater(len(json.dumps(summary)), 0)


if __name__ == "__main__":
    unittest.main()
