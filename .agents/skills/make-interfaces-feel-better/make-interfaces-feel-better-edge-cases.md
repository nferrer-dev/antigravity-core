# Edge Cases & Heuristics: make-interfaces-feel-better

- **Respect Repository Stack Constraints**: Adopt CSS or existing motion dependencies in package.json without introducing unrequested packages or conflicting with style-js.
- **Restrict Composited Properties**: Use explicit transition-property and will-change values limited to transform, opacity, or filter rather than all.
- **Keep Hit Areas Non-Overlapping**: Expand small icon controls to at least 40x40px while verifying adjacent hit targets do not overlap.
