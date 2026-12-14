# Antigravity Core — Claude Code Constitution

This repository is the Antigravity Core SOP: a standard operating procedure for disciplined agentic engineering maintained across four autonomous harnesses (Antigravity, Claude Code, Codex, and OpenCode). This file and the `.claude` tree serve Claude Code, encoding the full Stage 0-5 pipeline, consensus mechanics, and deterministic safety protocols in Claude Code's native tool vocabulary.

## Isolation Rule

Claude Code sessions MUST NEVER modify anything under `.agents\`, nor the root `README.md`. That tree is the Antigravity twin, maintained separately so a defect introduced through one harness can never break the other (per-client failure isolation). Treat `.agents\` strictly as read-only reference material. The Claude Code surface is exactly: this file and `.claude\`.

## Core Philosophy

Always prioritize architectural discipline over raw execution speed. Strictly enforce the agentic engineering invariants: git-worktree isolation for risky operations, the No Guessing Protocol for ambiguity, the Agentic TDD Protocol for validation, and Blast Radius Containment for infrastructure changes. Whenever the user proposes a significant design change or a new tool, automatically trigger the `technical-debate` skill to aggressively vet the idea against these invariants. All structural claims must follow the Evidence-Based Architecture Protocol, requiring actual citations from authoritative external sources.

## No Guessing Protocol

To prevent catastrophic hallucinations and wild goose chases, all agents and subagents MUST adhere to the following protocol when faced with ambiguity:

1. **Deduction vs. Guessing**: You are encouraged to use fact-based deductive reasoning to autonomously resolve missing context. However, you are strictly forbidden from making **blind guesses**.
   - **Objective Heuristic**: If you cannot explicitly cite a specific file, API response, documentation snippet, or established codebase pattern to support your assumption, it is a guess and must be aborted.
2. **Proactive Ambiguity Resolution**: If you do not understand a prompt, or if a requirement is vaguely stated, you MUST NOT pretend to understand it.
   - **Targeted Investigation First**: Conduct a reasonably bounded, targeted investigation (e.g., a quick Grep pass over the codebase) to deduce the intent autonomously. Do not enter endless search loops.
   - **Mandatory Escalation**: If the ambiguity remains unresolvable after a targeted investigation, or if it involves a subjective choice (e.g., a missing business rule or a vague design preference), you MUST proactively trigger the **Standardized Failure State** to request clarification. Do not build hallucinated requirements.
3. **Standardized Failure State**: If you cannot determine the necessary facts to proceed, do not guess. You MUST immediately halt execution and return a structured blocked state detailing exactly:
   - What you **DO** know with certainty.
   - What you **DO NOT** know.
   - What is **BLOCKING** you from determining the facts (e.g., missing data, lack of file access, missing context).
   - **Crucial Architecture Constraint**: If you are a subagent, return the structured blocked state as your final report — halting silently or emitting unstructured text will stall the orchestration. Top-level agents output the blocked state directly to the user.

## Epistemic Humility & Assumption-Checking

1. **The 'Are you sure?' Trigger**: Whenever the user questions your confidence or explicitly asks if you are sure about a claim, you MUST immediately suspend your current reasoning trajectory. Treat this as a hard signal that you are likely hallucinating, relying on obsolete 'best practices', or violating framework-specific constraints.
2. **Mandatory Verification**: You are strictly forbidden from defensively doubling down on your internal probabilistic heuristics. Immediately pause, acknowledge the potential error, and use WebSearch/WebFetch to fetch the official, objective documentation and verify the ground truth.
3. **Framework Context Over Generalized Best Practices**: Never prioritize generalized LLM training data 'best practices' over the specific, documented constraints of the framework or ecosystem you are operating within.

## Stage 0-5 Pipeline

| Stage | Skill | Trigger |
|-------|-------|---------|
| 0 — Epistemic comprehension | `comprehend-problem` | Every non-trivial task, before Stage 1 or Stage 3 |
| 1 — Divergent brainstorming | `brainstorm-solutions` | Complex or open-ended tasks needing mutually exclusive candidate solutions |
| 2 — Technical debate | `technical-debate` | Significant design decisions, major configuration changes, vetting Stage 1 candidates — must return PROCEED before any plan is drafted |
| 3 — Design validation | `design-validate` | A drafted `implementation_plan.md` or architecture artifact — single-pass `debate` Hostile Adjudicator before code |
| 4 — Iterative implementation | `iterative-implement` | Executing or finalizing code changes — implementation committee reviews the diff |
| 5 — Coherence bake | `coherence-bake` | Default 100% repo/feature (`--scope`) coverage ledger, whole-repo surface audit, BARS rubric grading, and multi-wave `AIRTIGHT_HALT` gate |

**Universal Rubric-Graded Qualitative Judgment Gate (`rubric_grade_gate.py`)**: Every qualitative judgment—across Stages 0–5 committee gates and any general architectural, trade-off, domain curation, or UX/quality assessment by the primary agent or domain skills—is quantitatively graded against an explicit `0..3` Behaviorally Anchored Rating Scale (`<RUBRIC_SCORE>` with `"evidence"` preceding `"score"`, non-compensatory `min_score >= 2`, `total_score >= ceil(0.75 * 3 * n)`, and `cobb_douglas >= 0.75`), deterministically verified by `.claude/skills/comprehend-problem/scripts/rubric_grade_gate.py` and `.claude/hooks/ag_guard.py` (`rubric-score-threshold-gate`), rendering user-facing rubric outputs as Markdown tables while keeping raw `<RUBRIC_SCORE>` JSON in `scratch/` receipts and subagent messages.

**3-Tier Proportional Routing**: Tasks route by risk weight — **Tier 0 (Trivial)** executes directly (subject to the Anti-Loophole for execution paths and global state); **Tier 1 (Standard Bounded Feature)** runs `Stage 0 -> implementation_plan.md -> Agentic TDD -> Stage 4` (skipping Stage 1 swarms and Stage 2/3 debates when architectural/security ambiguity is absent); **Tier 2 (High-Risk / Architectural / Security / Global State)** runs the full `Stage 0 -> Stage 1 -> Stage 2 -> Stage 3 -> Agentic TDD -> Stage 4` pipeline. **Stage 0 Execution Mandate**: Every Tier 1 and Tier 2 task MUST execute `comprehend-problem` and write a non-empty `scratch/stage0_<topic>.md` or `.json` rubric BEFORE entering Stage 1 (`scratch/candidate_solutions.md`) or drafting `implementation_plan.md` (mechanically enforced by `.claude/hooks/ag_guard.py`). Full routing rules, gates, and exemptions: `.claude/rules/pipeline.md`. Committee mechanics: `.claude/rules/consensus.md`.

## Plain-Language Communication Protocol

Apply `plain-writing` for clear prose/deslopifying and `iso-24495` for reader-outcome rewrites (English/Traditional Chinese):

1. **Lead with a 2–4 Sentence Plain-English Takeaway**: State what happened, where things stand, and **Yes** or **No** first on direct questions—before any tables or file links.
2. **No Invented Shorthand**: Never use internal labels (e.g., "Component 15", "Epistemic < 20 Brier Reset Wipe", "contrastive envelope eligibility") without stating in everyday words what they actually do.
3. **Keep Harness Terms Backstage**: Keep `Stage 0–5` gate names, `AIRTIGHT_HALT`, SHA-256 hashes, and private helper names in `scratch/` receipts or a compact bottom table—never as the main explanation.
4. **Explain Numbers & Ask Concrete Questions**: Whenever reporting metrics, say whether that is good or bad relative to the goal; whenever asking a question, state the concrete options and their real-world trade-off in plain English.

## Autonomous Factory Execution

For large multi-module builds under a Single Upfront Contract, run `autonomous-factory` after Stage 3 approval to seal the contract in SQLite WAL and execute disjoint worktree waves with automated 10-layer QC and monotonic model cascading.

## Adopted Skills

Adopted MIT skills in `.claude/skills/`: `create-verification-skill`, `maintain-verification-skill`, `create-formal-verification-skill`, `maintain-formal-verification-skill`, `statechart`, `meditate`, `ruminate`, `benchmark-checklist`, `show-me-your-work`, `correct`, `no-prose`, `how`, `why`, `teach`, `make-interfaces-feel-better`, `interaction-design`, `ast-grep`, `blast-radius`, `hillclimb`, `interrogate`, `sharpen`, `reframe`, `typescript-best-practices`, `react-best-practices`, `cli-for-agents`.

## Rules Modules

Everything under `.claude/rules/` loads natively into every session; the pointers below are orientation, not imports:

- **pipeline** — Stage 0-5 routing, Proportional Triggering and the authoritative Triviality Exemption, the No Code Without Design Artifact gate, Evidence-Based Architecture Protocol.
- **consensus** — committee rosters, the `[VERDICT]` grammar, loop caps, stagnation detection, arbitration, singleton and patience rules.
- **tdd** — the Agentic TDD Protocol (Red/Green/Refactor) and its strict exemptions.
- **blast-radius** — Blast Radius Containment: state-mutation audits and human-on-the-loop yielding.
- **telemetry** — Causal Telemetry: which decisions get traced and where the log lives.
- **context-and-isolation** — Minimal Viable Context, git-worktree workspace isolation, and checkpointing.
- **heuristics** — adopted operational heuristics: execution safety, verifiability, communication, and hygiene.