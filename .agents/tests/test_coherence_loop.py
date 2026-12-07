"""TDD tests for coherence-loop state controller, CLI, shims, and 3-tree parity."""

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
HC_PATH = REPO_ROOT / "harness_core" / "coherence_loop.py"
AG_SKILL = REPO_ROOT / ".agents" / "skills" / "coherence-loop"
CL_SKILL = REPO_ROOT / ("." + "claude") / "skills" / "coherence-loop"
CX_SKILL = REPO_ROOT / ("." + "codex") / "skills" / "coherence-loop"
CREATOR_GATE = REPO_ROOT / ".agents" / "skills" / "skill-creator" / "scripts" / "skill_creator_gate.py"


def _load_controller():
    spec = importlib.util.spec_from_file_location("coherence_loop", HC_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_ledger(files: dict[str, str]) -> dict[str, Any]:
    return {
        "file_coverage_ledger": {
            rel_path: {"sha256": digest, "status": "CLEAN"}
            for rel_path, digest in sorted(files.items())
        }
    }


def _make_decision(
    status: str = "PROCEED_FIX",
    findings: list[dict[str, Any]] | None = None,
    ast_gaps: int = 0,
    z3_status: str = "SAT",
    z3_unconstrained: int = 0,
    exh_status: str = "ok",
    rejected_count: int = 0,
    surface_gaps: list[str] | None = None,
    tamper_cert: bool = False,
) -> dict[str, Any]:
    verified = findings or []
    payload = json.dumps(
        {
            "status": status,
            "ast_contract_gaps": ast_gaps,
            "z3_status": z3_status,
            "z3_unconstrained_count": z3_unconstrained,
            "exhaustiveness_status": exh_status,
            "verified_findings": verified,
            "rejected_count": rejected_count,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    cert = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    if tamper_cert:
        cert = ("0" if cert[0] != "0" else "1") + cert[1:]
    return {
        "status": status,
        "ast_contract_gaps": ast_gaps,
        "surface_gap_details": surface_gaps or [],
        "z3_status": z3_status,
        "z3_unconstrained_count": z3_unconstrained,
        "exhaustiveness_status": exh_status,
        "verified_findings_count": len(verified),
        "rejected_speculative_count": rejected_count,
        "verified_findings": verified,
        "certificate_sha256": cert,
    }


def _run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    shim = AG_SKILL / "scripts" / "coherence_loop.py"
    return subprocess.run(
        [sys.executable, str(shim), *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=20,
    )


def _write_json(path: Path, data: dict[str, Any]) -> str:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return str(path)


class TestCoherenceLoopController(unittest.TestCase):
    def test_init_bounds_and_atomic_schema(self):
        mod = _load_controller()
        self.assertTrue(hasattr(mod, "record_wave"))
        with tempfile.TemporaryDirectory() as tmp:
            state_p = Path(tmp) / "state.json"
            bad_zero = _run_cli(["init", "--state", str(state_p), "--repo-root", tmp, "--max-waves", "0"])
            self.assertNotEqual(bad_zero.returncode, 0)
            bad_six = _run_cli(["init", "--state", str(state_p), "--repo-root", tmp, "--max-waves", "6"])
            self.assertNotEqual(bad_six.returncode, 0)
            bad_ret = _run_cli(["init", "--state", str(state_p), "--repo-root", tmp, "--max-incomplete-retries", "-1"])
            self.assertNotEqual(bad_ret.returncode, 0)
            ok = _run_cli(["init", "--state", str(state_p), "--repo-root", tmp, "--scope", "src"])
            self.assertEqual(ok.returncode, 0, ok.stderr)
            state = json.loads(state_p.read_text(encoding="utf-8"))
            self.assertEqual(state["status"], "RUNNING")
            self.assertEqual(state["current_wave"], 0)
            self.assertEqual(state["max_waves"], 5)
            for forbidden_key in ("stage", "verdict", "criteria"):
                self.assertNotIn(forbidden_key, state)

    def test_w1_fix_then_w2_converged_clean(self):
        _load_controller()
        with tempfile.TemporaryDirectory() as tmp_s:
            tmp = Path(tmp_s)
            st = tmp / "loop.json"
            self.assertEqual(_run_cli(["init", "--state", str(st), "--repo-root", tmp_s]).returncode, 0)
            l0 = _write_json(tmp / "l0.json", _make_ledger({"a.py": "1" * 64}))
            l1 = _write_json(tmp / "l1.json", _make_ledger({"a.py": "2" * 64}))
            f1 = [{"id": "F-1", "category": "COHERENCE_CONTRACT", "file_and_line": "a.py:1-5"}]
            d1 = _write_json(tmp / "d1.json", _make_decision("PROCEED_FIX", findings=f1))
            r1 = _run_cli(
                ["record-wave", "--state", str(st), "--wave", "1", "--pre-ledger", l0, "--ledger", l1, "--decision", d1, "--files-modified", "1"]
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            out1 = json.loads(r1.stdout)
            self.assertEqual(out1["action"], "NEXT_WAVE")
            self.assertEqual(out1["next_wave"], 2)

            d2_obj = _make_decision("AIRTIGHT_HALT", findings=[])
            d2 = _write_json(tmp / "d2.json", d2_obj)
            r2 = _run_cli(
                ["record-wave", "--state", str(st), "--wave", "2", "--ledger", l1, "--decision", d2, "--files-modified", "0"]
            )
            self.assertEqual(r2.returncode, 0, r2.stderr)
            out2 = json.loads(r2.stdout)
            self.assertEqual(out2["status"], "CONVERGED_CLEAN")
            self.assertEqual(out2["action"], "HALT_CLEAN")
            self.assertEqual(out2["final_certificate_sha256"], d2_obj["certificate_sha256"])

    def test_wave2_incomplete_audit_retry_stale_ledger_and_cap(self):
        _load_controller()
        with tempfile.TemporaryDirectory() as tmp_s:
            tmp = Path(tmp_s)
            st = tmp / "loop.json"
            self.assertEqual(
                _run_cli(["init", "--state", str(st), "--repo-root", tmp_s, "--max-incomplete-retries", "2"]).returncode,
                0,
            )
            l1 = _write_json(tmp / "l1.json", _make_ledger({"a.py": "1" * 64}))
            d1 = _write_json(
                tmp / "d1.json",
                _make_decision("PROCEED_FIX", findings=[{"id": "F-1", "category": "SYSTEM_DESIGN", "file_and_line": "a.py:1-2"}]),
            )
            self.assertEqual(
                _run_cli(["record-wave", "--state", str(st), "--wave", "1", "--ledger", l1, "--decision", d1, "--files-modified", "1"]).returncode,
                0,
            )

            stale = _write_json(tmp / "stale.json", _make_ledger({"a.py": "9" * 64}))
            d_inc = _write_json(tmp / "d_inc.json", _make_decision("INCOMPLETE_AUDIT_RETRY", exh_status="stale_ledger"))
            for expected_retry in (1, 2):
                res = _run_cli(
                    ["record-wave", "--state", str(st), "--wave", "2", "--ledger", stale, "--decision", d_inc, "--files-modified", "0"]
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                payload = json.loads(res.stdout)
                self.assertEqual(payload["status"], "RUNNING")
                self.assertEqual(payload["action"], "RETRY_AUDIT")
                self.assertEqual(payload["consecutive_incomplete_retries"], expected_retry)
            state_mid = json.loads(st.read_text(encoding="utf-8"))
            self.assertEqual(state_mid["current_wave"], 1)
            self.assertEqual(len(state_mid["seen_ledger_hashes"]), 1)

            res3 = _run_cli(
                ["record-wave", "--state", str(st), "--wave", "2", "--ledger", stale, "--decision", d_inc, "--files-modified", "0"]
            )
            self.assertEqual(res3.returncode, 0)
            self.assertEqual(json.loads(res3.stdout)["status"], "FAILED_GATE")

    def test_wave2_blocked_external_reachable_and_colon_id(self):
        _load_controller()
        with tempfile.TemporaryDirectory() as tmp_s:
            tmp = Path(tmp_s)
            st = tmp / "loop.json"
            self.assertEqual(_run_cli(["init", "--state", str(st), "--repo-root", tmp_s]).returncode, 0)
            l1 = _write_json(tmp / "l1.json", _make_ledger({"a.py": "a" * 64}))
            d1 = _write_json(
                tmp / "d1.json",
                _make_decision("PROCEED_FIX", findings=[{"id": "F-1", "category": "OPTIMIZATION", "file_and_line": "a.py:1-2"}]),
            )
            self.assertEqual(
                _run_cli(["record-wave", "--state", str(st), "--wave", "1", "--ledger", l1, "--decision", d1, "--files-modified", "1"]).returncode,
                0,
            )

            d2 = _write_json(
                tmp / "d2.json",
                _make_decision("PROCEED_FIX", findings=[{"id": "EXT:42", "category": "SYSTEM_DESIGN", "file_and_line": "a.py:3-4"}]),
            )
            r2 = _run_cli(
                [
                    "record-wave",
                    "--state",
                    str(st),
                    "--wave",
                    "2",
                    "--ledger",
                    l1,
                    "--decision",
                    d2,
                    "--files-modified",
                    "0",
                    "--defer",
                    "EXT:42:missing_external_credential",
                ]
            )
            self.assertEqual(r2.returncode, 0, r2.stderr)
            out2 = json.loads(r2.stdout)
            self.assertEqual(out2["status"], "BLOCKED_EXTERNAL")
            self.assertEqual(out2["action"], "HALT_EXTERNAL_BLOCKER")

    def test_defer_validation_and_zero_progress_failed_gate(self):
        _load_controller()
        with tempfile.TemporaryDirectory() as tmp_s:
            tmp = Path(tmp_s)
            l1 = _write_json(tmp / "l1.json", _make_ledger({"a.py": "b" * 64}))
            f1 = {"id": "F-1", "category": "COHERENCE_CONTRACT", "file_and_line": "a.py:1-2"}
            f2 = {"id": "F-2", "category": "COHERENCE_CONTRACT", "file_and_line": "a.py:3-4"}

            st_a = tmp / "st_a.json"
            _run_cli(["init", "--state", str(st_a), "--repo-root", tmp_s])
            d_one = _write_json(tmp / "d_one.json", _make_decision("PROCEED_FIX", findings=[f1]))
            self.assertNotEqual(
                _run_cli(
                    ["record-wave", "--state", str(st_a), "--wave", "1", "--ledger", l1, "--decision", d_one, "--files-modified", "0", "--defer", "FAKE:out_of_repo"]
                ).returncode,
                0,
            )
            self.assertNotEqual(
                _run_cli(
                    ["record-wave", "--state", str(st_a), "--wave", "1", "--ledger", l1, "--decision", d_one, "--files-modified", "0", "--defer", "F-1:force_ask"]
                ).returncode,
                0,
            )

            d_clean = _write_json(tmp / "d_clean.json", _make_decision("AIRTIGHT_HALT", findings=[]))
            self.assertNotEqual(
                _run_cli(
                    ["record-wave", "--state", str(st_a), "--wave", "1", "--ledger", l1, "--decision", d_clean, "--files-modified", "0", "--defer", "F-1:out_of_repo"]
                ).returncode,
                0,
            )

            st_b = tmp / "st_b.json"
            _run_cli(["init", "--state", str(st_b), "--repo-root", tmp_s])
            d_two = _write_json(tmp / "d_two.json", _make_decision("PROCEED_FIX", findings=[f1, f2]))
            res_partial = _run_cli(
                ["record-wave", "--state", str(st_b), "--wave", "1", "--ledger", l1, "--decision", d_two, "--files-modified", "0", "--defer", "F-1:out_of_repo"]
            )
            self.assertEqual(res_partial.returncode, 0)
            self.assertEqual(json.loads(res_partial.stdout)["status"], "FAILED_GATE")

            st_c = tmp / "st_c.json"
            _run_cli(["init", "--state", str(st_c), "--repo-root", tmp_s])
            res_zero = _run_cli(
                ["record-wave", "--state", str(st_c), "--wave", "1", "--ledger", l1, "--decision", d_one, "--files-modified", "0"]
            )
            self.assertEqual(res_zero.returncode, 0)
            self.assertEqual(json.loads(res_zero.stdout)["status"], "FAILED_GATE")

    def test_forged_cert_unknown_status_and_ledger_mismatch(self):
        _load_controller()
        with tempfile.TemporaryDirectory() as tmp_s:
            tmp = Path(tmp_s)
            l1 = _write_json(tmp / "l1.json", _make_ledger({"a.py": "1" * 64}))
            l2 = _write_json(tmp / "l2.json", _make_ledger({"a.py": "2" * 64}))

            st_cert = tmp / "st_cert.json"
            _run_cli(["init", "--state", str(st_cert), "--repo-root", tmp_s])
            d_forged = _write_json(tmp / "d_forged.json", _make_decision("AIRTIGHT_HALT", tamper_cert=True))
            res_forged = _run_cli(
                ["record-wave", "--state", str(st_cert), "--wave", "1", "--ledger", l1, "--decision", d_forged, "--files-modified", "0"]
            )
            self.assertEqual(res_forged.returncode, 0)
            self.assertEqual(json.loads(res_forged.stdout)["status"], "FAILED_GATE")

            st_unk = tmp / "st_unk.json"
            _run_cli(["init", "--state", str(st_unk), "--repo-root", tmp_s])
            d_unk = _write_json(tmp / "d_unk.json", _make_decision("MYSTERY_STATE"))
            self.assertNotEqual(
                _run_cli(
                    ["record-wave", "--state", str(st_unk), "--wave", "1", "--ledger", l1, "--decision", d_unk, "--files-modified", "1"]
                ).returncode,
                0,
            )

            st_delta = tmp / "st_delta.json"
            _run_cli(["init", "--state", str(st_delta), "--repo-root", tmp_s])
            d1 = _write_json(
                tmp / "d1.json",
                _make_decision("PROCEED_FIX", findings=[{"id": "F-1", "category": "SYSTEM_DESIGN", "file_and_line": "a.py:1-2"}]),
            )
            _run_cli(["record-wave", "--state", str(st_delta), "--wave", "1", "--ledger", l1, "--decision", d1, "--files-modified", "1"])
            d_halt = _write_json(tmp / "d_halt.json", _make_decision("AIRTIGHT_HALT"))
            res_delta = _run_cli(
                ["record-wave", "--state", str(st_delta), "--wave", "2", "--pre-ledger", l2, "--ledger", l2, "--decision", d_halt, "--files-modified", "0"]
            )
            self.assertEqual(res_delta.returncode, 0)
            self.assertEqual(json.loads(res_delta.stdout)["status"], "FAILED_GATE")

    def test_oscillation_cycle_and_ast_stagnation(self):
        _load_controller()
        with tempfile.TemporaryDirectory() as tmp_s:
            tmp = Path(tmp_s)
            l1 = _write_json(tmp / "l1.json", _make_ledger({"a.py": "1" * 64}))
            l2 = _write_json(tmp / "l2.json", _make_ledger({"a.py": "2" * 64}))
            l3 = _write_json(tmp / "l3.json", _make_ledger({"a.py": "3" * 64}))
            d1 = _write_json(
                tmp / "d1.json",
                _make_decision("PROCEED_FIX", findings=[{"id": "F-1", "category": "SYSTEM_DESIGN", "file_and_line": "a.py:1-2"}]),
            )
            d2 = _write_json(
                tmp / "d2.json",
                _make_decision("PROCEED_FIX", findings=[{"id": "F-2", "category": "SYSTEM_DESIGN", "file_and_line": "a.py:3-4"}]),
            )
            st_cyc = tmp / "st_cyc.json"
            _run_cli(["init", "--state", str(st_cyc), "--repo-root", tmp_s])
            self.assertEqual(_run_cli(["record-wave", "--state", str(st_cyc), "--wave", "1", "--ledger", l1, "--decision", d1, "--files-modified", "1"]).returncode, 0)
            self.assertEqual(_run_cli(["record-wave", "--state", str(st_cyc), "--wave", "2", "--ledger", l2, "--decision", d2, "--files-modified", "1"]).returncode, 0)
            r3 = _run_cli(["record-wave", "--state", str(st_cyc), "--wave", "3", "--ledger", l1, "--decision", d1, "--files-modified", "1"])
            self.assertEqual(r3.returncode, 0)
            self.assertEqual(json.loads(r3.stdout)["status"], "OSCILLATION_HALT")

            st_ast = tmp / "st_ast.json"
            _run_cli(["init", "--state", str(st_ast), "--repo-root", tmp_s])
            d_ast = _write_json(tmp / "d_ast.json", _make_decision("PROCEED_FIX", findings=[], ast_gaps=1))
            self.assertEqual(_run_cli(["record-wave", "--state", str(st_ast), "--wave", "1", "--ledger", l2, "--decision", d_ast, "--files-modified", "1"]).returncode, 0)
            r_stag = _run_cli(["record-wave", "--state", str(st_ast), "--wave", "2", "--ledger", l3, "--decision", d_ast, "--files-modified", "1"])
            self.assertEqual(r_stag.returncode, 0)
            self.assertEqual(json.loads(r_stag.stdout)["status"], "OSCILLATION_HALT")

    def test_max_waves_halt_scope_mismatch_export_and_self_test(self):
        _load_controller()
        with tempfile.TemporaryDirectory() as tmp_s:
            tmp = Path(tmp_s)
            st = tmp / "loop.json"
            _run_cli(["init", "--state", str(st), "--repo-root", tmp_s, "--scope", "pkg", "--max-waves", "2"])
            l1 = _write_json(tmp / "l1.json", _make_ledger({"pkg/a.py": "1" * 64}))
            l2 = _write_json(tmp / "l2.json", _make_ledger({"pkg/a.py": "2" * 64}))
            d1 = _write_json(
                tmp / "d1.json",
                _make_decision("PROCEED_FIX", findings=[{"id": "F-1", "category": "OPTIMIZATION", "file_and_line": "pkg/a.py:1-2"}]),
            )
            bad_scope = _run_cli(
                ["record-wave", "--state", str(st), "--wave", "1", "--ledger", l1, "--decision", d1, "--files-modified", "1", "--scope", "other"]
            )
            self.assertNotEqual(bad_scope.returncode, 0)
            self.assertEqual(_run_cli(["record-wave", "--state", str(st), "--wave", "1", "--ledger", l1, "--decision", d1, "--files-modified", "1", "--scope", "pkg"]).returncode, 0)

            exp = _run_cli(["export-wave-history", "--state", str(st), "--append-clean-wave", "2"])
            self.assertEqual(exp.returncode, 0, exp.stderr)
            hist = json.loads(exp.stdout)
            self.assertEqual(len(hist), 2)
            self.assertEqual(hist[-1], {"wave": 2, "files_modified": 0, "findings_count": 0})

            d2 = _write_json(
                tmp / "d2.json",
                _make_decision("PROCEED_FIX", findings=[{"id": "F-2", "category": "OPTIMIZATION", "file_and_line": "pkg/a.py:3-4"}]),
            )
            r2 = _run_cli(["record-wave", "--state", str(st), "--wave", "2", "--ledger", l2, "--decision", d2, "--files-modified", "1"])
            self.assertEqual(r2.returncode, 0)
            self.assertEqual(json.loads(r2.stdout)["status"], "MAX_WAVES_HALT")

            st_res = _run_cli(["status", "--state", str(st)])
            self.assertEqual(st_res.returncode, 0)
            self.assertEqual(json.loads(st_res.stdout)["status"], "MAX_WAVES_HALT")

        self_res = _run_cli(["--self-test"])
        self.assertEqual(self_res.returncode, 0, self_res.stderr)

    def test_three_tree_skill_shim_parity_and_creator_gate(self):
        ag_shim = (AG_SKILL / "scripts" / "coherence_loop.py").read_bytes()
        ref_shim = (REPO_ROOT / ".agents" / "skills" / "coherence-bake" / "scripts" / "coherence_bake_gate.py").read_bytes()
        self.assertEqual(ag_shim, ref_shim)
        self.assertLessEqual(len(ag_shim.decode("utf-8").splitlines()), 13)

        h2_sets = []
        edge_counts = []
        trees = (
            ("agents", AG_SKILL),
            ("." + "claude", CL_SKILL),
            ("." + "codex", CX_SKILL),
        )
        for harness, s_dir in trees:
            skill_md = s_dir / "SKILL.md"
            edge_md = s_dir / "coherence-loop-edge-cases.md"
            shim_py = s_dir / "scripts" / "coherence_loop.py"
            self.assertTrue(skill_md.is_file(), f"Missing {skill_md}")
            self.assertTrue(edge_md.is_file(), f"Missing {edge_md}")
            self.assertEqual(shim_py.read_bytes(), ag_shim)
            text = skill_md.read_text(encoding="utf-8")
            self.assertLessEqual(len(text.splitlines()), 80)
            self.assertNotIn("disable-slash-command", text)
            h2_sets.append([ln for ln in text.splitlines() if ln.startswith("## ")])
            edge_bullets = [ln for ln in edge_md.read_text(encoding="utf-8").splitlines() if ln.startswith("- ")]
            self.assertEqual(len(edge_bullets), 6)
            edge_counts.append(len(edge_bullets))

            h_arg = "claude" if "claude" in harness else ("codex" if "codex" in harness else "agents")
            audit = subprocess.run(
                [sys.executable, str(CREATOR_GATE), "--audit-skill", str(s_dir), "--harness", h_arg, "--max-skill-lines", "80", "--max-edge-bullets", "10"],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(audit.returncode, 0, f"{h_arg}: {audit.stdout}\n{audit.stderr}")
        self.assertEqual(h2_sets[0], h2_sets[1])
        self.assertEqual(h2_sets[0], h2_sets[2])
        self.assertEqual(len(set(edge_counts)), 1)


if __name__ == "__main__":
    unittest.main()
