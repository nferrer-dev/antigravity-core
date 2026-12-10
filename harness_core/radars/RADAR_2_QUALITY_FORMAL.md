# Radar 2: Bug, Optimization & Formal Verification Radar

Generic, repo-agnostic playbook for continuous read-only bug hunting, static/type hygiene, subsystem spot-checks, and diff-triggered formal verification.

## Operating Guarantees

- **Strictly read-only:** Run [`radar_runner.py`](../radar_runner.py) with `PYTHONDONTWRITEBYTECODE=1`, `ruff --no-cache`, `pytest -p no:cacheprovider`, and `git --no-pager -c safe.directory=*`. Never mutate target repositories or caches.
- **Secret isolation:** Never read `.env*`, `.pem`, `.key`, `.p12`, `.pfx`, SSH key files, or `secrets*` files.
- **Bounded formal scope:** Model critical state machines, concurrency/lease invariants, and safety predicates rather than whole repositories.

## Step-by-Step Procedure

1. **Run Read-Only Verification & Diff Discovery**
   Execute the central verifier across each target repository:
   ```bash
   python -B <harness_core>/radar_runner.py verify --repo <path> [--repo <path> ...] --since-days 7 --last-commits 15 --rotate-subsystem --json
   ```
   Inspect `changed_files`, `rotating_subsystem`, `layer1`, and `formal` sections from the JSON output.

2. **Check Deduplication Memory (`quality-formal-radar`)**
   Search `quality-formal-radar` memory (or project-scoped equivalents) to filter out unchanged acknowledged findings unless severity increased or new files regressed.

3. **Triage Layer 1 (Static, Security & File Hygiene)**
   Review non-passing Layer 1 checks emitted by `radar_runner.py`:
   - `ruff` lint errors, `ty` type issues, and `vulture` high-confidence dead code.
   - `opengrep` static security findings (when `.opengrep` exists) and `zizmor` CI workflow security findings (when `.github/workflows/` exists).
   - `encoding` violations on changed text files (non-UTF-8 bytes, UTF-8 BOM, CRLF line endings, or forbidden control bytes).

4. **Layer 2: Targeted Verification on Changed Hot Paths & Weekly Rotating Subsystem**
   Inspect recent git changes and the weekly deterministically selected `rotating_subsystem` (`ISO week % len(code_dirs)`):
   - Run targeted read-only unit/property tests (`python -B -m pytest -q -p no:cacheprovider <test_target>`) where safe and fast.
   - Check boundary conditions, fail-closed error paths, resource cleanup, concurrency locks, and performance regressions (redundant I/O or O(n^2) loops on hot paths).

5. **Layers 3-4: Diff-Triggered Formal Verification (`formal/manifest.json`)**
   Inspect `formal` output validated against [formal_manifest.schema.json](./formal_manifest.schema.json):
   - When `formal.status == "failed"` or `formal.status == "invalid_manifest"`: escalate immediately as **P0** (if a safety invariant or trace replay broke) or **P1** (if manifest/typecheck failed), including failing invariants and command output.
   - When `formal.status == "skipped"`: confirm watched sources had no changes during the diff window (re-run with `--force-formal` only when requested or doing a full audit).
   - When `formal.status == "no_manifest"`: nominate 1 or 2 bounded starter formal targets (for example: state-machine transitions, lease/lock mutual exclusion, admission/guard predicates, or conservation bounds) rather than modeling an entire repository.

6. **Signal-Only Gate (`routine_no_update`)**
   If Layers 1-4 are clean and no new bugs, meaningful optimizations, or high-value starter formal targets remain after deduplication, call `routine_no_update` and exit quietly.

7. **Severity-Ranked Digest & User Approval (`ask_user`)**
   - Lead with a two-sentence plain-English takeaway covering overall health and highest-priority findings.
   - Rank findings clearly by severity (**P0** correctness/safety/formal break, **P1** bug/security/type gap, **P2** dead code/optimization/hygiene/starter formal spec) with file paths, evidence, and concrete fix proposals.
   - Update `quality-formal-radar` deduplication memory with new or resolved findings.
   - Present an `ask_user` approval card asking which fixes or starter formal specs to execute. Never edit target repositories during a radar run.
