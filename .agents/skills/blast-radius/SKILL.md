---
name: blast-radius
description: Audits small or deceptive code diffs to uncover hidden downstream breakage and prove the core safety assumption by executing real code. Use when checking what a code change could break elsewhere or reviewing a small diff you do not trust yet. Do not use for infrastructure or database Blast Radius Containment (BRC) mutation tables or routine style linting.
license: MIT
---

# Blast Radius

Find what a code change breaks somewhere else before it ships. Use this alongside `how` (what the code does) and `why` (why it is shaped that way) whenever a small diff looks risky or touches shared boundaries. Keep this distinct from the infrastructure/database Blast Radius Containment (`BRC`) state-mutation table protocol.

Listing static callers is only the baseline because symbol search misses serialization contracts, runtime ordering, external schemas, and downstream consumers.

## Do Not Trust Your Own Writeup

A blast-radius writeup that merely sounds plausible is worthless. Find the one or two load-bearing facts the change's safety depends on and prove them by running real code.

### Confidence Ladder

For each safety assumption, push proof as far down this ladder as practical and report where verification stopped:

1. Claimed in prose only (worthless on its own).
2. Pointed to an exact `file:line` in repository or library source.
3. Walked the failure path step by step and showed it cannot reach the bad state.
4. Executed a real script or test importing the actual shipped code that fails loudly if wrong.
5. Reproduced the behavior in the running application.

## Steps

1. **Inspect the full change:** Examine the diff, added/changed/deleted symbols, commit history, and implicit behavioral changes not spelled out in the diff.
2. **Isolate the core safety fact:** Identify the single invariant that clears most risk if true (for example, "this path only drops expired cache keys and never touches active entries"). Spend effort testing that core fact rather than listing speculative maybes.
3. **Trace past static symbol search:** Inspect pinned dependency sources, local patches, lifecycle timing (teardown, unmount, async microtasks), wire formats, JSON/DB column shapes, feature flags, and callers multiple hops downstream.
4. **Assess and separate risks honestly:** Keep confirmed risks with real likelihood, impact, and `file:line` citations; list checked-and-cleared paths separately. Never fabricate a caller or API, and record empty search results accurately.
5. **Execute the live proof:** Run a focused script or regression test against the real implementation and capture the observed output.
6. **Fan out on wide diffs:** For broad or high-risk diffs, send the same question to multiple independent reviewers (or models) in parallel and merge confirmed findings.

## Output Contract

- **What it does:** Summary of the change, including implicit side effects.
- **Core safety fact:** Statement of the key invariant, confidence ladder rung reached, and live proof output (or `unproven`).
- **Confirmed risks:** Failure mechanism, `file:line`, likelihood, cost, and reproduction check.
- **Cleared paths:** What was checked and why it is safe.
- **Pre-merge guard:** Cheapest test or repro script catching the real failure mode.

Keep reports direct via `plain-writing`, cite real `file:line` locations, and strip any private data or local paths before publishing.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`cursor/plugins` `blast-radius`](https://github.com/cursor/plugins/tree/main/pstack/skills/blast-radius).
