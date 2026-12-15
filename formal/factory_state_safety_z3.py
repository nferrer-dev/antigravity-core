"""Formal Z3 safety proofs for harness_core/factory_state.py."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from typing import Any, Sequence

import z3  # type: ignore[import-untyped]

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness_core import factory_state  # noqa: E402

EXPECTED_TIERS: tuple[str, ...] = ("flash_lite", "flash", "pro", "inherit")
EXPECTED_MANDATORY_QC: tuple[str, ...] = (
    "L1_brc_taint",
    "L2_patch_firewall",
    "L3_static_lint",
    "L4_tdd_integrity",
    "L8_stage4_audit",
)
EXPECTED_BLOCKED_MODES: tuple[str, ...] = ("120000", "160000", "100755")
EXPECTED_SCRIPT_EXTS: tuple[str, ...] = (".ps1", ".sh", ".bat", ".cmd")


def _prove_unsat(solver: Any, label: str) -> None:
    status = solver.check()
    if status != z3.unsat:
        raise AssertionError(f"Z3 expected unsat for {label}, got {status}: {solver.model()}")


def _prove_sat(solver: Any, label: str) -> Any:
    status = solver.check()
    if status != z3.sat:
        raise AssertionError(f"Z3 expected sat for {label}, got {status}")
    return solver.model()


def _valid_stage3_receipt_text() -> str:
    tag = "RUBRIC_" + "SCORE"
    body = json.dumps(
        {
            "stage": 3,
            "role": "Formal Reviewer",
            "verdict": "APPROVE",
            "criteria": [
                {"id": "c1", "evidence": "src/a.py:1", "score": 3},
                {"id": "c2", "evidence": "src/b.py:1", "score": 3},
                {"id": "c3", "evidence": "src/c.py:1", "score": 3},
            ],
        }
    )
    return f"<{tag}>\n{body}\n</{tag}>\n[GLOBAL " + "VERDICT: PROCEED]\n"


def _setup_approved_run(
    td: Path,
    db_path: str,
    run_id: str,
    *,
    allowed_globs: Sequence[str] = ("src/**", "tests/**"),
    out_of_scope: Sequence[str] = ("src/forbidden/**",),
    policy: dict[str, Any] | None = None,
    max_waves: int = 16,
    max_total_invocations: int = 200,
) -> tuple[Path, Path]:
    plan = td / f"plan_{run_id}.md"
    s3 = td / f"stage3_{run_id}.md"
    plan.write_text("# Implementation Plan\n", encoding="utf-8", newline="\n")
    s3.write_text(_valid_stage3_receipt_text(), encoding="utf-8", newline="\n")
    factory_state.init_run(
        db_path,
        run_id,
        str(td),
        max_waves=max_waves,
        max_total_invocations=max_total_invocations,
    )
    factory_state.register_contract(
        db_path,
        run_id,
        str(plan),
        str(s3),
        list(allowed_globs),
        list(out_of_scope),
        policy=policy,
    )
    return plan, s3


def _assert_live_factory_constants() -> int:
    assert factory_state._TIER_NAMES == EXPECTED_TIERS, factory_state._TIER_NAMES
    assert factory_state._MANDATORY_QC_LAYERS == EXPECTED_MANDATORY_QC, factory_state._MANDATORY_QC_LAYERS
    assert factory_state._BLOCKED_MODES == EXPECTED_BLOCKED_MODES, factory_state._BLOCKED_MODES
    assert factory_state._SCRIPT_EXTS == EXPECTED_SCRIPT_EXTS, factory_state._SCRIPT_EXTS
    return len(EXPECTED_TIERS) - 1


def _z3_max3(a: Any, b: Any, c: Any) -> Any:
    ab = z3.If(a >= b, a, b)
    return z3.If(ab >= c, ab, c)


def _z3_escalate_step(cur_tier: Any, min_tier: Any, att: Any, max_tier: int) -> tuple[Any, Any, Any, Any]:
    nxt_att = att + 1
    raw_tier = _z3_max3(cur_tier + 1, min_tier, nxt_att - 1)
    clamped = z3.If(raw_tier <= max_tier, raw_tier, max_tier)
    can_retry = att < 4
    nxt_tier = z3.If(can_retry, clamped, cur_tier)
    out_att = z3.If(can_retry, nxt_att, 5)
    escalated = z3.Not(can_retry)
    return out_att, nxt_tier, escalated, can_retry


def _prove_tier_single_step_z3(max_tier: int) -> list[str]:
    min_t, cur_t, att = z3.Ints("min_t cur_t att")
    domain = [
        min_t >= 0,
        min_t <= max_tier,
        cur_t >= 0,
        cur_t <= max_tier,
        att >= 1,
        att <= 4,
    ]
    out_att, nxt_t, escalated, can_retry = _z3_escalate_step(cur_t, min_t, att, max_tier)
    att_floor = z3.If(att <= max_tier, att, max_tier)
    laws = (
        ("bounded_tier", z3.Or(nxt_t < 0, nxt_t > max_tier)),
        ("monotonic_vs_current", nxt_t < cur_t),
        ("retry_enforces_min_floor", z3.And(can_retry, nxt_t < min_t)),
        ("inductive_min_floor_preserved", z3.And(cur_t >= min_t, nxt_t < min_t)),
        ("strict_progress_below_cap", z3.And(can_retry, cur_t < max_tier, nxt_t < cur_t + 1)),
        ("attempt_floor_preserved", z3.And(can_retry, nxt_t < att_floor)),
        ("escalates_at_max_attempts", z3.And(att == 4, z3.Or(z3.Not(escalated), out_att != 5))),
        ("retry_stays_pending_before_4", z3.And(att < 4, z3.Or(escalated, out_att != att + 1))),
    )
    for label, bad in laws:
        s = z3.Solver()
        s.add(*domain, bad)
        _prove_unsat(s, f"tier_step.{label}")
    return [name for name, _ in laws]


def _prove_tier_trajectory_z3(max_tier: int) -> list[str]:
    min_t = z3.Int("traj_min_t")
    t1 = min_t
    a1 = z3.IntVal(1)
    a2, t2, esc1, _ = _z3_escalate_step(t1, min_t, a1, max_tier)
    a3, t3, esc2, _ = _z3_escalate_step(t2, min_t, a2, max_tier)
    a4, t4, esc3, _ = _z3_escalate_step(t3, min_t, a3, max_tier)
    a5, t5, esc4, _ = _z3_escalate_step(t4, min_t, a4, max_tier)

    dom = [min_t >= 0, min_t <= max_tier]
    laws = (
        ("saturates_at_top_tier_by_attempt4", z3.Or(t4 != max_tier, a4 != 4, esc1, esc2, esc3)),
        ("attempt5_always_escalates", z3.Or(z3.Not(esc4), a5 != 5, t5 != max_tier)),
        ("monotone_4step_sequence", z3.Or(t1 > t2, t2 > t3, t3 > t4, t4 > t5)),
    )
    for label, bad in laws:
        s = z3.Solver()
        s.add(*dom, bad)
        _prove_unsat(s, f"tier_traj.{label}")

    for m_val in (0, 2, 3):
        sw = z3.Solver()
        sw.add(*dom, min_t == m_val, esc4, t4 == max_tier)
        _prove_sat(sw, f"tier_traj.witness_min_{m_val}")
    return [name for name, _ in laws]


def _verify_live_tier_cascade_for_min(db_path: str, td: Path, min_tier: int) -> list[int]:
    run_id = f"tier-{min_tier}"
    _setup_approved_run(td, db_path, run_id)
    factory_state.add_wave(db_path, run_id, 0)
    factory_state.add_task(db_path, run_id, f"t-{min_tier}", 0, "Tier task", ["src/a.py"], [], min_tier=min_tier)

    p_file = td / f"patch_{min_tier}.patch"
    p_file.write_text(
        "diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n",
        encoding="utf-8",
        newline="\n",
    )
    tiers_seen: list[int] = []
    for att in range(1, 5):
        claimed = factory_state.claim_task(db_path, run_id, f"t-{min_tier}", f"worker-{att}", scratch_dir=str(td))
        assert claimed["attempt"] == att
        tiers_seen.append(int(claimed["current_tier"]))
        if att == 1:
            vp = factory_state.verify_patch(db_path, run_id, f"t-{min_tier}", str(p_file))
            assert vp["status"] == "VALID"
        res = factory_state.fail_task(db_path, run_id, f"t-{min_tier}", "err " + ("sk-" + "proj-" + "A" * 24))
        expected_status = "PENDING" if att < 4 else "ESCALATED"
        assert res["status"] == expected_status
    st = factory_state.get_status(db_path, run_id)
    assert st["run"]["status"] == "HALTED_ESCALATED"
    _assert_next_batch_raises(db_path, run_id, str(td))
    assert st["tasks"][0]["patch_sha256"] == ""
    assert st["tasks"][0]["lease_owner"] == ""
    assert factory_state.verify_event_chain(db_path, run_id)["valid"]
    return tiers_seen


def prove_monotonic_tier_escalation() -> dict[str, Any]:
    """Prove 4-tier monotonic escalation, attempt-5 escalation, and live SQLite cascade."""
    max_tier = _assert_live_factory_constants()
    step_laws = _prove_tier_single_step_z3(max_tier)
    traj_laws = _prove_tier_trajectory_z3(max_tier)
    trajectories: dict[int, list[int]] = {}
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp).resolve()
        db_path = str(td / "tier.sqlite")
        for m_val in range(4):
            trajectories[m_val] = _verify_live_tier_cascade_for_min(db_path, td, m_val)
    assert trajectories == {0: [0, 1, 2, 3], 1: [1, 2, 3, 3], 2: [2, 3, 3, 3], 3: [3, 3, 3, 3]}, trajectories
    return {
        "z3_laws": step_laws + traj_laws,
        "witnesses": ["min_0", "min_2", "min_3"],
        "live_trajectories": trajectories,
    }


def _prove_admission_z3() -> dict[str, Any]:
    already_halted, contract_app, stage3_app, web_taint = z3.Bools(
        "already_halted contract_app stage3_app web_taint"
    )
    req_base, base_clean = z3.Bools("req_base base_clean")
    total_inv, max_inv = z3.Ints("total_inv max_inv")
    domain = [max_inv >= 1, total_inv >= 0, total_inv <= max_inv]

    approved = z3.And(contract_app, stage3_app)
    base_ok = z3.Implies(req_base, base_clean)
    outcome = z3.If(
        already_halted,
        1,
        z3.If(
            z3.Not(approved),
            2,
            z3.If(
                web_taint,
                3,
                z3.If(total_inv >= max_inv, 4, z3.If(z3.Not(base_ok), 5, 0)),
            ),
        ),
    )

    laws = (
        ("halted_absorbing", (already_halted, outcome != 1)),
        ("unapproved_blocked", (z3.Not(already_halted), z3.Not(approved), outcome != 2)),
        ("taint_precedes_quota", (z3.Not(already_halted), approved, web_taint, total_inv >= max_inv, outcome != 3)),
        ("quota_ceiling_never_exceeded", (outcome == 0, total_inv + 1 > max_inv)),
        ("baseline_guard_blocks_unverified", (outcome == 0, req_base, z3.Not(base_clean))),
    )
    for label, conds in laws:
        s = z3.Solver()
        s.add(*domain, *conds)
        _prove_unsat(s, f"admission.{label}")

    witnesses = (
        ("missing_stage3", (z3.Not(already_halted), contract_app, z3.Not(stage3_app), outcome == 2)),
        ("missing_contract", (z3.Not(already_halted), z3.Not(contract_app), stage3_app, outcome == 2)),
        (
            "dual_taint_and_quota_halts_taint",
            (z3.Not(already_halted), approved, web_taint, total_inv == max_inv, outcome == 3),
        ),
        (
            "clean_quota_ceiling_halts_quota",
            (z3.Not(already_halted), approved, z3.Not(web_taint), total_inv == max_inv, outcome == 4),
        ),
        ("baseline_optional_admitted", (outcome == 0, z3.Not(req_base), z3.Not(base_clean))),
        ("baseline_verified_admitted", (outcome == 0, req_base, base_clean)),
    )
    for label, conds in witnesses:
        s = z3.Solver()
        s.add(*domain, *conds)
        _prove_sat(s, f"admission.{label}_witness")
    return {"z3_laws": [n for n, _ in laws], "witnesses": [n for n, _ in witnesses]}


def _assert_next_batch_raises(db_path: str, run_id: str, scratch_dir: str) -> None:
    try:
        factory_state.next_batch(db_path, run_id, scratch_dir=scratch_dir)
    except RuntimeError:
        return
    raise AssertionError(f"Expected RuntimeError on next_batch for {run_id}")


def _verify_live_admission_guards(td: Path, db_path: str) -> int:
    factory_state.init_run(db_path, "adm-unapp", str(td))
    _assert_next_batch_raises(db_path, "adm-unapp", str(td))

    _setup_approved_run(td, db_path, "adm-dual", max_total_invocations=1)
    factory_state.add_wave(db_path, "adm-dual", 0)
    factory_state.add_task(db_path, "adm-dual", "td1", 0, "Dual", ["src/d.py"], [])
    with contextlib.closing(factory_state._connect(db_path)) as conn:
        conn.execute("UPDATE runs SET total_invocations = 1 WHERE run_id = 'adm-dual'")
        conn.commit()
    taint_file = td / ".untrusted_web_taint.json"
    taint_file.write_text('{"url":"https://example.invalid"}', encoding="utf-8", newline="\n")
    _assert_next_batch_raises(db_path, "adm-dual", str(td))
    taint_file.unlink()
    assert factory_state.get_status(db_path, "adm-dual")["run"]["status"] == "HALTED_WEB_TAINT"
    _assert_next_batch_raises(db_path, "adm-dual", str(td))

    _setup_approved_run(td, db_path, "adm-quota", max_total_invocations=2)
    factory_state.add_wave(db_path, "adm-quota", 0)
    for idx in range(3):
        factory_state.add_task(db_path, "adm-quota", f"tq{idx}", 0, "Q", [f"src/q{idx}.py"], [])
    factory_state.claim_task(db_path, "adm-quota", "tq0", "w1", scratch_dir=str(td))
    factory_state.claim_task(db_path, "adm-quota", "tq1", "w2", scratch_dir=str(td))
    try:
        factory_state.claim_task(db_path, "adm-quota", "tq2", "w3", scratch_dir=str(td))
    except RuntimeError:
        pass
    else:
        raise AssertionError("Expected HALTED_QUOTA on 3rd claim")
    assert factory_state.get_status(db_path, "adm-quota")["run"]["status"] == "HALTED_QUOTA"

    _setup_approved_run(td, db_path, "adm-base", policy={"require_baseline": 1})
    factory_state.add_wave(db_path, "adm-base", 0)
    factory_state.add_task(db_path, "adm-base", "tb0", 0, "Base", ["src/b.py"], [])
    _assert_next_batch_raises(db_path, "adm-base", str(td))
    factory_state.capture_baseline(db_path, "adm-base", "factory/adm-base", "abc123", 1, 0, 0, [], 2, 2, 0)
    assert len(factory_state.next_batch(db_path, "adm-base", scratch_dir=str(td))) == 1
    return 4


def prove_run_admission_taint_and_quota() -> dict[str, Any]:
    """Prove absorbing halts, approval gate, taint precedence, quota bound, and baseline gate."""
    z3_rep = _prove_admission_z3()
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp).resolve()
        live_runs = _verify_live_admission_guards(td, str(td / "admission.sqlite"))
    return {**z3_rep, "live_runs_checked": live_runs}


def _dag_order_rules(n: int, waves: list[Any], edges: list[list[Any]]) -> list[Any]:
    rules: list[Any] = [w >= 0 for w in waves]
    for i in range(n):
        rules.append(z3.Not(edges[i][i]))
        for j in range(n):
            rules.append(z3.Implies(edges[i][j], waves[i] < waves[j]))
    return rules


def _cycle_step_expr(n: int, cur_node: Any, nxt_node: Any, edges: list[list[Any]]) -> Any:
    opts = []
    for i in range(n):
        for j in range(n):
            opts.append(z3.And(cur_node == i, nxt_node == j, edges[i][j]))
    return z3.Or(*opts)


def _prove_dag_cycle_k(n: int, k: int, order_rules: list[Any], edges: list[list[Any]]) -> None:
    nodes = [z3.Int(f"c_{n}_{k}_{m}") for m in range(k)]
    node_bounds = [z3.And(c >= 0, c < n) for c in nodes]
    cycle_steps = [_cycle_step_expr(n, nodes[m], nodes[(m + 1) % k], edges) for m in range(k)]
    s_cyc = z3.Solver()
    s_cyc.add(*order_rules, *node_bounds, *cycle_steps)
    _prove_unsat(s_cyc, f"dag.cycle_n{n}_k{k}")


def _prove_dag_cycles_for_n(n: int) -> None:
    waves = [z3.Int(f"w_{n}_{i}") for i in range(n)]
    edges = [[z3.Bool(f"e_{n}_{i}_{j}") for j in range(n)] for i in range(n)]
    order_rules = _dag_order_rules(n, waves, edges)
    for k in range(2, n + 1):
        _prove_dag_cycle_k(n, k, order_rules, edges)


def _prove_wave_barrier_z3() -> list[str]:
    s0, s1, s2 = z3.Ints("s0 s1 s2")
    dep_0_2 = z3.Bool("dep_0_2")
    bounds = [z3.And(s >= 0, s <= 2) for s in (s0, s1, s2)]
    target_w = z3.If(z3.Or(s0 != 2, s1 != 2), 0, 1)
    sel_0 = z3.And(target_w == 0, s0 == 0)
    sel_1 = z3.And(target_w == 0, s1 == 0)
    sel_2 = z3.And(target_w == 1, s2 == 0, z3.Implies(dep_0_2, s0 == 2))

    laws = (
        ("wave1_blocked_while_wave0_incomplete", (z3.Or(s0 != 2, s1 != 2), sel_2)),
        ("only_pending_selectable", (z3.Or(z3.And(sel_0, s0 != 0), z3.And(sel_1, s1 != 0), z3.And(sel_2, s2 != 0)),)),
        ("dep_required_for_wave1", (dep_0_2, s0 != 2, sel_2)),
    )
    for label, conds in laws:
        s = z3.Solver()
        s.add(*bounds, *conds)
        _prove_unsat(s, f"wave_barrier.{label}")

    s_open = z3.Solver()
    s_open.add(*bounds, s0 == 2, s1 == 2, s2 == 0, sel_2)
    _prove_sat(s_open, "wave_barrier.wave1_unlocks_witness")
    return [n for n, _ in laws]


def _verify_live_dag_and_barrier(td: Path, db_path: str) -> int:
    _setup_approved_run(td, db_path, "dag-bad")
    factory_state.add_wave(db_path, "dag-bad", 0)
    factory_state.add_wave(db_path, "dag-bad", 1)
    factory_state.add_task(db_path, "dag-bad", "a", 0, "A", ["src/**"], [])
    factory_state.add_task(db_path, "dag-bad", "b", 0, "B", ["src/sub.py"], ["a"])
    factory_state.add_task(db_path, "dag-bad", "c", 1, "C", ["src/c.py"], ["d"])
    factory_state.add_task(db_path, "dag-bad", "d", 1, "D", ["src/d.py"], ["c"])
    bad_dag = factory_state.validate_dag(db_path, "dag-bad")
    assert not bad_dag["valid"]
    err_txt = " | ".join(bad_dag["errors"])
    assert "cross-wave order violation" in err_txt and "overlap" in err_txt and "cycle" in err_txt

    _setup_approved_run(td, db_path, "dag-ok")
    factory_state.add_wave(db_path, "dag-ok", 0)
    factory_state.add_wave(db_path, "dag-ok", 1)
    factory_state.add_task(db_path, "dag-ok", "w0a", 0, "W0A", ["src/a.py"], [])
    factory_state.add_task(db_path, "dag-ok", "w0b", 0, "W0B", ["src/b.py"], [])
    factory_state.add_task(db_path, "dag-ok", "w1", 1, "W1", ["src/a.py"], [])
    assert factory_state.validate_dag(db_path, "dag-ok")["valid"]
    b0 = [t["task_id"] for t in factory_state.next_batch(db_path, "dag-ok", scratch_dir=str(td))]
    assert b0 == ["w0a", "w0b"]

    with contextlib.closing(factory_state._connect(db_path)) as conn:
        conn.execute("UPDATE tasks SET status='PASSED' WHERE run_id='dag-ok' AND wave_idx=0")
        conn.commit()
    b1 = [t["task_id"] for t in factory_state.next_batch(db_path, "dag-ok", scratch_dir=str(td))]
    assert b1 == ["w1"]
    return 6


def prove_dag_acyclicity_and_wave_barrier() -> dict[str, Any]:
    """Prove strict cross-wave ordering implies acyclicity and wave barrier enforcement."""
    for n in range(2, 6):
        _prove_dag_cycles_for_n(n)
    barrier_laws = _prove_wave_barrier_z3()
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp).resolve()
        live_checks = _verify_live_dag_and_barrier(td, str(td / "dag.sqlite"))
    return {
        "checked_ns": [2, 3, 4, 5],
        "z3_laws": ["dag_strict_wave_order_acyclic", *barrier_laws],
        "witnesses": ["wave1_unlocks"],
        "live_checks": live_checks,
    }


def _prove_firewall_z3() -> dict[str, Any]:
    taint, canon_ok, exact_pref_prot, harness_cfg_prot = z3.Bools(
        "taint canon_ok exact_pref_prot harness_cfg_prot"
    )
    build_cred_prot, script_ext, allow_app_scripts = z3.Bools(
        "build_cred_prot script_ext allow_app_scripts"
    )
    in_oos, in_task, in_contract, blocked_mode, has_secret = z3.Bools(
        "in_oos in_task in_contract blocked_mode has_secret"
    )
    is_test, allow_refactor, test_tamper = z3.Bools("is_test allow_refactor test_tamper")

    protected = z3.Or(
        exact_pref_prot,
        harness_cfg_prot,
        build_cred_prot,
        z3.And(script_ext, z3.Not(allow_app_scripts)),
    )
    scope_ok = z3.And(z3.Not(protected), z3.Not(in_oos), in_task, in_contract)
    hunk_ok = z3.And(
        z3.Not(blocked_mode),
        z3.Not(has_secret),
        z3.Or(z3.Not(is_test), allow_refactor, z3.Not(test_tamper)),
    )
    admitted = z3.And(z3.Not(taint), canon_ok, scope_ok, hunk_ok)

    laws = (
        ("protected_dominates_globs", (exact_pref_prot, in_task, in_contract, admitted)),
        (
            "harness_script_protected_with_allow_app_scripts",
            (exact_pref_prot, script_ext, allow_app_scripts, in_task, in_contract, admitted),
        ),
        ("oos_dominates_globs", (in_oos, in_task, in_contract, admitted)),
        ("intersection_requires_task_and_contract", (z3.Or(z3.Not(in_task), z3.Not(in_contract)), admitted)),
        ("taint_canon_mode_or_secret_blocks", (z3.Or(taint, z3.Not(canon_ok), blocked_mode, has_secret), admitted)),
        ("test_tamper_blocked_without_refactor", (is_test, test_tamper, z3.Not(allow_refactor), admitted)),
        (
            "refactor_never_bypasses_secret_or_protected",
            (allow_refactor, z3.Or(has_secret, exact_pref_prot, in_oos), admitted),
        ),
    )
    for label, conds in laws:
        s = z3.Solver()
        s.add(*conds)
        _prove_unsat(s, f"firewall.{label}")

    clean_base = (z3.Not(taint), canon_ok, z3.Not(exact_pref_prot), z3.Not(harness_cfg_prot), z3.Not(build_cred_prot))
    clean_tail = (z3.Not(in_oos), in_task, in_contract, z3.Not(blocked_mode), z3.Not(has_secret))
    witnesses = (
        ("clean_app_admitted", (*clean_base, z3.Not(script_ext), *clean_tail, z3.Not(is_test), admitted)),
        (
            "app_script_allowed_by_flag",
            (*clean_base, script_ext, allow_app_scripts, *clean_tail, z3.Not(is_test), admitted),
        ),
        (
            "app_script_blocked_without_flag",
            (*clean_base, script_ext, z3.Not(allow_app_scripts), *clean_tail, z3.Not(admitted)),
        ),
        (
            "test_refactor_allowed_when_clean",
            (*clean_base, z3.Not(script_ext), *clean_tail, is_test, allow_refactor, test_tamper, admitted),
        ),
    )
    for label, conds in witnesses:
        s = z3.Solver()
        s.add(*conds)
        _prove_sat(s, f"firewall.{label}_witness")
    return {"z3_laws": [n for n, _ in laws], "witnesses": [n for n, _ in witnesses]}


def _verify_live_firewall_paths_and_patches(td: Path, db_path: str) -> int:
    _assert_live_factory_constants()
    assert factory_state._is_protected_path(".agents/scripts/x.sh", policy={"allow_app_scripts": 1})
    assert factory_state._is_protected_path("scripts/migrate.sh", policy={"allow_app_scripts": 0})
    assert not factory_state._is_protected_path("scripts/migrate.sh", policy={"allow_app_scripts": 1})

    _setup_approved_run(td, db_path, "fw-1", allowed_globs=("src/**", "tests/**"), out_of_scope=("src/forbidden/**",))
    factory_state.add_wave(db_path, "fw-1", 0)
    factory_state.add_task(db_path, "fw-1", "t-app", 0, "App", ["src/app.py"], [])
    factory_state.add_task(db_path, "fw-1", "t-tst", 0, "Test", ["tests/test_a.py"], [])
    factory_state.add_task(db_path, "fw-1", "t-ref", 0, "Ref", ["tests/test_a.py"], [], allow_test_refactor=1)

    bad_list = [
        (
            "t-app",
            "diff --git a/src/other.py b/src/other.py\n--- a/src/other.py\n+++ b/src/other.py\n"
            "@@ -1 +1 @@\n-1\n+2\n",
        ),
        (
            "t-app",
            "diff --git a/src/forbidden/x.py b/src/forbidden/x.py\n--- /dev/null\n+++ b/src/forbidden/x.py\n"
            "@@ -0,0 +1 @@\n+1\n",
        ),
        (
            "t-app",
            "diff --git a/src/app.py b/src/app.py\nnew file mode 120000\n--- /dev/null\n+++ b/src/app.py\n"
            "@@ -0,0 +1 @@\n+x\n",
        ),
        (
            "t-app",
            "diff --git a/src/app.py b/src/app.py\n--- a/src/app.py\n+++ b/src/app.py\n"
            "@@ -1 +1 @@\n-x=1\n+k='" + ("sk-" + "proj-" + "A" * 24) + "'\n",
        ),
        (
            "t-tst",
            "diff --git a/tests/test_a.py b/tests/test_a.py\n--- a/tests/test_a.py\n+++ b/tests/test_a.py\n"
            "@@ -1 +1 @@\n-    assert True\n+    pass\n",
        ),
    ]
    for idx, (tid, body) in enumerate(bad_list):
        pf = td / f"fw_bad_{idx}.patch"
        pf.write_text(body, encoding="utf-8", newline="\n")
        try:
            factory_state.verify_patch(db_path, "fw-1", tid, str(pf))
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected ValueError for firewall vector {idx}")

    ref_patch = td / "fw_bad_4.patch"
    assert factory_state.verify_patch(db_path, "fw-1", "t-ref", str(ref_patch))["status"] == "VALID"
    return len(bad_list) + 4


def prove_patch_firewall_scope_lattice() -> dict[str, Any]:
    """Prove fail-closed path protection, scope intersection, and test/secret firewall."""
    z3_rep = _prove_firewall_z3()
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp).resolve()
        live_vectors = _verify_live_firewall_paths_and_patches(td, str(td / "firewall.sqlite"))
    return {**z3_rep, "live_vectors_checked": live_vectors}


def _prove_qc_completion_z3() -> dict[str, Any]:
    patch_ok, l1_cur, l2, l3, l4, l8_prev, l8_cur = z3.Bools(
        "patch_ok l1_cur l2 l3 l4 l8_prev l8_cur"
    )
    req_base, l7, base_clean, base_eval = z3.Bools("req_base l7 base_clean base_eval")
    base_layers = z3.And(l1_cur, l2, l3, l4, l8_cur)
    can_complete = z3.And(
        patch_ok,
        base_layers,
        z3.Implies(req_base, z3.And(l7, base_clean, base_eval)),
    )

    laws = (
        ("missing_patch_blocks", (z3.Not(patch_ok), can_complete)),
        ("missing_base_qc_blocks", (z3.Not(base_layers), can_complete)),
        ("latest_qc_fail_overrides_prior_pass", (l8_prev, z3.Not(l8_cur), can_complete)),
        (
            "baseline_policy_requires_l7_clean_and_eval",
            (req_base, z3.Or(z3.Not(l7), z3.Not(base_clean), z3.Not(base_eval)), can_complete),
        ),
        ("post_rollback_state_blocks_completion", (z3.Not(patch_ok), z3.Not(base_eval), z3.Not(l8_cur), can_complete)),
    )
    for label, conds in laws:
        s = z3.Solver()
        s.add(*conds)
        _prove_unsat(s, f"qc_gate.{label}")

    witnesses = (
        ("base_5layer_pass", (patch_ok, base_layers, z3.Not(req_base), can_complete)),
        ("baseline_6layer_pass", (patch_ok, base_layers, req_base, l7, base_clean, base_eval, can_complete)),
        (
            "latest_pass_overrides_prior_fail",
            (patch_ok, base_layers, z3.Not(l8_prev), l8_cur, z3.Not(req_base), can_complete),
        ),
    )
    for label, conds in witnesses:
        s = z3.Solver()
        s.add(*conds)
        _prove_sat(s, f"qc_gate.{label}_witness")
    return {"z3_laws": [n for n, _ in laws], "witnesses": [n for n, _ in witnesses]}


def _record_base_qc(db_path: str, run_id: str, task_id: str, wave_idx: int) -> None:
    for layer in EXPECTED_MANDATORY_QC:
        factory_state.record_qc(db_path, run_id, task_id, wave_idx, layer, "PASS", 0, "ok")


def _assert_complete_wave_fails(db_path: str, run_id: str, wave_idx: int) -> None:
    try:
        factory_state.complete_wave(db_path, run_id, wave_idx)
    except RuntimeError:
        return
    raise AssertionError(f"Expected complete_wave({run_id}, {wave_idx}) to fail")


def _verify_live_qc_and_rollback(td: Path, db_path: str) -> int:
    _assert_live_factory_constants()
    _setup_approved_run(td, db_path, "qc-1", policy={"require_baseline": 1})
    factory_state.add_wave(db_path, "qc-1", 0)
    factory_state.add_wave(db_path, "qc-1", 1)
    factory_state.add_task(db_path, "qc-1", "t0", 0, "W0", ["src/a.py"], [])
    factory_state.add_task(db_path, "qc-1", "t1", 1, "W1", ["src/b.py"], [])
    factory_state.capture_baseline(db_path, "qc-1", "factory/qc-1", "abc", 1, 0, 0, [], 1, 1, 0)
    p0 = td / "qc0.patch"
    p0.write_text(
        "diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-1\n+2\n",
        encoding="utf-8",
        newline="\n",
    )
    p1 = td / "qc1.patch"
    p1.write_text(
        "diff --git a/src/b.py b/src/b.py\n--- a/src/b.py\n+++ b/src/b.py\n@@ -1 +1 @@\n-1\n+2\n",
        encoding="utf-8",
        newline="\n",
    )

    factory_state.verify_patch(db_path, "qc-1", "t0", str(p0))
    _record_base_qc(db_path, "qc-1", "t0", 0)
    factory_state.record_qc(db_path, "qc-1", "t0", 0, "L8_stage4_audit", "FAIL", 1, "reject")
    factory_state.record_qc(db_path, "qc-1", "t0", 0, "L7_wave_integration", "PASS", 0, "ok")
    assert factory_state.eval_baseline(db_path, "qc-1", 0, 0, [], 1, 1, 0)["passed"]
    _assert_complete_wave_fails(db_path, "qc-1", 0)

    factory_state.rollback_wave(db_path, "qc-1", 0, "reset")
    st_rb = factory_state.get_status(db_path, "qc-1")
    assert st_rb["qc_layers"] == [] and st_rb["tasks"][0]["patch_sha256"] == ""
    assert st_rb["baseline"]["eval_passed"] == 0
    _assert_complete_wave_fails(db_path, "qc-1", 0)

    factory_state.verify_patch(db_path, "qc-1", "t0", str(p0))
    _record_base_qc(db_path, "qc-1", "t0", 0)
    factory_state.record_qc(db_path, "qc-1", "t0", 0, "L7_wave_integration", "PASS", 0, "ok")
    assert factory_state.eval_baseline(db_path, "qc-1", 0, 0, [], 1, 1, 0)["passed"]
    assert factory_state.complete_wave(db_path, "qc-1", 0)["remaining"] == 1
    assert factory_state.get_status(db_path, "qc-1")["baseline"]["eval_passed"] == 0

    factory_state.verify_patch(db_path, "qc-1", "t1", str(p1))
    _record_base_qc(db_path, "qc-1", "t1", 1)
    _assert_complete_wave_fails(db_path, "qc-1", 1)
    factory_state.record_qc(db_path, "qc-1", "t1", 1, "L7_wave_integration", "PASS", 0, "ok")
    assert factory_state.eval_baseline(db_path, "qc-1", 0, 0, [], 1, 1, 0)["passed"]
    assert factory_state.complete_wave(db_path, "qc-1", 1)["remaining"] == 0
    return 6


def prove_qc_completion_and_rollback_hygiene() -> dict[str, Any]:
    """Prove QC layer completeness, baseline/L7 coupling, and rollback invalidation."""
    z3_rep = _prove_qc_completion_z3()
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp).resolve()
        live_steps = _verify_live_qc_and_rollback(td, str(td / "qc.sqlite"))
    return {**z3_rep, "live_steps_checked": live_steps}


def _prove_baseline_z3() -> dict[str, Any]:
    base_tot, base_pass, base_l_exit, base_l_warn, base_b_exit = z3.Ints(
        "base_tot base_pass base_l_exit base_l_warn base_b_exit"
    )
    cur_tot, cur_pass, cur_t_exit, cur_fail_cnt, cur_new_fail = z3.Ints(
        "cur_tot cur_pass cur_t_exit cur_fail_cnt cur_new_fail"
    )
    cur_l_exit, cur_l_warn, cur_b_exit = z3.Ints("cur_l_exit cur_l_warn cur_b_exit")
    allow_ref, allow_broken = z3.Bools("allow_ref allow_broken")

    dom = [
        base_tot >= 1,
        base_pass >= 0,
        base_pass <= base_tot,
        base_l_exit >= 0,
        base_l_warn >= 0,
        base_b_exit >= 0,
        cur_tot >= 0,
        cur_t_exit >= 0,
        cur_fail_cnt >= 0,
        cur_new_fail >= 0,
        cur_l_warn >= 0,
    ]
    test_ok = z3.And(
        z3.Implies(cur_t_exit != 0, cur_fail_cnt > 0),
        cur_pass >= 0,
        cur_pass <= cur_tot,
        cur_pass >= base_pass,
    )
    lint_ok = z3.And(
        z3.Or(allow_ref, cur_tot >= base_tot),
        cur_new_fail == 0,
        cur_l_exit >= 0,
        cur_l_exit <= base_l_exit,
        z3.Implies(cur_l_exit != 0, cur_l_warn > 0),
        cur_l_warn <= base_l_warn,
    )
    build_ok = z3.And(cur_b_exit >= 0, cur_b_exit <= base_b_exit, z3.Or(allow_broken, cur_b_exit == 0))
    eval_ok = z3.And(test_ok, lint_ok, build_ok)

    laws = (
        ("passed_tests_never_drop", (cur_pass < base_pass, eval_ok)),
        ("no_test_deletion_without_refactor", (z3.Not(allow_ref), cur_tot < base_tot, eval_ok)),
        ("no_unenumerated_test_failure", (cur_t_exit != 0, cur_fail_cnt == 0, eval_ok)),
        ("no_new_failing_tests", (cur_new_fail > 0, eval_ok)),
        (
            "no_lint_regression_or_uncounted_exit",
            (
                z3.Or(cur_l_warn > base_l_warn, cur_l_exit > base_l_exit, z3.And(cur_l_exit != 0, cur_l_warn == 0)),
                eval_ok,
            ),
        ),
        (
            "no_build_regression_without_flag",
            (z3.Or(cur_b_exit > base_b_exit, z3.And(cur_b_exit != 0, z3.Not(allow_broken))), eval_ok),
        ),
        (
            "no_negative_counts_or_exits",
            (z3.Or(cur_pass < 0, cur_l_exit < 0, cur_b_exit < 0), eval_ok),
        ),
    )
    for label, conds in laws:
        s = z3.Solver()
        s.add(*dom, *conds)
        _prove_unsat(s, f"baseline.{label}")

    witnesses = (
        ("clean_pass", (eval_ok, cur_t_exit == 0, cur_b_exit == 0)),
        ("legacy_failure_preserved", (eval_ok, cur_t_exit == 1, cur_fail_cnt == 1, cur_new_fail == 0)),
        ("refactor_shrinks_total_safely", (eval_ok, allow_ref, cur_tot < base_tot, cur_pass >= base_pass)),
    )
    for label, conds in witnesses:
        s = z3.Solver()
        s.add(*dom, *conds)
        _prove_sat(s, f"baseline.{label}_witness")
    return {"z3_laws": [n for n, _ in laws], "witnesses": [n for n, _ in witnesses]}


def _verify_live_baseline_and_chain(td: Path, db_path: str) -> int:
    _setup_approved_run(td, db_path, "base-1", policy={"require_baseline": 1})
    factory_state.capture_baseline(db_path, "base-1", "factory/base-1", "abc", 1, 1, 0, ["T_OLD"], 5, 4, 2)
    assert not factory_state.eval_baseline(db_path, "base-1", 1, 0, [], 5, 4, 2)["passed"]
    assert not factory_state.eval_baseline(db_path, "base-1", 1, 0, ["T_OLD"], 5, 3, 2, allow_test_refactor=1)["passed"]
    assert not factory_state.eval_baseline(db_path, "base-1", 1, 0, ["T_OLD"], 4, 4, 2, allow_test_refactor=0)["passed"]
    assert factory_state.eval_baseline(db_path, "base-1", 1, 0, ["T_OLD"], 4, 4, 2, allow_test_refactor=1)["passed"]
    assert not factory_state.eval_baseline(db_path, "base-1", 1, 0, ["T_OLD", "T_NEW"], 5, 4, 2)["passed"]
    assert not factory_state.eval_baseline(db_path, "base-1", 1, 1, ["T_OLD"], 5, 4, 0)["passed"]
    assert not factory_state.eval_baseline(db_path, "base-1", 1, 0, ["T_OLD"], 5, 4, 3)["passed"]
    assert not factory_state.eval_baseline(db_path, "base-1", 1, 0, ["T_OLD"], 5, 4, 2, build_exit=1)["passed"]
    assert not factory_state.eval_baseline(db_path, "base-1", 1, -1, ["T_OLD"], 5, 4, 2)["passed"]
    assert not factory_state.eval_baseline(db_path, "base-1", 1, 0, ["T_OLD"], 5, 4, 2, build_exit=-1)["passed"]
    assert factory_state.eval_baseline(db_path, "base-1", 1, 0, ["T_OLD"], 5, 4, 2)["passed"]

    assert factory_state.verify_event_chain(db_path, "base-1")["valid"]
    with contextlib.closing(sqlite3.connect(db_path)) as conn:
        conn.execute("UPDATE events SET payload_json = '{\"tampered\":1}' WHERE seq = 1")
        conn.commit()
    assert not factory_state.verify_event_chain(db_path, "base-1")["valid"]
    return 12


def prove_baseline_anti_gaming_and_event_chain() -> dict[str, Any]:
    """Prove brownfield baseline anti-gaming guarantees and tamper-evident event hashing."""
    z3_rep = _prove_baseline_z3()
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp).resolve()
        live_cases = _verify_live_baseline_and_chain(td, str(td / "baseline.sqlite"))
    return {**z3_rep, "live_cases_checked": live_cases}


def run_all_proofs() -> dict[str, Any]:
    """Run all six factory_state Z3 proofs and live SQLite WAL cross-checks."""
    return {
        "status": "PROVED",
        "monotonic_tier_escalation": prove_monotonic_tier_escalation(),
        "run_admission_taint_and_quota": prove_run_admission_taint_and_quota(),
        "dag_acyclicity_and_wave_barrier": prove_dag_acyclicity_and_wave_barrier(),
        "patch_firewall_scope_lattice": prove_patch_firewall_scope_lattice(),
        "qc_completion_and_rollback_hygiene": prove_qc_completion_and_rollback_hygiene(),
        "baseline_anti_gaming_and_event_chain": prove_baseline_anti_gaming_and_event_chain(),
    }


def main() -> int:
    """CLI entrypoint running all factory_state formal Z3 safety proofs."""
    summary = run_all_proofs()
    sys.stdout.write(json.dumps(summary, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
