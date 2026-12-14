# Claude Code Harness

This tree is the Claude Code-native port of the Antigravity SOP: the staged workflow (Stage 0 comprehend-problem through Stage 5 coherence-bake), the consensus committees, the style skills, and the supporting agents and rules — re-expressed in Claude Code vocabulary (Task subagents, Skills, `.claude/agents`, `.mcp.json`).

## 4-Harness Isolation Rule

This repository runs four autonomous harnesses side by side with per-client failure isolation:

- **Antigravity** reads its peer Antigravity harness tree and the root `README.md`.
- **Claude Code** reads the root `CLAUDE.md` plus this `.claude/` tree and `.mcp.json`.
- **OpenAI Codex** reads its peer OpenAI Codex root instruction file and harness tree.
- **OpenCode** reads its peer OpenCode root instruction file and harness tree.

NEVER modify anything under the peer Antigravity harness tree, the peer OpenAI Codex harness tree, the peer OpenCode harness tree, or the root `README.md` from a Claude Code session. Changes to the Claude Code port belong exclusively in `CLAUDE.md`, `.claude/`, and `.mcp.json`.

## Adopting in Another Project

Copy four paths into the target repository root for a project-local setup:

1. `CLAUDE.md`
2. `.claude\` (this directory)
3. `harness_core\` (shared Python guard, telemetry, and validation modules)
4. `.mcp.json`

`.claude/hooks/ag_guard.py` and the `.claude/skills/*/scripts/*.py` shims
import shared modules from `harness_core\` at runtime and fail closed if
`harness_core\` is omitted.

Example copy (PowerShell, from the target repo root):

```powershell
$src = "C:\Projects\antigravity-core"
Copy-Item "$src\CLAUDE.md", "$src\.mcp.json" .
Copy-Item -Recurse "$src\.claude", "$src\harness_core" .
```

Do NOT junction or symlink `.claude\`: `.claude/tests/validate_tree.py` (`INV-9`)
enforces root-anchor integrity and rejects junction deployments. Prefer copying
the four paths above for project-local installs, or run the repository's global
sync tool (`sync_global_config.py --apply`) for user-level global setup.

Then run the `harness-scaffold` skill in the target repo to create `tests/`, the
`run_tests` scripts, and the telemetry artifact.

## Local Z3 Solver & CodeGraphContext

`.mcp.json` ships with `code-graph-context`, which requires the PyPI package: `pip install codegraphcontext` (the historical `npx @codegraphcontext/mcp-server` invocation is a nonexistent npm package — CodeGraphContext is distributed on PyPI). If `code-graph-context` is absent, `comprehend-problem` degrades gracefully to `.claude/skills/comprehend-problem/scripts/structural_graph_polyfill.py`. For Stage 0 logical verification, `comprehend-problem` runs the local Z3 solver directly via `.claude/skills/comprehend-problem/scripts/logical_z3_polyfill.py` (using `z3-solver` when installed or its stdlib finite-domain solver fallback), so no separate logical MCP server entry is needed in `.mcp.json`.
