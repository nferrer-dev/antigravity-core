# Edge Cases & Heuristics: maintain-verification-skill

- **Never Mask App Regressions**: Keep verification skill edits scoped strictly to the verify skill directory; report broken application behavior instead of weakening feature expectations.
- **Re-Check Doctor After Failures**: Re-run the verification doctor check before first drive, on each new session, and after any failed drive before continuing.
- **Verify Unreachable Prerequisites**: Label a route unreachable only after recording both the attempted command and the missing auth, OS, or seed precondition.
