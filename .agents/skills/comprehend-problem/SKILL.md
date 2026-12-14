---
name: comprehend-problem
description: The Stage 0 Epistemic Router to deterministically comprehend non-trivial or ambiguous problems via structural, logical, or exploratory modeling. Use before planning or coding Tier 1 and Tier 2 tasks. Do not use for Tier 0 trivial or cosmetic edits.
---
# Stage 0: Comprehend Problem

This skill acts as the Epistemic Comprehension Router. Do NOT guess the structure of a problem. Follow these steps to map the problem space deterministically before proceeding to Stage 1.

## 1. Classify the Problem
Analyze the user's request and select the single appropriate routing path:

*   **Structural Path**: Involves codebase refactoring, tracing data flows, or finding impacted files.
*   **Logical Path**: Involves formal algorithmic design, constraints, or proving state logic.
*   **Exploratory Path**: Involves highly branching architectural decisions with massive ambiguity (e.g. database migrations, framework selections).

## 2. Execute the Epistemic Engine
Execute the chosen path using the designated tooling:

### A. Structural (CodeGraphContext)
1. Use `call_mcp_tool` on the `code-graph-context` server to perform an AST traversal (e.g., extracting a call graph or blast radius).
2. **Graceful Degradation (Polyfill)**: If the `code-graph-context` server fails or is unavailable, you MUST fallback to executing the local pure-Python polyfill script located at `.agents/skills/comprehend-problem/scripts/structural_graph_polyfill.py` via the `run_command` tool.
3. The output will be a JSON graph.
4. **Structural Pattern, Framing & History Routing**: Pair AST graph mapping with `ast-grep` for structural AST code-pattern search/refactoring, `how` for multi-angle architectural comprehension, `why` for git/ADR historical rationale, and `sharpen` or `reframe` before execution when tightening or mapping ambiguous pre-work briefs.

### B. Logical (Local Z3 Polyfill)
1. Translate the problem requirements into formal constraints.
2. Execute the local Python Z3 polyfill script located at `.agents/skills/comprehend-problem/scripts/logical_z3_polyfill.py` via `run_command` (`python .agents/skills/comprehend-problem/scripts/logical_z3_polyfill.py <spec_json_path> <output_json_path>`) to run Z3 SMT logic proofs (or its deterministic stdlib finite-domain fallback when `z3-solver` is absent) and extract verifiable invariants.
3. **VeriHarness 2.0–3.0 Formal Verification Capabilities (`logical_z3_polyfill.py`)**:
    - Single-step Python AST-to-SMT verification via `"program_target": {"file": "<repo_rel_path>", "function": "<func_name>", "result_var": "result", "preconditions": [...], "postconditions": [...]}` (computing `function_ast_sha256`).
    - Multi-step TLA+-style temporal state-machine model checking via `"state_machine": {"state_vars": [...], "init": [...], "transitions": [...], "invariants": [...], "terminal": "...", "liveness": [...]}` (verifying Safety $\Box P$, Deadlock Freedom, and Liveness $\Diamond Q$ non-progress cycles).
    - Negative fault-mutation falsifiability via `"must_refute": [...]` and bidirectional clause equivalence via `"equivalence_constraints": [...]`.

### C. Exploratory (Blackboard Swarm)
1. Use `invoke_subagent` (`TypeName: "research"`, `Workspace: "inherit"`, `Model: "inherit"`) to spawn multiple decoupled research subagents under a 3-minute `schedule` timeout (`DurationSeconds=180`, `TimerCondition="never"`).
2. Assign each subagent a disjoint output file in `scratch/` (if output exceeds 200 lines) and explicitly forbid `run_command` and `read_url_content` in their prompt to prevent non-interactive permission or redirect hangs.
3. Instruct them to map the dead-ends and vectors of the problem space and report back via `send_message`, then terminate the timer (`manage_task(Action="kill")`) and subagents (`manage_subagents(Action="kill")`).

## 3. The MVC "Pull" Mandate & Rubric Grading Engine (`rubric_grade_gate.py`)
You are strictly forbidden from dumping the raw graphs or SMT proofs directly into the prompt of downstream Stage 1 subagents. Token bloat causes catastrophic hallucination.
1. Write the formal rubric (JSON graph or logical constraints) to `scratch/stage0_<topic>.md` or `scratch/stage0_<topic>.json` in your artifact `scratch/` directory (enforced by `ag_guard.py` before writing `implementation_plan.md`).
2. Pass ONLY the **absolute file path** of this temporary file to the Stage 1 Idea Vetting committee, instructing them to use `grep_search` (or `run_command` with `rg -n` / `Select-String` when `grep_search` is unmounted) or `view_file` to pull the exact context they need.
3. **Universal Rubric Evaluation (`scripts/rubric_grade_gate.py`)**: Every qualitative judgment emitted across Stages 0–5 (`<RUBRIC_SCORE>` JSON block (`"stage"`, `"role"`, `"verdict"`, and `"criteria"` items with `"id"`, `"evidence"`, `"score"`) with `"evidence"` lexically preceding `"score"`, `min_score >= 2`, `total_score >= ceil(0.75 * 3 * n)`, and `cobb_douglas >= 0.75`, plus optional Proof-Carrying Verification witnesses `"witness_symbol"`, `"sha256_anchor"`, and `"z3_receipt"` enforced when `--require-witness` is passed) is deterministically validated via `python .agents/skills/comprehend-problem/scripts/rubric_grade_gate.py <input_path> --repo-root <repo_root>`.

