# Edge Cases & Heuristics: create-formal-verification-skill

- **Test Mutation Sensitivity First**: Always prove a new formal check catches an injected break in covered code before trusting a clean pass.
- **Never Weaken Failing Properties**: Report invariant violations with concrete counterexample steps rather than relaxing model bounds or assertions to force green output.
- **Sync With Manifests**: Link new formal checks with formal/manifest.json watched sources and trace-replay tests when available.
