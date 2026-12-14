---
name: no-prose
description: Audits unstructured agent-facing instructions, converts enforceable claims into code, types, lints, or tests, and prunes dead prose via blinded ablation. Use when trimming bloated agent constitutions, rules, or skill docs without weakening safety guards. Do not use for styling human-facing docs covered by plain-writing or iso-24495.
license: MIT
---

# No prose

Audit unstructured agent-facing text in scope, convert enforceable claims into executable checks, and retain only prose that proves value under controlled ablation. Apply `plain-writing` and `iso-24495` for human-facing prose quality; use this skill strictly to shrink agent-facing instruction bloat.

## 1. Inventory and classify

List every agent-facing instruction file in scope (`.agents/AGENTS.md`, `.agents/rules/*.md`, `.agents/skills/**/*.md`, and agent architecture docs) and record baseline byte counts. Classify each claim as restating code/types, mechanically enforceable, or an irreducible judgment call.

## 2. Enforce first and delete dead prose

1. Delete claims that restate code, types, package scripts, or rules an existing linter or validator already enforces.
2. Convert remaining mechanically enforceable claims into typed APIs, repository validator rules whose error names the replacement, or automated tests. Prove each new check fails on a real violation before deleting the duplicate prose.
3. Never delete operational, runtime, or security guardrails based on a speculative sketch; keep guardrails until real enforcing code exists and passes verification.
4. Keep always-on root files such as `.agents/AGENTS.md` limited to concise non-derivable invariants, routing task-specific judgment into on-demand skills or path-scoped rules.

If zero prose survives Step 2, stop and report concisely without ablation ceremony.

## 3. Run a blinded ablation eval on surviving prose

When significant agent-facing prose remains, run an isolated ablation across 1 or 2 real tasks with objective rubrics and probe tests:

1. Pre-register the prune rule before running any arm (drop larger text unless its median beats the smaller arm by the pre-set threshold with zero probe regressions).
2. Run isolated replicates comparing Condition A (full instructions/skills), Condition B (domain-only instructions), and Condition C (minimal root instructions only).
3. Audit raw transcripts for actual file opens and cross-branch leaks, grading blinded diffs with automated probes and an independent reviewer model.

## 4. Report, prune by the rule, and encode failures

Report median scores, replicate spreads, probe pass rates, and byte deltas before and after. Delete prose that fails the pre-registered threshold, and encode recurring failures into tests, types, or lints rather than adding more prose.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`cursor/plugins` `no-prose`](https://github.com/cursor/plugins/tree/main/pstack/skills/no-prose).
