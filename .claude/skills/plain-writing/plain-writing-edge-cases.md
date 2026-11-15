# Edge Cases & Heuristics: plain-writing

- **Code and Protocol Token Preservation**: Apply plain-writing prose rules only to human-facing sentences and headings, never mutating code identifiers, CLI flags, file paths, or mandatory harness markers.
- **Fact and Metric Retention During Deslopify**: Keep all concrete measurements, error thresholds, and causal mechanisms intact when running `deslopify`, defining unfamiliar domain terms on first mention rather than omitting technical facts.
- **Dash-Free Numeric Ranges in Prose**: Write numeric spans in ordinary prose using `to` (such as `10 to 20 seconds`) rather than en-dashes or em-dashes, reserving hyphens strictly for code literals, CLI flags, and established dictionary compounds.
