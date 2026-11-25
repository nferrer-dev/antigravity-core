# Claude Code Harness

This tree is the Claude Code-native port of the Antigravity SOP: the staged workflow (Stage 0 comprehend-problem through Stage 5 coherence-bake), the consensus committees, the style skills, and the supporting agents and rules — re-expressed in Claude Code vocabulary (Task subagents, Skills, `.claude/agents`, `.mcp.json`).

## Tri-Harness Isolation Rule

This repository runs three autonomous harnesses side by side with per-client failure isolation:

- **Antigravity** reads its peer Antigravity harness tree and the root `README.md`.
- **Claude Code** reads the root `CLAUDE.md` plus this `.claude/` tree and `.mcp.json`.
- **OpenAI Codex** reads its peer OpenAI Codex root instruction file and harness tree.

NEVER modify anything under the peer Antigravity harness tree, the peer OpenAI Codex harness tree, or the root `README.md` from a Claude Code session. Changes to the Claude Code port belong exclusively in `CLAUDE.md`, `.claude/`, and `.mcp.json`.

## Adopting in Another Project

Copy (or junction, to track updates from this repo) three things into the target repository root:

1. `CLAUDE.md`
2. `.claude\` (this directory)
3. `.mcp.json`

Junction example (PowerShell, from the target repo root):

```powershell
New-Item -ItemType Junction -Path .claude -Target C:\Projects\antigravity-core\.claude
Copy-Item C:\Projects\antigravity-core\CLAUDE.md, C:\Projects\antigravity-core\.mcp.json .
```

Then run the `harness-scaffold` skill in the target repo to create `tests/`, the `run_tests` scripts, and the telemetry artifact.

## Optional MCP Server: chiasmus

`.mcp.json` ships with only `code-graph-context`, which requires the PyPI package: `pip install codegraphcontext` (the historical `npx @codegraphcontext/mcp-server` invocation is a nonexistent npm package — CodeGraphContext is distributed on PyPI). If the package is absent, `comprehend-problem` degrades gracefully to its bundled Python polyfill. The `chiasmus` logical engine is likewise not installed on every machine; when you have it, add this entry to `mcpServers` in `.mcp.json`:

```json
"chiasmus": {
  "command": "python",
  "args": ["-m", "chiasmus.mcp"]
}
```
