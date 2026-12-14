---
name: hillclimb
description: Directs sustained, scientific single-metric optimization loops (baseline, frozen harness, hypothesis, isolated edit, measure, keep or revert) against a clear target. Use when iterating on a measurable metric across multiple rounds. Do not use for one-off bug fixes or unmeasured speculative refactors.
license: MIT
---

# Hillclimb

**You own the metric and experiment integrity. Supervise, review, and delegate individual attempts.** Use this workflow for sustained, iterative improvement of one measurable quantity against an explicit target rather than one-off bug fixes.

Core discipline: one hypothesis, one measurement, keep or revert in full. Never stack untested edits, and never claim a win from reading code instead of executing the benchmark.

## Steps

1. **Ground workload and stop predicate:** Trace the target subsystem, list realistic workload dimensions (data size, history, state, concurrency), and pick a case that reproduces the real bottleneck. Fix one metric, the direction that counts as better, and a checkable stop predicate pairing a target threshold with a minimum attempt floor so an early lucky run cannot stop exploration prematurely.
2. **Build, vet, and freeze the harness:** Create one repeatable measurement command that emits the metric plus error counts and work-done counts using enough trials (median of `N` runs) to clear noise. Vet the harness with `benchmark-checklist`, verify contrasting workloads separate as expected, freeze the harness, and record both the baseline metric and a green regression test run before touching target code.
3. **Open the decision trail:** Initialize an append-only `decision.tsv` log using `show-me-your-work` (`id`, `hypothesis`, `change`, `before`, `after`, `delta`, `tests`, `verdict`, `note`) in an untracked scratch or gitignored path, and inspect it before each iteration.
4. **Form mechanism-grounded hypotheses:** Base each hypothesis on the system model from Step 1 (naming a concrete mechanism such as deferring synchronous I/O off startup rather than guessing). Order performance hypotheses from highest-leverage architectural/algorithmic changes down to local micro-optimizations.
5. **Run the single-hypothesis loop:**
   - Delegate each scoped attempt inside an isolated git worktree when running hypotheses in parallel; keep the orchestrator context focused on reviewing diffs and results.
   - Run the frozen measurement harness and regression gate before and after the change.
   - Accept only when the metric moves past noise and all regression tests stay green; otherwise revert the change completely.
   - Create one clean commit per accepted improvement staging only changed files (`git add <files>`, never `git add -A`), and append every kept or reverted attempt to `decision.tsv`.
6. **Break plateaus without relaxing standards:** After consecutive reverts, pivot strategy category, combine complementary near-misses, re-inspect hot-path source, or test structural simplifications. Correctness and simplicity always outrank the raw number: revert any win that breaks behavior, and keep any simplification that holds the metric steady.
7. **Stop cleanly:** Halt only when the stop predicate is met or remaining ideas are marginal relative to cost; never relax the target predicate mid-run, and surface blockers clearly instead of spinning.
8. **Deliver stacked summary:** Present accepted commits in order alongside full measurement evidence.

## Output Contract

- Metric definition, stop predicate, baseline to final value, and percent delta.
- Iteration counts (kept vs. reverted) and one-line summary per accepted fix.
- Absolute path to the `decision.tsv` log and the strongest remaining untried idea.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`cursor/plugins` `hillclimb`](https://github.com/cursor/plugins/blob/main/pstack/skills/poteto-mode/playbooks/hillclimb.md).
