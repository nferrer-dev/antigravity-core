# Edge Cases & Heuristics: correct

- **Never Bypass Runtime Guards**: Apply structural mistake fixes strictly inside target repositories without weakening ag_guard, guard, or pre-commit hooks.
- **Prove Checks Catch Real Bugs**: Test every new lint or validator rule against an actual historical violation before claiming a mistake class is closed.
- **Quarantine Residual Rules Cleanly**: Keep only non-enforceable judgment calls as compact rules rather than duplicating what types or validators enforce.
