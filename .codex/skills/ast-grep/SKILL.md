---
name: ast-grep
description: Structural AST code search and refactoring via the ast-grep CLI when code shape, nesting, or element relationships matter. Use when searching or rewriting code patterns structurally across languages. Do not use for simple text or identifier lookups.
license: MIT
---

# ast-grep

Use the `ast-grep` CLI for structural Abstract Syntax Tree (AST) search and refactoring when syntax shape, nesting, or node relationships matter (for example, finding async functions without error handling or rewriting call signatures). Use plain text search for simple literal or identifier lookups.

Always invoke `ast-grep` directly rather than `sg` (`sg` is deprecated as of v0.51.4 and can collide with shell aliases or POSIX `sg`).

## Workflow

1. Write a minimal test snippet representing the target code.
2. Draft the rule (start with `pattern`, then escalate to `kind` + `has`/`inside` if needed).
3. Test the rule against the snippet with `--stdin` before scanning the repository.
4. Run the verified pattern or rule across the target directory.

## Critical Gotchas

### Always use `stopBy: end` on relational rules

Without `stopBy: end`, `has` and `inside` stop at the first non-matching neighbor instead of traversing the full subtree:

```yaml
# WRONG — misses deeply nested matches
has:
  pattern: await $EXPR

# RIGHT
has:
  pattern: await $EXPR
  stopBy: end
```

### Protect metavariables from shell expansion

Shells expand `$VAR` inside double quotes. Quote patterns and inline YAML rules literally:

```bash
# POSIX shell: single-quote patterns and inline rules
ast-grep scan --inline-rules 'id: test
language: javascript
rule:
  pattern: await $EXPR' .
```

```powershell
# Windows PowerShell: use single quotes or a single-quoted here-string (@' ... '@)
$rule = @'
id: test
language: javascript
rule:
  pattern: await $EXPR
'@
ast-grep scan --inline-rules $rule .
```

### Metavariables must be the sole content of an AST node

These **do not work**: `obj.on$EVENT`, `"Hello $WORLD"`, `a $OP b`, `$jq`.

Use `$VAR` for a single named node, `$$OP` for a single unnamed node (operators, punctuation), and `$$$ARGS` for zero-or-more nodes.

## Testing with --stdin

```bash
# POSIX shell
printf '%s\n' 'async function test() { await fetch(); }' | ast-grep scan --inline-rules 'id: test
language: javascript
rule:
  kind: function_declaration
  has:
    pattern: await $EXPR
    stopBy: end' --stdin
```

```powershell
# Windows PowerShell
$rule = @'
id: test
language: javascript
rule:
  kind: function_declaration
  has:
    pattern: await $EXPR
    stopBy: end
'@
'async function test() { await fetch(); }' | ast-grep scan --inline-rules $rule --stdin
```

## Debugging with --debug-query

When a rule fails to match, inspect the parsed syntax tree to find the exact `kind` names:

```bash
ast-grep run --pattern 'your code here' --lang javascript --debug-query=cst
```

Supported formats: `cst` (all nodes), `ast` (named nodes only), and `pattern` (how `ast-grep` parses your pattern).

## Rule Syntax

See [references/rule_reference.md](references/rule_reference.md) for the full atomic, relational, composite, and metavariable rule reference.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`poteto/noodle`](https://github.com/poteto/noodle) (`ast-grep` skill on `main`).
