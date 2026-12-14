# Edge Cases & Heuristics: interaction-design

- **Enforce Reduced Motion Support**: Always implement prefers-reduced-motion fallbacks before considering any UI motion feature complete.
- **Avoid Layout-Thrashing Properties**: Animate transform and opacity instead of width, height, top, or left during interactive 60fps transitions.
- **Keep Animations Interruptible**: Ensure toggles, drawers, and gestures respond immediately to mid-flight user cancellations.
