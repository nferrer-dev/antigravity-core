# Radar 2: Bug, Optimization & Formal Verification Radar

Generic, repo-agnostic playbook for continuous read-only bug hunting, static/type hygiene, subsystem spot-checks, and diff-triggered formal verification.

## Operating Guarantees

- **Strictly read-only:** Run [`radar_runner.py`](../radar_runner.py) with `PYTHONDONTWRITEBYTECODE=1 python -B -S`, `ruff --no-cache`, `pytest -p no:cacheprovider`, and `git --no-pager -c safe.directory=* -c core.quotepath=false`. Never mutate target repositories or caches.
- **Secret isolation:** Never read `.env*`, `*.env`, `.pem`, `.key`, `.p12`, `.pfx`, `.p8`, `.jks`, `.kdbx`, SSH keys, `secrets*`, `credentials*`, `tokens*`, `private_key*`, or `.env.example`/`.sample`/`.template` files.
- **Bounded formal scope:** Model critical state machines, concurrency/lease invariants, and safety predicates rather than whole repositories.

## Step-by-Step Procedure

1. **Run Read-Only Verification & Diff Discovery**
   Execute the central verifier across each target repository:
   ```bash
   PYTHONDONTWRITEBYTECODE=1 python -B -S <harness_core>/radar_runner.py verify --repo <path> [--repo <path> ...] --since-days 7 --last-commits 15 --rotate-subsystem --json
   ```
   **Exit-code contract:** `verify` exits `0` unless a target repo path is invalid (`status != "ok"`), formal verification fails or has an invalid manifest (`formal.status` not in `passed`, `skipped`, `no_manifest`), or `--fail-on-layer1` is set and any Layer 1 check returns `failed`, `error`, or `timeout`.
   Inspect `changed_files`, `deleted_files`, `commit_cap_hit`, `rotating_subsystem` (which includes code-bearing harness dot-dirs alongside standard top-level code directories while skipping vendor/cache directories), `layer1`, and `formal`.

2. **Check Deduplication Memory (`quality-formal-radar`)**
   Search `quality-formal-radar` memory to filter out unchanged acknowledged findings within a **30-day deduplication window** unless severity increased, a security advisory landed, or new files regressed.
   When saving or updating entries via `openbot.remember`:
   - Prefix `text` with `"quality-formal-radar (<project>): ..."` (at most `500` characters).
   - Pass only `text` and `inclusion="searchable"` (plus `memoryId` when updating an existing entry); do **not** pass a `tag` argument.

3. **Triage Layer 1 (Static, Security & File Hygiene)**
   Review Layer 1 results emitted by [`radar_runner.py`](../radar_runner.py):
   - `ruff` and `ty` run with `--output-format concise` and report `changed_files_status`, `changed_files_findings_count`, and `changed_files_findings` separately from repo-wide `total_findings` so regressions in recently edited files are never buried behind pre-existing noise. Long outputs preserve both head and tail summaries.
   - `vulture` excludes vendor/cache/build artifacts and standard context-manager parameters (`exc_type,exc_val,exc_tb`).
   - `opengrep` parses full JSON output into `results_count`, `errors_count`, `scanned_count`, and bounded `results`; `zizmor` audits `.github/workflows/` when present.
   - `encoding` checks streaming UTF-8 validity, BOM, control bytes, and LF hygiene across changed text files (including `.jsonl` and extensionless repo files such as `Dockerfile`, `Makefile`, `LICENSE`, `.gitattributes`, `.gitignore`, `.semgrepignore`, `.cgcignore`). Under git `core.autocrlf=true`, clean tracked files are checked against index blobs and `.gitattributes` `eol` rules while still flagging working-tree BOM, control bytes, and invalid UTF-8.

4. **Layer 2: Targeted Verification on Changed Hot Paths & Weekly Rotating Subsystem**
   Inspect `changed_files`, `deleted_files`, and the weekly deterministically selected `rotating_subsystem` (`ISO week % len(code_dirs)`):
   - Run targeted read-only unit/property tests where safe and fast:
     ```bash
     PYTHONDONTWRITEBYTECODE=1 python -B -m pytest -q -p no:cacheprovider <test_target>
     ```
   - Check boundary conditions, fail-closed error paths, resource cleanup, concurrency locks, and performance regressions (redundant I/O or quadratic loops on hot paths).

5. **Layers 3-4: Diff-Triggered Formal Verification (`formal/manifest.json`)**
   Inspect `formal` output validated against [formal_manifest.schema.json](./formal_manifest.schema.json) (`quint`, `z3`, `lean`, and `tla` with ephemeral temp `-metadir`/`--out` isolation and `TLA2TOOLS` env resolution; note `resolved_python` to see which interpreter executed Python/Z3 checks):
   - When `formal.status == "failed"` or `formal.status == "invalid_manifest"`: escalate immediately as **P0** (if a safety invariant or trace replay broke) or **P1** (if manifest validation or typecheck failed), including failing invariants and head/tail command output.
   - When `formal.status == "skipped"`: confirm watched sources had no changes or deletions during the diff window (re-run with `--force-formal` only when requested or doing a full audit).
   - When `formal.status == "no_manifest"`: nominate 1 or 2 bounded starter formal targets (for example: state-machine transitions, lease/lock mutual exclusion, admission/guard predicates, or conservation bounds) rather than modeling an entire repository.

6. **Signal-Only Gate (`routine_no_update`)**
   If Layers 1-4 are clean (including zero `changed_files_findings`) and no new bugs, meaningful optimizations, or high-value starter formal targets remain after the 30-day deduplication window, record the silent outcome and call `routine_no_update` without noise.

7. **Severity-Ranked Digest, Local Run-Outcome Telemetry & User Approval (`ask_user`)**
   - Lead with a two-sentence plain-English takeaway covering overall health and highest-priority findings.
   - Rank findings clearly by severity (**P0** correctness/safety/formal break, **P1** bug/security/type gap, **P2** dead code/optimization/hygiene/starter formal spec) with file paths, evidence, and concrete fix proposals. When citing external advisories or docs, use canonical upstream URLs only (never grounding redirect URLs).
   - Update `quality-formal-radar (<project>)` deduplication memory (`inclusion="searchable"`, `<= 500` chars).
   - Record concise **Local Run-Outcome Telemetry** in your local tracker (run date, project, silent vs. surfaced outcome, accepted fixes, declined alerts, false positives, and truncated outputs) to catch recurring noise early.
   - Present an `ask_user` approval card asking which fixes or starter formal specs to execute. Never edit target repositories during a radar run.
