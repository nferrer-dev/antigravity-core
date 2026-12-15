---
name: create-verification-skill
description: Generates a project-local verification skill that drives the real application the way a user does across any language or platform. Use when adding scripted proof of UI, CLI, API, or service behavior. Do not use for auditing an existing verification skill (use maintain-verification-skill) or formal model checking.
license: MIT
---

# Create a verification skill

Every project needs a scripted way to drive the real app and prove behavior: launch it, exercise a feature the way a user would, and capture evidence. This skill generates a project-local skill under `.opencode/skills/` (for example `verify-<app>/`) tailored to the repo. Write the output for the next agent, not for a human: it will be read cold, mid-task, by an agent that has never seen the app.

## 1. Interview the repo, not the user

Answer these from the codebase and only ask the user what you cannot observe:

- **Surface:** What does a user touch? A web UI, CLI/TUI, desktop app, API, mobile app, or library? Pick the primary surface and note the rest.
- **Run:** How does the app start locally? Prefer the repo's documented dev command, noting ports, env vars, seed data, and auth.
- **Drive:** How can an agent interact with it programmatically? Existing harnesses first (Playwright, Cypress, expect/PTY helpers, HTTP endpoints, debug ports). Otherwise pick a generic recipe: browser automation for web/Electron, PTY or Windows ConPTY/tmux for CLI/TUI, or HTTP for services.
- **Observe:** What evidence can be captured? Screenshots, terminal transcripts, response bodies, logs, exit codes, or database state.
- **Isolate:** Can two instances run side by side with separate ports, data dirs, and profiles? If not, state that explicitly in the generated skill rather than corrupting an active session.

If the checkout does not build or start as-is, fix or report that first. Never document steps against a broken base.

## 2. Generate the skill

Write `verify-<app>/SKILL.md` under `.opencode/skills/` with valid YAML frontmatter (`name: verify-<app>` and a `description` naming the app, surface, positive triggers, and negative boundaries) and these sections grounded in observed repo facts (zero placeholders):

- **Launch:** Exact command starting the app for verification and the readiness signal (log line or prompt) proving it is usable from an empty data directory, plus teardown. For a short-lived CLI or TUI, build once and start each drive in an isolated PTY/session.
- **Doctor:** One read-only health check answering whether the instance is worth driving (process up, right build, port owned, auth valid).
- **Drive:** Harness recipe using real selectors, ARIA labels, prompts, or routes from the repo rather than pixel coordinates.
- **Evidence:** What artifacts to capture and where they live. Exercise real user paths, capture action plus resulting state, verify side effects, and verify what any dry-run or test flag actually skips.
- **Cleanup:** Tear down only processes and scratch state this run started; never kill unrelated processes by broad name, and never delete saved proof artifacts.
- **Helpers:** Any helper script shipped by the skill must work cross-platform and show its exact invocation in `SKILL.md`.

## 3. Seed the feature map

Create `verify-<app>/features/README.md` under `.opencode/skills/` plus one file per top user-facing feature (3 to 5 to start). Follow the layout in [references/feature-map-example/README.md](references/feature-map-example/README.md) (index) and its sample feature files [references/feature-map-example/create-note.md](references/feature-map-example/create-note.md) and [references/feature-map-example/search.md](references/feature-map-example/search.md): one index README and one file per feature with the four H2 headings `Sub-features`, `How to get to it (user POV)`, `Driving it with <harness>`, and `Gotchas`. Never weaken a journey to hide missing seed preconditions; log the gap in `Gotchas` and report failure.

## 4. Prove the generated skill before handing it over

Execute its own instructions end to end once: launch, run doctor, drive one mapped feature, capture evidence, and run cleanup. Confirm proof artifacts survive cleanup at the named location, and fix anything that fails (cleaning up failed iterations too). Document any stand-in setup differences as unverified until run against the real target.

## 5. Offer the maintenance loop

Point the operator at `maintain-verification-skill` for keeping the feature map aligned as the application evolves.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`cursor/plugins` `create-verification-skill`](https://github.com/cursor/plugins/tree/main/pstack/skills/create-verification-skill) and [`poteto/verification-skill-example`](https://github.com/poteto/verification-skill-example).
