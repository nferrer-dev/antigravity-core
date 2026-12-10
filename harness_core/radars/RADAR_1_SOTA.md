# Radar 1: Tooling SOTA & Upstream Dependency Radar

Generic, repo-agnostic playbook for monitoring upstream open-source releases, tooling improvements, and compose-before-building opportunities without modifying target repositories.

## Operating Guarantees

- **Strictly read-only:** Never write, format, cache, commit, or auto-upgrade files in target repositories during a radar run.
- **Secret isolation:** Never read `.env*`, private keys, certificates, or secret files. [`radar_runner.py`](../radar_runner.py) hard-refuses these paths.
- **Zero proprietary leaks:** Keep all external search queries strictly generic open-source package, framework, or protocol keywords. Never include internal repo names, proprietary symbols, private hostnames, or credentials in search queries.

## Step-by-Step Procedure

1. **Collect Read-Only Inventory**
   Run the central runner against every target repository path:
   ```bash
   python -B <harness_core>/radar_runner.py inventory --repo <path> [--repo <path> ...] --json
   ```
   Review pinned dependencies, tooling manifests (`pyproject.toml`, `package.json`, `Cargo.toml`, `go.mod`, `.pre-commit-config.yaml`, `Dockerfile`, `Makefile`, `CMakeLists.txt`), top-level scripts, and `has_formal_manifest`.

2. **Check Deduplication Memory (`sota-radar`)**
   Search `sota-radar` memory (or project-scoped `sota-radar` memory tags) before ranking candidates. Skip releases, tools, or recommendations already reported or declined unless a new security fix, breaking deprecation, or major capability improvement changed the recommendation.

3. **Search Upstream OSS Releases**
   Query official release feeds, changelogs, and primary repositories across the project's configured tracks using generic OSS keywords only (for example, language runtime, linter/type-checker, test runner, formal solver, or protocol library release notes). Verify version numbers, release dates, and license/runtime fit from primary sources.

4. **Compose-Before-Building Evaluation**
   For each candidate upgrade or OSS alternative, record:
   - **Primary source:** Clickable URL to the official release note or repository.
   - **Version delta:** Current pinned constraint vs. latest stable release.
   - **Exact gap:** What current problem, missing capability, or maintenance burden it solves relative to existing scripts and manifests.
   - **Effort and risk:** Concrete rating (`Low`, `Medium`, or `High`) with migration notes.
   - **Recommendation:** `Adopt`, `Upgrade`, `Trial`, or `Defer`.

5. **Signal-Only Gate (`routine_no_update`)**
   If no new actionable upgrades, security advisories, or high-leverage OSS replacements pass screening after deduplication, call `routine_no_update` and stop without creating noise.

6. **Digest & User Approval (`ask_user`)**
   - Lead with a two-sentence plain-English takeaway.
   - Present a scannable ranked table or bullet list with clickable URLs, exact gaps, effort/risk, and concrete next steps.
   - Update `sota-radar` deduplication memory with reported items and timestamps.
   - Present an `ask_user` approval card asking which items (if any) to queue for implementation. Never apply edits during the radar run.
