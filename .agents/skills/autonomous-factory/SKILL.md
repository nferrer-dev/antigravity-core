---
name: autonomous-factory
description: Orchestrates large multi-wave software and content projects from a single batched discovery interview and Master SOP approval through disjoint-scope parallel waves, monotonic tiered model cascading, SQLite WAL state tracking, loopback live monitoring, and 10-layer automated QC. Use when automating end-to-end Tier 1 or Tier 2 multi-module builds under a Single Upfront Contract. Do not use for trivial Tier 0 edits or single-turn exploratory questions.
---

# Autonomous Large-Project Factory (`autonomous-factory`)

Converts open-ended, multi-module projects into deterministic, unattended execution waves while preserving all `brc-guard.ps1` safety gates.

## Overview

- **State & Control Plane**: Uses `scripts/factory_state.py` (single-writer SQLite WAL ledger in session `scratch/`) and `scripts/factory_control_plane.py` (`127.0.0.1:0` read-only loopback dashboard with Bearer auth and `--snapshot` export).
- **Detail Playbooks**: Load [references/master-sop-and-decision-policy.md](./references/master-sop-and-decision-policy.md) for the batched interview and contract rules, and [references/qc-pipeline-and-routing.md](./references/qc-pipeline-and-routing.md) for the 10-layer QC funnel and model cascade.

## Phase 1: Batched Upfront Discovery

1. Run Stage 0 `comprehend-problem` (`structural_graph_polyfill.py` + `logical_z3_polyfill.py`) to map repository boundaries before asking questions.
2. Emit **one** batched `ask_question` call covering `<= 5` orthogonal high-information-gain choices (architecture, scope boundaries, verification oracle, execution budget, live dashboard).

## Phase 2: Stage 0-3 Vetting and Single Upfront Contract

1. Isolate any pre-contract Stage 2 web verification (`read_url_content` / `WebFetch`) inside a separate-scratch read-only `research` subagent so parent `scratch/` never acquires `.untrusted_web_taint.json`.
2. Draft `implementation_plan.md` containing the Master SOP, Delegated Decision Policy, and disjoint wave DAG (`resources/contract_schema.json`). Pass Stage 3 `design-validate` (`scratch/stage3_<topic>.md`), then get **one** user **Proceed** approval.
3. Seal the contract in SQLite via `factory_state.py init`, `register-contract --plan-path ... --stage3-receipt-path ...`, `add-wave`, `add-task`, and `validate-dag`.

## Phase 3: Disjoint-Scope Wave Execution

1. Optionally start `factory_control_plane.py --db <db> --pid-file <pid> --token-file <tok>` for read-only live monitoring (never binding `0.0.0.0` or port `3000`).
2. Render `<scratch>/factory_workflow.py` via `factory_state.py render-workflow --template resources/factory_workflow.py.tmpl` and invoke `run_workflow` (or fan out parallel `invoke_subagent` `TypeName="self", Workspace="branch"` workers per wave, or collaborative `swarm` + `swarm_pane` workers reading the same SQLite ledger).
3. Forbid `read_url_content` and `WebFetch` in all worker prompts; inspect every returned `.patch` with `factory_state.py verify-patch --worker-scratch <dir>` before `git apply --check` and sequential `git am --3way`.
4. Halt immediately for human input ONLY on High-BRC actions, `brc-guard.ps1` `deny`/`force_ask`, parent/worker web taint, uncontracted scope drift, or `max_total_invocations` exhaustion.

## Phase 4: Monotonic Model Cascade and 10-Layer Automated QC

1. Route leaf/boilerplate tasks at `tier 0 (flash_lite)`, progressing monotonically across attempts `1..4` (`flash_lite -> flash -> pro -> inherit`) on deterministic QC failures via `factory_state.py fail-task`, and escalate to `ESCALATED` at `attempt >= 5`.
2. Record all 5 mandatory per-task QC layers (`L1_brc_taint`, `L2_patch_firewall`, `L3_static_lint`, `L4_tdd_integrity`, `L8_stage4_audit` with read-only `stage4-code-auditor` + `rubric_grade_gate.py`) via `record-qc` before `complete-task`, then run post-merge wave tests and terminal `coherence-bake`.

## Phase 5: Wake-Up Report, Control Plane Shutdown, and Consolidation

1. Stop the loopback dashboard (`SIGINT`/`SIGTERM` removing `--pid-file` and `--token-file`), emit `factory_state.py wakeup-report` in plain English, and store durable non-secret lessons in optional `cortex` if configured.

## Quarantined Edge Cases

Read companion [autonomous-factory-edge-cases.md](./autonomous-factory-edge-cases.md) via `read_file` whenever a worker patch fails verification, a SQLite lease expires, or a web-taint check blocks dispatch.
