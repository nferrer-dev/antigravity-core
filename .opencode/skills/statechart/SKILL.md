---
name: statechart
description: Checks a TLA+ model with TLC or a Lean 4 theorem and draws Mermaid statecharts, lemma dependency graphs, and proof trees. Use when verifying or visualizing TLA+ state spaces or Lean 4 proof obligations. Do not use for Quint or Z3 checks without TLA+ or Lean 4 inputs.
license: MIT
---

# Statechart

Draw how a TLA+ system moves between states or how a Lean 4 proof works, in plain words.

## Run

Run `.opencode/skills/statechart/scripts/statechart_runner.py` with Python (`python -B`), which launches the bundled TypeScript engine via Node (`22.18..22.x` or `>= 23.6`), Bun (`>= 1.1.5`), or Deno (`>= 2.0`) on both Windows and POSIX. Run `--doctor` first to inspect installed runtimes, and `--self-test` for an offline smoke check. `--out DIR` must point to a new or empty directory outside the repository checkout.

### TLA+ models

Work in a scratch folder outside the repository checkout, write a `.tla` spec and `.cfg`, and run:

```powershell
python -B .opencode/skills/statechart/scripts/statechart_runner.py SPEC.tla [--config FILE] [--view FILE] [--out DIR] [--tla2tools JAR] [--java BIN]
```

If `mise` is absent (for example on Windows with system Java 11+/21), set `TLA2TOOLS=<path-to-tla2tools.jar>` and `JAVA=java` (or pass `--tla2tools` and `--java`). `--tactics` applies only to `.lean` files and exits `2` on `.tla` inputs.

### Lean 4 proofs

Run against a standalone `.lean` file or a Lake package pinned to Lean `v4.34.1`:

```powershell
python -B .opencode/skills/statechart/scripts/statechart_runner.py FILE.lean THEOREM [--view FILE] [--tactics] [--out DIR]
```

- `THEOREM` takes a full declaration name or unique dotted suffix; unsafe or non-theorem declarations exit `2`.
- Always pass `--out <scratch-dir>` outside the repo checkout so generated files stay untracked; Lake packages run `lake setup-file` in place, so copy Lake packages to a temp folder first.
- `--view FILE` supplies plain-English titles, lemma labels, subgraphs, and proof-branch labels; `--tactics` shows raw tactic lines inside `proof.mmd`.
- Toolchain lookup checks `LEAN_SYSROOT`, then `lean`/`lake` on `PATH`, then `mise` pinned to `v4.34.1`; unsupported versions exit `2`.

## TLA+ workflow

### Write the spec

- Express each user-visible rule as an `INVARIANT` without weakening rules to force a pass.
- Write `Next` as a top-level disjunction of named actions so TLC labels arrows distinctly.
- Add an explicit stuttering/done action for terminal states when checking `NoDeadlock` (`CHECK_DEADLOCK`).

### Pick the TLA+ chart

Supply a `--view FILE` JS module exporting pure `state(vars)` (returning a string for flat states, array for nested hierarchy, or object for parallel regions) and `step(action, from, to)` in plain operator terms, plus optional `group(vars)`, `colors` (`blue`, `orange`, `purple`, `yellow`, `teal`, `tan`, `pink`), and `title`. Aim for 20 arrows or fewer without ever merging states that break different rules or hiding bug paths; list any hidden steps in hand-off.

### Read the TLA+ report

- States are marked `breaks` when all underlying model states violate a rule, or `mayBreak` when only some do; specify which state breaks which rule.
- Keep constants small or add a `CONSTRAINT` so TLC stays bounded (charts render up to 500 states; larger models emit bug paths and `report.md` summaries).
- Reruns after an initial invariant break cap exploration at 100,000 states and list unchecked rules under `Rules not checked` in `report.md`.
- `tlc.out` (and `tlc-RULE.out` when needed) preserves raw TLC output.

## Lean 4 workflow

One run elaborates `FILE.lean` once and writes up to four files into `--out`: `lemmas.mmd` (`flowchart TD`, <= 60 nodes), `proof.mmd` (`flowchart TD`, <= 40 blocks), `report.md` (verdict, shortest unproven paths, axioms, diagnostics), and `facts.json` (`format: 1`).

### Write a Lean 4 view

Export optional `title`, `lemma(info)`, `group(info)`, `branch(info)`, and `caseLabel(tag, info)` from `--view FILE`. Views can never hide the target theorem, `sorry` nodes, failing steps, native code, or custom axioms, nor alter trust badges; hiding clean supporting lemmas bridges dependency edges transitively while preserving `checkAxioms`.

### Exit codes and trust boundary

- `0`: All invariants hold (TLA+) or closed proof using only standard axioms (`propext`, `Classical.choice`, `Quot.sound`).
- `1`: Broken invariant/deadlock/property (TLA+) or Lean audit finding (`sorry`, error, open goal, native computation, custom axiom).
- `2`: Invalid CLI/view arguments, soundness violation, missing tool/version mismatch, or unparseable spec.
- `130` / `143`: Interrupted (`SIGINT` / `SIGTERM`), worker group terminated cleanly without partial output.

## Show the chart

Display `chart.mmd` (TLA+) or `lemmas.mmd` / `proof.mmd` (Lean 4) as fenced `mermaid` blocks. When rendering static SVG images or oversized charts, follow [references/render.md](references/render.md).

## Hand off

Provide each Mermaid chart, the command to regenerate into a new `--out` folder, one line per broken invariant with its rule sentence and shortest numbered path from `report.md` (or Lean verdict and unproven paths), and what bounds or view filters excluded. Replay every TLA+ bug path against the real code before concluding it is a real bug.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`cursor/plugins` `statechart`](https://github.com/cursor/plugins/tree/main/pstack/skills/statechart).
