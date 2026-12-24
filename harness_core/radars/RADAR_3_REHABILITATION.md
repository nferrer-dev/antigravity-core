# Radar 3: Code Rehabilitation & Style-Gate Radar

Once a month, look for complexity, file size, dead code, type and style issues. Report what needs review without changing the project.

## Scope and limits

- **No edits:** Run [`radar_runner.py`](../radar_runner.py) with `PYTHONDONTWRITEBYTECODE=1 python -B -S`. Never edit, format, commit or fix files during the scan. The runner disables Ruff fixes and caching, requests no Python bytecode and asks Git only whether this is a worktree.
- **Direct reads:** The line counter skips protected names, links and paths outside the root. `summary.skipped_secret_files` counts individual entries encountered. `skipped_secret_dirs` counts whole directories once, not their contents. `skipped_links` counts links or paths rejected by the root check.
- **External tools:** Ruff, ty and Vulture get exclusion patterns for common secret names. These patterns can miss variants or exclude unrelated code. They do not guarantee isolation from imports, links, project settings, caches or other side effects. Use only trusted tools and projects. If isolation matters, use an approved disposable copy without secrets or external links. Otherwise stop and report incomplete coverage.
- **No external leaks:** Do not send repository names, private paths, hostnames, or proprietary symbols in external searches. Radar 3 normally needs no web search.
- **Recovery is separate from scanning.** See the installer’s operator notes for `--restore`. It checks the original worktree and commit and handles only the four mapped files. It removes a new playbook only if its bytes match the installed version. It refuses unrelated edits. It does not restore the whole checkout, Git index, caches or temporary files.
- **Repository restore does not undo global sync.** Sync can create or overwrite global files, copy a whole tree and normalize repository text beyond those four paths. An overwrite backup alone cannot reverse all of that. Keep the source unchanged during any separately approved sync.

## Step-by-Step Procedure

1. **Run the read-only scan on every target repository**
   ```bash
   PYTHONDONTWRITEBYTECODE=1 python -B -S <harness_core>/radar_runner.py rehab --repo <path> [--repo <path> ...] --rotate-subsystem --json
   ```
   Review each repository result:
   - Check the exit code, overall `status` and each repository. `ok` means the checks completed, not that they found nothing. A missing path is an error. An unconfirmed Git worktree, unreadable inventory or failed check gives `partial`. See `incomplete_checks` and each tool's status and return code.
   - Missing, timed out, unlaunchable or crashed tools have `null` counts, not zero. Ruff and ty accept exits 0 and 1, Vulture 0 and 3. A findings exit without readable diagnostics is incomplete. With no eligible Python files the tools are `skipped`.
   - **Never stay silent after a partial or failed run.** For any nonzero exit, missing result, `silent_allowed: false`, or incomplete repository, record `silent_run = 0` and report the affected checks even if every known finding is a duplicate. Do not convert unknown counts to zero.
   - `rotating_subsystem.selected` names the top-level code directory selected by ISO week. If it is `null` (for example a flat repository), audit the repo-wide hotspots instead and say so.
   - `thresholds`: McCabe complexity above `9` and files above `500` lines.
   - `summary` and `god_files`: counts plus up to `50` largest files, split into production and test files. Inventory counts after read errors cover only what was seen. If `truncated` is true, the sample does not cover all findings. Report the gap rather than dismissing the whole run as duplicates.
   - `complexity`: `ruff check --no-cache --select C901` with maximum complexity `9`, concise findings.
   - `ty`: read-only type-check summary, useful for spotting concentrated type debt.
   - `dead_code`: Vulture candidates; treat them as leads and verify before proposing removal.
   - `style_gate.read_status` distinguishes absent files from unknown evidence. An unreadable, unsafe or incomplete configuration gives null matches and makes the run partial. See `c901_by_file` for the individual results.
   - Style flags report literal text only. A missing `C901` string in a hook does not prove the rule is off. Check the effective settings before proposing a change. `noqa` and per-file ignores can hide findings. Rotation sets review priority, not scan scope.

2. **Check deduplication memory (`rehab-radar (<project>)`)**
   Search `openbot.search_memories` for `rehab-radar (<project>)` and skip findings already reported or declined within a **30-day window**, unless severity increased, a safety issue appeared, or new code regressed. If you save or update an entry with `openbot.remember`:
   - Prefix `text` with `"rehab-radar (<project>): ..."` (at most `500` characters).
   - Pass only `text` and `inclusion="searchable"` (plus `memoryId` when updating); do **not** pass a `tag` argument.
   - Include zero secrets, private paths, or private hostnames.

3. **Triage the rotating subsystem and repo-wide hotspots**
   - Inspect the selected `rotating_subsystem` directory first when one exists; also check the highest-ranked `complexity` and `god_files` items.
   - Prioritize a **small number of high-confidence, low-risk improvements**: split an oversized function or file along clear seams, extract a pure helper, remove a verified dead branch or unused dependency, or fix a concrete type/style gate gap.
   - Check whether a finding is real before proposing it: read the cited code; for complexity or dead code, inspect callers and tests. Do not propose deletion when reflection, dynamic dispatch, framework hooks, or test fixtures may use the symbol.
   - Look for style-gate gaps only when they matter: missing C901 enforcement, inconsistent Ruff/ty configuration, a pre-commit hook that does not run the configured gate, or repeated manual fixes that a deterministic check should prevent.
   - When multiple repositories are scanned, look for duplicated helpers or drift between them, but keep each ticket scoped to one owner and one repository unless a coordinated change is essential.
   - Do not pad the report with pre-existing low-value lint noise, mass-formatting ideas, or refactors that change behavior.

4. **Use the documented fallback only when needed**
   If the runner or a tool is unavailable, keep the incomplete result. For extra evidence only, use these commands in an approved disposable copy stripped of protected content and external links:
   ```bash
   ruff check --no-cache --no-fix --no-fix-only --select C901 --config "lint.mccabe.max-complexity = 9" --output-format concise .
   ty check --output-format concise
   vulture --min-confidence 80 --ignore-names exc_type,exc_val,exc_tb --exclude "*/.venv/*,*/venv/*,*/vendor/*,*/third_party/*,*/build/*,*/dist/*,*/__pycache__/*,*/.git/*,*/node_modules/*,*secret*,*credential*,*token*" .
   ```
   For oversized files, count lines with a read-only script or command and report the same `> 500` split. Inspect Ruff, ty, and pre-commit configuration without editing them. Never run commands that install packages, rewrite files, or create caches inside the repository.

5. **Record run-outcome telemetry**
   Upsert one row into shared table `radar_runs` (`INSERT ... ON CONFLICT(run_key) DO UPDATE`) with:
   - `run_key = "<YYYY-MM-DD>:<project>:radar3"`
   - `run_date` = current date in the routine's timezone
   - `project = "<project>"`
   - `radar_type = "radar3"`
   - Record `ok` only for completed scans. Record incomplete coverage and its reason in the status and notes. If a count cannot store null, leave the unknown count out and explain it in the notes.
   - counts for findings, false positives, truncated checks and whether the run was silent, plus concise notes and accepted/declined counts when known.

6. **Signal-only gate (`routine_no_update`)**
   Only when the command exits 0, all results are `ok`, `silent_allowed` is true and no evidence is missing may you consider silence. If there are no new findings after the 30-day duplicate check, record `silent_run = 1` and call `openbot.routine_no_update`. Otherwise report the issue. A partial run always needs a visible report, even without a ticket.

7. **Publish a short rehabilitation digest**
   - Lead with a plain-English takeaway and end with numbered next-step choices directly in the routine thread. Never call `openbot.ask_user` in an unattended routine run.
   - Cap the output at **1 to 3 bite-sized, strictly scoped tickets**. Each ticket must name the exact file and line, the problem, evidence or command output, the smallest safe change, the relevant test or check, and effort/risk.
   - Prefer tickets that do not change behavior. If a behavior change is unavoidable, say so explicitly and mark it for the owning agent's normal review process.
   - Include a short note for any repository whose scan was unavailable, truncated, or had no rotating subsystem selected.
   - Save dedupe notes and stop. Do not create branches, commits, pull requests, or scheduled follow-up work from the radar run; the team lead or owner decides what to implement.
