---
name: coherence-loop
description: Iteratively runs coherence-bake audit waves and applies bounded local fixes until the repository converges on a zero-mutation AIRTIGHT_HALT receipt or hits a fail-closed halt condition. Use when hardening a codebase end-to-end across multiple audit-and-fix waves until clean. Do not use for trivial single-line cosmetic edits or greenfield prototyping.
---

# Fixed-Point Iterative Coherence Loop (`coherence-loop`)

Executes repeated single-wave `coherence-bake` audits and local remediations under `scripts/coherence_loop.py` until a clean zero-edit confirmation wave verifies zero remaining findings.

## 1. Fixed-Point Convergence Contract

- **Clean Halt (`CONVERGED_CLEAN`)**: Allowed only when `coherence_bake_gate.py` returns `AIRTIGHT_HALT`, `files_modified == 0`, `test_failures == 0`, `ast_contract_gaps == 0`, `z3_status == "SAT"`, `z3_unconstrained_count == 0`, and `certificate_sha256` matches.
- **Retry Safety (`RETRY_AUDIT`)**: `INCOMPLETE_AUDIT_RETRY` never advances `wave` or poisons ledger history and fails closed to `FAILED_GATE` once `consecutive_incomplete_retries > max_incomplete_retries` (default `2`).
- **External vs. Cycle Guards**: Valid `--defer <id:reason>` (`out_of_repo`, `missing_external_credential`, `missing_external_tool`, `high_brc_deny`) is checked before oscillation detection when `files_modified == 0` and must cover `100%` of open findings; period-k ledger cycles, repeated non-zero-edit fingerprints, or `wave >= max_waves` (`1..5`) halt deterministically.

## 2. Iterative Audit-and-Fix Loop

1. **Initialize State**: Choose a `scratch/` state path outside repository git tracking (never inside `.agents/` or git-tracked folders) and initialize via `run_command`:
   ```powershell
   python .agents/skills/coherence-loop/scripts/coherence_loop.py init --state <scratch_dir>/coherence_loop_state.json --repo-root <repo_root> [--scope <subpath>] --max-waves 5
   ```
2. **Run Audit Wave `w`**: Execute `coherence-bake` Phases 1–4 (`structural_graph_polyfill.py`, `--build-ledger` into `<scratch_dir>/pre_ledger_w.json`, `--audit-repo`, `logical_z3_polyfill.py`). On the clean confirmation check, generate `wave_history` before gating:
   ```powershell
   python .agents/skills/coherence-loop/scripts/coherence_loop.py export-wave-history --state <scratch_dir>/coherence_loop_state.json --append-clean-wave <w>
   ```
3. **Gate & Triage**: Run `coherence_bake_gate.py` to emit `decision_w.json`. If `PROCEED_FIX`, partition `verified_findings` into locally fixable items versus external blockers; halt on `High` BRC actions or external blockers without local workarounds.
4. **Fix Locally Fixable Findings (When Present)**: Apply minimal fixes via Agentic TDD and Stage 4 verification, run the project test suite, rebuild `<scratch_dir>/post_ledger_w.json` (`--build-ledger`), and record the wave:
   ```powershell
   python .agents/skills/coherence-loop/scripts/coherence_loop.py record-wave --state <scratch_dir>/coherence_loop_state.json --wave <w> --pre-ledger <scratch_dir>/pre_ledger_w.json --ledger <scratch_dir>/post_ledger_w.json --decision <scratch_dir>/decision_w.json --files-modified <n> [--test-failures <k>] [--defer <id:reason>]
   ```
5. **Transition**: Repeat Step 2 on `NEXT_WAVE` or `RETRY_AUDIT` (fixing missing manifest coverage first); halt immediately on `HALT_CLEAN`, `HALT_OSCILLATION`, `HALT_EXTERNAL_BLOCKER`, `HALT_MAX_WAVES`, or `HALT_FAILED_GATE`, returning final `status` and `final_certificate_sha256` (or residual blockers/diff).

## 3. Quarantined Edge Cases

Read companion [coherence-loop-edge-cases.md](./coherence-loop-edge-cases.md) via `view_file` whenever `record-wave` returns `FAILED_GATE`, `OSCILLATION_HALT`, or `BLOCKED_EXTERNAL`.
