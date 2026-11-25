# Type 7: Sidecars, Scheduled Automations, & Generative UI

> **Customization Surface**:
> [`.agents/skills/restart-phone-ui/SKILL.md`](../../.agents/skills/restart-phone-ui/SKILL.md),
> [`.agents/rules/generative-ui.md`](../../.agents/rules/generative-ui.md),
> [`.agents/rules/mobile-ui.md`](../../.agents/rules/mobile-ui.md),
> [`.claude/rules/heuristics.md`](../../.claude/rules/heuristics.md),
> and [`.codex/rules/heuristics.md`](../../.codex/rules/heuristics.md)

Auxiliary companion processes (`sidecar.json`), background cron automations
(`schedule`), and rich interactive HTML/Mermaid widgets (`<agent-embed>`)
require strict process isolation, least-privilege permission grants, and
deterministic layout/accessibility invariants.

---

## 1. Decoupled Sidecar Process Architecture (`sidecar.json`)

Auxiliary web servers and companion UIs (such as the
`antigravity-remote-control` Phone UI server on port `3000`) must never be
coupled into the core governance repository or left running as unmanaged orphan
processes.

1. **Watchdog-Managed Lifecycle (`restart_policy: "always"`)**:
   As documented in [`restart-phone-ui/SKILL.md`](../../.agents/skills/restart-phone-ui/SKILL.md),
   background sidecars declared in `sidecar.json` with
   `"restart_policy": "always"` are supervised by the host watchdog. To reload a
   sidecar cleanly on Windows, terminate the owning TCP listener process on port
   `3000` (`Get-NetTCPConnection -LocalPort 3000 -State Listen`) and allow the
   watchdog to respawn it automatically within `2–3` seconds.
2. **UI Sidecar Navigation Pills (`sidecar://<id>/`)**:
   When a sidecar declares `"has_web_ui": true`, surface a compact clickable
   pill (`[Open Antigravity Phone UI](sidecar://antigravity-remote-control/)`)
   at the end of relevant responses rather than instructing the user to manually
   open a localhost port.

---

## 2. Scheduled Background Automations & Asynchronous Patience (`schedule`)

### 2.1 Cron Automation Hygiene (`CRON_TZ`, Jitter, & Least-Privilege `access_grants`)

Background scheduled automations (`"builtin": "schedule"` in
`~/.gemini/config/sidecars/<id>/sidecar.json`) execute unattended in new
conversations (`agentapi new-conversation`). Unconstrained unattended agents
pose a high blast-radius risk ([`arXiv:2505.23643`](https://arxiv.org/abs/2505.23643),
*Fides*):

1. **Explicit IANA Timezone Prefix (`CRON_TZ=<Zone>`)**:
   Always prefix cron expressions with `CRON_TZ=<IANA_Timezone>` (for example,
   `"CRON_TZ=America/New_York 7 9 * * 1-5"`) so daylight-saving transitions never
   shift unattended runs.
2. **Cron Boundary Jitter**:
   Jitter recurring schedules away from `:00` and `:30` top-of-hour spikes (e.g.,
   minute `7` or `37`) to avoid API rate-limit contention.
3. **Dry-Run Verification & Zero-Wildcard `access_grants`**:
   Author `sidecar.json` with `"enabled": false` first, execute the workflow
   once interactively to observe the exact tool calls required, and populate
   `agent_permissions.access_grants` with narrow, explicit grants
   (`read_file(/abs/path)`, `mcp(code-graph-context/find_code)`). **Never grant wildcard
   permissions (`command(*)`, `read_file(*)`, `mcp(*)`) to an unattended
   automation.**

### 2.2 The Asynchronous Patience Protocol (`TimerCondition="never"`)

When waiting on multiple parallel subagents in Stage 1, Stage 2, Stage 3, or
Stage 4, setting `TimerCondition="any"` on a one-shot `schedule` timer cancels
the timer as soon as the *first* subagent replies, leaving slow or hung
subagents unmonitored.

- **Deterministic Enforcement (`schedule-patience-timer-condition`)**: Both
  [`.agents/AGENTS.md`](../../.agents/AGENTS.md) and
  [`.agents/hooks/ag_guard.py`](../../.agents/hooks/ag_guard.py)
  (backed by [`harness_core/guard.py`](../../harness_core/guard.py), with
  [`.agents/hooks/brc-guard.ps1`](../../.agents/hooks/brc-guard.ps1) retained
  as an 8-line compatibility trampoline for cached IDE sessions) reject
  one-shot `schedule` calls that set `TimerCondition="any"`, requiring
  `TimerCondition="never"` (`DurationSeconds=180`) until all awaited subagents
  have reported and been cleaned up via `manage_task(Action="kill")`.

---

## 3. Generative UI (`<agent-embed>`) & Mobile Accessibility Rules

When rendering interactive HTML widgets or Mermaid diagrams,
[`.agents/rules/generative-ui.md`](../../.agents/rules/generative-ui.md),
[`.agents/rules/mobile-ui.md`](../../.agents/rules/mobile-ui.md),
and [`.claude/rules/heuristics.md`](../../.claude/rules/heuristics.md) enforce
strict structural and WCAG 2.1 AA visual invariants:

| Surface | Mandatory Engineering Invariant | Rationale |
| :--- | :--- | :--- |
| **Inline `<agent-embed>` Viewport** | Never use `100vh` or `h-screen`; bind root styling to `:root` and `body` (`background: transparent`, `12px` card radius, `1px solid var(--border)`). | Inline `<agent-embed>` iframes have a fixed `500px` maximum height; `100vh` causes clipping and double scrollbars. |
| **Allowlisted Tailwind & Theme Tokens** | Load `https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js` and bind colors to `var(--background)`, `var(--foreground)`, `var(--card)`, `var(--primary)`, `var(--muted-foreground)`. | Ensures automatic dark/light theme synchronization with the host IDE. |
| **SVG & Mermaid Ordering** | Place `<style>` and `<defs>` at the top of `<svg>` blocks; quote Mermaid node labels containing parentheses (`id["Stage 0 (Router)"]`); use `flowchart TD`/`LR`, `sequenceDiagram`, `stateDiagram-v2`, `classDiagram`, `erDiagram`, or `xychart-beta`. | Prevents Mermaid parser syntax failures and unstyled SVG flashes. |
| **Mobile UI & WCAG 2.1 AA Contrast** | Enforce a `4px`/`8px` spacing grid, minimum `>= 4.5:1` contrast ratio for normal text, and `>= 3:1` contrast ratio for large text and interactive UI components. | Guarantees legibility across mobile viewports on the port `3000` Phone UI sidecar. |

---

## 4. Verified Citations

1. **Costa, M., Fournet, C., Köpf, B., Paverd, A., Russinovich, M., & Zanella-Béguelin, S. (May 2025).**
   *"Securing AI Agents with Information-Flow Control (Fides)."*
   Microsoft Research, `arXiv:2505.23643`.
   [https://arxiv.org/abs/2505.23643](https://arxiv.org/abs/2505.23643)
2. **Cemri, M., et al. (Mar 2025).**
   *"Why Do Multi-Agent LLM Systems Fail? (MAST)."*
   UC Berkeley, `arXiv:2503.13657`.
   [https://arxiv.org/abs/2503.13657](https://arxiv.org/abs/2503.13657)
3. **W3C Web Content Accessibility Guidelines (WCAG) 2.1 AA Specification.**
   [https://www.w3.org/TR/WCAG21/](https://www.w3.org/TR/WCAG21/)

### OpenAI Codex Multi-Agent Patience & Worktree Isolation (`CODEX.md` & `.codex/`)

In OpenAI Codex sessions governed by [`CODEX.md`](../../CODEX.md) and [`.codex/rules/context-and-isolation.md`](../../.codex/rules/context-and-isolation.md), parallel subagent waves launched via `spawn_agent` are awaited to completion via `wait_agent` and deterministically cleaned up via `close_agent`, while the decoupled `antigravity-remote-control` Phone UI sidecar (governed by [`.agents/rules/mobile-ui.md`](../../.agents/rules/mobile-ui.md) and managed via `restart-phone-ui`) stays process-isolated on port `3000`.

## 5. Opt-In Token Compression, Usage Accounting & OpenTelemetry

1. **Opt-In CLI Output Compression (`rtk`, `Apache-2.0`)**: Operators who want compact CLI output in local terminal sessions can build `rtk` from [`rtk-ai/rtk`](https://github.com/rtk-ai/rtk) without the optional non-Apache `rtk-engine` feature so only the `Apache-2.0` core is compiled (or install via Homebrew `brew install rtk-ai/tap/rtk-oss`), and disable runtime telemetry via `RTK_TELEMETRY_DISABLED=1`:

   ```bash
   cargo install --git https://github.com/rtk-ai/rtk --locked rtk --no-default-features
   RTK_TELEMETRY_DISABLED=1 rtk --version
   ```

   Never auto-rewrite global shell profiles or enable `rtk` telemetry hooks inside repository CI scripts.

2. **Opt-In Session Usage Auditing (`ccusage`)**: For local token-cost reporting outside CI, operators can run `npx ccusage` read-only against local session logs without modifying repository config files.

3. **Additive OpenTelemetry (MLflow `:5000` / Arize Phoenix `:6006`, Sparing `:3000`)**:

    - **Claude Code**: Copy [`.claude/settings.otel.example.json`](../../.claude/settings.otel.example.json) fields into your local `~/.claude/settings.json` (never overwrite tracked `.claude/settings.json`), setting `CLAUDE_CODE_ENABLE_TELEMETRY=1`, `OTEL_TRACES_EXPORTER=otlp`, `OTEL_METRICS_EXPORTER=none`, `OTEL_LOGS_EXPORTER=none`, `OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf`, and `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://127.0.0.1:6006/v1/traces` for Arize Phoenix (with `mlflow_alt=http://127.0.0.1:5000/v1/traces` in `OTEL_RESOURCE_ATTRIBUTES` for MLflow).
    - **OpenAI Codex**: Uncomment the `[otel]` and `[otel.trace_exporter."otlp-http"]` blocks in [`.codex/config.toml`](../../.codex/config.toml) pointing to `http://127.0.0.1:6006/v1/traces` (Arize Phoenix) or `http://127.0.0.1:5000/v1/traces` (MLflow).
    - **Port Isolation Invariant**: Never bind OTel collectors or sidecars to port `3000`, which remains dedicated to the `antigravity-remote-control` Phone UI sidecar.
    - **Core Harness Parity**: The shared `.agents/` verification scripts remain pure Python stdlib and offline-safe when no OTel collector is listening.
