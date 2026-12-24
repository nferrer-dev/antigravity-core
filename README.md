# Antigravity Core

> **The 2026 Agentic Architecture Ecosystem**

This repository contains the globally vetted **Tri-Harness Customizations &
Governance Ecosystem** for **Google Antigravity (`.agents/`)**, **Claude Code
(`CLAUDE.md` / `.claude/`)**, and **OpenAI Codex (`CODEX.md` / `.codex/`)**,
with synchronized 4th-harness runtime support for **OpenCode (`OPENCODE.md` /
`.opencode/`)**. It enforces enterprise-grade safety, deterministic execution
gates, and observability for autonomous AI coding agents operating on your
codebase.

---

## 🏗️ The 2026 Agentic Architecture

By installing this ecosystem, you inject the **Harness-Nexus** orchestration
engine into your environment. This transforms raw LLM execution into a
structured, self-policing loop backed by deterministic `PreToolUse` guards.

### High-Level Execution Flow

```mermaid
flowchart TD
    A["User Request"]
    B["Stage 0: Epistemic Router (AST / Z3 Polyfills)"]
    C["Stage 1: Divergent Brainstorm (Zero-Shared-Context Swarms)"]
    D["Stage 2: Technical Debate (Map-Reduce / Scratchpad)"]
    E["Stage 3: Design-Validate (Single-Pass Hostile Adjudicator)"]
    F["Stage 4: Iterative-Implement (Agentic TDD / Expert Roster)"]
    G["Stage 5: Coherence Bake (coherence-bake / AIRTIGHT_HALT)"]
    H["Production Code"]

    A -->|Parse Ambiguity| B
    B -->|Structural Context| C
    C -->|Candidate Solutions| D
    D -->|implementation_plan.md| E
    E -->|GLOBAL VERDICT: PROCEED| F
    F -->|Tested Patch| G
    G -->|Certified Change| H
```

### Deep Architectural Dive

```mermaid
flowchart TD
    A["User Request"] --> B{"Stage 0: Epistemic Router"}

    subgraph "Epistemic Engines"
    B -->|Structural| S1["CodeGraphContext / structural_graph_polyfill.py"]
    B -->|Logical| S2["Logical SMT Polyfill / logical_z3_polyfill.py"]
    B -->|Exploratory| S3["Blackboard Swarms"]
    S1 --> S4["MVC Pull Mandate: Scratch File"]
    S2 --> S4
    S3 --> S4
    end

    S4 -->|Complex/Ambiguous| C{"Stage 1: Divergent Brainstorm"}
    B -->|Trivial/Cosmetic| E["Stage 4: Iterative-Implement"]

    subgraph "ADHD Framework (Stage 1)"
    C -->|Zero Shared Context| C1["The Radical Innovator"]
    C -->|Zero Shared Context| C2["The Enterprise Minimalist"]
    C -->|Zero Shared Context| C3["The Security Paranoiac"]
    C1 --> C4["Sequential Compilation"]
    C2 --> C4
    C3 --> C4
    end

    C4 --> D{"Stage 2: Technical Debate"}

    subgraph "Canonical Debate Engine (Stage 2)"
    D --> D1["Dynamic Ontology Discovery: AST Sharder"]
    D1 --> D2["Concurrent Map-Reduce Debate"]
    D2 --> D3["Deterministic Empirical Survival Gate"]
    D3 --> D4["Ephemeral Scratchpad: Anonymized Survivors"]
    D4 --> D5["Hostile Adjudicator: Terminal Verdict"]
    end

    D5 -->|GLOBAL VERDICT: PROCEED| D6["Draft implementation_plan.md Artifact"]
    D5 -->|GLOBAL VERDICT: REJECT| C

    D6 --> E1{"Stage 3: Design-Validate"}

    subgraph "Artifact Validation (Stage 3)"
    E1 --> E2["Single-Pass Debate Shards"]
    E2 --> E3["Empirical Survival Gate & Anonymization"]
    E3 --> E4{"Hostile Adjudicator"}
    E4 -->|GLOBAL VERDICT: REJECT| E5["Halt & Escalate Dissent to User"]
    E4 -->|GLOBAL VERDICT: PROCEED| E7["Proceed to Code Generation"]
    end

    E7 --> E["Stage 4: Iterative-Implement"]

    subgraph "Iterative-Implement (Stage 4)"
    E --> F1["Agentic TDD Protocol: Red/Green"]
    F1 --> F["Bounded Pre-Flight Gate: Linters & Tests"]
    F --> G1{"Context-Dependent Roster"}
    G1 -->|Always| G2["Language Style Expert"]
    G1 -->|Conditional| G3["Security/Performance Experts"]
    G2 --> G4["5-Round Consensus & Diff-Only Review"]
    G3 --> G4
    G4 -->|5-Round Deadlock| G5["Stage 4 Arbitration (technical-debate)"]
    G5 -->|Override| E
    G4 -->|Reject| E
    G4 -->|Approve| G6["Stage 5: Coherence Bake (coherence-bake)"]
    end

    G6 -->|AIRTIGHT_HALT / Certified| H["Final Execution & Push"]
```

### Core Protocols & Deterministic `PreToolUse` Gates

1. **Harness-Nexus Consensus Loop**: Requires domain-specific subagents to
   explicitly validate and approve implementation plans before code is written.
   Uses the Hostile Adjudicator pattern to resolve deadlocks and prevent
   infinite oscillation loops.
2. **Deterministic Lifecycle & Safety Gates (`ag_guard.py` / `harness_core/guard.py`)**:
   - `stage0-comprehend-problem-gate`: Blocks creating or editing
     `implementation_plan.md` unless a non-empty `scratch/stage0*` artifact
     exists in the active session directory.
   - `stage3-premature-execution-lock`: Blocks setting `RequestFeedback=true`
     on `implementation_plan.md` unless a non-empty `scratch/stage3*` approval
     artifact exists.
   - `subagent-mvc-prompt-cap`: Rejects `invoke_subagent` calls whose `Prompt`
     exceeds the 200-line Minimal Viable Context (MVC) limit.
   - `schedule-patience-timer-condition`: Rejects one-shot `schedule` timers
     that set `TimerCondition="any"` instead of `"never"` or a sender ID.
   - `generated-output-write-guard`: Blocks direct edits to `/dist/` or
     `/build/` outside `scratch/` or `tmp/`.
   - `git-config-mutation-guard` & `git-no-verify-bypass`: Blocks `git config`
     mutations and any `git --no-verify` or `git commit -n` hook bypasses.
   - `secret-file-access` & `harness-config-self-tampering`: Blocks reading
     `.env`, SSH/cloud credentials, or inline API tokens and protects harness
     configs (`hooks.json`, `ag_guard.py`, `telemetry_append.py`, `harness_core/`, `settings.json`, `plugin.json`; `.agents/hooks/brc-guard.ps1` and `.agents/hooks/telemetry-append.ps1` remain 8-line compatibility trampolines for cached IDE sessions).
3. **Workspace Isolation Protocol**: Forces exploratory coding and structural
   refactoring into branched, ephemeral sandboxes (`Workspace: "branch"`) to
   protect `master` from state contamination.
4. **Agentic Test-Driven Development (TDD)**: Enforces a strict Red/Green
   testing loop (the Bounded Pre-Flight Gate) before agents invoke Stage 4 code
   review subagents.
5. **Blast Radius Containment (BRC)**: Forbids high-risk infrastructure
   mutations without emitting a `<BLAST_RADIUS>` XML assessment and yielding for
   explicit human authorization.
6. **Causal Telemetry**: Logs structured decision traces to
   `agentic_telemetry.md` via `Stop` (`telemetry_append.py`) hooks in
   Antigravity (`Stop` and `SubagentStop` in Claude Code and OpenAI Codex)
   when critical autonomous verdicts occur, while `PreToolUse` and
   `PostToolUse` hooks (`ag_guard.py`) enforce runtime guards and web-taint
   tracking.

---

## 🛠️ The Ecosystem (48 Skills & Declarative Subagents)

Antigravity executes these protocols via the 48 dynamic skills in
`.agents/skills/` and declarative read-only subagent manifests in
`.agents/agents/` (`stage3-design-reviewer.md`, `stage4-code-auditor.md`):

### Stage Orchestration

- `comprehend-problem`: The Stage 0 Epistemic Router for deterministic problem
  modeling (`structural_graph_polyfill.py`, `logical_z3_polyfill.py`) and the
  universal `0..3` BARS qualitative judgment and multi-block jury (`PoLL`) gate (`rubric_grade_gate.py`, [`arXiv:2404.18796`](https://arxiv.org/abs/2404.18796)).
- `brainstorm-solutions`: Stage 1 Divergent Brainstorming via
  zero-shared-context swarms (ADHD & ReDNA frameworks).
- `debate` & `technical-debate`: The canonical Level 4 Map-Reduce engines for
  rigorous Stage 2 adversarial vetting and deadlock arbitration.
- `design-validate`: Stage 3 orchestration that validates architecture
  artifacts and `implementation_plan.md` prior to code execution.
- `iterative-implement`: Stage 4 orchestration that triggers the bounded
  pre-flight test gate and expert implementation committee.
- `coherence-bake`: Stage 5 full-system coherence, system design, optimization,
  and SOTA benchmark bake with a deterministic diminishing-returns gate
  (`coherence_bake_gate.py`).
- `coherence-loop`: Bounded fixed-point iterative driver around `coherence-bake`
  enforcing retry caps, external-blocker isolation, cycle detection, and
  zero-edit confirmation (`coherence_loop.py`).
- `autonomous-factory`: Large-project orchestrator executing sealed Single
  Upfront Contracts across disjoint worktree waves with SQLite WAL state
  tracking (`factory_state.py`), static HTML status snapshots
  (`factory_control_plane.py`), 10-layer automated QC, and monotonic model
  cascading.

### Governance, Security & Linter Experts

- `security-auditor`: Two-pass Hunter-Verifier security auditing rubric for
  Stage 4 code diffs and harness configurations covering CWE and OWASP LLM 2025
  threat classes.
- `markdown-style-expert`: Validates Markdown files and skill heuristics against
  the Google Markdown Style Guide.
- `style-cpp`, `style-go`, `style-java`, `style-js`, `style-python`,
  `style-rust`: Authoritative language-specific style guides, companion
  `-edge-cases.md` references, and mechanical linters.

### Optional MCP Servers & Self-Evolution (`code-graph-context` & `skill-evolve`)

- **`code-graph-context` (Optional AST Graph Engine)**: When the `cgc` CLI is unavailable, Stage 0 (`comprehend-problem`) automatically falls back to its bundled zero-dependency Python AST polyfill (`structural_graph_polyfill.py`). Any opt-in persistent memory MCP servers added locally remain guarded by `ag_guard.py` (`harness_core/guard.py`) via `mcp-memory-poisoning-guard` and `untrusted-web-memory-taint`.
- `skill-evolve`: Universal self-evolution hook that patches systemic edge-case failures into companion `*-edge-cases.md` skill references and durable local Markdown notes.

### Skill Authoring, Plain Language & Tooling

- `skill-creator`: Designs, scaffolds, compiles domain corpora for, and
  validates Type-1 and Type-2 Progressive Disclosure agent skills across the
  4-harness tree (`skill_creator_gate.py`).
- `plain-writing`: Writes and edits prose in a plain, direct style using
  everyday words, complete sentences, no dashes, and no jargon.
- `iso-24495`: Applies ISO 24495-1:2023 plain-language standards across English
  and Traditional Chinese reports, documentation, and UI text.
- `reverse-engineer-anything`: Multi-surface static and runtime reverse
  engineering across native, managed, Electron/JS, mobile, and firmware targets.
- `harness-scaffold`: Bootstraps an unmanaged repository with testing
  infrastructure, pre-commit secret scanning, and Git isolation sandboxing.

### Verification, Formal Methods, Exploration, TypeScript/React & CLI Craft (MIT — Lauren Tan & Cursor)

- `create-verification-skill` & `maintain-verification-skill`: Generate and
  audit user-POV end-to-end verification skills with maintained feature maps.
- `create-formal-verification-skill`, `maintain-formal-verification-skill`, &
  `statechart`: Build and maintain TLA+/TLC, Lean 4, Quint, and Z3 formal
  checks and draw Mermaid statecharts, lemma graphs, and proof trees via a
  cross-platform TypeScript runner (`harness_core/statechart/`).
- `meditate` & `ruminate`: Snapshot and audit notes vaults (`snapshot.py`)
  and mine Claude/Codex/Antigravity JSONL transcripts (`extract-conversations.py`).
- `benchmark-checklist` & `show-me-your-work`: Vet performance claims and
  keep append-only formula-sanitized TSV decision trails (`log.py`).
- `hillclimb`: Scientific single-metric optimization loop (baseline, frozen
  harness, single hypothesis, measure, keep or revert).
- `blast-radius` & `interrogate`: Audit small-looking code changes beyond
  static grep by running real code proofs, and run empirical-proof-only
  adversarial diff reviews.
- `sharpen` & `reframe`: Deepen under-specified prompts before execution and
  map rough problem descriptions onto verified domain terminology and
  neighboring-field analogies.
- `correct` & `no-prose`: Eliminate recurring mistake classes structurally
  and prune agent-facing prose via enforceable checks and blinded ablation.
- `how`, `why`, & `teach`: Multi-angle subsystem exploration and optional
  critique, git/ADR historical rationale, and progressive plain-English teaching.
- `make-interfaces-feel-better` & `interaction-design`: Frontend design
  engineering craft, microinteractions, and `prefers-reduced-motion` safety.
- `typescript-best-practices` & `react-best-practices`: Strict TypeScript
  type-system discipline (`references/patterns.md`) and 47 prioritized
  client-side React performance guidelines (`references/*.md`, Vercel
  Engineering / `poteto/noodle`).
- `ast-grep`: Structural AST code search and refactoring via the `ast-grep`
  CLI (`references/rule_reference.md`).
- `cli-for-agents`: Agent-friendly CLI design patterns (`--help` examples,
  non-interactive flags, stdin pipelines, idempotency, `--dry-run`, MIT
  `Copyright (c) 2026 Cursor`, Eric Zakariasson).

### Central Read-Only Radars & Formal Verification Manifests

- [`harness_core/radar_runner.py`](harness_core/radar_runner.py): Pure-stdlib
  (`python -B -S` safe) read-only `inventory`, `verify`, `rehab`, and
  `--self-test` runner vendored automatically across all four global harness
  directories by
  [`sync_global_config.py`](.agents/scripts/sync_global_config.py). The runner
  filters protected paths on direct reads. External tools are not sandboxed.
  For `rehab`, report any partial result even if no findings are available.
- [`harness_core/radars/RADAR_1_SOTA.md`](harness_core/radars/RADAR_1_SOTA.md),
  [`harness_core/radars/RADAR_2_QUALITY_FORMAL.md`](harness_core/radars/RADAR_2_QUALITY_FORMAL.md) &
  [`harness_core/radars/RADAR_3_REHABILITATION.md`](harness_core/radars/RADAR_3_REHABILITATION.md):
  Generic Radar 1 (upstream OSS SOTA monitoring), Radar 2 (Layer 1
  static/type/hygiene, deterministic weekly subsystem spot-checks, and
  diff-triggered formal verification), and Radar 3 (monthly read-only
  rehabilitation hotspots, complexity/file-size thresholds, dead-code and
  style-gate checks) playbooks.
- [`harness_core/radars/formal_manifest.schema.json`](harness_core/radars/formal_manifest.schema.json):
  Schema v1 contract for per-repository `formal/manifest.json` specs across
  `quint`, `z3`, `lean`, and `tla` with watched-source diff triggers and optional
  `trace_replay_test` verification.

---

## 🧩 Decoupled Sidecars

External companion servers and web interfaces are decoupled into standalone
processes managed via `sidecar.json` boundaries rather than coupled into the
core governance repository.

---

## 🚀 Installation Modes

You can deploy `antigravity-core` in three ways depending on your workflow:

### 1. Standalone Antigravity Plugin (`package_plugin.py`)

Build a self-contained plugin bundle containing all rules, skills, declarative
subagents, hooks, and MCP configurations:

```powershell
python .agents/scripts/package_plugin.py --output-dir dist/antigravity-core-plugin --enable
agy plugin install dist/antigravity-core-plugin
```

### 2. Global Machine Config Sync (`sync_global_config.py`)

Synchronize the repository's rules, skills, declarative subagents, Starlark
policies, OpenCode server guard plugin (`antigravity-guard`), hooks, and MCP
catalogs across all four global harness directories (`~/.gemini/config`,
`~/.claude` + `~/.claude.json`, `~/.codex`, and `~/.config/opencode`) and
verify zero drift:

```powershell
python .agents/scripts/sync_global_config.py --apply
python .agents/scripts/sync_global_config.py --check
```

### 3. Workspace Submodule Mode (`vendor/antigravity-core` -> `.agents/plugins/antigravity-core`)

Mount the repository under a vendor path (never directly at `.agents`, which
nests files under `.agents/.agents/`), then materialize an enabled Antigravity
plugin bundle into `.agents/plugins/antigravity-core`:

```bash
git submodule add https://github.com/nferrer-dev/antigravity-core.git vendor/antigravity-core
python vendor/antigravity-core/.agents/scripts/package_plugin.py --output-dir .agents/plugins/antigravity-core --enable
```

This writes a complete enabled plugin bundle (`plugin.json`, `rules/AGENTS.md`,
`rules/*.md`, `skills/`, `agents/`, `hooks.json`, `hooks/`, `mcp_config.json`,
`scripts/`, and `harness_core/`) under `.agents/plugins/antigravity-core/`
without nesting `.agents/.agents/`. Pre-existing workspace `.agents/AGENTS.md`
and `.agents/rules/*.md` files stay untouched, avoiding `.agents/` overwrites
and `INV-4` frontmatter or root violations. Alternatively, copy `.agents/` and
`harness_core/` into the project root so Antigravity discovers
`.agents/AGENTS.md`, `.agents/rules/`, `.agents/skills/`, `.agents/agents/`, and
`.agents/hooks.json` directly.

---

## Optional External CLI Tools & Doctor Check

Run the read-only doctor check to inspect installed linters, AST search
(`ast-grep`), formal verification engines (`tla2tools.jar` + Java, `quint`,
`z3`), JS runtimes (`statechart`), and `noodle`:

```powershell
python -B .agents/scripts/sync_global_config.py --doctor
python -B -S harness_core/radar_runner.py inventory --repo . --include-local-tools --json
```

| Tool | Purpose | Windows Install | Linux (Ubuntu / Kubuntu) Install |
| :--- | :--- | :--- | :--- |
| `ast-grep` | Structural AST search (`ast-grep` skill) | `winget install ast-grep.ast-grep` | `cargo install ast-grep --locked` or `npm i -g @ast-grep/cli` |
| `tla2tools.jar` + Java 11+ | TLA+ / TLC checks (`statechart`, `radar_runner.py`) | Install Temurin JDK 21; download [`tla2tools.jar`](https://github.com/tlaplus/tlaplus/releases/latest/download/tla2tools.jar) and set `$env:TLA2TOOLS` | `sudo apt install openjdk-21-jre-headless`; download [`tla2tools.jar`](https://github.com/tlaplus/tlaplus/releases/latest/download/tla2tools.jar) and export `TLA2TOOLS` |
| `quint` | Quint model checker (`formal/*.qnt`) | `npm install -g @informalsystems/quint` | `npm install -g @informalsystems/quint` |
| `z3-solver` | SMT proofs (`logical_z3_polyfill.py`, `formal/*_z3.py`) | `uv pip install z3-solver` (or `pip install z3-solver`) | `uv pip install z3-solver` (or `pip install z3-solver`) |
| `noodle` | Optional supervised backlog orchestrator (keep `.noodle.toml` isolated outside main repo) | Download release binary from [`poteto/noodle`](https://github.com/poteto/noodle/releases) to `~/.local/bin` | Download release binary from [`poteto/noodle`](https://github.com/poteto/noodle/releases) to `~/.local/bin` |

Keep compiled binaries strictly out of git, and keep any experimental
`.noodle.toml` / `.noodle-pilot/` configuration isolated in its own
branch/worktree rather than `antigravity-core` `master`.

---

## 📚 Research-Backed Best-Practices Documentation (`docs/best-practices/`)

For an evidence-backed engineering deep dive into all **7 AI Coding Agent
Customization Surfaces** across **Google Antigravity (`.agents/`)**, **Claude Code (`CLAUDE.md` /
`.claude/`)**, **OpenAI Codex (`CODEX.md` / `.codex/`)**, and **OpenCode (`OPENCODE.md` /
`.opencode/`)**—complete with **36+ verified academic citations (`arXiv` 2024–2026)** and
platform specifications—see the
[**AI Agent Customization Best-Practices Suite**](docs/best-practices/README.md):

1. [**Master Index, Routing Hierarchy, & 4-Harness Matrix**](docs/best-practices/README.md)
2. [**Type 1: Rules & Hierarchical Instructions (`AGENTS.md` & `CLAUDE.md`)**](docs/best-practices/01-rules-and-instructions.md)
3. [**Type 2: Skills, Progressive Disclosure, & Self-Evolution (`SKILL.md`)**](docs/best-practices/02-skills-and-progressive-disclosure.md)
4. [**Type 3: Lifecycle Hooks, Runtime Guards, & Information-Flow Control**](docs/best-practices/03-lifecycle-hooks-and-deterministic-guards.md)
5. [**Type 4: MCP Servers, Supply-Chain Security, & RAG Memory Defense**](docs/best-practices/04-mcp-servers-and-supply-chain-security.md)
6. [**Type 5: Subagents, Consensus Orchestration, & Anti-Sycophancy**](docs/best-practices/05-subagents-and-consensus-orchestration.md)
7. [**Type 6: Distributable Plugins, Cryptographic BOMs, & Global Sync**](docs/best-practices/06-plugins-and-packaging.md)
8. [**Type 7: Sidecars, Scheduled Automations, & Generative UI**](docs/best-practices/07-sidecars-automations-and-generative-ui.md)

