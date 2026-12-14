# Edge Cases & Heuristics: benchmark-checklist

- **Separate Profiling From Timing**: Never report runtime measurements collected while profilers, tracers, or debug builds are attached.
- **Verify Work Actually Ran**: Check error counts and confirm results were flushed and consumed before claiming any speedup or regression.
- **Interleave Alternating Trials**: Run at least 5 alternating A/B trials and mark verdicts inconclusive whenever limiters or tuning parity are missing.
