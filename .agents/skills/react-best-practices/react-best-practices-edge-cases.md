# Edge Cases & Heuristics: react-best-practices

- **Eliminate Async Waterfalls First**: Address sequential `await` chains and oversized barrel imports before micro-optimizing memoization or JavaScript loop helpers.
- **Avoid Derived State in Effects**: Compute derived values during render and keep event-triggered work inside event handlers rather than chaining `useEffect` state updates.
- **Load Specific Reference Rules On Demand**: Inspect only the targeted files under `references/` matching the active bottleneck rather than loading all 48 reference files at once.
- **Check Third-Party Link Health**: Keep `references/*.md` formatted as clean UTF-8 LF without trailing external tracking links or broken anchors.
