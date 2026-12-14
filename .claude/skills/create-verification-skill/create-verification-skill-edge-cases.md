# Edge Cases & Heuristics: create-verification-skill

- **Prove Before Handoff**: Never hand off a generated verify skill without running launch, doctor, one mapped feature drive, cleanup, and post-cleanup artifact survival.
- **Keep Feature Maps User-POV**: Write feature steps using ARIA roles, CLI flags, and visible outputs rather than internal test-only endpoints or hidden setters.
- **Preserve Evidence Across Cleanup**: Separate runtime scratch cleanup from saved proof artifacts so teardown never deletes screenshots or transcripts.
