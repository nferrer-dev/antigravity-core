# Edge Cases & Heuristics: no-prose

- **Preserve Runtime Guardrails**: Never strip operational safety, blast-radius, or security rules until deterministic code enforces them and passes verification.
- **Audit Agent Instructions Only**: Use no-prose to prune agent-facing prompts and configs while preserving plain-writing and iso-24495 clarity for human docs.
- **Require Blinded Ablation Evidence**: Prune surviving prose strictly against pre-registered thresholds with transcript leak checks.
