---
name: technical-debate
description: Automates a rigorous adversarial review to vet a technical proposition or arbitrate a consensus deadlock (Stage 2 Idea Vetting). Use for Tier 2 architectural propositions, major config changes, or deadlock arbitration. Do not use for Tier 0/1 bounded tasks or routine code diff reviews.
---

# Technical Debate Workflow (Stage 2 Idea Vetting)

When this skill triggers to vet a technical proposition or configuration change, execute the canonical Map-Reduce debate engine. This skill auto-triggers upstream of `design-validate`: no `implementation_plan.md` may be written until it returns `[GLOBAL VERDICT: PROCEED]`.

## 1. Context Scoping & Pre-Flight

- **Triviality Fast-Path**: Evaluate if the proposition is purely cosmetic, non-functional, or trivial. If so, bypass the debate, log a 'Triviality Exemption', and proceed.
- **Workflow Delegation**: You MUST immediately read the sibling canonical debate skill at `.opencode/skills/debate/SKILL.md` (or `~/.config/opencode/skills/debate/SKILL.md`) and follow it exactly.
- **Execution**: You act as the sole Parent Orchestrator for the entire flattened topology — there are no Sub-Orchestrators. Execute Phase 1 (Dynamic Ontology Discovery), spawn each shard's Proponent and Critic directly in parallel via `subagent` (omit `sessionID` for fresh isolation) for Phase 2 (Concurrent Map-Reduce Debate), and run the Phase 3 Deterministic Empirical Survival Gate before any verdict.

## 2. Adjudication & Scratchpad Synthesis

- Once the map-reduce waves complete, execute Phase 4 (Ephemeral Scratchpad Synthesis): synthesize the surviving arguments directly from the consolidated survivors file at `<scratchpad>\debate\<session-id>\survivors.md`.
- **Blind Argument Anonymization (`arXiv:2510.07517`):** Ensure retrieved shard arguments use neutral `Claim_A` / `Claim_B` envelopes (`{claim_id, empirical_gate_command, exit_code, file_and_line_evidence}`) stripped of `Proponent` / `Critic` role headers so the Hostile Adjudicator evaluates empirical proof rather than persona framing.
- Spawn the Phase 5 Hostile Adjudicator to attack the surviving consensus and emit a `<RUBRIC_SCORE>` JSON block (`"stage"`, `"role"`, `"verdict"`, and `"criteria"` items with `"id"`, `"evidence"`, `"score"`) (`stage: 2`, `0..3` BARS with `"evidence"` before `"score"`) plus the terminal line — `[GLOBAL VERDICT: PROCEED]` (with panel parity `[VERDICT: APPROVE]`) or `[GLOBAL VERDICT: REJECT]` with its one-paragraph causal justification (and `<REJECTION_EVIDENCE>` whenever `REJECT`).
- You MUST explicitly present the retrieved empirical causal chain and the final verdict to the user.
- **Strict Gate**: Do NOT proceed to write an implementation plan (validated at Stage 3, `design-validate`) until this Stage 2 verdict is `[GLOBAL VERDICT: PROCEED]`. On `[GLOBAL VERDICT: REJECT]`, halt and yield the proposition plus empirical dissent to the user.

## 3. Consensus-Loop Arbitration

Per `.opencode/rules/consensus.md`, a Stage 4 consensus loop that hits its round cap (max 5) or trips stagnation detection (two consecutive rounds with materially identical objections) escalates here. Feed the deadlocked committee's final objections and the disputed artifact into Phase 1 as the proposition under debate. The Hostile Adjudicator's verdict is terminal: it ends the arbitration with no further rounds, and the committee inherits its `[GLOBAL VERDICT: PROCEED]` or `[GLOBAL VERDICT: REJECT]` ruling.
