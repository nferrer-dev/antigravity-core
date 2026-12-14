# Edge Cases & Heuristics: blast-radius

- **Separate Code Audits from Infra BRC**: Use `blast-radius` to prove small or deceptive code diffs are safe via live code execution; keep infrastructure or database mutation audits in the dedicated Blast Radius Containment (`BRC`) table protocol.
- **Prove Beyond Grep**: Never stop at listing static callers because dynamic dispatch, serialization formats, lifecycle hooks, feature flags, and downstream consumers break outside symbol search.
- **Fail Loud in Live Repros**: Step 4 proofs must call the real shipped code path and raise or exit non-zero when the core safety assumption fails rather than mocking away the boundary.
- **Distinguish Confirmed vs. Cleared Risks**: Report confirmed breakage paths with exact `file:line` citations separately from risks you actively checked and cleared, and mark unproven safety assumptions explicitly as unproven.
