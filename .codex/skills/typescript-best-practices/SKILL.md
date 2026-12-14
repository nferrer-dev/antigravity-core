---
name: typescript-best-practices
description: Enforces strict TypeScript type modeling, boundary validation, narrowing, exhaustiveness, and safe testing in .ts and .tsx files alongside style-js. Use when writing, reviewing, or refactoring TypeScript code. Do not use for plain JavaScript style rules covered by style-js or non-TypeScript languages.
license: MIT
---

# TypeScript Best Practices

Enforce type-system discipline first: represent valid domain states explicitly so illegal states fail at compile time, validate external inputs once at boundaries, and keep internal application code strictly typed. Apply these rules alongside project formatting and linter checks in `style-js`.

## Type-System Rules

| Rule | Summary |
| :--- | :--- |
| Discriminated unions | Model variants with a `kind` literal discriminant so impossible states cannot be represented. Avoid optional-field bags. |
| Branded types | Brand primitives with `& { readonly __brand: "X" }` so identifiers cannot be mixed up. Validate once at the boundary via a verifying type guard (`input is AgentId`), never with `as`. |
| Constructive modeling | Construct types so illegal values cannot exist: `[T, ...T[]]` for non-empty arrays, `[T, T][]` for pairs, `start` plus `duration` for bounded ranges. |
| Simplest total type | Keep `T[]` while every operation on it stays total. Strengthen to `NonEmpty<T>` only where the looser type forces `!`, a cast, or an unreachable throw. |
| `unknown` over `any` | Treat all unvalidated external payloads as `unknown`. |
| Schemas before guards | Prefer the repository's runtime schema validator and infer domain types via schema inference (such as `z.infer`) before hand-writing property checks. |
| No `as` casts | Every `as` cast bypasses soundness. Cast only after explicit runtime validation if a boundary truly demands it. |
| Narrowing hierarchy | Prefer discriminant `switch` > `in` operator > `typeof`/`instanceof` > verified user-defined type guard > `as`. |
| Honest type guards | User-defined `isX` / `hasX` predicates must check every invariant they claim; a lying type guard hides runtime crashes behind safe-looking types. |
| Exhaustiveness | Include `const _exhaustive: never = x;` in default switch branches so adding a union variant fails compilation immediately. |
| `satisfies` over `as` | Use `satisfies` to validate object conformance without widening narrow literal types. |
| Boundary validation | Parse untrusted inputs into named domain types right at ingress; stop raw `Record<string, unknown>` shapes at the parser and trust typed values inside. |
| Schema-derived types | Derive variations via `Pick`, `Omit`, `Parameters`, `ReturnType`, `Awaited`, and `typeof` before duplicating interfaces. |
| Object arguments | Prefer named option objects over long positional parameter lists so call sites stay self-documenting (except hot loops, parsers, or tokenizers). |
| Real tests | Run real implementations and framework test primitives with leak/disposable checks; mock only external dependencies that cannot run locally. |
| Structured telemetry | Emit structured diagnostic logger events traceable by ID; remove `console.log` debugging from shipped code. |

## Code Patterns

See [references/patterns.md](references/patterns.md) for concrete good/bad TypeScript examples covering discriminated unions, branded primitives, schema boundary parsing, exhaustiveness checks, and utility types.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`cursor/plugins` `typescript-best-practices`](https://github.com/cursor/plugins/tree/main/pstack/skills/typescript-best-practices).
