---
name: how
description: Explains how a subsystem, runtime flow, or ownership boundary works by exploring the codebase from multiple angles and optionally running an independent architectural critique. Use for how-does-X-work walkthroughs, placement questions, or pre-refactor mental models. Do not use for commit history rationale (use why).
license: MIT
---

# How

Explore the codebase to answer how a subsystem works at the level of a senior engineer onboarding onto it: enough to build an accurate mental model without turning into line-by-line annotated source. Pair with [why](../why/SKILL.md) when historical design rationale is also needed.

Two modes: **Explain** (default) and **Critique** (explain first, then spawn independent reviewers to surface architectural problems).

## Explain Mode

### Step 1 — Understand the Question and Assess Complexity

Identify scope (state your interpretation if ambiguous and start exploring). Choose the path:

- **Simple** (single module, small utility, focused function): Skip parallel explorers; spawn one explorer-explainer directly (Step 2b).
- **Complex** (multi-file subsystem, cross-cutting feature flow, broad architecture): Launch 2 to 4 parallel explorers along disjoint angles first (Step 2a), then synthesize (Step 3).

### Step 2a — Explore (complex questions only)

Decompose the subsystem into 2 to 4 distinct slices (for example: data model/state, execution pipeline, and boundary/error handling). Spawn parallel read-only subagents via invoke_subagent in read-only mode using [references/explorer-prompt.md](references/explorer-prompt.md) plus each worker's assigned angle, insisting on reading real source via read_file / view_file and grep_search without guessing.

### Step 2b — Direct Explain (simple questions)

Spawn a read-only subagent via invoke_subagent following [references/explainer-prompt.md](references/explainer-prompt.md) to trace the code via read_file / view_file and grep_search and write the explanation directly.

### Step 3 — Synthesize (complex questions only)

Once all explorers return, spawn a read-only subagent via invoke_subagent with all explorer findings and [references/explainer-prompt.md](references/explainer-prompt.md) to reconcile overlaps, verify contradictions directly in source, and write one unified explanation (`Overview`, `Key Concepts`, `How It Works`, `Where Things Live`, `Gotchas`).

### Step 4 — Present

Present the explanation directly, preserving concrete file paths, symbol names, diagrams, and honest open questions.

## Critique Mode

Triggered when the caller asks for architectural flaws, bottlenecks, or structural risks alongside understanding:

1. **Explain first:** Complete Explain Mode so every reviewer shares an accurate map.
2. **Spawn critics:** Launch 2 to 3 independent read-only reviewers (using distinct reviewer models when available) with [references/critic-prompt.md](references/critic-prompt.md), [references/critique-rubric.md](references/critique-rubric.md), the explanation, and concrete file paths.
3. **Lead judgment:** Categorize findings pragmatically (`Act on`, `Consider`, `Noted`, `Dismissed`) and present the explanation first with the critique verdict below it.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`poteto/how`](https://github.com/poteto/how) (compared with `cursor/plugins` `how`).
