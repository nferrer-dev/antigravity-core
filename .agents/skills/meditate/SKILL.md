---
name: meditate
description: Audits and prunes a notes vault, distills recurring engineering principles, and reviews skills for contradictions or structural enforcement gaps. Use when asked to consolidate notes, prune stale vault entries, or review skill alignment. Do not use for mining raw session JSONL transcripts (use ruminate).
license: MIT
---

# Meditate

Audit a notes vault and skill catalog to prune stale noise, surface cross-cutting principles, and convert repeated lessons into deterministic structure. Keep notes lean and high-signal: retain only knowledge that prevents repeated mistakes, recurs frequently, or guards high-impact operations.

## Autonomous Session Mode

- Keep changes minimal and reversible: confirm with the user (following Blast Radius Containment) before deleting user notes or rewriting shared principles.
- Do not auto-commit or bypass repository review gates unless explicitly authorized.

## Process

Track progress using your step checklist across all seven steps.

### 1. Build snapshots

Run the cross-platform snapshot helper with run_command into a temporary scratch folder outside git tracking:

```powershell
python -B .agents/skills/meditate/scripts/snapshot.py <notes-dir> <scratch-dir>/notes-snapshot.md
python -B .agents/skills/meditate/scripts/snapshot.py .agents/skills/ <scratch-dir>/skills-snapshot.md
```

Files are delimited with `=== <relative-path> ===` headers. Locate any active session memory or constitution file (`.agents/AGENTS.md`) as well.

### 2. Auditor (blocking — its report feeds step 3)

Spawn a read-only subagent with invoke_subagent following `Auditor` in [references/agents.md](references/agents.md). Inputs: `<scratch-dir>/notes-snapshot.md`, any memory index path, and `.agents/AGENTS.md`. Audits notes, instructions, and memories for staleness, redundancy, low value, verbosity, and orphans.

**Early-exit gate:** If the auditor finds fewer than 3 actionable items, skip step 3 and go directly to step 4.

### 3. Reviewer (after auditor completes)

Spawn a read-only subagent with invoke_subagent following `Reviewer` in [references/agents.md](references/agents.md). Inputs: `<scratch-dir>/notes-snapshot.md`, `<scratch-dir>/skills-snapshot.md`, the auditor report, and the principles index. Synthesizes missing links/tensions, distills independent principles (evidenced by 2+ notes), and cross-references skills against principles and `skill-creator` structural hygiene.

### 4. Review reports

Present the consolidated report to the user using the template in [references/agents.md](references/agents.md).

### 5. Route skill-specific learnings

When findings belong in a skill rather than general notes, apply them through `skill-evolve` (compact `*-edge-cases.md` bullets) or update `SKILL.md`/`references/` directly, preserving multi-harness parity and `skill_creator_gate.py` limits.

### 6. Apply changes

Apply approved edits cleanly:

- **Outdated / low-value / redundant notes:** Update, merge into the stronger note, or remove after user confirmation.
- **Verbose notes & bloated skill descriptions:** Condense in place while keeping trigger clauses (`Use when...` / `Do not use for...`).
- **New connections & tensions:** Add cross-links and clarify boundary conditions.
- **New independent principles:** Add only genuinely independent, multi-note principles to the principles index.

### 7. Housekeep

Remove temporary `<scratch-dir>` snapshot files, update the notes index for added/moved files, and run tree validation if any skills changed.

## Summary

```markdown
## Meditate Summary
- Pruned: [N notes deleted, M condensed, K merged]
- Extracted: [N new principles, with one-line summary + evidence count]
- Skill review: [N findings, M applied]
- Housekeep: [scratch files cleaned, index updated]
```

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`poteto/noodle`](https://github.com/poteto/noodle) (`meditate` skill on `main`).
