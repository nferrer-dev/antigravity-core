---
name: cli-for-agents
description: Designs and reviews CLIs so autonomous coding agents run them reliably with non-interactive flags, layered --help examples, stdin pipelines, actionable errors, idempotency, and --dry-run safety. Use when building a CLI, adding subcommands, writing --help text, or reviewing terminal UX for agent automation. Do not use for web or GUI layouts or internal non-CLI library APIs.
license: MIT
---

# CLI for Agents

Human-oriented CLIs frequently stall coding agents through interactive arrow-key prompts, sprawling manual pages, and `--help` output lacking runnable examples. Design commands to run headlessly and compose cleanly in pipelines.

## Non-Interactive First

- Express every input as a named flag or flag value without arrow keys, menus, or timed prompts.
- When flags are missing, only fall back to interactive prompts if a TTY is intentionally requested; never trap headless callers in interactive mode.

```text
# Bad:  mycli deploy          -> "? Which environment? (use arrow keys)"
# Good: mycli deploy --env staging
```

## Discoverability Without Context Bloat

- Support incremental discovery (`mycli --help`, then `mycli deploy --help`) instead of dumping an entire manual on every command.
- Keep subcommand documentation scoped to that subcommand so unused commands stay out of agent context.

## `--help` With Concrete Examples

- Provide `--help` on the root CLI and every subcommand.
- Include an `Examples:` section with real copy-pasteable invocations because examples guide command composition better than abstract prose.

```text
Options:
  --env     Target environment (staging, production)
  --tag     Image tag (default: latest)
  --force   Skip confirmation

Examples:
  mycli deploy --env staging
  mycli deploy --env production --tag v1.2.3
  mycli deploy --env staging --force
```

## `stdin`, Flags, and Pipelines

- Support `--stdin` or standard input where structured payloads apply (for example, `cat config.json | mycli config import --stdin`).
- Avoid brittle positional-argument ordering or interactive fallbacks for omitted inputs.
- Return clean parseable output modes (`--output json` or scalar values) so commands compose in shell pipelines.

## Fail Fast With Actionable Errors

- On missing required flags or invalid arguments, exit non-zero immediately with a clear error and a **valid example invocation**, never hanging on stdin.

```text
Error: No image tag specified.
  mycli deploy --env staging --tag <image-tag>
  Available tags: mycli build list --output tags
```

## Idempotency

- Agents retry failed or timed-out commands automatically. Running the same mutating command twice with identical inputs must be safe (explicit no-op or `"already done"`), never creating duplicate records.

## Destructive Actions

- Provide `--dry-run` so agents can preview changes before mutating state.
- Provide `--yes` / `--force` to bypass confirmation prompts explicitly while preserving safe defaults for human operators.

## Predictable Command Structure

- Follow consistent `resource` + `verb` naming across the CLI (for example, if `mycli service list` exists, `mycli deploy list` and `mycli config list` should share the same shape).

## Structured Success Output

- Emit machine-useful identifiers, URLs, paths, and durations on stdout in predictable plain-text key/value or JSON output rather than decorative spinners alone.

```text
deployed v1.2.3 to staging
url: https://staging.myapp.com
deploy_id: dep_abc123
duration: 34s
```

## Review Checklist

Check every existing or new CLI against: non-interactive flags, layered subcommand `--help`, runnable `--help` examples, `--stdin`/pipeline support, fast actionable errors, idempotency, `--dry-run`, confirmation bypass flags, consistent `resource verb` structure, and structured success output.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Cursor`, author Eric Zakariasson) from [`cursor/plugins` `cli-for-agents`](https://github.com/cursor/plugins/tree/main/cli-for-agent/skills/cli-for-agents).
