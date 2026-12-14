---
name: interaction-design
description: Designs and implements UI microinteractions, motion transitions, loading states, gestures, and scroll feedback with strict reduced-motion accessibility. Use when adding interactive motion or user feedback patterns to web UIs. Do not use for backend APIs, CLI tools, or linter style enforcement.
license: MIT
---

# Interaction Design

Create responsive, intuitive UI interactions through calibrated motion, feedback, and interruptible state transitions.

## Project Conventions

- **Motion approach:** Match the target repository's stack (CSS transitions/WAAPI by default, or Framer Motion / GSAP when already adopted in `package.json`).
- **GPU compositing:** Animate `transform` and `opacity` for smooth 60fps frames without layout thrashing.
- **Physics & interruptibility:** Prefer responsive spring curves or interruptible CSS transitions for user-driven controls so rapid reversals never lock input.

### Timing Scale

| Duration | Use Case |
| :--- | :--- |
| 100-150ms | Micro-feedback (hovers, press states) |
| 200-300ms | Small transitions (toggles, dropdowns) |
| 300-500ms | Medium transitions (modals, route changes) |
| 500ms+ | Choreographed multi-step sequences |

### Accessibility

Always honor `prefers-reduced-motion: reduce` by eliminating spatial motion or collapsing transition durations appropriately.

## Reference Files

Read these on demand based on the task:

| File | When to read |
| :--- | :--- |
| [animation-libraries.md](references/animation-libraries.md) | Choosing or configuring Framer Motion, GSAP, or CSS transitions |
| [microinteraction-patterns.md](references/microinteraction-patterns.md) | Building button feedback, toggles, loading indicators, and toasts |
| [scroll-animations.md](references/scroll-animations.md) | Implementing scroll-triggered reveals, sticky progress, or intersection observers |

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`poteto/noodle`](https://github.com/poteto/noodle) (`interaction-design` skill on `main`).
