# Automated QC Pipeline & Monotonic Model Routing (`autonomous-factory`)

Deterministic verification funnel and bounded escalation ladder protecting unattended wave execution.

## Ten-Layer Automated QC Pipeline

| Layer | Recorded Key | Enforcement Timing | Pass / Fail Gate |
| --- | --- | --- | --- |
| L1 | `L1_brc_taint` *(mandatory)* | Pre-dispatch & pre-merge | Zero `.untrusted_web_taint.json` markers in parent or worker scratch; zero `brc-guard.ps1` violations |
| L2 | `L2_patch_firewall` *(mandatory)* | Pre-merge (`verify-patch`) | Canonicalized relpaths (`//`, invisible Unicode & `..` blocked), scoped prefix-lattice allowing app `src/hooks/`, `scripts/`, `src/build/`, & `app/settings.json` while blocking harness roots & top-level `dist/`/`build/`, dual-path `pa`/`pb` rename checks, zero secrets (with URL userinfo, JWT, Bearer, `hex>=24` assignment gating), strict `write_globs` containment |
| L3 | `L3_static_lint` *(mandatory)* | Worker sandbox & pre-merge | Syntax/compile checks, McCabe complexity `<= 7` (`<= 9` repo validators), unused-constant & LF UTF-8 checks |
| L4 | `L4_tdd_integrity` *(mandatory)* | Worker sandbox & `verify-patch` | Polyglot assertion-deletion, skip-annotation, & test-to-non-test rename guards (Python, JS/TS, Go, Rust, Java/Kotlin, Dart) when `allow_test_refactor = 0`; requires Red-then-Green tests |
| L5 | `L5_git_dry_apply` | Parent pre-merge | `git apply --check <patch>` cleanly matches current `HEAD` before sequential `git am --3way` |
| L6 | `L6_tree_validator` | Post-merge (cross-tree tasks) | Structural validators (`validate_tree.py`, `skill_creator_gate.py`) pass cleanly |
| L7 | `L7_wave_integration` | Post-wave merge | Sealed multi-stack `build_cmds` / `lint_cmds` / `test_cmds` (`eval-baseline` anti-gaming build-exit, collection-error, broken-linter, failure-swap, per-stack count & global test-drop checks); mandatory when `require_baseline = 1` before `complete-wave`/`complete-task` |
| L8 | `L8_stage4_audit` *(mandatory)* | Per-wave / per-task review | `record-invocation` charges quota before read-only `stage4-code-auditor` emits BARS JSON (`evidence` before `score`, `min_score >= 2`, `cobb_douglas >= 0.75`) verified by `rubric_grade_gate.py` |
| L9 | `L9_regression_suite` | Post-wave integration | Cross-wave regression checks confirm zero breakage of prior completed waves |
| L10 | `L10_coherence_bake` | Terminal run gate | Final `coherence-bake` audit and `verify-event-chain` confirm cryptographic log continuity |

- `factory_state.py complete-wave` / `complete-task` fail closed unless all mandatory layers (including `L7_wave_integration` and `baselines.eval_passed = 1` when `require_baseline = 1`) hold `status = 'PASS'` in SQLite.

## Monotonic Four-Tier Model Cascade

| Attempt | Tier Index | Subagent Model Tier | Routing Intent |
| --- | --- | --- | --- |
| 1 | `0` | `flash_lite` | Scoped boilerplate, CRUD modules, fixtures, deterministic transforms |
| 2 | `1` | `flash` | Retry after Tier 0 deterministic lint, type, or single-module test failure |
| 3 | `2` | `pro` | Complex algorithmic integration, tricky failure recovery, cross-function synthesis |
| 4 | `3` | `inherit` | Parent-class reasoning on persistent multi-constraint bugs |
| >= 5 | `ESCALATED` | *Human / Coordinator* | Automatic halt for that task; surfaced cleanly in `wakeup-report` |

- Tasks requiring elevated baseline reasoning may specify `--min-tier 1..3` at `add-task` time.
- Every retry advances `current_tier = max(current_tier + 1, min_tier)` monotonically (`<= 3`); a lower-tier model never retries a failed higher-tier attempt.
- Expired leases (`ttl_sec`) are automatically reaped back to `PENDING` during `next-batch` without bypassing the `attempt` counter or `max_total_invocations` ceiling.

## Pre-Merge Patch Firewall

1. Require every branched worker to commit cleanly and export via `git format-patch -1 HEAD -o <patch_dir>` without PowerShell `>` BOM redirection.
2. Call `factory_state.py verify-patch --db <db> --run-id <run_id> --task-id <task_id> --patch-path <patch> --worker-scratch <dir>`.
3. Enforce `_canonicalize_rel_path`, allow valid dual-path renames only when both `pa` and `pb` stay inside `write_globs`, reject patches attempting directory traversal (`..`), Windows drive paths, symlinks (`120000`), submodules (`160000`), executable bit `100755`, binary diffs, copies, `.env` or secret files, top-level build outputs (`dist/`/`build/`), harness configs, added secret tokens, or unauthorized polyglot test assertion deletion/skipping/test-to-non-test renames.

## Decision Logging and Telemetry

- Subagents log bounded design choices (`record-decision`) with structured BARS JSON containing `"evidence"` before `"score"`, `min_score >= 2`, and `cobb_douglas >= 0.75`. `factory_state.py` enforces the rubric math deterministically before committing rows.
- Every mutating event (`TASK_CLAIMED`, `PATCH_VERIFIED`, `QC_RECORDED`, `TASK_COMPLETED`, `TASK_FAILED`, `TASK_ESCALATED`, `DECISION_RECORDED`) strips secret patterns (`[REDACTED:sha256:...]`) and chains into a rolling SHA-256 `events` log verifiable via `verify-event-chain`.
- Log parent critical decisions (rejections, escalations, taint halts, High-BRC yields) to `<artifact_dir>/agentic_telemetry.md` via `edit_file`/`write_file`.

## Failure Handling and Escalation

1. Never delete or loosen failing tests (or add skip annotations / rename tests away) to force green QC.
2. On wave apply conflict, `eval-baseline` regression, or `L8` rejection, abort `am` if needed, `git reset --hard <base>`, run `rollback-wave` (deleting stale non-`PASSED` `qc_layers` rows and resetting `eval_passed=0`), and call `factory_state.py fail-task --error <summary>` for culprit task(s) so only failing tasks escalate tiers cleanly.
3. On parent/worker web taint, uncontracted scope expansion, `max_total_invocations` ceiling, or `ESCALATED` blockers, leave completed waves clean on disk, capture `--snapshot`, stop `factory_control_plane.py`, and report the exact blocking condition in `wakeup-report`.
