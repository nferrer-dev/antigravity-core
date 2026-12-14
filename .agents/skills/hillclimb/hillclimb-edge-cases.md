# Edge Cases & Heuristics: hillclimb

- **One Hypothesis Per Iteration**: Never stack unmeasured changes; test one hypothesis against the frozen measurement harness and keep or revert cleanly before starting the next.
- **Freeze and Vet the Harness First**: Validate the benchmark script with `benchmark-checklist` before the first edit so timer noise, skipped work, or dead-code elimination never masquerade as speedups.
- **Keep Decision Logs Out of Git**: Write the append-only `decision.tsv` log via `show-me-your-work` inside an untracked scratch or gitignored path and stage only modified code files (`git add <files>`).
- **Correctness Ranks Above Metrics**: Immediately revert any metric gain that fails the regression gate, and keep simplifications that hold the baseline metric within noise.
