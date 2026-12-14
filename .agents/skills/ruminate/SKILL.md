---
name: ruminate
description: Extracts and mines past Claude, Codex, and Antigravity conversation transcripts for uncaptured user corrections, preferences, and recurring technical lessons. Use when reviewing past session history to extract durable workflow improvements. Do not use for single-vault note pruning (use meditate).
license: MIT
---

# Ruminate

Mine past conversation history for durable knowledge that was never captured in persistent notes or skills. Complements `meditate` (notes vault audit) by scanning archived transcripts across Claude Code, Codex, and Antigravity.

## Process

Track progress using your step checklist across all seven steps.

### 1. Read existing notes

Build a snapshot of the target notes directory using `meditate`:

```powershell
python -B .agents/skills/meditate/scripts/snapshot.py <notes-dir> <scratch-dir>/notes-snapshot-ruminate.md
```

Pass `<scratch-dir>/notes-snapshot-ruminate.md` to analysis workers so they skip topics already documented.

### 2. Locate conversations

Pass `--auto-discover` to inspect existing default user-level Claude project transcripts, Codex sessions, and Antigravity brain logs on the host, or pass explicit paths (`--claude-dir <dir>`, `--codex-dir <dir>`, `--antigravity-dir <dir>`). Filter by repository path with `--cwd <repo-root>` and date range with `--from YYYY-MM-DD` / `--to YYYY-MM-DD`.

### 3. Extract conversations

Run the cross-platform extractor via run_command:

```powershell
python -B .agents/skills/ruminate/scripts/extract-conversations.py <scratch-dir>/ruminate-out --auto-discover --cwd <repo-root> --batches 4
```

Pick `--batches N` (~1 batch per 20 extracted conversations, between 2 and 10). Output manifests land in `<scratch-dir>/ruminate-out/batches/batch_*.txt`.

### 4. Spawn analysis team

Spawn parallel read-only subagents with invoke_subagent (one worker per `batch_N.txt`). Provide each worker with its batch manifest path, output findings file `<scratch-dir>/ruminate-out/findings_N.md`, and topics already covered in existing notes. Instruct workers to cite `[PROVIDER]`, `[CWD]`, and `[SOURCE_FILE]` headers while extracting:

- **User corrections:** Cases where the user corrected an approach, command, or assumption.
- **Recurring preferences:** Style, tooling, or communication rules requested repeatedly.
- **Technical learnings:** Repo-specific gotchas, schemas, and invariants discovered.
- **Workflow patterns & friction:** Repeated wasted steps or capability gaps.

### 5. Synthesize

Read all `findings_N.md` outputs, cross-reference against the notes snapshot, and deduplicate across batches. Keep only findings backed by:

- **Frequency:** Repeated across multiple sessions (skip isolated one-offs).
- **Factual correction:** Fixes an outdated or inaccurate note in the vault.
- **Impact:** Prevents multi-round rework or safety mistakes in future sessions.

### 6. Present and apply

Present candidate findings in a Markdown table (`Finding | Frequency / Evidence | Proposed Action`), clearly distinguishing one-offs from recurring patterns, and ask the user which changes to apply.

- Route skill-specific heuristics through `skill-evolve` (`*-edge-cases.md`) or update the relevant skill across all mirrored harness trees while preserving repo parity.
- Route personal preferences or durable notes only to user-approved note locations (never commit private data or personal paths into public repositories).

### 7. Clean up

Remove temporary extraction artifacts under `<scratch-dir>/ruminate-out` cleanly using safe Python `shutil.rmtree` on that specific scratch folder (never run broad recursive deletes outside scratch).

## Guidelines

- **Filter aggressively:** Surface 3 high-signal patterns rather than 10 noisy one-offs.
- **Prefer updating existing notes:** Consolidate into existing topics instead of proliferating redundant files.
- **Quote user corrections verbatim** (excluding any secrets or credentials) alongside their source file pointer.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`poteto/noodle`](https://github.com/poteto/noodle) (`ruminate` skill on `main`).
