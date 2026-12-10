"""Formal Z3 proofs for guard decision lattice and rubric Cobb-Douglas gate."""

from __future__ import annotations

import itertools
import json
import math
from pathlib import Path
import sys
from typing import Any, Sequence

import z3  # type: ignore[import-untyped]

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness_core import guard, rubric_grade_gate  # noqa: E402

DECISIONS: tuple[str, ...] = ("allow", "force_ask", "deny")


def _guard_rank_vals() -> tuple[Any, Any, Any]:
    ranks = guard._DECISION_RANK
    return (
        z3.IntVal(ranks["allow"]),
        z3.IntVal(ranks["force_ask"]),
        z3.IntVal(ranks["deny"]),
    )


def _z3_merge(cur: Any, cand: Any) -> Any:
    return z3.If(cand > cur, cand, cur)


def _z3_domain(val: Any) -> Any:
    allow_r, ask_r, deny_r = _guard_rank_vals()
    return z3.Or(val == allow_r, val == ask_r, val == deny_r)


def _z3_min_int(items: Sequence[Any]) -> Any:
    cur = items[0]
    for item in items[1:]:
        cur = z3.If(item < cur, item, cur)
    return cur


def _z3_product(items: Sequence[Any]) -> Any:
    prod: Any = items[0]
    for item in items[1:]:
        prod = prod * item
    return prod


def _prove_unsat(solver: Any, label: str) -> None:
    status = solver.check()
    if status != z3.unsat:
        raise AssertionError(f"Z3 expected unsat for {label}, got {status}: {solver.model()}")


def _prove_sat(solver: Any, label: str) -> Any:
    status = solver.check()
    if status != z3.sat:
        raise AssertionError(f"Z3 expected sat for {label}, got {status}")
    return solver.model()


def _extract_int_list(model: Any, vars_seq: Sequence[Any]) -> list[int]:
    return [int(model.eval(var, model_completion=True).as_long()) for var in vars_seq]


def _z3_cd_piecewise(xs: Sequence[Any], min_x: Any) -> Any:
    n = len(xs)
    return z3.If(min_x >= 2, (4**n) * _z3_product(xs) >= (9**n), False)


def _z3_approve_err(min_x: Any, total_x: Any, eff_thr: Any, cd_ok: Any) -> Any:
    return z3.If(
        min_x < 2,
        1,
        z3.If(
            total_x < eff_thr,
            2,
            z3.If(z3.Not(cd_ok), 3, 0),
        ),
    )


def _z3_reject_err(min_x: Any, total_x: Any, eff_thr: Any, cd_ok: Any) -> Any:
    return z3.If(z3.Not(z3.And(min_x >= 2, total_x >= eff_thr, cd_ok)), 0, 4)


def _make_rubric_payload(
    scores: Sequence[int],
    verdict: str,
    threshold: int | None = None,
) -> dict[str, Any]:
    criteria = [
        {"id": f"c{idx + 1}", "evidence": f"criterion {idx + 1} verified", "score": score}
        for idx, score in enumerate(scores)
    ]
    payload: dict[str, Any] = dict(
        stage=0 if len(scores) < 3 else 3,
        role="Formal Verifier",
        verdict=verdict,
        criteria=criteria,
    )
    if threshold is not None:
        payload["threshold"] = threshold
    return payload


def _prove_guard_z3_laws() -> list[str]:
    allow_r, ask_r, deny_r = _guard_rank_vals()
    x, y, z = z3.Ints("x y z")
    x1, x2, y1, y2 = z3.Ints("x1 x2 y1 y2")
    laws: list[tuple[str, Any, Any]] = [
        ("strict_order", True, z3.And(allow_r < ask_r, ask_r < deny_r)),
        ("closure", z3.And(_z3_domain(x), _z3_domain(y)), _z3_domain(_z3_merge(x, y))),
        ("commutativity", z3.And(_z3_domain(x), _z3_domain(y)), _z3_merge(x, y) == _z3_merge(y, x)),
        (
            "associativity",
            z3.And(_z3_domain(x), _z3_domain(y), _z3_domain(z)),
            _z3_merge(_z3_merge(x, y), z) == _z3_merge(x, _z3_merge(y, z)),
        ),
        ("idempotence", _z3_domain(x), _z3_merge(x, x) == x),
        (
            "monotone_escalation",
            z3.And(_z3_domain(x), _z3_domain(y)),
            z3.And(_z3_merge(x, y) >= x, _z3_merge(x, y) >= y),
        ),
        (
            "order_preserving",
            z3.And(_z3_domain(x1), _z3_domain(x2), _z3_domain(y1), _z3_domain(y2), x1 <= x2, y1 <= y2),
            _z3_merge(x1, y1) <= _z3_merge(x2, y2),
        ),
        (
            "deny_absorbing",
            _z3_domain(x),
            z3.And(_z3_merge(x, deny_r) == deny_r, _z3_merge(deny_r, x) == deny_r),
        ),
        (
            "allow_identity",
            _z3_domain(x),
            z3.And(_z3_merge(x, allow_r) == x, _z3_merge(allow_r, x) == x),
        ),
    ]
    for name, domain, prop in laws:
        solver = z3.Solver()
        solver.add(domain, z3.Not(prop))
        _prove_unsat(solver, f"guard_lattice.{name}")
    return [name for name, _, _ in laws]


def _verify_live_guard_merge() -> tuple[int, int]:
    ranks = guard._DECISION_RANK
    if not (ranks["allow"] < ranks["force_ask"] < ranks["deny"]):
        raise AssertionError(f"Expected allow < force_ask < deny, got {ranks}")
    pair_count = 0
    for d1 in DECISIONS:
        h1 = (d1, f"r-{d1}", d1)
        assert guard._merge_hit(None, h1) == h1
        assert guard._merge_hit(h1, None) == h1
        for d2 in DECISIONS:
            h2 = (d2, f"r-{d2}", d2)
            merged = guard._merge_hit(h1, h2)
            assert merged is not None
            assert ranks[merged[0]] == max(ranks[d1], ranks[d2])
            pair_count += 1
    triple_count = 0
    for d1, d2, d3 in itertools.product(DECISIONS, repeat=3):
        h1, h2, h3 = (d1, "r1", "1"), (d2, "r2", "2"), (d3, "r3", "3")
        lhs = guard._merge_hit(guard._merge_hit(h1, h2), h3)
        rhs = guard._merge_hit(h1, guard._merge_hit(h2, h3))
        assert lhs is not None and rhs is not None
        assert ranks[lhs[0]] == ranks[rhs[0]] == max(ranks[d1], ranks[d2], ranks[d3])
        triple_count += 1
    return pair_count, triple_count


def prove_guard_lattice_laws() -> dict[str, Any]:
    """Prove guard lattice laws in Z3 and verify live guard._merge_hit."""
    laws = _prove_guard_z3_laws()
    pairs, triples = _verify_live_guard_merge()
    return {
        "laws_proved": laws,
        "live_pairs_checked": pairs,
        "live_triples_checked": triples,
    }


def _score_vars(n: int) -> tuple[list[Any], list[Any]]:
    xs = [z3.Int(f"s_{i}") for i in range(n)]
    bounds = [z3.And(x >= 0, x <= 3) for x in xs]
    return xs, bounds


def _default_threshold(n: int) -> int:
    return (9 * n + 3) // 4


def _prove_veto_for_n(n: int) -> list[int] | None:
    xs, bounds = _score_vars(n)
    thr = _default_threshold(n)
    min_x = _z3_min_int(xs)
    total_x = sum(xs)
    cd_alg = (4**n) * _z3_product(xs) >= (9**n)
    cd_piecewise = z3.If(min_x >= 2, cd_alg, False)

    s_non_redundant = z3.Solver()
    s_non_redundant.add(*bounds, min_x < 2, total_x >= thr, cd_alg)
    witness: list[int] | None = None
    if n >= 4:
        model = _prove_sat(s_non_redundant, f"min_score_veto.non_redundant.n={n}")
        witness = _extract_int_list(model, xs)
    else:
        _prove_unsat(s_non_redundant, f"min_score_veto.alg_unreachable.n={n}")

    approve_err = _z3_approve_err(min_x, total_x, thr, cd_piecewise)
    s_veto = z3.Solver()
    s_veto.add(*bounds, min_x < 2, approve_err != 1)
    _prove_unsat(s_veto, f"min_score_veto.sequential_lock.n={n}")
    return witness


def _verify_live_veto_scores(scores: Sequence[int]) -> None:
    metrics = rubric_grade_gate.compute_rubric_metrics(scores)
    assert metrics["min_score"] < 2
    assert metrics["cobb_douglas"] == 0.0
    for verdict in rubric_grade_gate.APPROVAL_VERDICTS:
        reason = rubric_grade_gate._check_verdict_consistency(verdict, metrics, metrics["threshold"])
        assert reason == "min_score_veto", (len(scores), verdict, reason)
        res = rubric_grade_gate.evaluate_rubric_payload(_make_rubric_payload(scores, verdict))
        assert res["status"] == "INVALID" and res["reason"] == "min_score_veto"
    for verdict in rubric_grade_gate.REJECTION_VERDICTS:
        res = rubric_grade_gate.evaluate_rubric_payload(_make_rubric_payload(scores, verdict))
        assert res["status"] == "VALID", (len(scores), verdict, res)


def _verify_live_veto_for_n(n: int, z3_witness: list[int] | None) -> None:
    _verify_live_veto_scores([1] + [3] * (n - 1))
    if z3_witness is not None:
        assert len(z3_witness) == n
        assert min(z3_witness) == 1
        assert sum(z3_witness) >= _default_threshold(n)
        assert (4**n) * math.prod(z3_witness) >= (9**n)
        _verify_live_veto_scores(z3_witness)


def prove_rubric_min_score_veto(min_n: int = 1, max_n: int = 6) -> dict[str, Any]:
    """Prove min_score < 2 veto across n=1..6 and capture n>=4 non-redundancy witnesses."""
    checked_ns: list[int] = []
    non_redundant_witnesses: dict[int, list[int]] = {}
    for n in range(min_n, max_n + 1):
        witness = _prove_veto_for_n(n)
        _verify_live_veto_for_n(n, witness)
        if witness is not None:
            non_redundant_witnesses[n] = witness
        checked_ns.append(n)
    return {
        "checked_ns": checked_ns,
        "veto_unsat": True,
        "non_redundant_witnesses": non_redundant_witnesses,
    }


def _prove_cd_for_n(n: int) -> list[int] | None:
    xs, _ = _score_vars(n)
    thr = _default_threshold(n)
    ge2_bounds = [z3.And(x >= 2, x <= 3) for x in xs]
    cd_pass = (4**n) * _z3_product(xs) >= (9**n)
    sum_pass = sum(xs) >= thr

    s_imply = z3.Solver()
    s_imply.add(*ge2_bounds, cd_pass, z3.Not(sum_pass))
    _prove_unsat(s_imply, f"cd_implies_sum.n={n}")

    s_gap = z3.Solver()
    s_gap.add(*ge2_bounds, sum_pass, z3.Not(cd_pass))
    status = s_gap.check()
    if n == 4:
        assert status == z3.sat, "Expected sum>=thr but CD<0.75 boundary witness at n=4"
        model = s_gap.model()
        return [model.eval(x, model_completion=True).as_long() for x in xs]
    assert status == z3.unsat, f"Unexpected sum>=thr & CD<0.75 gap at n={n}: {s_gap.model()}"
    return None


def _verify_live_cd_boundaries(n: int) -> int:
    checked = 0
    expected_thr = _default_threshold(n)
    for scores in itertools.product((2, 3), repeat=n):
        metrics = rubric_grade_gate.compute_rubric_metrics(scores)
        assert metrics["threshold"] == expected_thr
        exact_cd = (4**n) * math.prod(scores) >= (9**n)
        float_cd = metrics["cobb_douglas"] >= 0.75
        assert exact_cd == float_cd, (n, scores, metrics, exact_cd)
        expected_ok = exact_cd and (metrics["total_score"] >= expected_thr)
        verdict = "APPROVE"
        res = rubric_grade_gate.evaluate_rubric_payload(_make_rubric_payload(scores, verdict))
        assert (res["status"] == "VALID") == expected_ok, (n, scores, res)
        checked += 1
    return checked


def prove_rubric_cobb_douglas_soundness(min_n: int = 1, max_n: int = 6) -> dict[str, Any]:
    """Prove Cobb-Douglas >= 0.75 soundness, sum implication, and n=4 non-compensatory witness."""
    witness_n4: list[int] | None = None
    tuples_checked = 0
    for n in range(min_n, max_n + 1):
        witness = _prove_cd_for_n(n)
        if witness is not None:
            witness_n4 = witness
        tuples_checked += _verify_live_cd_boundaries(n)
    assert witness_n4 is not None and sorted(witness_n4) == [2, 2, 2, 3]
    metrics = rubric_grade_gate.compute_rubric_metrics(witness_n4)
    assert metrics["min_score"] == 2 and metrics["total_score"] == metrics["threshold"] == 9
    assert metrics["cobb_douglas"] < 0.75
    app_res = rubric_grade_gate.evaluate_rubric_payload(_make_rubric_payload(witness_n4, "APPROVE"))
    rej_res = rubric_grade_gate.evaluate_rubric_payload(_make_rubric_payload(witness_n4, "REJECT"))
    assert app_res["status"] == "INVALID" and app_res["reason"] == "cobb_douglas_below_threshold"
    assert rej_res["status"] == "VALID"
    return {
        "tuples_checked": tuples_checked,
        "n4_non_compensatory_witness": witness_n4,
        "n4_cobb_douglas": metrics["cobb_douglas"],
    }


def _prove_mutual_exclusion_for_n(n: int) -> tuple[tuple[list[int], int], tuple[list[int], int]]:
    xs, bounds = _score_vars(n)
    eff_thr = z3.Int("eff_thr")
    min_x = _z3_min_int(xs)
    total_x = sum(xs)
    cd_ok = _z3_cd_piecewise(xs, min_x)
    approve_pass = _z3_approve_err(min_x, total_x, eff_thr, cd_ok) == 0
    reject_pass = _z3_reject_err(min_x, total_x, eff_thr, cd_ok) == 0
    domain = [*bounds, eff_thr >= _default_threshold(n), eff_thr <= 3 * n + 1]

    s_excl = z3.Solver()
    s_excl.add(*domain, approve_pass, reject_pass)
    _prove_unsat(s_excl, f"verdict_mutual_exclusion.n={n}")

    s_part = z3.Solver()
    s_part.add(*domain, z3.Not(approve_pass), z3.Not(reject_pass))
    _prove_unsat(s_part, f"verdict_exhaustive_partition.n={n}")

    s_app = z3.Solver()
    s_app.add(*domain, approve_pass)
    app_model = _prove_sat(s_app, f"verdict_approve_non_vacuous.n={n}")
    app_witness = (
        _extract_int_list(app_model, xs),
        int(app_model.eval(eff_thr, model_completion=True).as_long()),
    )

    s_rej = z3.Solver()
    s_rej.add(*domain, reject_pass)
    rej_model = _prove_sat(s_rej, f"verdict_reject_non_vacuous.n={n}")
    rej_witness = (
        _extract_int_list(rej_model, xs),
        int(rej_model.eval(eff_thr, model_completion=True).as_long()),
    )
    return app_witness, rej_witness


def _verify_live_non_vacuity_witnesses(
    app_witness: tuple[list[int], int],
    rej_witness: tuple[list[int], int],
) -> None:
    app_scores, app_thr = app_witness
    app_ok = rubric_grade_gate.evaluate_rubric_payload(
        _make_rubric_payload(app_scores, "APPROVE", threshold=app_thr)
    )
    app_rej = rubric_grade_gate.evaluate_rubric_payload(
        _make_rubric_payload(app_scores, "REJECT", threshold=app_thr)
    )
    assert app_ok["status"] == "VALID", (app_witness, app_ok)
    assert app_rej["status"] == "INVALID"
    assert app_rej["reason"] == "contradictory_reject_on_passing_rubric"

    rej_scores, rej_thr = rej_witness
    rej_ok = rubric_grade_gate.evaluate_rubric_payload(
        _make_rubric_payload(rej_scores, "REJECT", threshold=rej_thr)
    )
    rej_app = rubric_grade_gate.evaluate_rubric_payload(
        _make_rubric_payload(rej_scores, "APPROVE", threshold=rej_thr)
    )
    assert rej_ok["status"] == "VALID", (rej_witness, rej_ok)
    assert rej_app["status"] == "INVALID"
    assert rej_app["reason"] in {
        "min_score_veto",
        "rubric_threshold_not_met",
        "cobb_douglas_below_threshold",
    }


def _verify_live_exclusion_samples(n: int) -> int:
    samples = (
        [3] * n,
        [1] + [3] * (n - 1),
        [2] * n,
    )
    checked = 0
    for scores in samples:
        metrics = rubric_grade_gate.compute_rubric_metrics(scores)
        for thr in (metrics["threshold"], 3 * n + 1):
            app_errs = [
                rubric_grade_gate._check_verdict_consistency(v, metrics, thr) is None
                for v in rubric_grade_gate.APPROVAL_VERDICTS
            ]
            rej_errs = [
                rubric_grade_gate._check_verdict_consistency(v, metrics, thr) is None
                for v in rubric_grade_gate.REJECTION_VERDICTS
            ]
            assert len(set(app_errs)) == 1 and len(set(rej_errs)) == 1
            assert app_errs[0] != rej_errs[0], (n, scores, thr, app_errs, rej_errs)
            checked += 1
    return checked


def prove_rubric_verdict_mutual_exclusion(min_n: int = 1, max_n: int = 6) -> dict[str, Any]:
    """Prove approval and rejection verdict regions are mutually exclusive, exhaustive, and non-vacuous."""
    live_cases = 0
    non_vacuous_witnesses: dict[int, dict[str, Any]] = {}
    for n in range(min_n, max_n + 1):
        app_witness, rej_witness = _prove_mutual_exclusion_for_n(n)
        _verify_live_non_vacuity_witnesses(app_witness, rej_witness)
        non_vacuous_witnesses[n] = {
            "approve": {"scores": app_witness[0], "threshold": app_witness[1]},
            "reject": {"scores": rej_witness[0], "threshold": rej_witness[1]},
        }
        live_cases += _verify_live_exclusion_samples(n)
    return {
        "checked_ns": list(range(min_n, max_n + 1)),
        "live_exclusion_cases": live_cases,
        "non_vacuous_witnesses": non_vacuous_witnesses,
    }


def run_all_proofs() -> dict[str, Any]:
    """Run all Z3 proofs and live cross-checks, returning a JSON-serializable summary."""
    return {
        "status": "PROVED",
        "guard_lattice": prove_guard_lattice_laws(),
        "rubric_min_score_veto": prove_rubric_min_score_veto(),
        "rubric_cobb_douglas_soundness": prove_rubric_cobb_douglas_soundness(),
        "rubric_verdict_mutual_exclusion": prove_rubric_verdict_mutual_exclusion(),
    }


def main() -> int:
    """CLI entrypoint running all formal Z3 proofs."""
    summary = run_all_proofs()
    sys.stdout.write(json.dumps(summary, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
