# Radar 1: Tooling SOTA & Upstream Dependency Radar

Generic, repo-agnostic playbook for monitoring upstream open-source releases, tooling improvements, and compose-before-building opportunities without modifying target repositories.

## Operating Guarantees

- **Strictly read-only:** Run [`radar_runner.py`](../radar_runner.py) with `PYTHONDONTWRITEBYTECODE=1 python -B -S`. Never write, format, cache, commit, or auto-upgrade files in target repositories during a radar run.
- **Secret isolation:** Never read `.env*`, `*.env`, private keys, keystores, certificates, or secret files. [`radar_runner.py`](../radar_runner.py) hard-refuses these paths and checked-in `.env.example`/`.sample`/`.template` files, tracking `skipped_secret_count`, `skipped_env_template_count`, and `skipped_secret_dirs` separately.
- **Zero proprietary leaks:** Keep all external search queries strictly generic open-source package, framework, or protocol keywords. Never include internal repo names, proprietary symbols, private hostnames, or credentials in search queries.

## Step-by-Step Procedure

1. **Collect Read-Only Inventory & Local Tool Versions**
   Run the central runner against every target repository path (default walk depth is `6`, configurable with `--max-depth`; `vendor/` and `third_party/` manifests are listed separately under `vendored_manifests` unless `--include-vendor` is passed):
   ```bash
   PYTHONDONTWRITEBYTECODE=1 python -B -S <harness_core>/radar_runner.py inventory --repo <path> [--repo <path> ...] --include-local-tools --json
   ```
   Review:
   - Pinned dependencies and lockfiles across `pyproject.toml`, `package.json`, `requirements*.txt`, `uv.lock`, `package-lock.json`, `poetry.lock`, `Cargo.toml`, `go.mod`, `.pre-commit-config.yaml`, `pytest.ini`, `ruff.toml`/`.ruff.toml`, `setup.cfg`, `setup.py`, `Dockerfile`, `docker-compose*.yml`, `Makefile`, `CMakeLists.txt`, and `systemd/*.service`.
   - `deps_total`/`deps_truncated`, `scripts_total`/`scripts_truncated`, `top_level_scripts`, `root_files`, `vendored_manifests`, and `has_formal_manifest`.
   - `local_tools` (`ruff`, `ty`, `vulture`, `opengrep`, `zizmor`, `quint`, `pytest`, `uv`, `agnix`, `dcg`, `betterleaks`, `cgc`, `ast-grep`, `noodle`, `z3`, `tla2tools`) so recommendations compare upstream versions against actually installed local versions and never emit stale alerts.

2. **Check Deduplication Memory (`sota-radar`)**
   Search `sota-radar` memory before ranking candidates. Skip releases, tools, or recommendations already reported or declined within a **30-day deduplication window** unless a new security CVE, breaking deprecation, or major capability improvement changed the recommendation.
   When saving or updating entries via `openbot.remember`:
   - Prefix `text` with `"sota-radar (<project>): ..."` (at most `500` characters).
   - Pass only `text` and `inclusion="searchable"` (plus `memoryId` when updating an existing entry); do **not** pass a `tag` argument.

3. **Search Upstream OSS Releases (Including the Radar Self-Upgrade Track)**
   Query official release feeds, changelogs, and primary repositories across the project's configured tracks using generic OSS keywords only.
   Always include a dedicated **Radar Self-Upgrade Track** covering the radar toolchain itself: package/packaging tools (`uv`), static, structural-search, and agent-config analyzers (`ruff`, `ty`, `vulture`, `agnix`, `ast-grep`), security/secret/guard scanners (`opengrep`, `zizmor`, `dcg`, `betterleaks`), code-graph/formal/orchestration tools (`cgc`, `quint`, `z3-solver`, `tla2tools`, `noodle`), and verification patterns.
   Verify version numbers, release dates, and license/runtime fit from primary sources. Always cite **canonical upstream URLs** (GitHub repository/release, PyPI, npm, crates.io, or official project docs) and never emit search grounding redirect URLs.

4. **Compose-Before-Building Evaluation**
   For each candidate upgrade or OSS alternative, record:
   - **Primary source:** Clickable canonical upstream URL to the official release note or repository.
   - **Version delta:** Current pinned/locked or local tool version vs. latest stable release.
   - **Exact gap:** What current problem, missing capability, CVE, or maintenance burden it solves relative to existing scripts and manifests.
   - **Effort and risk:** Concrete rating (`Low`, `Medium`, or `High`) with migration notes.
   - **Recommendation:** `Adopt`, `Upgrade`, `Trial`, or `Defer`.

5. **Signal-Only Gate (`routine_no_update`)**
   If no new actionable upgrades, security advisories, or high-leverage OSS replacements pass screening after comparing `local_tools` and applying the 30-day deduplication window, record the silent outcome and call `routine_no_update` without creating noise.

6. **Digest, Local Run-Outcome Telemetry & User Approval (`ask_user`)**
   - Lead with a two-sentence plain-English takeaway.
   - Present a scannable ranked table or bullet list with canonical URLs, version deltas, exact gaps, effort/risk, and concrete next steps.
   - Update `sota-radar (<project>)` deduplication memory (`inclusion="searchable"`, `<= 500` chars).
   - Record concise **Local Run-Outcome Telemetry** in your local tracker (run date, project, silent vs. surfaced outcome, accepted upgrades, declined alerts, false positives, and truncated outputs) so recurring noise drives runner or playbook refinements.
   - Present an `ask_user` approval card asking which items (if any) to queue for implementation. Never apply edits during the radar run.
