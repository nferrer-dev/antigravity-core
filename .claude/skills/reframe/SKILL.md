---
name: reframe
description: Maps a vague problem description onto verified expert terminology and neighboring-field analogies before rewriting the brief. Use when translating rough user descriptions into precise domain concepts and searchable terms. Do not use for direct code implementation or unverified citation generation.
license: MIT
---

# Reframe

Teach the user the precise domain vocabulary for what they are building, starting directly from their own files, code, and description rather than a pre-digested summary.

## Disambiguation

If the user's description fits more than one distinct problem shape:

1. List the two or three candidate problem types, each with the exact technical term that names it and the observable sign that distinguishes it from the others.
2. Select the most likely problem type, explain why based on repository evidence, and proceed with its terminology.

## Reframe Steps

1. **Ranked domain terms (`8` to `12` terms):** Rank by how strongly each concept changes implementation decisions. For each term provide:
   - The term and a one-sentence plain-language meaning.
   - Which part of the user's system or description it names.
   - One verified external project, paper, or canonical system using the term that way (with a live-checked link).
   - What concrete capability or constraint it enables asking an agent for.
2. **Neighboring fields (`2` to `3` fields):** Identify adjacent domains that solved the same structural problem under different names. For each, note what transfers cleanly, where the analogy breaks down, and which new terms carry back.
3. **Missing concerns:** Call out critical operational or architectural factors the original description omitted.
4. **Rewritten description:** Rewrite the user's problem statement using the clarified domain terms.

## Verification Rule

Open and verify every external link you include to confirm it uses the term as described. Cut any citation or link you cannot directly confirm. Keep every section concise with zero filler.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`cursor/plugins` `reframe`](https://github.com/cursor/plugins/tree/main/pstack/skills/reframe).
