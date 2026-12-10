"""ITF trace replay and state-machine parity tests for formal/guard_and_loop_safety.qnt."""

from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness_core import coherence_loop, guard  # noqa: E402

MANIFEST_PATH = REPO_ROOT / "formal" / "manifest.json"
SPEC_PATH = REPO_ROOT / "formal" / "guard_and_loop_safety.qnt"

RANK_TO_DECISION: dict[int, str] = {0: "allow", 1: "force_ask", 2: "deny"}
FP_INDEX: dict[str, int] = {"FP1": 1, "FP2": 2, "FP3": 3, "FP4": 4, "FP5": 5}
LEDGER_CHAR: dict[str, str] = {"L1": "1", "L2": "2", "L3": "3", "L4": "4", "L5": "5"}


def _itf_int(val: Any) -> int:
    if isinstance(val, dict) and "#bigint" in val:
        return int(val["#bigint"])
    return int(val)


def _write_json_file(path: Path, payload: dict[str, Any]) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _make_ledger_file(tmp_dir: Path, ledger_tag: str) -> Path:
    digest = LEDGER_CHAR[ledger_tag] * 64
    return _write_json_file(
        tmp_dir / f"ledger_{ledger_tag}.json",
        {"file_coverage_ledger": {"module.py": {"sha256": digest}}},
    )


def _make_decision_file(
    tmp_dir: Path,
    name: str,
    status: str,
    open_find: int,
    fp_tag: str,
    cert_ok: bool = True,
) -> tuple[Path, list[str]]:
    findings = [
        {"id": f"F-{fp_tag}-{idx}", "category": "COHERENCE", "file_and_line": f"mod.py:{idx + 1}"}
        for idx in range(open_find)
    ]
    ast_gaps = 0 if status == "AIRTIGHT_HALT" else FP_INDEX[fp_tag]
    dec: dict[str, Any] = {
        "status": status,
        "ast_contract_gaps": ast_gaps,
        "surface_gap_details": [{"id": f"G-{idx}"} for idx in range(ast_gaps)],
        "z3_status": "SAT",
        "z3_unconstrained_count": 0,
        "exhaustiveness_status": "stale_ledger" if status == "INCOMPLETE_AUDIT_RETRY" else "ok",
        "verified_findings_count": len(findings),
        "rejected_speculative_count": 0,
        "verified_findings": findings,
    }
    dec["certificate_sha256"] = coherence_loop._expected_certificate_sha256(dec) if cert_ok else "0" * 64
    open_ids = [item["id"] for item in findings]
    return _write_json_file(tmp_dir / name, dec), open_ids


def _replay_guard_fault(kind: str) -> tuple[str, str, str]:
    if kind in ("empty_stdin", "timeout"):
        _, err = guard._parse_pretool_payload("")
        assert err is not None
        return err
    if kind == "corrupt_json":
        _, err = guard._parse_pretool_payload("{corrupt")
        assert err is not None
        return err
    if kind == "non_object":
        _, err = guard._parse_pretool_payload("[]")
        assert err is not None
        return err
    payload = json.dumps({"toolCall": {"name": "read_file", "args": {"Path": "README.md"}}})
    buf = io.StringIO()
    with (
        mock.patch.object(guard, "_evaluate_pretool", side_effect=RuntimeError("boom")),
        mock.patch("sys.stdout", buf),
    ):
        guard._dispatch_pretool("antigravity", payload, emit_json=True)
    parsed = json.loads(buf.getvalue())
    return (parsed["decision"], "fail-closed-internal-error", parsed["reason"])


def _replay_guard_step(
    cur_hit: tuple[str, str, str] | None,
    state: dict[str, Any],
) -> tuple[str, str, str] | None:
    event = state["last_event"]
    if event in ("init", "guard_reset"):
        assert _itf_int(state["guard_decision"]) == 0
        return None
    if event == "guard_merge":
        prev_rank = guard._DECISION_RANK[cur_hit[0]] if cur_hit is not None else 0
        cand_dec = RANK_TO_DECISION[_itf_int(state["guard_last_cand"])]
        cand_hit = (cand_dec, f"rule-{cand_dec}", f"reason-{cand_dec}")
        next_hit = guard._merge_hit(cur_hit, cand_hit)
        assert next_hit is not None
        next_rank = guard._DECISION_RANK[next_hit[0]]
        assert next_rank == _itf_int(state["guard_decision"])
        assert next_rank >= prev_rank
        return next_hit
    if event == "guard_fault":
        fault_hit = _replay_guard_fault(str(state["guard_last_fault"]))
        assert fault_hit[0] == "deny"
        assert _itf_int(state["guard_decision"]) == 2
        return fault_hit
    return cur_hit


def _assert_loop_state_parity(state_path: Path, state: dict[str, Any]) -> None:
    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    assert persisted["status"] == state["loop_status"], (persisted, state)
    assert persisted["current_wave"] == _itf_int(state["loop_wave_count"]), (persisted, state)
    assert len(persisted["waves"]) == _itf_int(state["loop_waves_recorded"]), (persisted, state)
    assert persisted["consecutive_incomplete_retries"] == _itf_int(
        state["loop_incomplete_retries"]
    ), (persisted, state)


def _replay_loop_step(
    state_path: Path,
    tmp_dir: Path,
    step_idx: int,
    state: dict[str, Any],
) -> None:
    event = state["last_event"]
    if event == "init":
        coherence_loop.init_loop_state(state_path, tmp_dir, max_waves=_itf_int(state["loop_max_waves"]))
        _assert_loop_state_parity(state_path, state)
        return
    if event not in ("loop_retry", "loop_airtight", "loop_proceed_fix", "loop_terminal_stutter"):
        return

    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    next_wave = int(persisted["current_wave"]) + 1
    if event == "loop_terminal_stutter":
        ledger_p = _make_ledger_file(tmp_dir, "L1")
        dec_p, _ = _make_decision_file(tmp_dir, f"stutter_{step_idx}.json", "AIRTIGHT_HALT", 0, "FP1")
        try:
            coherence_loop.record_wave(state_path, next_wave, ledger_p, dec_p, 0)
            raise AssertionError("Expected ValueError when recording wave in terminal state")
        except ValueError as exc:
            assert "Cannot record wave while state status is" in str(exc)
        _assert_loop_state_parity(state_path, state)
        return

    if event == "loop_retry":
        ledger_p = _make_ledger_file(tmp_dir, "L1")
        dec_p, _ = _make_decision_file(
            tmp_dir, f"retry_{step_idx}.json", "INCOMPLETE_AUDIT_RETRY", 0, "FP1"
        )
        coherence_loop.record_wave(state_path, next_wave, ledger_p, dec_p, 0)
        _assert_loop_state_parity(state_path, state)
        return

    ledger_tag = str(state["loop_last_ledger_arg"])
    fp_tag = str(state["loop_last_fp_arg"])
    files_mod = _itf_int(state["loop_last_files_modified"])
    test_fail = _itf_int(state["loop_last_test_failures"])
    open_find = _itf_int(state["loop_last_open_findings"])
    ledger_p = _make_ledger_file(tmp_dir, ledger_tag)

    if event == "loop_airtight":
        dec_p, _ = _make_decision_file(
            tmp_dir,
            f"airtight_{step_idx}.json",
            "AIRTIGHT_HALT",
            open_find,
            fp_tag,
            cert_ok=bool(state["loop_last_cert_valid"]),
        )
        coherence_loop.record_wave(state_path, next_wave, ledger_p, dec_p, files_mod, test_failures=test_fail)
        _assert_loop_state_parity(state_path, state)
        return

    dec_p, open_ids = _make_decision_file(
        tmp_dir, f"fix_{step_idx}.json", "PROCEED_FIX", open_find, fp_tag, cert_ok=True
    )
    defer_args = (
        [f"{fid}:missing_external_tool" for fid in open_ids]
        if bool(state["loop_last_all_deferred"]) and open_ids
        else []
    )
    coherence_loop.record_wave(
        state_path,
        next_wave,
        ledger_p,
        dec_p,
        files_mod,
        test_failures=test_fail,
        defer_args=defer_args,
    )
    _assert_loop_state_parity(state_path, state)


class TestFormalGuardAndLoopReplay(unittest.TestCase):
    """Replay Quint ITF traces against live guard.py and coherence_loop.py implementations."""

    def test_formal_manifest_and_quint_spec_well_formed(self) -> None:
        self.assertTrue(MANIFEST_PATH.is_file(), f"Missing {MANIFEST_PATH}")
        self.assertTrue(SPEC_PATH.is_file(), f"Missing {SPEC_PATH}")

        for path in (MANIFEST_PATH, SPEC_PATH):
            raw = path.read_bytes()
            self.assertNotIn(b"\r", raw, f"CRLF forbidden in {path}")
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM forbidden in {path}")

        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("schema_version"), 1)
        specs = {item["id"]: item for item in manifest.get("specs", [])}
        self.assertIn("guard-and-loop-safety", specs)
        self.assertIn("guard-and-rubric-z3", specs)
        q_spec = specs["guard-and-loop-safety"]
        self.assertEqual(q_spec["engine"], "quint")
        self.assertIn("--backend rust", q_spec["verify_command"])
        for spec in specs.values():
            self.assertTrue((REPO_ROOT / spec["spec_path"]).is_file())
            self.assertTrue((REPO_ROOT / spec["trace_replay_test"]).is_file())
            self.assertTrue(spec["invariants"])
            for watched in spec["watched_sources"]:
                self.assertTrue((REPO_ROOT / watched).is_file(), f"Missing watched source {watched}")

    def test_quint_itf_traces_replay_against_guard_and_coherence_loop(self) -> None:
        self.assertTrue(SPEC_PATH.is_file())
        quint_bin = shutil.which("quint")
        if quint_bin is None:
            return

        guard_steps = 0
        loop_steps = 0
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            out_pattern = tmp_dir / "trace_{seq}.itf.json"
            proc = subprocess.run(
                [
                    quint_bin,
                    "run",
                    "--backend",
                    "rust",
                    "--max-samples",
                    "20",
                    "--max-steps",
                    "12",
                    "--n-traces",
                    "20",
                    "--invariant=safety_invariant",
                    "--out-itf",
                    str(out_pattern),
                    str(SPEC_PATH),
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=60,
                shell=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            trace_files = sorted(tmp_dir.glob("trace_*.itf.json"))
            self.assertGreaterEqual(len(trace_files), 1, "Quint generated zero ITF traces")

            for t_idx, trace_file in enumerate(trace_files):
                itf = json.loads(trace_file.read_text(encoding="utf-8"))
                states = itf.get("states", [])
                self.assertGreaterEqual(len(states), 2)
                cur_hit: tuple[str, str, str] | None = None
                state_path = tmp_dir / f"loop_state_{t_idx}.json"
                for s_idx, state in enumerate(states):
                    cur_hit = _replay_guard_step(cur_hit, state)
                    _replay_loop_step(state_path, tmp_dir, s_idx, state)
                    ev = state["last_event"]
                    if ev.startswith("guard_"):
                        guard_steps += 1
                    elif ev.startswith("loop_"):
                        loop_steps += 1

        self.assertGreater(guard_steps, 0, "Expected guard transitions across Quint traces")
        self.assertGreater(loop_steps, 0, "Expected coherence_loop transitions across Quint traces")

    def test_deterministic_replay_all_terminal_states_and_guard_faults(self) -> None:
        cur_hit: tuple[str, str, str] | None = None
        for kind in ("empty_stdin", "corrupt_json", "non_object", "timeout", "internal_error"):
            fault_hit = _replay_guard_fault(kind)
            self.assertEqual(fault_hit[0], "deny", kind)
            cur_hit = guard._merge_hit(("force_ask", "r", "m"), fault_hit)
            self.assertIsNotNone(cur_hit)
            assert cur_hit is not None
            self.assertEqual(cur_hit[0], "deny")
            downgrade = guard._merge_hit(cur_hit, ("force_ask", "r2", "m2"))
            self.assertIsNotNone(downgrade)
            assert downgrade is not None
            self.assertEqual(downgrade[0], "deny")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            # 1. Clean convergence after one incomplete retry
            st_clean = tmp_dir / "st_clean.json"
            coherence_loop.init_loop_state(st_clean, tmp_dir, max_waves=3)
            l1 = _make_ledger_file(tmp_dir, "L1")
            d_retry, _ = _make_decision_file(tmp_dir, "d_retry.json", "INCOMPLETE_AUDIT_RETRY", 0, "FP1")
            r_retry = coherence_loop.record_wave(st_clean, 1, l1, d_retry, 0)
            self.assertEqual(r_retry["status"], "RUNNING")
            d_clean, _ = _make_decision_file(tmp_dir, "d_clean.json", "AIRTIGHT_HALT", 0, "FP1")
            self.assertEqual(coherence_loop.record_wave(st_clean, 1, l1, d_clean, 0)["status"], "CONVERGED_CLEAN")
            with self.assertRaises(ValueError):
                coherence_loop.record_wave(st_clean, 2, l1, d_clean, 0)

            # 2. Stagnation oscillation halt (identical wave_fingerprint across disjoint ledgers)
            st_osc = tmp_dir / "st_osc.json"
            coherence_loop.init_loop_state(st_osc, tmp_dir, max_waves=5)
            l2 = _make_ledger_file(tmp_dir, "L2")
            d_fix1, _ = _make_decision_file(tmp_dir, "d_fix1.json", "PROCEED_FIX", 1, "FP2")
            self.assertEqual(coherence_loop.record_wave(st_osc, 1, l1, d_fix1, 1)["status"], "RUNNING")
            self.assertEqual(coherence_loop.record_wave(st_osc, 2, l2, d_fix1, 1)["status"], "OSCILLATION_HALT")

            # 3. External blocker halt & max waves halt & forged cert failed gate
            st_ext = tmp_dir / "st_ext.json"
            coherence_loop.init_loop_state(st_ext, tmp_dir, max_waves=2)
            d_ext, open_ids = _make_decision_file(tmp_dir, "d_ext.json", "PROCEED_FIX", 1, "FP3")
            res_ext = coherence_loop.record_wave(
                st_ext, 1, l1, d_ext, 0, defer_args=[f"{open_ids[0]}:missing_external_tool"]
            )
            self.assertEqual(res_ext["status"], "BLOCKED_EXTERNAL")

            st_max = tmp_dir / "st_max.json"
            coherence_loop.init_loop_state(st_max, tmp_dir, max_waves=1)
            self.assertEqual(coherence_loop.record_wave(st_max, 1, l1, d_fix1, 1)["status"], "MAX_WAVES_HALT")

            st_fail = tmp_dir / "st_fail.json"
            coherence_loop.init_loop_state(st_fail, tmp_dir, max_waves=2)
            d_forged, _ = _make_decision_file(tmp_dir, "d_forged.json", "AIRTIGHT_HALT", 0, "FP1", cert_ok=False)
            self.assertEqual(coherence_loop.record_wave(st_fail, 1, l1, d_forged, 0)["status"], "FAILED_GATE")


if __name__ == "__main__":
    unittest.main()
