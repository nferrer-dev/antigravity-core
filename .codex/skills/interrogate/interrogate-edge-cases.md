# Edge Cases & Heuristics: interrogate

- **Require Live Failure Output**: Drop every adversarial claim lacking an exact command, observed failing output, and required intent behavior; never keep hypothetical risks or style opinions.
- **Re-Run Every Surviving Finding**: Independently re-execute each reported reproduction command before surfacing it in the final list, merging duplicate findings that share one root cause.
- **Report Findings Without Mutating Target**: Do not apply fixes during an interrogation pass; keep temporary reproduction scripts strictly inside isolated worktrees or scratch paths.
- **Respect Zero-Finding Runs**: Reporting zero verified findings is a valid outcome when every tested attack path holds under execution.
