---
name: make-interfaces-feel-better
description: Applies design engineering principles for concentric radii, optical alignment, layered shadows, interruptible transitions, typography, and hit areas to polish UI components. Use when building or reviewing frontend UI details and micro-interactions. Do not use for backend logic, CLI tools, or language linter rules covered by style-js.
license: MIT
---

# Details that make interfaces feel better

Great interfaces rarely come from a single flourish; they emerge from compounding visual and motion details. Apply these principles when building or reviewing frontend UI components alongside project TypeScript/CSS rules (`style-js`).

## Quick Reference

| Category | When to Inspect |
| :--- | :--- |
| [Typography](references/typography.md) | Text wrapping, font smoothing, tabular numbers |
| [Surfaces](references/surfaces.md) | Border radius, optical alignment, shadows, image outlines, hit areas |
| [Animations](references/animations.md) | Interruptible animations, enter/exit transitions, icon animations, press scale |
| [Performance](references/performance.md) | Transition property specificity, `will-change` discipline |

## Core Principles

1. **Concentric Border Radius:** Compute `outerRadius = innerRadius + padding` so nested rounded containers never look mismatched.
2. **Optical Over Geometric Alignment:** Adjust icon-button padding or SVG offsets optically when geometric centering looks shifted.
3. **Shadows Over Borders:** Layer multiple subtle transparent `box-shadow` values that adapt to varied backgrounds instead of harsh solid borders.
4. **Interruptible Animations:** Prefer CSS transitions or spring physics for interactive state changes so mid-flight reversals stay smooth.
5. **Split and Stagger Enter Animations:** Stagger semantic content chunks (~100ms apart) rather than popping an entire container at once.
6. **Subtle Exit Animations:** Keep exit displacements small and softer than enter motions.
7. **Contextual Icon Animations:** Cross-fade or transition icons with `opacity`, `scale` (`0.25` to `1`), and `blur` (`4px` to `0px`), keeping spring bounce at `0`.
8. **Font Smoothing:** Apply `-webkit-font-smoothing: antialiased` on macOS roots when appropriate for crisp display text.
9. **Tabular Numbers:** Set `font-variant-numeric: tabular-nums` on dynamic counters and metrics to prevent horizontal jitter.
10. **Text Wrapping:** Use `text-wrap: balance` on headings and `text-wrap: pretty` on body copy to prevent awkward orphans.
11. **Image Outlines:** Add a subtle low-opacity `1px` inset/outline on media thumbnails for edge definition.
12. **Scale on Press:** Apply `scale(0.96)` (never below `0.95`) on interactive press feedback with a disable option where motion distracts.
13. **Skip Animation on Page Load:** Set `initial={false}` on `AnimatePresence` (when used) so initial mount stays calm.
14. **Never Use `transition: all`:** Explicitly list composited properties (`transition-property: transform, opacity`).
15. **Use `will-change` Sparingly:** Restrict `will-change` to `transform`, `opacity`, or `filter` only when addressing measured first-frame stutter.
16. **Minimum Hit Area:** Guarantee at least `40x40px` interactive hit targets (expanding via pseudo-elements without overlapping neighbors).

## Common Mistakes

| Mistake | Fix |
| :--- | :--- |
| Same radius on parent and child | Enforce `outerRadius = innerRadius + padding` |
| Icons look off-center | Nudge optically with padding or viewBox alignment |
| Harsh divider borders | Use layered low-opacity shadows |
| Shifting live counters | Add `font-variant-numeric: tabular-nums` |
| `transition: all` / `will-change: all` | List exact GPU-composited properties |
| Undersized icon buttons | Extend hit region to `40x40px` without overlap |

## Review Checklist

- [ ] Nested rounded elements follow concentric border-radius math
- [ ] Interactive transitions are interruptible and omit `transition: all`
- [ ] Dynamic numbers use `tabular-nums` and headings use `text-wrap: balance`
- [ ] Interactive controls satisfy `>= 40x40px` hit areas and respect reduced-motion settings

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`poteto/noodle`](https://github.com/poteto/noodle) (`make-interfaces-feel-better` skill on `main`).
