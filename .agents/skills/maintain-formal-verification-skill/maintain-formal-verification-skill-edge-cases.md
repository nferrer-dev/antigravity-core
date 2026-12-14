# Edge Cases & Heuristics: maintain-formal-verification-skill

- **Distinguish Drift From Product Bugs**: Update models from the actual source diff before rerunning so stale descriptions are never mistaken for valid code proofs.
- **Block Sync Commit Advances**: Advance the recorded sync commit only after confirming the updated check passes and fails on an injected fault.
- **Separate Verification Commits**: Keep formal verification updates in their own commit distinct from product bug fixes.
