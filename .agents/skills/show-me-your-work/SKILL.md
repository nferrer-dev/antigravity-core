---
name: show-me-your-work
description: Maintains an append-only TSV decision trail logging what was chosen, why, resolving evidence pointers, and verification outcomes. Use for long-running, multi-phase, or unattended work requiring a reviewable audit trail. Do not use as a replacement for hash-chained causal telemetry.
license: MIT
---

# Show me your work

Keep one canonical append-only decision trail alongside (not replacing) harness causal telemetry.

## The format

Use a single TSV file with one row per decision, single-line cells, and evidence pointers rather than prose. Copy [references/decision-log-template.tsv](references/decision-log-template.tsv) to initialize a log with the six columns:

- **ts:** UTC ISO-8601 timestamp.
- **phase:** Workflow phase or workstream.
- **decision:** Concrete action or choice made (one line).
- **why:** Plain-English rationale (apply `plain-writing`, no jargon tags).
- **evidence:** Resolvable pointer (commit SHA, `file:line`, artifact path, or test summary).
- **result:** Outcome state (`tests green`, `reverted`, `INCONCLUSIVE`, `open`).

```tsv
ts	phase	decision	why	evidence	result
2026-12-13T09:02:00Z	frame	counted affected modules before editing	size the blast radius before multi-file edits	commit 3a9f1c2	5 files scoped
2026-12-13T11:15:00Z	impl	kept existing API contract unchanged	avoid breaking downstream callers	file:src/api.py:42	tests green
```

## Logging a row

Write plain teammate-readable cells (`plain-writing` applies to log text). Invoke the cross-platform Python helper via run_command:

```powershell
python -B .agents/skills/show-me-your-work/scripts/log.py <logfile> <phase> <decision> <why> <evidence> <result>
```

The helper stamps UTC `ts`, initializes the header once when empty, flattens tabs/CR/LF to spaces, and prefixes cells whose first non-space character is `=`, `+`, `-`, or `@` with a single quote to prevent spreadsheet formula injection.

Log meaningful decision forks, completed units with test results, pivots/reverts, blockers, and loop iterations. When a new run appends to an existing log, begin with a `start` row recording the prior `ts` range and current run/agent identifier.

## Where it lives

Keep the TSV log as an untracked scratch/working artifact (for example `scratch/decisions.tsv` or `scratch/<task-slug>.tsv`) by default; commit it only when explicitly requested for reviewer auditability.

## Rules

- **Append-only:** Never edit or delete prior rows; append a superseding row when correcting an earlier call.
- **Prefer scripted evidence:** Link outputs produced by deterministic verification scripts over manual claims.

## Audit the log against the transcript

Before handing work back, verify this run's stretch of rows (from each `start` row of the current run forward) against the active session's execution record: confirm every row reflects a real action, every evidence pointer resolves and matches claims, and no pivot or abandoned attempt was omitted. Supersede any inaccurate row with a new corrective row rather than editing history.

## Cross-model review of the trail

When running high-stakes or unattended work, spawn a read-only subagent with invoke_subagent (ideally on an independent reviewer model) to scan the TSV trail and execution log for weak evidence, skipped verification, premature/risky choices, or blind spots. End your hand-off with an `Attention` section naming the reviewer and listing flagged rows or `No flags`.

## Reviewing the trail

Read top to bottom, resolve evidence pointers, and inspect rendered columns (for example with `python -B -c` / `Import-Csv -Delimiter "\t"` on Windows or `column -s$'\t' -t` on POSIX).

## Composing this skill

Other workflows that maintain an audit TSV should reference `show-me-your-work` directly rather than redefining the six-column schema or building separate TSV sanitizers.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`cursor/plugins` `show-me-your-work`](https://github.com/cursor/plugins/tree/main/pstack/skills/show-me-your-work).
