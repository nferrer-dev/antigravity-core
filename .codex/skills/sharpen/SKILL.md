---
name: sharpen
description: Deepens an under-specified prompt into a sharper, evidence-backed brief before work starts without expanding feature scope or running the task. Use before complex implementation when tightening requirements and verification criteria. Do not use to execute the underlying task or for trivial one-line edits.
license: MIT
---

# Sharpen

Produce a **deeper** version of the user's prompt rather than a bigger one. Do **not** execute the underlying task; return only the analysis and the sharpened prompt.

## Pre-Rewrite Analysis

Before rewriting the prompt, answer these four questions directly:

1. **Expert practice:** What would a top practitioner in this domain check or enforce here that the prompt has not asked for yet?
2. **Rawest source material:** What primary, un-digested material (raw specs, source files, logs, measurements, protocol frames) should the work start from instead of second-hand summaries?
3. **Concrete methods and tools:** Which exact deterministic tools, checks, measurements, or protocols would that practitioner run?
4. **Independent proof:** What objective signal—other than the agent or user asserting it looks good—proves the final result is actually right?

## Prompt Rewrite Rules

- Rewrite the user's prompt to ask directly for those practices, primary sources, concrete methods, and independent checks without adding unrelated features.
- Instruct the downstream agent to prototype any technical choice that an experiment can settle and recommend one option grounded in observed measurements.
- Explicitly reserve product, UX, and subjective preference choices that no experiment can resolve for the user to decide.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`cursor/plugins` `sharpen`](https://github.com/cursor/plugins/tree/main/pstack/skills/sharpen).
