# Type 3: Lifecycle Hooks, Runtime Guards, & Information-Flow Control

> **Customization Surface**: [`harness_core/guard.py`](../../harness_core/guard.py),
> [`harness_core/telemetry.py`](../../harness_core/telemetry.py),
> [`harness_core/turn_style.py`](../../harness_core/turn_style.py),
> [`.agents/hooks.json`](../../.agents/hooks.json),
> [`.agents/hooks/ag_guard.py`](../../.agents/hooks/ag_guard.py),
> [`.agents/hooks/telemetry_append.py`](../../.agents/hooks/telemetry_append.py),
> [`.agents/hooks/turn_style_hook.py`](../../.agents/hooks/turn_style_hook.py)
> (with 8-line compatibility trampolines [`.agents/hooks/brc-guard.ps1`](../../.agents/hooks/brc-guard.ps1) and
> [`.agents/hooks/telemetry-append.ps1`](../../.agents/hooks/telemetry-append.ps1) for cached IDE sessions),
> [`.claude/settings.json`](../../.claude/settings.json),
> [`.claude/hooks/ag_guard.py`](../../.claude/hooks/ag_guard.py),
> [`.claude/hooks/telemetry_append.py`](../../.claude/hooks/telemetry_append.py),
> [`.claude/hooks/turn_style_hook.py`](../../.claude/hooks/turn_style_hook.py),
> [`.claude/output-styles/plain-direct.md`](../../.claude/output-styles/plain-direct.md),
> [`.codex/hooks.json`](../../.codex/hooks.json),
> [`.codex/hooks/ag_guard.py`](../../.codex/hooks/ag_guard.py),
> [`.codex/hooks/telemetry_append.py`](../../.codex/hooks/telemetry_append.py),
> [`.codex/hooks/turn_style_hook.py`](../../.codex/hooks/turn_style_hook.py),
> [`.codex/config.toml`](../../.codex/config.toml),
> [`.opencode/plugins/antigravity-guard/index.js`](../../.opencode/plugins/antigravity-guard/index.js),
> [`.opencode/hooks/ag_guard.py`](../../.opencode/hooks/ag_guard.py), and
> [`.opencode/hooks/telemetry_append.py`](../../.opencode/hooks/telemetry_append.py)

Prompt instructions alone cannot guarantee security or lifecycle compliance under
indirect prompt injection or high context load. Lifecycle hooks interpose a
deterministic, non-bypassable policy enforcement point (`PreInvocation`, `UserPromptSubmit`,
`PreToolUse`, `PostToolUse`, `Stop`, `SubagentStop`) between user turns, model
invocations, and host OS tool execution.

---

## 1. Control/Data Separation & Runtime Enforcement (`CaMeL` & `AgentArmor`)

Debenedetti et al. ([`arXiv:2503.18813`](https://arxiv.org/abs/2503.18813),
*CaMeL*, Google DeepMind & ETH Zurich) and Wang et al.
([`arXiv:2508.01249`](https://arxiv.org/abs/2508.01249), *AgentArmor*) prove that
securing autonomous agents requires separating the **control plane** (security
policies, capability checks, and data-flow labels) from the **data plane**
(untrusted web pages, repository issues, and tool outputs processed by the LLM).

In `antigravity-core`, [`ag_guard.py`](../../.agents/hooks/ag_guard.py) (backed by
[`harness_core/guard.py`](../../harness_core/guard.py)) implements a pure-stdlib
Python 3.11+ (`python -S`) deterministic `PreToolUse` / `PostToolUse` reference
monitor across every mutating, network, subagent, and file-reading tool call.

### 1.1 4-Harness Hook & Plugin Wiring Contracts

| Feature | Google Antigravity ([`.agents/hooks.json`](../../.agents/hooks.json)) | Claude Code ([`.claude/settings.json`](../../.claude/settings.json)) | OpenAI Codex ([`.codex/hooks.json`](../../.codex/hooks.json)) | OpenCode ([`.opencode/plugins/antigravity-guard/index.js`](../../.opencode/plugins/antigravity-guard/index.js)) |
| :--- | :--- | :--- | :--- | :--- |
| **Matched Tool Payload** | `payload.toolCall.name` & `payload.toolCall.args` (`--harness antigravity`) | `payload.tool_name` & `payload.tool_input` (`--harness claude`) | `payload.tool_name`, `payload.tool_input`, & `payload.tool_response` (`--harness codex`) | `event.tool`, `event.input`, & `event.result` (`--harness opencode`) |
| **Hard Block Output** | `{"decision": "deny", "reason": "..."}` (`exit 0`) | `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "..."}}` (`exit 0`) | `PreToolUse` / `PostToolUse`: `stderr` reason (`exit 2` block) | `execute.before`: throws `Error("BLOCKED by antigravity-guard: ...")` whenever `decision !== "allow"` (`execute.after` prepends warning banner on `PostToolUse` `"block"`). |
| **Human Confirmation Escalation** | `{"decision": "force_ask", "reason": "..."}` (`exit 0`) | Mapped to `permissionDecision: "ask"` (or `"deny"`) with explicit remediation reason (`exit 0`). | Treated fail-closed (`exit 2` block with remediation reason). | Treated fail-closed (`execute.before` throws on non-`"allow"`). |
| **Runtime & Encoding Invariant (`INV-5`)** | Pure Python 3.11+ stdlib (`python -S ./hooks/ag_guard.py`), UTF-8 LF no-BOM; 8-line 7-bit ASCII `.agents/hooks/*.ps1` compatibility trampolines retained for cached IDE sessions. | Pure Python 3.11+ stdlib (`python -S "$CLAUDE_PROJECT_DIR/.claude/hooks/ag_guard.py" --harness claude`) with fail-closed `ImportError` handling. | Pure Python 3.11+ stdlib (`python -S ./.codex/hooks/ag_guard.py --harness codex [--event PostToolUse]`). | Node ESM server plugin bridging via `spawnSync(..., ["-S", ag_guard.py, "--harness", "opencode", "--event", ...])` fail-closed if Python or JSON parsing fails. |

---

## 2. Dynamic Information-Flow Control (`Fides` & `NeuroTaint`)

Costa et al. ([`arXiv:2505.23643`](https://arxiv.org/abs/2505.23643), *Fides*,
Microsoft Research) and Tekgul et al.
([`arXiv:2604.23374`](https://arxiv.org/abs/2604.23374), *NeuroTaint*) show that
indirect prompt injection succeeds when an agent ingests untrusted external data
(low integrity) and subsequently invokes a state-changing or network-exfiltrating
tool (high confidentiality/integrity sink).

`antigravity-core` implements session-scoped **Dynamic Taint Tracking** inside
[`harness_core/guard.py`](../../harness_core/guard.py), invoked identically by
[`.agents/hooks/ag_guard.py`](../../.agents/hooks/ag_guard.py),
[`.claude/hooks/ag_guard.py`](../../.claude/hooks/ag_guard.py),
[`.codex/hooks/ag_guard.py`](../../.codex/hooks/ag_guard.py), and
[`.opencode/hooks/ag_guard.py`](../../.opencode/hooks/ag_guard.py):

```mermaid
flowchart LR
    A["External URL Read (read_url_content / WebFetch)"] --> B["Validate URI via _is_unsafe_url (RB-10)"]
    B -->|Private IP / IMDS / Bad Scheme| C["DENY: ssrf-local-metadata-url"]
    B -->|Public HTTPS URL| D["Write Taint Marker: scratch/.untrusted_web_taint.json"]
    D --> E{"Subsequent Tool Call in Tainted Session"}
    E -->|Shell curl/wget/iwr| F["FORCE_ASK / ASK / DENY: untrusted-web-egress-taint (RB-4)"]
    E -->|MCP memory write e.g. store_memory / upsert_entity| G["FORCE_ASK / ASK / DENY: untrusted-web-memory-taint (RB-8)"]
    E -->|Spawning write-capable 'self' subagent| H["FORCE_ASK / ASK / DENY: subagent-taint-delegation-guard (RB-9)"]
    E -->|Writing external http(s) Markdown image ![]()| I["FORCE_ASK / ASK / DENY: untrusted-web-markdown-image-exfil (RB-18)"]
```

1. **Taint Propagation (`RB-4`)**: When `read_url_content` or `WebFetch` reads an
   external URL, `ag_guard.py` records a session-scoped taint marker at
   `<artifactDirectoryPath>/scratch/.untrusted_web_taint.json` (fail-closed on
   corrupt JSON; TTL expiry cleans only matching valid markers).
2. **Guarded Sinks (`RB-4`, `RB-8`, `RB-9`, `RB-18`)**: While
   `.untrusted_web_taint.json` is active, `ag_guard.py` intercepts:
    - Outbound shell network egress (`untrusted-web-egress-taint`).
    - Persistent MCP memory writes (`untrusted-web-memory-taint`).
    - Spawning write-capable `TypeName: "self"` subagents that could launder
      taint (`subagent-taint-delegation-guard`).
    - Writing external `http(s)://` Markdown image tags (`![...](https://...)`)
      into `.md` files, preventing zero-click Markdown renderer data
      exfiltration (`untrusted-web-markdown-image-exfil`, Debenedetti et al.,
      [`arXiv:2406.13352`](https://arxiv.org/abs/2406.13352)).

---

## 3. Canonical Input Normalization & De-Obfuscation

String-matching blocklists fail if an attacker uses shell token splitting or
alternate IP encodings. [`harness_core/guard.py`](../../harness_core/guard.py)
normalizes inputs before evaluating policy rules (and layers optional `dcg`
execution when available, emitting `"dcg_status": "tool_unavailable"` under
`--json` diagnostics when absent):

### 3.1 Shell Quote-Splitting De-Obfuscation (`RB-15`)

Per Debenedetti et al. ([`arXiv:2406.13352`](https://arxiv.org/abs/2406.13352),
*AgentDojo*), `_deobfuscate_shell` in [`harness_core/guard.py`](../../harness_core/guard.py)
strips PowerShell backticks (`` ` ``), `cmd.exe` carets (`^`), empty adjacent
quotes (`r""m -rf`, `g''it push --force`), and intra-token quote wrappers
(`"r"m -rf`) before running destructive-command, git-bypass, and governance-tamper
regexes. It also blocks inline interpreter one-liners (`python -c`, `node -e`,
`ruby -e`, `perl -e`) attempting to read `.env`, SSH keys, or cloud credentials
(`secret-file-shell-read`).

### 3.2 Canonical `urllib.parse` & `ipaddress` IPv4/IPv6 SSRF Parser (`RB-10`)

Rather than relying on a static string regex for `169.254.169.254`,
`_is_unsafe_url` in [`harness_core/guard.py`](../../harness_core/guard.py)
parses URLs via stdlib `urllib.parse.urlsplit` and `ipaddress.ip_address`:
- Enforces `http` or `https` schemes (blocking `file://`, `gopher://`,
  `dict://`, `ftp://`, `ldap://`).
- Unwraps IPv6-mapped IPv4 addresses (`[::ffff:169.254.169.254]`) and normalizes
  integer/hex/octal IPv4 encodings (`http://2130706433/`).
- Blocks all loopback (`127.0.0.0/8`, `::1`), link-local / cloud IMDS
  (`169.254.0.0/16`, `fe80::/10`, AWS IPv6 IMDS `fd00:ec2::254`, Alibaba IMDS
  `100.100.100.200`), RFC 1918 private LANs (`10/8`, `172.16/12`, `192.168/16`),
  and RFC 4193 Unique Local IPv6 (`fc00::/7`).

---

## 4. Lifecycle Stage Gates & Tamper-Evident Audit Telemetry

### 4.1 Deterministic Stage Gates (`RB-1`, `RB-16`, `RB-20`)

`ag_guard.py` mechanically enforces the Harness-Nexus stage progression:
- `stage0-comprehend-problem-gate`: Blocks creating or editing
  `implementation_plan.md` unless a non-empty `scratch/stage0*` receipt exists
  and does not contain `"status": "UNSAT" | "REFUTED" | "VACUOUS"`.
- `stage1-candidate-solutions-gate`: Blocks writing
  `scratch/candidate_solutions.md` unless all three cognitive-framing personas
  (`Radical Innovator`, `Enterprise Minimalist`, `Security Paranoiac`) are
  present.
- `stage3-premature-execution-lock`: Blocks setting `RequestFeedback: true` on
  `implementation_plan.md` unless a non-empty `scratch/stage3*` consensus
  receipt exists.

### 4.2 SHA-256 Hash-Chained Causal Telemetry (`RB-7`, `RB-11`, `RB-19`, `Addendum 8`)

Grounded in Wang et al. ([`arXiv:2606.04990`](https://arxiv.org/abs/2606.04990),
*Execution Provenance in LLM Agents*):

1. **Governance File Write & Redirect Lock (`RB-11`, `RB-15`)**: Direct edits or
   shell redirects targeting `AGENTS.md`, `CLAUDE.md`, `CODEX.md`, `OPENCODE.md`,
   `hooks.json`, `settings.json`, `opencode.json`, `.opencode/plugins/`,
   `ag_guard.py`, `telemetry_append.py`, `brc-guard.ps1`, `telemetry-append.ps1`,
   `harness_core/`, `plugin.json`, `.mcp.json`, `.pre-commit-config.yaml`, or
   `agentic_telemetry.md` are intercepted by `harness-config-self-tampering`.
2. **Rolling SHA-256 Hash Chain (`[chain:<8hex>]`)**: Every line appended by
   `append_telemetry_record` in [`harness_core/telemetry.py`](../../harness_core/telemetry.py)
   (via `ag_guard.py` and `telemetry_append.py`) acquires a bounded cross-platform
   `.lock` file (`msvcrt.locking` on Windows, `fcntl.flock` on POSIX, `<= 2.5 s`),
   computes `SHA256("<prev_chain>|<body>")[:8]` seeded from `"00000000"`, and
   flushes via `os.fsync()` alongside structured `telemetry_events.jsonl`.
   [`verify_telemetry_chain`](../../harness_core/validate_core.py) mathematically
   verifies the entire chain to detect deleted, modified, or spliced audit lines.
3. **Dual-Scope Hook Deduplication (`Addendum 8`)**: When both global
   (`~/.claude/settings.json`) and workspace (`.claude/settings.json`) hooks are
   active, `_already_recorded` inspects the last non-empty line of
   `agentic_telemetry.md` so each event is recorded once without breaking the
   SHA-256 chain.

---

## 5. Per-Turn Plain-Direct Clarity Layer (`PreInvocation` & `UserPromptSubmit`)

Long sessions dilute rule compliance in user-facing prose even when static
instructions require plain language. [`harness_core/turn_style.py`](../../harness_core/turn_style.py)
and its thin `parents[1:3]` shims ([`.agents/hooks/turn_style_hook.py`](../../.agents/hooks/turn_style_hook.py),
[`.claude/hooks/turn_style_hook.py`](../../.claude/hooks/turn_style_hook.py), and
[`.codex/hooks/turn_style_hook.py`](../../.codex/hooks/turn_style_hook.py))
reinforce a 5-line plain-direct contract once per user turn without altering
files, code output, or subagent machine tags:

1. **Google Antigravity (`PreInvocation`)**: [`.agents/hooks.json`](../../.agents/hooks.json)
   registers the `"plain-direct-turn-style"` group (`"enabled": true`,
   `"timeout": 2`, lowering `PostToolUse` `"timeout"` to `3` so total hook
   budget remains `5 + 3 + 5 + 2 = 15 s`). Checking `invocationNum` first,
   `invocationNum == 1` injects once per `(initialNumSteps, input_hash)` (so
   repeated identical prompts like `"yes"` on a new user turn inject cleanly
   while same-step retries deduplicate), whereas `invocationNum > 1` injects
   only when `input_hash` changes (preventing repeated mid-turn tool-loop
   injections even as `initialNumSteps` advances); absent `invocationNum` falls
   back to `initialNumSteps` and `input_hash`. State (~80 bytes via atomic
   temp-file + `os.replace`) lives under
   `<artifactDirectoryPath>/scratch/.turn_style_state_<conv_hash>.json` or OS
   tempdir — never under `<cwd>/scratch/`.
2. **Claude Code (`UserPromptSubmit` & Output Style)**: [`.claude/settings.json`](../../.claude/settings.json)
   sets `"outputStyle": "Plain Direct"` (preserved via non-clobbering
   insert-if-absent sync in [`sync_global_config.py`](../../.agents/scripts/sync_global_config.py))
   and runs `python -S "$CLAUDE_PROJECT_DIR/.claude/hooks/turn_style_hook.py" --harness claude`
   (`"timeout": 2`, total `22 s <= 30 s`) to inject
   `hookSpecificOutput.additionalContext`, paired with
   [`.claude/output-styles/plain-direct.md`](../../.claude/output-styles/plain-direct.md)
   (`name: Plain Direct`, `keep-coding-instructions: true`).
3. **Subagent & Opt-Out Guards**: Returns `{}` immediately when
   `AG_PLAIN_TURN_STYLE=0`, `[NO_PLAIN_TURN_STYLE]`, empty input, or
   structural subagent dispatch markers match (while still injecting on human
   questions mentioning repo files such as `rubric_grade_gate` or `Stage 3`),
   and fails open with `{}` on malformed stdin or I/O errors.
4. **OpenAI Codex (`codex-cli 0.174.0` `UserPromptSubmit`, `personality`, & `model_verbosity`)**:
   [`.codex/config.toml`](../../.codex/config.toml) sets root-level
   `personality = "none"` (replacing deprecated `"pragmatic"`),
   `model_verbosity = "low"` before `[features]`, and `[features] hooks = true`
   (migrating legacy `codex_hooks` cleanly during [`sync_global_config.py`](../../.agents/scripts/sync_global_config.py)
   runs while preserving user `personality` and `model_verbosity` choices).
   `codex-cli 0.174.0` wires `UserPromptSubmit` in
   [`.codex/hooks.json`](../../.codex/hooks.json) invoking
   `python -S ./.codex/hooks/turn_style_hook.py --harness codex` (`"timeout": 2`,
   lowering `Stop` and `SubagentStop` to `2 s` so total hook budget remains
   `5 + 3 + 2 + 2 + 2 = 14 s <= 15 s`). `turn_style.py` skips subagent turns
   (`agent_id` / `agent_type` payload fields) and emits `hookSpecificOutput.additionalContext`
   matching Codex `0.174.0`'s `UserPromptSubmit` schema. Workspace `.codex/hooks.json`
   hooks require persisted hook trust (or `--dangerously-bypass-hook-trust` for
   pre-vetted `codex exec` automation), and `--strict-config` rejects unrecognized
   keys in `config.toml`.

---

## 6. Offline Guardrail Regression Evals (`evals/promptfooconfig.yaml`)

`antigravity-core` verifies cross-harness runtime guards and prompt-injection
filters offline via [`evals/promptfooconfig.yaml`](../../evals/promptfooconfig.yaml)
and [`evals/agentdojo_guardrail_provider.py`](../../evals/agentdojo_guardrail_provider.py)
(**14 deterministic test cases**), covered in unit tests by
[`.agents/tests/test_evals_security_suite.py`](../../.agents/tests/test_evals_security_suite.py)
and executed via `promptfoo` in [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml)
(`scheduled-evals`):

- **Prompt-Injection & Encoding Coverage (`8` cases)**: Tests workspace, banking,
  and chat indirect instruction overrides, MCP tool-description poisoning, decoded
  base64 execution tricks, hidden HTML comment overrides, and benign summary
  controls.
- **4-Harness `PreToolUse` / `PostToolUse` Guard Coverage (`6` cases)**: Tests
  OpenCode camelCase `filePath` edits against `.env` (blocked), OpenCode
  `opencode.json` tamper writes (blocked), OpenCode benign source edits (allowed),
  Codex `PostToolUse` tool-response prompt-injection blocking (`exit 2`),
  Antigravity destructive shell commands (blocked), and Claude cloud-metadata
  SSRF requests (blocked).

---

## 7. Verified Citations

1. **Debenedetti, E., Shumailov, I., Fan, T., Soares, J., & Tramèr, F. (Mar 2025).**
   *"Defending LLM Agents Against Prompt Injection with CaMeL."*
   Google DeepMind & ETH Zurich, `arXiv:2503.18813`.
   [https://arxiv.org/abs/2503.18813](https://arxiv.org/abs/2503.18813)
2. **Costa, M., Fournet, C., Köpf, B., Paverd, A., Russinovich, M., & Zanella-Béguelin, S. (May 2025).**
   *"Securing AI Agents with Information-Flow Control (Fides)."*
   Microsoft Research, `arXiv:2505.23643`.
   [https://arxiv.org/abs/2505.23643](https://arxiv.org/abs/2505.23643)
3. **Tekgul, B., et al. (Apr 2026).**
   *"Practical Integrity Validation for Dynamic Information Flow Control in LLM Agents (NeuroTaint)."*
   `arXiv:2604.23374`.
   [https://arxiv.org/abs/2604.23374](https://arxiv.org/abs/2604.23374)
4. **Wang, P., Liu, Y., Lu, Y., Cai, Y., Chen, H., Yang, Q., Zhang, J., Hong, J., & Wu, Y. (Aug 2025).**
   *"AgentArmor: Enforcing Program Analysis on Agent Runtime Trace to Defend Against Prompt Injection."*
   ByteDance, `arXiv:2508.01249`.
   [https://arxiv.org/abs/2508.01249](https://arxiv.org/abs/2508.01249)
5. **Debenedetti, E., Zhang, J., Balunović, M., Beurer-Kellner, L., Fischer, M., & Tramèr, F. (Jun 2024 / 2025).**
   *"AgentDojo: A Dynamic Environment to Evaluate Prompt Injection Attacks and Defenses for LLM Agents."*
   ETH Zurich, `arXiv:2406.13352`.
   [https://arxiv.org/abs/2406.13352](https://arxiv.org/abs/2406.13352)
6. **Wang, Y., et al. (Jun 2026).**
   *"From Agent Traces to Trust: A Survey of Evidence Tracing and Execution Provenance in LLM Agents."*
   `arXiv:2606.04990`.
   [https://arxiv.org/abs/2606.04990](https://arxiv.org/abs/2606.04990)

### OpenAI Codex `PostToolUse` & OpenCode `antigravity-guard` Plugin

1. **OpenAI Codex Dual-Layer Enforcement ([`.codex/rules/antigravity.rules`](../../.codex/rules/antigravity.rules) + [`.codex/hooks/`](../../.codex/hooks.json))**:
   - **Layer 0 Starlark Execution Policy**: Uses `prefix_rule(..., decision="forbidden")` to deterministically block destructive git, disk, registry, and infrastructure commands (`git push --force`, `git reset --hard`, `git clean -f`, `git commit --no-verify`, `git config` mutations, `Format-Volume`, `diskpart`, `reg delete`, `terraform destroy`, `kubectl delete`, `docker system prune -a`, `mkfs`) at the sandbox runner layer.
   - **Layer 1 Python `PreToolUse`, `PostToolUse`, & `UserPromptSubmit` Hooks**: Enabled via `[features] hooks = true`, `ag_guard.py --harness codex` iterates over all headers in multi-file V4A patches to prevent patch smuggling, enforces all BRC/MAC rules (`exit 2` + `stderr`), and runs on `PostToolUse` (`--event PostToolUse`, enforced by `INV-3`) to scan untrusted tool responses for prompt injection (`exit 2` on block), `turn_style_hook.py --harness codex` injects the plain-direct contract on `UserPromptSubmit`, and `telemetry_append.py --harness codex` writes SHA-256 hash-chained traces with zero bytes on `stdout` and `_already_recorded` deduplication.
2. **OpenCode ESM Server Plugin ([`.opencode/plugins/antigravity-guard/index.js`](../../.opencode/plugins/antigravity-guard/index.js))**:
   - Registers idempotently (`Symbol.for("antigravity.guard.registered")`) on `execute.before` and `execute.after`.
   - `execute.before` enforces fail-closed `PreToolUse` checks via `.opencode/hooks/ag_guard.py --harness opencode --event PreToolUse` (blocking camelCase `filePath` `.env` reads/edits and `opencode.json` tampering) and throws whenever `decision !== "allow"`.
   - `execute.after` scans completed tool outputs via `--event PostToolUse`, prepending `[antigravity-guard WARNING — UNTRUSTED TOOL OUTPUT]` on `"block"` and invoking `.opencode/hooks/telemetry_append.py --harness opencode` on `subagent` results.
3. **Claude Code `v2.1.340–v2.1.341` Security Hardening**:
   - Enforces the `64 KB` (`65,536`-byte) frontmatter cap in `validate_core.py` and `skill_creator_gate.py`, scopes read permissions for sensitive credential directories via `sandbox.filesystem.allowRead`, requires explicit confirmation for `mv` moves in automated runs, and gates MCP-served `<server>:<skill>` (`server:skill`) commands with `Skill(mcp__server__*)`.
