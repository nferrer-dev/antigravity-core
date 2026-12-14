---
name: teach
description: Explains a subsystem, change, or concept in plain conversational English by combining how it works with why it was built that way. Use when asked to teach, onboard, or break down an unfamiliar architecture step by step. Do not use for modifying code or running benchmarks.
license: MIT
---

# Teach

Explain what a thing is, how it works, and why it is built that way in one plain account at the reader's pace. The goal is understanding, not changing code.

## Combine how and why

Teach builds on [how](../how/SKILL.md) and [why](../why/SKILL.md). Get oriented in the files using file reading, then delegate runtime exploration to `how` and historical rationale to `why` (running them in parallel when appropriate for a full subsystem). Blend their findings into one plain explanation while keeping `why`'s confidence qualifiers and uncertainty hedges intact.

## Teaching guidelines

1. **Target what they need:** Pick the few concepts the reader needs based on why they asked and skip basics they already know.
2. **Lead with a plain definition:** Name the concept in everyday engineering terms, tie it immediately to the concrete repo case, and give a short 1 to 2 sentence core answer before offering deeper layers.
3. **Keep it natural, not theatrical:** Avoid quizzes, fake pauses, or framing clichés such as "at its core" or "here is the tricky part". Offer concrete follow-ups at the end.
4. **Build diagrams progressively:** When explaining three or more interacting parts, draw a short progressive series of Mermaid diagrams (or spatial sketches via an image or diagram generation tool if available) adding one piece per diagram rather than one dense diagram at the end.
5. **Apply plain-writing:** Write short active-voice sentences with consistent terms, concrete mechanisms, and zero em dashes or filler prose.

## Output

Deliver the explanation directly (never a status report about running tools), leading with the main point, then what it is, how it works, why it exists, and optional threads worth exploring next.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`cursor/plugins` `teach`](https://github.com/cursor/plugins/tree/main/pstack/skills/teach).
