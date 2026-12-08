---
name: debate
description: The canonical Level 4 Map-Reduce orchestration engine for harness-nexus executing Concurrent Hierarchical Map-Reduce technical debates with Dynamic Ontology Discovery, Deterministic Empirical Survival, and Ephemeral Scratchpad Synthesis. Use when delegated by technical-debate (Stage 2) or design-validate (Stage 3). Do not invoke for Stage 4 code diffs.
---

# Canonical Debate Engine (Flattened Map-Reduce Orchestration)

This is the central execution engine for all Stage 2 (Idea Vetting, `technical-debate`) and Stage 3 (Design Validation, `design-validate`) workflows. It executes a rigorously sandboxed, adversarial review that proves or kills propositions via the Hostile Adjudicator pattern, replacing multi-round consensus loops at these two gates (the Stage 4 implementation review committee remains a bounded loop governed by `.opencode/rules/consensus.md`). It is also the terminal arbitration mechanism for deadlocked or stagnated consensus loops under that rule.

Before spawning any agents, read `debate-edge-cases.md` (bundled with this skill) for learned failure modes.

## Global Override Context

By explicit User directive, this skill overrides the unanimous consensus requirement at the gates it governs. The Hostile Adjudicator provides the final, terminal binary exit condition, ensuring deadlocks are structurally impossible.

### Topology Constraint: The Parent Is the Only Orchestrator

OpenCode subagents spawned via `subagent` do not nest Sub-Orchestrators in this engine. Every agent in every phase is spawned directly by the parent session via `subagent` (omit `sessionID` for fresh isolation), and the parent alone performs sharding, gating, scratchpad staging, and cleanup. Omitting `sessionID` isolates each subagent's context window (Zero Shared Context), so domain isolation is preserved without nesting.

## Execution Topology

### Phase 1: Dynamic Ontology Discovery (The Pre-Flight Sharder)

The parent MUST NEVER "guess" the semantic domains of a proposition.

1. **Semantic Explorers:** Spawn parallel, read-only explorer subagents via `subagent` (`agent="explore"`, fresh session without `sessionID`) against the current checkout and await them via `<background-result kind="subagent">`.
2. **Empirical Parsing Constraint:** Explorers are forbidden from relying solely on text search (`rg -n`). They MUST map dependency structure — imports, module boundaries, AST regions — to identify all deeply impacted sub-systems, and return a dependency cluster report.
3. **Dynamic Sharding:** Map the debate domains (Shards) 1:1 against the empirical dependency clusters returned by the Explorers. Merge trivially small clusters into a neighbor; never invent a shard no explorer evidenced.

### Phase 2: Concurrent Map-Reduce Debate (Domain Isolation)

For each shard, the PARENT spawns two debater agents directly in parallel via `subagent` (omit `sessionID` for fresh isolation):

- **Proponent:** Argues strictly for the proposition within its specific shard.
- **Critic:** Actively seeks fatal flaws and contradictions within its specific shard.

Debaters are read-only by default. Each debater's role prompt MUST require it to:

1. Tag every claim as **empirically testable** (names the exact command, compile check, or PoC spike that would prove it) or **analytic** (argument from structure alone).
2. Cite concrete evidence: file paths, line references, observed symbols.
3. End its report with a line containing exactly `[VERDICT: APPROVE]` or `[VERDICT: REJECT]` followed by a one-paragraph causal justification citing that evidence (and, for `[VERDICT: REJECT]`, a `<REJECTION_EVIDENCE>` block with `FILE_AND_LINE`, `REPRODUCIBLE_CHECK`, and `FALSIFIABLE_FIX`).

### Phase 3: Deterministic Empirical Survival Gate

Subjective LLM scoring is strictly banned to prevent infinite hallucination loops. No verdict may count a testable claim that has not been tested.

1. **The Gate:** For every claim tagged empirically testable, run the named test — compile check, PoC spike, or schema validation — before adjudication.
2. **Worktree Sandbox:** All gate execution happens in a throwaway git worktree (`git worktree add --detach <scratchpad>\debate-worktree` — detached HEAD, because git refuses to check out a branch that is already checked out in the primary working tree), never in the primary checkout. Read-only probes against committed files may run in the primary checkout directly; probes against untracked/ignored files (which a worktree does not contain) must be non-mutating. If a PoC requires code changes, spawn a read-write gate agent scoped strictly to the worktree; hand any candidate patch between checkouts via `git format-patch` then `git am --3way` (this dodges PowerShell BOM corruption — do not pipe file contents through the shell).
3. **Fail-Closed Pruning:** A claim that fails its gate is deterministically rejected, regardless of how persuasive the prose was. A claim whose test cannot be run is demoted to analytic and flagged as unverified to the Adjudicator.
4. **Teardown:** Remove the worktree (`git worktree remove --force`) once the gate completes or aborts.

### Phase 4: Ephemeral Scratchpad Synthesis (State Isolation)

1. **Ephemeral Scratchpad Staging:** The parent writes each surviving argument and its PoC output directly to `<scratchpad>\debate\<session-id>\survivors.md` (one scoped section per shard).
2. **Session-ID Path Bounding:** To prevent cross-talk between concurrent debates, every survivors file MUST reside under its unique `<session-id>` scratch directory (`debate-<artifact-slug>-<session-id>`).
3. **Synthesis via Scratchpad Retrieval:** The Hostile Adjudicator MUST NOT read a monolithic transcript. It reads only `<scratchpad>\debate\<session-id>\survivors.md` to inspect the anonymized shard arguments.
4. **Blind Argument Anonymization & Canonical Digest Ordering (`arXiv:2510.07517`, `arXiv:2505.19477`, `arXiv:2406.07791`):** Before writing `survivors.md` for the Hostile Adjudicator, strip persona role labels (`Proponent`, `Critic`, `Radical Innovator`, `Enterprise Minimalist`, `Security Paranoiac`), sort surviving claims by the lexicographical SHA-256 digest of their normalized `{empirical_gate_command, exit_code, file_and_line_evidence}` payload (so `Proponent` is never deterministically placed in slot 1), and re-key each claim as neutral `Claim_A` / `Claim_B` (`Claim_1` / `Claim_2`) envelopes. When two claims have identical empirical exit codes, the Hostile Adjudicator MUST verify verdict consistency across both `(Claim_A, Claim_B)` and `(Claim_B, Claim_A)` orderings.

### Phase 5: Hostile Adjudicator (Terminal Verdict)

Spawn one final subagent via `subagent` (omit `sessionID` for fresh isolation) whose explicit role is to ATTACK the surviving consensus: hunt for cross-shard contradictions, unexamined couplings, and survivorship bias in what passed the gate. It retrieves shard arguments per Phase 4 and outputs:

1. A `<RUBRIC_SCORE>` JSON block (`"stage"`, `"role"`, `"verdict"`, and `"criteria"` items with `"id"`, `"evidence"`, `"score"`) (`0..3` BARS with `"evidence"` preceding `"score"`, `min_score >= 2`, and `total_score >= threshold` on `PROCEED`) plus a one-paragraph causal justification citing the empirical evidence chain (and, on `REJECT`, a `<REJECTION_EVIDENCE>` block with `FILE_AND_LINE`, `REPRODUCIBLE_CHECK`, and `FALSIFIABLE_FIX`).
2. A terminal binary verdict line: `[GLOBAL VERDICT: PROCEED]` (with panel parity `[VERDICT: APPROVE]`) or `[GLOBAL VERDICT: REJECT]`.

The Adjudicator's verdict is terminal — no appeal, no further rounds. On `[GLOBAL VERDICT: REJECT]`, halt the gated stage and yield the plan plus empirical `<REJECTION_EVIDENCE>` dissent summary to the caller or user without looping.

## Resource Cleanup (Anti-Leak Protocol)

1. **One Debate per Artifact:** Before Phase 1, check child completion (`<background-result kind="subagent">`); if debate agents for the same artifact are already live, join or abort — never start a second debate. Also take a lock file at `<scratchpad>\locks\debate-<artifact-slug>.lock` and release it at the end.
2. **Shard Deadlines:** Bound each child completion (`<background-result kind="subagent">`) wave against a per-shard time budget. A shard that blows its budget is stopped via clean child completion and its untested claims are pruned fail-closed.
3. **Runaway Agents:** clean child completion any agent that loops, writes outside its sandbox, or exceeds budget.
4. **Cleanup Sweep:** Immediately after the Adjudicator returns (or upon premature halt), run child completion (`<background-result kind="subagent">`) and clean child completion every lingering debate agent or PoC task, remove worktrees, and release locks. This sweep is mandatory even on timeout or abort paths.
5. **Telemetry:** Only when the outcome is a Critical Autonomous Decision per `.opencode/rules/telemetry.md` (a `[VERDICT: REJECT]`, or the debate ran as deadlock arbitration) does the parent append a trace line to `.opencode/telemetry/agentic_telemetry.md` (UTF-8). A routine `APPROVE` is not logged.

## Final Output Structure

The parent synthesizes and reports:

1. **Global Verdict** — the Adjudicator's terminal `[GLOBAL VERDICT: PROCEED]` or `[GLOBAL VERDICT: REJECT]` directive (alongside panel `<RUBRIC_SCORE>` parity).
2. **Retrieved Empirical Causal Chain** — the specific compile/PoC successes and failures that decided each contested claim.
3. **Dependency Map** — shards mapped 1:1 to discovered dependency clusters, proving zero blind spots.
