---
name: design-validate
description: Automatically triggers the Stage 3 design validation workflow to audit implementation_plan.md and architecture artifacts before code generation. Use when a non-trivial design artifact is drafted. Do not use for Tier 0 trivial tasks or post-implementation Stage 4 code diffs.
---

# Design Validation Workflow (Stage 3)

When the user finalizes a draft of an implementation plan, design document, or architecture artifact, you must execute the canonical Map-Reduce debate engine to rigorously validate the artifact before any code is written.

## 1. Context Scoping & Pre-Flight

- **Triviality Fast-Path:** If the proposed change is purely cosmetic or non-functional, you may bypass this validation.
- **Workflow Delegation:** You MUST immediately read the canonical debate skill instructions at `.opencode/skills/debate/SKILL.md` (or `~/.config/opencode/skills/debate/SKILL.md`).
- **Execution:** You act as the sole Parent Orchestrator for the entire flattened topology — there are no Sub-Orchestrators. Execute Phase 1 (Dynamic Ontology Discovery), spawn each shard's Proponent and Critic (or the 4 `stage3-design-reviewer` specialists) in parallel via `subagent` (omit `sessionID` for fresh isolation) and await them via `<background-result kind="subagent">` (Zero Shared Context), and run the Phase 3 Deterministic Empirical Survival Gate before any verdict counts.
- **Gate Semantics:** This gate is governed by the debate engine, not a multi-round committee loop: the Hostile Adjudicator's single terminal verdict decides it, so deadlocks are structurally impossible here. The `[VERDICT: ...]` grammar of `.opencode/rules/consensus.md` still applies to every verdict emitted inside the debate.
- **Target Artifacts:** The debate rigorously audits the proposed `implementation_plan.md` (or equivalent artifact).

## 2. Adjudication & Scratchpad Synthesis

- Once the map-reduce waves complete, execute Phase 4 (Ephemeral Scratchpad Synthesis): synthesize the surviving arguments directly from the consolidated survivors file at `<scratchpad>\debate\<session-id>\survivors.md`.
- Spawn the Phase 5 Hostile Adjudicator to attack the surviving consensus and emit a `<RUBRIC_SCORE>` JSON block (`"stage"`, `"role"`, `"verdict"`, and `"criteria"` items with `"id"`, `"evidence"`, `"score"`) (`stage: 3`, `0..3` BARS with `"evidence"` before `"score"`, `min_score >= 2`, and `total_score >= threshold` on `PROCEED`, verified by `rubric_grade_gate.py` and `ag_guard.py`) plus the terminal line — `[GLOBAL VERDICT: PROCEED]` or `[GLOBAL VERDICT: REJECT]` with its one-paragraph causal justification (and a `<REJECTION_EVIDENCE>` block with `FILE_AND_LINE`, `REPRODUCIBLE_CHECK`, and `FALSIFIABLE_FIX` whenever the verdict is `REJECT`).
- You MUST explicitly present the retrieved empirical causal chain and the final verdict to the user.
- **Vote-Tally Blindness (`arXiv:2509.23055`):** Stage 3 executes as a single-pass `debate` (anonymized `Claim_A`/`Claim_B` shards without exposing peer identities or stance counts) before Hostile Adjudication, preventing conformity cascades and sycophantic convergence.
- **Stage 3 Consensus Receipt (`ag_guard.py` Premature Execution Lock):** Upon `[GLOBAL VERDICT: PROCEED]` (with valid `<RUBRIC_SCORE>`), write a non-empty consensus receipt to `scratch/stage3_<topic>.md` or `scratch/stage3_<topic>.json` before concluding Stage 3 and handing off for user review or Stage 4 execution.
- **Strict Gate:** Do NOT proceed to write code (Stage 4, `iterative-implement`) until this single-pass Stage 3 gate emits `[GLOBAL VERDICT: PROCEED]`. On `[GLOBAL VERDICT: REJECT]`, halt and yield the plan plus `<REJECTION_EVIDENCE>` summary to the user without looping.
