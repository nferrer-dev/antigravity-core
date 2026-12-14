---
name: autonomous-factory
description: Orchestrates large multi-wave software and content projects from a single batched discovery interview and Master SOP approval through disjoint-scope parallel waves, monotonic tiered model cascading, SQLite WAL state tracking, static HTML status snapshots, and 10-layer automated QC. Use when automating end-to-end Tier 1 or Tier 2 multi-module builds under a Single Upfront Contract. Do not use for trivial Tier 0 edits or single-turn exploratory questions.
---

# Autonomous Large-Project Factory (`autonomous-factory`)

Converts open-ended, multi-module projects into deterministic, unattended execution waves while preserving all `ag_guard.py` safety gates.

## Overview

- **State, Profiler & Control Plane**: Uses `scripts/factory_state.py` (single-writer SQLite WAL ledger + `baselines` table in `scratch/`), pure-stdlib `scripts/repo_profiler.py` (`--repo-root`, `--out`, `--json`, `parse-metrics`), and `scripts/factory_control_plane.py` (`--snapshot` offline static HTML status export).
- **Detail Playbooks**: Load [references/master-sop-and-decision-policy.md](./references/master-sop-and-decision-policy.md) for the batched interview and contract rules, and [references/qc-pipeline-and-routing.md](./references/qc-pipeline-and-routing.md) for the 10-layer QC funnel and model cascade.
- **Decision Audit Trail**: Pair SQLite WAL state and causal telemetry with `show-me-your-work` (`scripts/log.py`) when a reviewable append-only TSV decision trail is helpful.

## Phase 1: Batched Upfront Discovery

1. Run Stage 0 `comprehend-problem` (`structural_graph_polyfill.py` + `logical_z3_polyfill.py`) and `scripts/repo_profiler.py --repo-root <repo> --out <scratch>/repo_profile.md --json` (identifying `>= 3`-importer Hot Hubs while tagging inferred commands `UNTRUSTED_UNTIL_SEALED`) before asking questions.
2. Emit **one** batched `ask_question` call covering `<= 5` orthogonal high-information-gain choices (architecture, scope boundaries, sealed single or multi-stack `build_cmds`/`lint_cmds`/`test_cmds` verification oracle, execution budget, live dashboard).

## Phase 2: Stage 0-3 Vetting and Single Upfront Contract

1. Isolate any pre-contract Stage 2 web verification (`read_url_content`) inside a separate-scratch read-only `research` subagent so parent `scratch/` never acquires `.untrusted_web_taint.json`.
2. Draft `implementation_plan.md` containing the Master SOP, Delegated Decision Policy, and disjoint wave DAG (`resources/contract_schema.json`). Pass Stage 3 `design-validate` (`scratch/stage3_<topic>.md`), then get **one** user **Proceed** approval.
3. Seal the contract in SQLite via `factory_state.py init`, `register-contract --policy '{"require_baseline":1,"build_cmds":[...],"test_cmds":[...],"lint_cmds":[...],"allow_app_scripts":0}'`, `preflight-repo` (isolating `factory/<run-id>` without touching `main`/`master`), `capture-baseline` (`--clean-verified 1` plus `--build-exit`/`--stack-metrics`), `add-wave`, `add-task`, and `validate-dag`.

## Phase 3: Disjoint-Scope Wave Execution

1. Optionally render an offline progress snapshot via `factory_control_plane.py --db <db> --run-id <run_id> --snapshot <scratch>/snapshot.html` between waves.
2. Render `<scratch>/factory_workflow.py` via `factory_state.py render-workflow --template resources/factory_workflow.py.tmpl` and invoke `run_workflow` (or drive `start-wave` -> parallel `invoke_subagent` `TypeName="self", Workspace="branch"` workers referencing `repo_profile.md` -> `verify-patch` -> sequential `git am --3way` -> `eval-baseline` -> `record-invocation` + `L8` audit -> `complete-wave`).
3. Forbid `read_url_content` in all worker prompts; inspect every returned `.patch` with `factory_state.py verify-patch --worker-scratch <dir>` before `git apply --check` and sequential `git am --3way`. On any apply conflict, regression, or `L8` failure, run `git am --abort`, `git reset --hard <base>`, `rollback-wave`, and `fail-task` ONLY for culprit tasks.
4. Halt immediately for human input ONLY on High-BRC actions, `ag_guard.py` `deny`/`force_ask`, parent/worker web taint, uncontracted scope drift, or `max_total_invocations` exhaustion.

## Phase 4: Monotonic Model Cascade and 10-Layer Automated QC

1. Route leaf/boilerplate tasks at `tier 0 (flash_lite)`, progressing monotonically across attempts `1..4` (`flash_lite -> flash -> pro -> inherit`) on deterministic QC failures via `factory_state.py fail-task`, and escalate to `ESCALATED` at `attempt >= 5`.
2. Record all mandatory per-task QC layers (`L1_brc_taint`, `L2_patch_firewall`, `L3_static_lint`, `L4_tdd_integrity`, `L8_stage4_audit` after `record-invocation`, plus `L7_wave_integration` when `require_baseline = 1`) via `record-qc` and pass `eval-baseline` before `complete-wave`/`complete-task`, then run terminal `coherence-bake`.

## Phase 5: Wake-Up Report, Snapshot Export, and Consolidation

1. Render a final static snapshot via `factory_control_plane.py --snapshot <scratch>/snapshot.html` if enabled, emit `factory_state.py wakeup-report` in plain English, and consolidate durable non-secret lessons into sibling `*-edge-cases.md` playbooks or local repo/vault Markdown notes.

## Quarantined Edge Cases

Read companion [autonomous-factory-edge-cases.md](./autonomous-factory-edge-cases.md) via `read_file` whenever a worker patch fails verification, a SQLite lease expires, or a web-taint check blocks dispatch.
