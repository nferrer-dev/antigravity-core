---
name: correct
description: Identifies recurring agent mistakes in a repository and eliminates each class structurally through architecture, types, lints, tests, or last-resort rules. Use when repeated review feedback or user corrections show an avoidable failure pattern. Do not use for one-off typo fixes or weakening runtime security guards.
license: MIT
---

# Correct

When the operator keeps correcting agents for the same mistake, change the repository so the next agent cannot repeat it. Assume every contributor only sees the files it opened, copies the nearest example, and takes the shortest path that compiles. Design the repo so a locally natural change is globally correct.

## Find the mistake classes

Inspect recent commits, reverts, review comments, `.agents/AGENTS.md`, `.agents/rules/`, and workaround comments using read_file / view_file and grep_search. Group recurring failures into classes once a pattern has happened at least twice.

## Fix each class at the highest level that works

1. **Eliminate it with architecture:** Give each piece of state one canonical owner and each workflow one supported path. Replace hand-synced duplicates with one source of truth, and remove dead legacy patterns an agent might copy.
2. **Enforce it with types and lints:** Make invalid states unrepresentable, or add a repository lint/validator check whose error message names the exact replacement file, type, or helper.
3. **Test the behavior:** Fix or remove brittle tests that pass when real behavior breaks or fail on harmless internal refactors.
4. **Write docs or edge-case rules last:** Only use prose rules (`skill-evolve` companion `*-edge-cases.md` or scoped rules) for judgment calls that cannot be checked mechanically. Never weaken or bypass runtime security guards or pre-commit hooks.

## Fix and prove

Fix the highest-frequency mistake classes one scoped commit at a time, proving each new check fails on a real past mistake before passing on clean code. Keep any temporary exception inline with its reason, expiry, and human approval.

## Keep the rule table

Maintain a compact enforcement mapping in `.agents/rules/` or `.agents/AGENTS.md` (respecting instruction size limits) pairing durable judgment rules with what enforces them, retiring rules once structural enforcement makes the failure impossible. Close by reporting each mistake class, its evidence, the enforcement level chosen, and why any higher level did not apply.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`cursor/plugins` `correct`](https://github.com/cursor/plugins/tree/main/pstack/skills/correct).
