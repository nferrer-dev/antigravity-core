# Edge Cases & Heuristics: cli-for-agents

- **Never Block on Missing Flags**: Always accept every required input via explicit CLI flags or `--stdin`, failing immediately with a concrete example command instead of launching an interactive prompt.
- **Keep Discovery Layered**: Keep root `--help` concise and move detailed options plus runnable examples onto each subcommand's `--help` so unused commands never bloat agent context.
- **Guarantee Dry-Run and Idempotent Retries**: Support `--dry-run` on mutating subcommands and ensure repeated identical invocations report clean no-op status instead of duplicating side effects.
