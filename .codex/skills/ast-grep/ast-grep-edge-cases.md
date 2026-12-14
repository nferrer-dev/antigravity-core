# Edge Cases & Heuristics: ast-grep

- **Invoke ast-grep Instead of sg**: Always run the `ast-grep` CLI binary directly because `sg` is deprecated as of v0.51.4 and collides with shell aliases or POSIX `sg`.
- **Protect Metavariables from Shell Expansion**: Wrap patterns and inline YAML rules in single quotes or PowerShell single-quoted here-strings (`@'...'@`) so `$VAR`, `$$OP`, and `$$$ARGS` are never expanded by the shell.
- **Always Set stopBy end on Relational Rules**: Include `stopBy: end` in `has` and `inside` rules unless immediate-neighbor matching is intentional, or deeply nested matches will be silently missed.
- **Validate Rules with stdin First**: Test every new pattern or inline YAML rule against a minimal `--stdin` snippet and inspect mismatches with `--debug-query=cst` before scanning a full repository.
