"""Deterministic bounded fixed-point convergence controller for coherence-loop.

Maintains atomic per-run wave state in scratch JSON, enforces Z3-verified
fixed-point termination invariants, detects period-k ledger cycles and
AST/Z3 stagnation, bounds incomplete audit retries, and validates external
blockers and gate certificates. Pure Python 3.11+ stdlib (`python -S` safe).

Usage:
    python coherence_loop.py init --state <p> --repo-root <d> [--scope <s>]
    python coherence_loop.py record-wave --state <p> --wave <n> --ledger <l> --decision <d> --files-modified <k>
    python coherence_loop.py export-wave-history --state <p> [--append-clean-wave <n>]
    python coherence_loop.py status --state <p>
    python coherence_loop.py --self-test
"""
import argparse
import hashlib
import json
import os
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

SCHEMA_VERSION = 1
MAX_WAVES_LIMIT = 5
DEFAULT_INCOMPLETE_RETRIES = 2
VALID_STATES = frozenset(
    {
        "RUNNING",
        "CONVERGED_CLEAN",
        "OSCILLATION_HALT",
        "MAX_WAVES_HALT",
        "BLOCKED_EXTERNAL",
        "FAILED_GATE",
    }
)
VALID_DECISION_STATUSES = frozenset(
    {"AIRTIGHT_HALT", "PROCEED_FIX", "INCOMPLETE_AUDIT_RETRY"}
)
ALLOWED_DEFER_REASONS = frozenset(
    {
        "out_of_repo",
        "missing_external_credential",
        "missing_external_tool",
        "high_brc_deny",
    }
)


def _read_json(path: Path) -> Dict[str, Any]:
    """Read and parse a UTF-8 JSON object file."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return data


def _write_atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    """Write JSON atomically using UTF-8 no-BOM and LF newlines on Windows/POSIX."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(payload, indent=2, sort_keys=False) + "\n").replace("\r\n", "\n")
    data = raw.encode("utf-8")
    tmp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            dir=str(path.parent),
            prefix=".cl_",
            suffix=".tmp",
            mode="wb",
            delete=False,
        ) as handle:
            tmp_name = handle.name
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        if tmp_name and os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def compute_ledger_sha256(ledger_obj: Mapping[str, Any]) -> str:
    """Compute canonical SHA-256 hex digest over sorted {path: sha256} entries."""
    raw_map = ledger_obj.get("file_coverage_ledger", ledger_obj)
    if not isinstance(raw_map, Mapping):
        raise ValueError("Invalid file_coverage_ledger mapping")
    normalized: Dict[str, str] = {}
    for rel_path, entry in sorted(raw_map.items()):
        digest = entry.get("sha256", "") if isinstance(entry, Mapping) else str(entry)
        normalized[str(rel_path)] = str(digest)
    blob = json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _extract_finding_signatures(decision: Mapping[str, Any]) -> List[str]:
    """Return sorted unique `category|file_and_line|id` finding signatures."""
    raw = decision.get("verified_findings", [])
    if not isinstance(raw, list):
        return []
    sigs = set()
    for item in raw:
        if isinstance(item, Mapping):
            sig = f"{item.get('category', '')}|{item.get('file_and_line', '')}|{item.get('id', '')}"
            sigs.add(sig)
    return sorted(sigs)


def _compute_wave_fingerprint(signatures: Sequence[str], decision: Mapping[str, Any]) -> str:
    """Hash findings plus AST/Z3 counts to detect non-list stagnation."""
    payload = json.dumps(
        {
            "finding_signatures": list(signatures),
            "ast_contract_gaps": int(decision.get("ast_contract_gaps", 0)),
            "z3_status": str(decision.get("z3_status", "")),
            "z3_unconstrained_count": int(decision.get("z3_unconstrained_count", 0)),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _expected_certificate_sha256(decision: Mapping[str, Any]) -> str:
    """Recompute canonical SHA-256 certificate matching coherence_bake_gate."""
    payload = json.dumps(
        {
            "status": str(decision.get("status", "")),
            "ast_contract_gaps": int(decision.get("ast_contract_gaps", 0)),
            "z3_status": str(decision.get("z3_status", "")),
            "z3_unconstrained_count": int(decision.get("z3_unconstrained_count", 0)),
            "exhaustiveness_status": str(decision.get("exhaustiveness_status", "")),
            "verified_findings": decision.get("verified_findings", []),
            "rejected_count": int(decision.get("rejected_speculative_count", 0)),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _parse_one_deferral(raw: str, open_ids: set[str]) -> Dict[str, str]:
    """Parse and validate a single `--defer <id:reason>` entry."""
    if ":" not in raw:
        raise ValueError(f"Invalid --defer syntax {raw!r}; expected <id:reason>")
    fid, reason = raw.rsplit(":", 1)
    if not fid or reason not in ALLOWED_DEFER_REASONS:
        raise ValueError(f"Disallowed external deferral reason {reason!r} for {fid!r}")
    if fid not in open_ids:
        raise ValueError(f"Deferred finding ID {fid!r} not in open verified_findings")
    return {"id": fid, "reason": reason}


def _parse_deferrals(
    defer_args: Sequence[str],
    open_ids: set[str],
    decision_status: str,
) -> List[Dict[str, str]]:
    """Validate `--defer <id:reason>` entries strictly against open findings."""
    if defer_args and decision_status != "PROCEED_FIX":
        raise ValueError("--defer is valid only when decision status is PROCEED_FIX")
    return [_parse_one_deferral(raw, open_ids) for raw in defer_args]


def _check_metadata_match(
    state: Mapping[str, Any],
    repo_root: Optional[str],
    scope: Optional[str],
) -> None:
    """Verify optional --repo-root and --scope flags match persisted state."""
    if repo_root is not None:
        resolved = str(Path(repo_root).resolve())
        if resolved != str(state.get("repo_root", "")):
            raise ValueError("repo_root does not match persisted loop state")
    if scope is not None and scope.strip("/") != str(state.get("scope", "")):
        raise ValueError("scope does not match persisted loop state")


def _validate_record_inputs(
    state: Mapping[str, Any],
    wave: int,
    files_modified: int,
    test_failures: int,
    decision: Mapping[str, Any],
    repo_root: Optional[str],
    scope: Optional[str],
) -> str:
    """Validate loop state, counters, status whitelist, and metadata parity."""
    status = str(state.get("status", ""))
    if status not in VALID_STATES or status != "RUNNING":
        raise ValueError(f"Cannot record wave while state status is {status!r}")
    expected_wave = int(state.get("current_wave", 0)) + 1
    if wave != expected_wave:
        raise ValueError(f"Expected wave {expected_wave}, got {wave}")
    if files_modified < 0 or test_failures < 0:
        raise ValueError("files_modified and test_failures must be non-negative")
    d_status = str(decision.get("status", ""))
    if d_status not in VALID_DECISION_STATUSES:
        raise ValueError(f"Unsupported decision status {d_status!r}")
    _check_metadata_match(state, repo_root, scope)
    return d_status


def init_loop_state(
    state_path: Path,
    repo_root: Path,
    scope: str = "",
    max_waves: int = MAX_WAVES_LIMIT,
    max_incomplete_retries: int = DEFAULT_INCOMPLETE_RETRIES,
    run_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Initialize bounded loop state atomically."""
    if not (1 <= max_waves <= MAX_WAVES_LIMIT):
        raise ValueError(f"max_waves must be in 1..{MAX_WAVES_LIMIT}")
    if max_incomplete_retries < 0:
        raise ValueError("max_incomplete_retries must be >= 0")
    payload: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id or uuid.uuid4().hex[:12],
        "repo_root": str(repo_root.resolve()),
        "scope": scope.strip("/"),
        "max_waves": max_waves,
        "max_incomplete_retries": max_incomplete_retries,
        "status": "RUNNING",
        "current_wave": 0,
        "consecutive_incomplete_retries": 0,
        "seen_ledger_hashes": [],
        "waves": [],
        "deferred_external": [],
        "final_certificate_sha256": "",
    }
    _write_atomic_json(state_path, payload)
    return payload


def _fail_gate(
    state: Dict[str, Any],
    state_path: Path,
    reason: str,
    wave_record: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Persist FAILED_GATE terminal status and return transition summary."""
    if wave_record is not None:
        state["waves"].append(wave_record)
    state["status"] = "FAILED_GATE"
    _write_atomic_json(state_path, state)
    return {
        "status": "FAILED_GATE",
        "action": "HALT_FAILED_GATE",
        "reason": reason,
        "current_wave": state["current_wave"],
    }


def _handle_incomplete_retry(state: Dict[str, Any], state_path: Path, wave: int) -> Dict[str, Any]:
    """Track incomplete audit retries without advancing current_wave or ledger history."""
    retries = int(state.get("consecutive_incomplete_retries", 0)) + 1
    state["consecutive_incomplete_retries"] = retries
    max_retries = int(state.get("max_incomplete_retries", DEFAULT_INCOMPLETE_RETRIES))
    if retries > max_retries:
        return _fail_gate(state, state_path, "max_incomplete_retries_exceeded")
    _write_atomic_json(state_path, state)
    return {
        "status": "RUNNING",
        "action": "RETRY_AUDIT",
        "wave": wave,
        "consecutive_incomplete_retries": retries,
    }


def _prev_wave_hash(state: Mapping[str, Any], wave: int) -> Optional[str]:
    """Return previous wave's recorded ledger SHA-256 on wave >= 2."""
    waves = state["waves"]
    if wave >= 2 and waves:
        return str(waves[-1]["ledger_sha256"])
    return None


def _check_ledger_delta_mismatch(
    state: Mapping[str, Any],
    wave: int,
    files_modified: int,
    ledger_hash: str,
    pre_ledger_hash: Optional[str],
) -> Optional[str]:
    """Verify files_modified == 0 aligns with baseline ledger hash."""
    prev_hash = _prev_wave_hash(state, wave)
    if prev_hash and pre_ledger_hash and pre_ledger_hash != prev_hash:
        return "pre_ledger_mismatch_with_prior_wave"
    baseline = prev_hash or pre_ledger_hash
    if files_modified == 0 and baseline not in (None, "", ledger_hash):
        return "ledger_changed_with_zero_files_modified"
    return None


def _airtight_ok(files_modified: int, test_failures: int, decision: Mapping[str, Any]) -> bool:
    """Return True if runtime counts, Z3 proof, and expected certificate all validate."""
    checks = (
        files_modified == 0,
        test_failures == 0,
        int(decision.get("ast_contract_gaps", -1)) == 0,
        int(decision.get("z3_unconstrained_count", -1)) == 0,
        len(decision.get("verified_findings", [])) == 0,
        str(decision.get("z3_status", "")) == "SAT",
        str(decision.get("exhaustiveness_status", "")) == "ok",
        str(decision.get("certificate_sha256", "")) == _expected_certificate_sha256(decision),
    )
    return all(checks)


def _make_wave_record(
    wave: int,
    files_modified: int,
    findings_count: int,
    test_failures: int,
    ledger_hash: str,
    wave_fp: str,
) -> Dict[str, Any]:
    """Construct canonical wave summary dictionary."""
    return {
        "wave": wave,
        "files_modified": files_modified,
        "findings_count": findings_count,
        "test_failures": test_failures,
        "ledger_sha256": ledger_hash,
        "wave_fingerprint": wave_fp,
    }


def _handle_airtight(
    state: Dict[str, Any],
    state_path: Path,
    wave_rec: Dict[str, Any],
    decision: Mapping[str, Any],
) -> Dict[str, Any]:
    """Handle AIRTIGHT_HALT -> CONVERGED_CLEAN or fail closed to FAILED_GATE."""
    if not _airtight_ok(wave_rec["files_modified"], wave_rec["test_failures"], decision):
        return _fail_gate(state, state_path, "airtight_preconditions_unmet", wave_rec)
    cert = str(decision["certificate_sha256"])
    state["waves"].append(wave_rec)
    state["seen_ledger_hashes"].append(wave_rec["ledger_sha256"])
    state["current_wave"] = wave_rec["wave"]
    state["status"] = "CONVERGED_CLEAN"
    state["final_certificate_sha256"] = cert
    _write_atomic_json(state_path, state)
    return {
        "status": "CONVERGED_CLEAN",
        "action": "HALT_CLEAN",
        "wave": wave_rec["wave"],
        "final_certificate_sha256": cert,
    }


def _can_halt_external(
    deferred: Sequence[Mapping[str, str]],
    open_ids: set[str],
    decision: Mapping[str, Any],
) -> bool:
    """Return True if deferrals cleanly account for 100% of open blockers."""
    if not deferred or not open_ids:
        return False
    deferred_ids = {item["id"] for item in deferred}
    surface_gaps = decision.get("surface_gap_details", [])
    gap_cap = len(surface_gaps) if isinstance(surface_gaps, list) else 0
    return all(
        (
            deferred_ids == open_ids,
            str(decision.get("z3_status", "")) == "SAT",
            int(decision.get("z3_unconstrained_count", -1)) == 0,
            int(decision.get("ast_contract_gaps", 0)) <= gap_cap,
        )
    )


def _handle_zero_progress(
    state: Dict[str, Any],
    state_path: Path,
    wave_rec: Dict[str, Any],
    deferred: Sequence[Dict[str, str]],
    open_ids: set[str],
    decision: Mapping[str, Any],
) -> Dict[str, Any]:
    """Evaluate BLOCKED_EXTERNAL or fail closed when PROCEED_FIX modified 0 files."""
    if not _can_halt_external(deferred, open_ids, decision):
        return _fail_gate(state, state_path, "zero_progress_without_full_deferral", wave_rec)
    wave_num = wave_rec["wave"]
    for item in deferred:
        state["deferred_external"].append({**item, "wave": wave_num})
    state["waves"].append(wave_rec)
    state["seen_ledger_hashes"].append(wave_rec["ledger_sha256"])
    state["current_wave"] = wave_num
    state["status"] = "BLOCKED_EXTERNAL"
    _write_atomic_json(state_path, state)
    return {
        "status": "BLOCKED_EXTERNAL",
        "action": "HALT_EXTERNAL_BLOCKER",
        "wave": wave_num,
        "deferred_external": list(deferred),
    }


def _is_oscillating(state: Mapping[str, Any], ledger_hash: str, wave_fp: str) -> bool:
    """Detect period-k ledger cycles or repeated non-zero-edit wave fingerprints."""
    if ledger_hash in state["seen_ledger_hashes"]:
        return True
    waves = state["waves"]
    if waves and int(waves[-1].get("files_modified", 0)) > 0:
        return str(waves[-1].get("wave_fingerprint", "")) == wave_fp
    return False


def _handle_proceed_fix(
    state: Dict[str, Any],
    state_path: Path,
    wave_rec: Dict[str, Any],
    deferred: Sequence[Dict[str, str]],
    open_ids: set[str],
    decision: Mapping[str, Any],
) -> Dict[str, Any]:
    """Transition on PROCEED_FIX across external blockers, cycles, wave cap, or next wave."""
    if wave_rec["files_modified"] == 0:
        return _handle_zero_progress(state, state_path, wave_rec, deferred, open_ids, decision)
    ledger_hash = wave_rec["ledger_sha256"]
    wave_num = wave_rec["wave"]
    if _is_oscillating(state, ledger_hash, wave_rec["wave_fingerprint"]):
        status, action = "OSCILLATION_HALT", "HALT_OSCILLATION"
    elif wave_num >= int(state["max_waves"]):
        status, action = "MAX_WAVES_HALT", "HALT_MAX_WAVES"
    else:
        status, action = "RUNNING", "NEXT_WAVE"
    state["waves"].append(wave_rec)
    state["seen_ledger_hashes"].append(ledger_hash)
    state["current_wave"] = wave_num
    state["status"] = status
    _write_atomic_json(state_path, state)
    out: Dict[str, Any] = {"status": status, "action": action, "wave": wave_num}
    if action == "NEXT_WAVE":
        out["next_wave"] = wave_num + 1
    return out


def record_wave(
    state_path: Path,
    wave: int,
    ledger_path: Path,
    decision_path: Path,
    files_modified: int,
    pre_ledger_path: Optional[Path] = None,
    repo_root: Optional[str] = None,
    scope: Optional[str] = None,
    test_failures: int = 0,
    defer_args: Sequence[str] = (),
) -> Dict[str, Any]:
    """Record one coherence-bake wave and return deterministic next action."""
    state = _read_json(state_path)
    decision = _read_json(decision_path)
    d_status = _validate_record_inputs(state, wave, files_modified, test_failures, decision, repo_root, scope)
    verified = decision.get("verified_findings", [])
    open_ids = {str(f["id"]) for f in verified if isinstance(f, Mapping) and "id" in f}
    deferred = _parse_deferrals(defer_args, open_ids, d_status)

    if d_status == "INCOMPLETE_AUDIT_RETRY":
        return _handle_incomplete_retry(state, state_path, wave)

    state["consecutive_incomplete_retries"] = 0
    ledger_hash = compute_ledger_sha256(_read_json(ledger_path))
    pre_hash = compute_ledger_sha256(_read_json(pre_ledger_path)) if pre_ledger_path else None
    delta_err = _check_ledger_delta_mismatch(state, wave, files_modified, ledger_hash, pre_hash)
    sigs = _extract_finding_signatures(decision)
    wave_rec = _make_wave_record(
        wave, files_modified, len(verified), test_failures, ledger_hash, _compute_wave_fingerprint(sigs, decision)
    )
    if delta_err is not None:
        return _fail_gate(state, state_path, delta_err, wave_rec)
    if d_status == "AIRTIGHT_HALT":
        return _handle_airtight(state, state_path, wave_rec, decision)
    return _handle_proceed_fix(state, state_path, wave_rec, deferred, open_ids, decision)


def export_wave_history(state_path: Path, append_clean_wave: Optional[int] = None) -> List[Dict[str, int]]:
    """Export wave_history formatted for coherence_bake_gate exhaustiveness_manifest."""
    state = _read_json(state_path)
    history = [
        {
            "wave": int(item["wave"]),
            "files_modified": int(item["files_modified"]),
            "findings_count": int(item["findings_count"]),
        }
        for item in state.get("waves", [])
    ]
    if append_clean_wave is not None:
        history.append({"wave": int(append_clean_wave), "files_modified": 0, "findings_count": 0})
    return history


def _st_cert(dec: Dict[str, Any]) -> Dict[str, Any]:
    """Attach canonical certificate_sha256 to a synthetic self-test decision."""
    dec["certificate_sha256"] = _expected_certificate_sha256(dec)
    return dec


def _st_write(path: Path, data: Mapping[str, Any]) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _st_ledger(root: Path, name: str, digest_char: str) -> Path:
    return _st_write(root / name, {"file_coverage_ledger": {"a.py": {"sha256": digest_char * 64}}})


def _st_dec(
    status: str,
    findings: Optional[List[Dict[str, Any]]] = None,
    ast_gaps: int = 0,
    exh: str = "ok",
) -> Dict[str, Any]:
    v = findings or []
    return _st_cert(
        {
            "status": status,
            "ast_contract_gaps": ast_gaps,
            "surface_gap_details": [],
            "z3_status": "SAT",
            "z3_unconstrained_count": 0,
            "exhaustiveness_status": exh,
            "verified_findings_count": len(v),
            "rejected_speculative_count": 0,
            "verified_findings": v,
        }
    )


def _assert_clean_and_retry_cases(tmp: Path) -> None:
    """Self-test W1->W2 clean convergence, stale retry, and forged cert."""
    st = tmp / "st1.json"
    init_loop_state(st, tmp)
    l0, l1, stale = _st_ledger(tmp, "l0.json", "0"), _st_ledger(tmp, "l1.json", "1"), _st_ledger(tmp, "ls.json", "9")
    f1 = [{"id": "F-1", "category": "SYSTEM_DESIGN", "file_and_line": "a.py:1-2"}]
    d1 = _st_write(tmp / "d1.json", _st_dec("PROCEED_FIX", findings=f1))
    assert record_wave(st, 1, l1, d1, 1, pre_ledger_path=l0)["action"] == "NEXT_WAVE"
    di = _st_write(tmp / "di.json", _st_dec("INCOMPLETE_AUDIT_RETRY", exh="stale_ledger"))
    assert record_wave(st, 2, stale, di, 0)["action"] == "RETRY_AUDIT"
    assert len(export_wave_history(st, append_clean_wave=2)) == 2
    dc = _st_write(tmp / "dc.json", _st_dec("AIRTIGHT_HALT"))
    assert record_wave(st, 2, l1, dc, 0)["status"] == "CONVERGED_CLEAN"
    st_bad = tmp / "st_bad.json"
    init_loop_state(st_bad, tmp)
    bad = _st_dec("AIRTIGHT_HALT")
    bad["certificate_sha256"] = "0" * 64
    assert record_wave(st_bad, 1, l1, _st_write(tmp / "dbad.json", bad), 0)["status"] == "FAILED_GATE"


def _assert_blocker_cycle_and_cap_cases(tmp: Path) -> None:
    """Self-test Wave 2 external blocker, A->B->A cycle, and wave cap."""
    l1, l2 = _st_ledger(tmp, "bl1.json", "a"), _st_ledger(tmp, "bl2.json", "b")
    d1 = _st_write(
        tmp / "bd1.json",
        _st_dec("PROCEED_FIX", findings=[{"id": "F-1", "category": "OPT", "file_and_line": "a.py:1"}]),
    )
    d2 = _st_write(
        tmp / "bd2.json",
        _st_dec("PROCEED_FIX", findings=[{"id": "EXT-1", "category": "OPT", "file_and_line": "a.py:2"}]),
    )
    sb = tmp / "stb.json"
    init_loop_state(sb, tmp)
    assert record_wave(sb, 1, l1, d1, 1)["action"] == "NEXT_WAVE"
    assert record_wave(sb, 2, l1, d2, 0, defer_args=["EXT-1:missing_external_tool"])["status"] == "BLOCKED_EXTERNAL"
    sc = tmp / "stc.json"
    init_loop_state(sc, tmp, max_waves=3)
    assert record_wave(sc, 1, l1, d1, 1)["action"] == "NEXT_WAVE"
    assert record_wave(sc, 2, l2, d2, 1)["action"] == "NEXT_WAVE"
    assert record_wave(sc, 3, l1, d1, 1)["status"] == "OSCILLATION_HALT"
    sm = tmp / "stm.json"
    init_loop_state(sm, tmp, max_waves=1)
    assert record_wave(sm, 1, l1, d1, 1)["status"] == "MAX_WAVES_HALT"


def run_self_test() -> int:
    """Execute self-contained deterministic state-machine verification."""
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        _assert_clean_and_retry_cases(tmp)
        _assert_blocker_cycle_and_cap_cases(tmp)
    print("SELF_TEST_OK: coherence_loop verified all transitions.")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    """Construct CLI parser for coherence_loop."""
    p = argparse.ArgumentParser(description="Bounded fixed-point controller for coherence-loop")
    p.add_argument("--self-test", action="store_true", help="Run built-in verification suite")
    sub = p.add_subparsers(dest="cmd")

    p_init = sub.add_parser("init", help="Initialize loop state JSON")
    p_init.add_argument("--state", required=True)
    p_init.add_argument("--repo-root", required=True)
    p_init.add_argument("--scope", default="")
    p_init.add_argument("--max-waves", type=int, default=MAX_WAVES_LIMIT)
    p_init.add_argument("--max-incomplete-retries", type=int, default=DEFAULT_INCOMPLETE_RETRIES)
    p_init.add_argument("--run-id", default=None)

    p_rec = sub.add_parser("record-wave", help="Record wave outcome and compute next action")
    p_rec.add_argument("--state", required=True)
    p_rec.add_argument("--wave", type=int, required=True)
    p_rec.add_argument("--ledger", required=True)
    p_rec.add_argument("--decision", required=True)
    p_rec.add_argument("--files-modified", type=int, required=True)
    p_rec.add_argument("--pre-ledger", default=None)
    p_rec.add_argument("--repo-root", default=None)
    p_rec.add_argument("--scope", default=None)
    p_rec.add_argument("--test-failures", type=int, default=0)
    p_rec.add_argument("--defer", action="append", default=[])

    p_exp = sub.add_parser("export-wave-history", help="Export wave_history JSON")
    p_exp.add_argument("--state", required=True)
    p_exp.add_argument("--append-clean-wave", type=int, default=None)

    p_st = sub.add_parser("status", help="Print persisted loop state JSON")
    p_st.add_argument("--state", required=True)
    return p


def _dispatch_cmd(args: argparse.Namespace) -> Any:
    """Dispatch parsed CLI subcommand to controller handler."""
    if args.cmd == "init":
        return init_loop_state(
            Path(args.state), Path(args.repo_root), args.scope, args.max_waves, args.max_incomplete_retries, args.run_id
        )
    if args.cmd == "record-wave":
        return record_wave(
            Path(args.state),
            args.wave,
            Path(args.ledger),
            Path(args.decision),
            args.files_modified,
            pre_ledger_path=Path(args.pre_ledger) if args.pre_ledger else None,
            repo_root=args.repo_root,
            scope=args.scope,
            test_failures=args.test_failures,
            defer_args=args.defer,
        )
    if args.cmd == "export-wave-history":
        return export_wave_history(Path(args.state), args.append_clean_wave)
    if args.cmd == "status":
        return _read_json(Path(args.state))
    raise ValueError("Specify a subcommand or --self-test")


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point for coherence_loop."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test()
    if not args.cmd:
        parser.print_help()
        return 2
    try:
        result = _dispatch_cmd(args)
    except Exception as exc:
        print(f"ERROR: coherence_loop: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
