# Edge Cases & Heuristics: statechart

- **Run Out-Of-Tree Outputs**: Always pass --out pointing to an empty temporary directory outside the repository checkout so generated charts and Lake caches stay untracked.
- **Configure Offline TLC Paths**: On hosts without mise, set TLA2TOOLS to tla2tools.jar and JAVA to a Java 11+ binary before invoking statechart_runner.py.
- **Preserve Soundness Views**: Never hide broken states, sorry gaps, custom axioms, or native computation nodes inside --view filters.
