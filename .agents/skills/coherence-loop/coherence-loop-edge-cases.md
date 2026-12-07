# Edge Cases & Heuristics: coherence-loop

- **External vs. Approval-Prompt Triage**: Reserve `--defer <id:reason>` strictly for `out_of_repo`, `missing_external_credential`, `missing_external_tool`, and `high_brc_deny`; never classify repo-local confirmation prompts as external blockers.
- **Two-Step Clean Confirmation**: Whenever Wave `w` modifies files (`files_modified > 0`), you MUST execute Wave `w + 1` as a zero-edit audit pass before `record-wave` will accept `CONVERGED_CLEAN`.
- **Pre-Gate Wave History Export**: Always invoke `export-wave-history --append-clean-wave <w>` before running `coherence_bake_gate.py` on a clean pass so `exhaustiveness_manifest.wave_history` stays synchronized without circular writes.
- **Authoritative Multi-Wave Baseline**: Keep loop state JSON strictly in `scratch/` outside `--build-ledger` coverage; for `wave >= 2`, `record-wave` treats the prior wave's recorded ledger hash as authoritative.
- **Incomplete Audit Retry Discipline**: Never bump `wave` or alter source files while resolving `INCOMPLETE_AUDIT_RETRY`; rebuild the complete coverage ledger and retry up to `max_incomplete_retries`.
- **Oscillation & Stagnation Escape**: On `OSCILLATION_HALT`, inspect the last two waves' diffs and `wave_fingerprint` instead of re-applying reverted edits, and escalate conflicting constraints to the user.
