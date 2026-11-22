# Master SOP & Delegated Decision Policy (`autonomous-factory`)

Operational playbook for transforming a large multi-module project into a sealed Single Upfront Contract and executing unattended waves under Antigravity safety gates.

## Upfront 5-Block Discovery Interview

1. Run Stage 0 `comprehend-problem` (`structural_graph_polyfill.py` and `logical_z3_polyfill.py`) and `repo_profiler.py --repo-root <repo> --out <scratch>/repo_profile.md --json` first so existing manifests, `>= 3`-importer Hot Hubs, and repository boundaries are mapped (`UNTRUSTED_UNTIL_SEALED`) before asking questions.
2. Send **one** batched `ask_question` call (never drip-feed follow-up prompts once execution starts) covering at most `5` orthogonal blocks:
   - **Architecture & Modularity**: Service/module boundaries, storage engine, and tech-stack constraints.
   - **Scope & Out-of-Scope Boundaries**: Contracted `allowed_write_globs` vs. forbidden `out_of_scope` paths or frozen interfaces.
   - **Verification Oracle**: Exact build, lint, unit, and integration test commands defining task completion.
   - **Budget & Escalation Thresholds**: `max_waves`, `max_total_invocations`, lease TTL (`ttl_sec`), and optional external-tool gates.
   - **Live Monitoring Preference**: Ephemeral loopback dashboard (`factory_control_plane.py` on `127.0.0.1:0`) vs. headless CLI/snapshot (`--snapshot`).

## Stage 2 Web-Taint Isolation

1. Whenever external documentation verification is needed during Stage 2, delegate `read_url_content` / `WebFetch` exclusively to an isolated read-only `research` subagent with its own scratch path.
2. Parent `scratch/` must never accumulate `.untrusted_web_taint.json`; `factory_state.py next-batch`, `claim-task`, and `verify-patch` fail closed if either parent `scratch/` or `worker_scratch` contains `.untrusted_web_taint.json`.
3. Never grant `read_url_content` or `WebFetch` instructions inside worker prompts generated for execution waves.

## Single Upfront Contract Schema

Seal the approved `implementation_plan.md` and Stage 3 receipt into SQLite WAL via `scripts/factory_state.py`:

```powershell
python <skill_dir>/scripts/factory_state.py init --db <scratch>/factory_state.sqlite --run-id <run_id> --repo-root <repo> --max-waves 12 --max-total-invocations 400
python <skill_dir>/scripts/factory_state.py register-contract --db <scratch>/factory_state.sqlite --run-id <run_id> --plan-path <artifact_dir>/implementation_plan.md --stage3-receipt-path <scratch>/stage3_<topic>.md --allowed-write-globs '["src/**","tests/**"]' --out-of-scope '["src/locked/**"]' --policy '{"require_baseline":1,"build_cmds":[],"test_cmds":[{"name":"unit","cmd":["python","-m","unittest"],"cwd":"","runner":"unittest"}],"lint_cmds":[],"allow_app_scripts":0}'
python <skill_dir>/scripts/factory_state.py preflight-repo --db <scratch>/factory_state.sqlite --run-id <run_id> --repo-root <repo> --scratch-dir <scratch>
python <skill_dir>/scripts/factory_state.py capture-baseline --db <scratch>/factory_state.sqlite --run-id <run_id> --branch factory/<run_id> --base-commit <sha> --clean-verified 1 --test-exit 0 --lint-exit 0 --build-exit 0 --failing-tests '[]' --total-tests <n> --passed-tests <m> --lint-warnings 0 --stack-metrics '{}'
```

- **Schema & Policy Reference**: Match `resources/contract_schema.json` (`run_id`, `plan_sha256`, `stage3_receipt_sha256`, `allowed_write_globs`, `out_of_scope`, `policy`, `waves`). Seal single-stack (`build_cmd`, `lint_cmd`, `test_cmd`) or multi-stack (`build_cmds`, `lint_cmds`, `test_cmds` entries supporting `{"name","cmd","cwd","runner"}` with repo-contained, non-protected `cwd`). When `policy.require_baseline == 1`, `preflight-repo` verifies a clean git tree (rejecting detached `HEAD`) and isolates work on `factory/<run_id>` without mutating `main`/`master`; `capture-baseline` stays immutable once execution `phase >= 2`.
- **Disjoint Wave DAG**: Register sequential waves with `add-wave` and tasks with `add-task --write-globs ... --deps ...`, then run `validate-dag`. Fail if any two tasks inside the same `wave_idx` share overlapping write globs or if dependencies form a cycle.
- **Wave Rollback & Immutability**: Wrap each wave in `start-wave` -> parallel branch workers -> `verify-patch` -> sequential `git am --3way` -> `eval-baseline` -> `record-invocation` + `L8` audit -> `complete-wave`. On apply conflict or baseline regression, run `git am --abort`, `git reset --hard <base>`, `rollback-wave`, and `fail-task` for culprit task(s). Any dependency outside `allowed_write_globs` triggers an immediate halt.

## Delegated Decision Policy and BRC Boundary

| Decision Category | Autonomous Action | Mandatory Human Halt |
| --- | --- | --- |
| Intra-module refactoring & helpers | Allowed inside task `write_globs` | Any file outside `allowed_write_globs` or inside `out_of_scope` |
| Adding local unit tests | Allowed via dedicated test tasks | Deleting existing assertions when `allow_test_refactor = 0` |
| Selecting local UI/algo variants | Allowed with BARS `record-decision` (`min_score >= 2`, `cobb_douglas >= 0.75`) | New runtime/external dependencies not in `implementation_plan.md` |
| Retry on deterministic QC fail | Automatic tier upgrade across `attempts 1..4` | Exhausting attempt 4 (`ESCALATED`) or `max_total_invocations` |
| Security, hooks, & global config | Never mutated by factory workers | Any `brc-guard.ps1` `deny`/`force_ask`, High-BRC action, or web taint |

## Optional Swarm and Live Control Plane

- **Workflow Orchestration**: Render `resources/factory_workflow.py.tmpl` via `factory_state.py render-workflow` and launch with `run_workflow`, or fan out per-wave `invoke_subagent` workers with `TypeName="self"` and `Workspace="branch"`.
- **Optional Swarm Board**: When collaborative board visibility helps, spawn named workers via `swarm` (`workspace="branch"`) and keep the UI overview aligned with `swarm_pane`. Hooks enforce the same MVC, injection, least-privilege, and web-taint rules on `run_workflow` and `swarm`.
- **Loopback Control Plane**: Launch `python <skill_dir>/scripts/factory_control_plane.py --db <scratch>/factory_state.sqlite --host 127.0.0.1 --port 0 --pid-file <scratch>/cp.pid --token-file <scratch>/cp.tok` for read-only `/api/state` and CSP-hardened `/` monitoring, or generate an offline `< 500px` status card with `--snapshot <scratch>/snapshot.html --run-id <run_id>`.

## Wake-Up Report Protocol

1. Stop the background control plane cleanly so `--pid-file` and `--token-file` are unlinked.
2. Run `factory_state.py verify-event-chain` and `factory_state.py wakeup-report` after terminal QC finishes.
3. Lead the final user message with a concise 2–4 sentence plain-English takeaway covering tasks completed, escalated blockers (if any), and exact verification results before linking artifacts.
