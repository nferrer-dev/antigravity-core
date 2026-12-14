---
name: interrogate
description: Runs empirical-proof-only adversarial stress testing across a diff, pull request, or design where only findings proven by live command execution survive. Use when challenging code changes to find blind spots or hidden failures. Do not use for routine style reviews or applying fixes directly.
license: MIT
---

# Interrogate

Independent adversaries try to break a code change or design. A finding survives **only** when a live execution run proves it breaks the intended behavior. Report verified findings without applying fixes.

## Frame

- **Define scope:** Use the user-specified scope, or the full branch diff from merge base through current working tree changes.
- **Restate intent clearly:** Summarize what the change intends to achieve in plain language from the request, commit history, and change description. Ask the user to clarify if intent is ambiguous before testing.

## Fan Out

Run independent adversarial reviewers concurrently in isolated read-only or worktree contexts (zero shared context between adversaries), copying any uncommitted scoped changes into each test sandbox. Give every reviewer the scope, restated intent, and this exact mandate:

> Try to break this change. Prove every finding by executing real code: a failing test, a reproduction script, or command output showing incorrect behavior. For a design or plan, prototype or probe the live tree. Keep any reproduction scripts inside your isolated sandbox. For each finding, report a title, exact command, observed output, and required output. Omit everything you did not execute, including style, naming, structure, and risks contingent on hypothetical future changes. Zero verified findings is a valid result.

## Verify

1. Independently re-run the exact reproduction command for every candidate finding.
2. Keep a finding only when observed execution output fails and genuinely violates the stated intent.
3. Discard unverified, non-reproducible, or out-of-scope items (recording counts and reasons).
4. Merge distinct findings that trace back to a single root cause. Keep every independently verified finding across all reviewers rather than filtering to one reviewer's output.

## Output Contract

- **Intent:** Plain-language restatement of the change's goal.
- **Findings:** For each verified finding, list the reproduction command, observed failing output, intent violation, and confirming reviewers (or state `No verified findings` when none survive).
- **Dropped:** Count of dropped candidate findings and why they failed verification.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`cursor/plugins` `interrogate`](https://github.com/cursor/plugins/tree/main/pstack/skills/interrogate).
