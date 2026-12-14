# Edge Cases & Heuristics: show-me-your-work

- **Guard Against Formula Injection**: Always append TSV decision rows through log.py so tabs/newlines flatten cleanly and leading =, +, -, or @ cells are quote-prefixed.
- **Append Only Never Rewrite**: Supersede inaccurate rows with a new corrective row rather than mutating or deleting prior TSV history.
- **Keep Causal Telemetry Distinct**: Use TSV decision logs for long-run reviewer trails alongside, not instead of, hash-chained causal telemetry.
