---
name: create-formal-verification-skill
description: Creates a project-local formal verification skill using TLA+ with TLC, Lean 4, Quint, or Z3 for high-stakes invariants and concurrency. Use when state machines, retries, parsers, or invariants need exhaustive checking beyond unit tests. Do not use for runtime UI or CLI smoke testing.
license: MIT
---

# Create a formal verification skill

A test checks only the cases someone thought to write. Formal verification checks every case within a declared scope: every interleaving in a state model, every input up to a bound, or an inductive proof. This skill selects the highest-value promise in the repo, verifies a critical invariant, and creates a project-local skill so future agents can re-verify changes deterministically.

## Choose the target from the code

Inspect the codebase using read_file / view_file and grep_search, asking the user only for requirements you cannot observe. Choose a promise where a break causes real harm and ordinary unit tests rarely reach the failure interleaving (concurrency, retry/lease recovery, state machines, parsers, or security/guard lattices).

## Let the question choose the tool

Select the lowest-cost formal tool that answers the exact question and fits the repository:

- **Concurrency / step ordering / state machines:** Model-check with TLA+ (`TLC`, supported locally on Java 11+/21 via `tla2tools.jar`) or Quint (`formal/*.qnt`).
- **Code/constraint invariants over inputs or policies:** Verify with an SMT solver such as Z3 (`formal/*_z3.py` + `pytest` replay) or property/symbolic checks on the code itself.
- **Unbounded structural or mathematical properties:** Prove in Lean 4 when bounded model checking is insufficient.

Align new repository specs with `formal/manifest.json` (`watched_sources`, `verify_command`, `trace_replay_test`) when `formal/manifest.json` is present, and explain why the chosen tool fits.

## What makes it good

- **True to the code:** Every model step or theorem maps to concrete source locations and indivisible atomic transitions in code.
- **Able to fail:** Demonstrate the property failing on a concrete broken variant (removed guard, swapped step) before trusting a pass.
- **Findings stay findings:** When current code breaks a property, report the counterexample in the code's words; never weaken the property to make it pass.
- **Honest about scope:** State bounds, assumptions, and what remains unmodeled.
- **Readable without the tool:** State each property and harm in one plain sentence and translate counterexamples into plain-English code steps.
- **Cheap to rerun:** Single reproducible command fast enough for routine change verification.
- **Kept in step with the code:** Record covered files, functions, and the verified sync commit SHA.

## Generate the verify skill

Write `verify-<area>-formal/SKILL.md` under `.agents/skills/` with YAML frontmatter, concrete repo commands/paths (no placeholders), coverage list, sync commit instructions, and failure-interpretation rules. For TLA+ models or Lean 4 theorems, instruct future agents to inspect results and counterexamples with the sibling [statechart](../statechart/SKILL.md) skill (`statechart` renders shortest bug paths, lemma graphs, and proof trees cleanly, without copying transient `statechart` flags or paths into the generated skill).

## Prove it before you hand off

Run the generated verify skill end to end on a temporary broken variant of the covered code to prove it catches the regression, revert the temporary break, and verify the baseline state is restored.

## Hand off

Report what property was verified, the chosen tool and rationale, bounds and assumptions, plain-English findings, exact rerun command, and what remains uncovered. Point to `maintain-formal-verification-skill` for keeping specs synchronized after future merges or refactors.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`cursor/plugins` `create-formal-verification-skill`](https://github.com/cursor/plugins/tree/main/pstack/skills/create-formal-verification-skill).
