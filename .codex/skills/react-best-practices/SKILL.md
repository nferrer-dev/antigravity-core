---
name: react-best-practices
description: Optimizes client-side React components, hooks, effects, data fetching, rendering, and bundle size across 47 prioritized guidelines. Use when writing, reviewing, or refactoring React components, hooks, effects, or bundle performance. Do not use for Next.js server-side SSR architecture or non-React UI frameworks.
license: MIT
---

# React Best Practices

Performance optimization guide for client-side React applications, containing 47 modular reference rules (plus the `_sections.md` index) across 8 categories prioritized by impact, focusing on client-side React (with Next.js server-component architecture rules removed; `async-api-routes` remains as a general async-handler waterfall pattern).

## When to Apply

Reference these guidelines when:

- Writing new React components or custom hooks.
- Reviewing code for render waterfalls, re-render churn, or bundle bloat.
- Refactoring existing React state management and effects.
- Choosing between `useEffect` vs. derived render state, key props, or event handlers.

## Rule Categories by Priority

| Priority | Category | Impact | Prefix |
| :---: | :--- | :--- | :--- |
| 1 | Eliminating Waterfalls | CRITICAL | `async-` |
| 2 | Bundle Size Optimization | CRITICAL | `bundle-` |
| 3 | Client-Side Data Fetching | MEDIUM-HIGH | `client-` |
| 4 | Re-render Optimization | MEDIUM | `rerender-` |
| 5 | `useEffect` Patterns | MEDIUM | `useeffect-` |
| 6 | Rendering Performance | MEDIUM | `rendering-` |
| 7 | JavaScript Performance | LOW-MEDIUM | `js-` |
| 8 | Advanced Patterns | LOW | `advanced-` |

## Quick Reference

### 1. Eliminating Waterfalls (CRITICAL)

- `async-defer-await` — Move `await` into branches where actually used.
- `async-parallel` — Use `Promise.all()` for independent operations.
- `async-dependencies` — Use promise chaining for partial dependencies.
- `async-api-routes` — Start independent promises early and await late in async handlers or API routes.

### 2. Bundle Size Optimization (CRITICAL)

- `bundle-barrel-imports` — Import directly, avoid barrel files.
- `bundle-conditional` — Load modules only when a feature is activated.
- `bundle-defer-third-party` — Load analytics/logging after mount.
- `bundle-preload` — Preload on hover/focus for perceived speed.

### 3. Client-Side Data Fetching (MEDIUM-HIGH)

- `client-event-listeners` — Deduplicate global event listeners.
- `client-passive-event-listeners` — Use passive listeners for scroll/touch.
- `client-swr-dedup` — Use SWR for automatic request deduplication.
- `client-localstorage-schema` — Version and minimize `localStorage` data.

### 4. Re-render Optimization (MEDIUM)

- `rerender-derived-state-no-effect` — Derive state during render, not effects.
- `rerender-defer-reads` — Do not subscribe to state only used in callbacks.
- `rerender-simple-expression-in-memo` — Avoid memo for simple primitives.
- `rerender-memo-with-default-value` — Hoist default non-primitive props.
- `rerender-memo` — Extract expensive work into memoized components.
- `rerender-dependencies` — Use primitive dependencies in effects.
- `rerender-move-effect-to-event` — Put interaction logic in event handlers.
- `rerender-derived-state` — Subscribe to derived booleans, not raw values.
- `rerender-functional-setstate` — Use functional `setState` for stable callbacks.
- `rerender-lazy-state-init` — Pass initializer functions to `useState` for expensive defaults.
- `rerender-transitions` — Use `startTransition` for non-urgent updates.
- `rerender-use-ref-transient-values` — Use refs for transient high-frequency values.

### 5. `useEffect` Patterns (MEDIUM)

- `useeffect-anti-patterns` — Common mistakes: derived state in effects, effect chains, notifying parents.
- `useeffect-alternatives` — Decision tree and alternatives: derived state, `key` prop, event handlers, `useSyncExternalStore`.

### 6. Rendering Performance (MEDIUM)

- `rendering-animate-svg-wrapper` — Animate a wrapper element rather than an `<svg>` node directly.
- `rendering-content-visibility` — Use `content-visibility` for long lists.
- `rendering-hoist-jsx` — Extract static JSX outside components.
- `rendering-svg-precision` — Reduce SVG coordinate precision.
- `rendering-conditional-render` — Use ternary expressions instead of `&&` for numeric/falsy guards.
- `rendering-usetransition-loading` — Prefer `useTransition` for loading states.

### 7. JavaScript Performance (LOW-MEDIUM)

- `js-batch-dom-css` — Batch DOM reads and writes to avoid layout thrashing.
- `js-index-maps` — Build a `Map` for repeated keyed lookups.
- `js-cache-property-access` — Cache object properties inside hot loops.
- `js-cache-function-results` — Cache pure function results in a module-level `Map`.
- `js-cache-storage` — Cache `localStorage` / `sessionStorage` reads.
- `js-combine-iterations` — Combine chained `filter` / `map` passes into one loop.
- `js-length-check-first` — Check array length before expensive equality comparisons.
- `js-early-exit` — Return early from functions.
- `js-hoist-regexp` — Hoist `RegExp` creation outside loops.
- `js-min-max-loop` — Use a single scan for min/max instead of sorting.
- `js-set-map-lookups` — Use `Set` / `Map` for $O(1)$ membership lookups.
- `js-tosorted-immutable` — Use `toSorted()` to preserve immutability.

### 8. Advanced Patterns (LOW)

- `advanced-init-once` — Initialize app singletons once per load.
- `advanced-event-handler-refs` — Store event handlers in refs.
- `advanced-use-latest` — Use `useEffectEvent` or latest-ref patterns for stable callbacks.

## How to Use

Load only the specific reference files needed under `references/` (plus `references/_sections.md` for category index details), for example:

- [references/async-parallel.md](references/async-parallel.md)
- [references/rerender-derived-state-no-effect.md](references/rerender-derived-state-no-effect.md)
- [references/useeffect-anti-patterns.md](references/useeffect-anti-patterns.md)

Each rule file contains the performance rationale, an incorrect example, a corrected pattern, and supporting notes.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`poteto/noodle`](https://github.com/poteto/noodle) (`react-best-practices` skill on `main`), which adapts Vercel Engineering's MIT-licensed React Best Practices guidelines (`Copyright (c) Vercel, Inc.`).
