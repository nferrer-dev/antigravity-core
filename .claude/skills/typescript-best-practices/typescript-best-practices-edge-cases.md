# Edge Cases & Heuristics: typescript-best-practices

- **Validate at External Boundaries**: Parse untrusted inputs into named domain types using the project's schema validator (`z.infer`) rather than trusting `Record<string, unknown>` internally.
- **Ban Unsafe Type Escapes**: Never silence compiler checks with `as` assertions or `any`; narrow via discriminated unions, `in`, `typeof`/`instanceof`, or `satisfies`, and prove `switch` exhaustiveness with `never`.
- **Verify Type Guards Actually Validate**: Every user-defined `isX`/`hasX` type guard must perform real runtime property checks matching its return predicate so callers never inherit false safety.
- **Pair With Style Rules**: Apply `typescript-best-practices` for strict type-system discipline alongside `style-js` formatting and Airbnb JavaScript/TypeScript linter invariants.
