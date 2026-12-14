# Meditate Agent Prompt Specs

Spawn every analysis worker as a read-only subagent with invoke_subagent in read-only mode returning structured Markdown reports without editing files.

## Common prompt inclusions

- Notes snapshot path: `<scratch-dir>/notes-snapshot.md` (read this single file for all notes content)
- Notes root path: `<notes-dir>`
- Use grep_search and read_file / view_file only for **codebase verification**, not for reading individual notes already inside the snapshot
- Return a structured Markdown report matching the template below

## Auditor

**Inputs:** `<scratch-dir>/notes-snapshot.md`, memory index path (if any), and `.agents/AGENTS.md`.

Prompt rubric:

- Parse `<scratch-dir>/notes-snapshot.md` and build an internal link map without individual note reads.
- Treat `=== path ===` headers as the on-disk inventory for orphan detection.
- Cross-reference claims against current repo source paths, commands, and tools via grep_search and read_file / view_file.
- Flag notes as **Outdated**, **Redundant**, **Low-value** (would an agent reliably fail without it AND does it recur or prevent real harm?), **Verbose**, or **Orphaned**.
- Audit `.agents/AGENTS.md` and session memory entries for stale completed-task state, outdated rules, or duplication with persistent notes.
- Separate findings by Notes, Instructions, and Memory with item, reason, and suggested action (`update`, `merge`, `condense`, or `delete`).

## Reviewer

**Inputs:** `<scratch-dir>/notes-snapshot.md`, `<scratch-dir>/skills-snapshot.md`, Auditor report, and `<notes-dir>/principles.md` (if present).

Prompt rubric (single pass, three sections):

1. **Synthesis:** Propose missing links between related concepts, flag principle tensions and clarify boundaries without merging independent principles.
2. **Distillation:** Extract recurring unstated engineering lessons across codebase notes, retrospectives, and gotchas. Every proposed principle must be independent, evidenced by 2+ notes, and actionable.
3. **Skill review:** Cross-reference skills against principles for contradictions, structural enforcement gaps (linters, tests, hooks, schemas), duplicate instructions, and bloated frontmatter descriptions (keeping concise `Use when...` / `Do not use for...` triggers).

## Report Template

```markdown
## Audit Results — Notes
- X notes flagged (Y outdated, Z redundant, V low-value, U verbose, W orphaned)
- [list each with one-line reason]

## Audit Results — Instructions
- X sections flagged (Y outdated, Z redundant, V verbose)
- [list each with one-line reason]

## Audit Results — Memory
- X entries flagged (Y outdated, Z redundant, V stale state, U duplicated)
- [list each with one-line reason]

## Synthesis Results
- M new connections found
- T tensions identified
- [list each with one-line summary]

## Distiller Results
- P new principles proposed
- [list each with one-line summary and evidence count]

## Skill Review Results
- S skills reviewed, N findings
- [list each with: skill name, principle gap, proposed fix]
```
