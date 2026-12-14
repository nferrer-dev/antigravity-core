---
name: maintain-formal-verification-skill
description: Brings formal verification models, proofs, and manifest-tracked specs back into alignment after covered code changes. Use after merges or refactors touching formally verified invariants without rechecking them. Do not use for creating a new formal verification skill from scratch.
license: MIT
---

# Maintain a formal verification skill

A formal check only proves what its model or spec describes. When code changes and the verification does not, a passing check can mask real bugs behind a stale description. This skill keeps formal verify skills and `formal/manifest.json` specs aligned with actual source commits.

## Outcomes

Assign one outcome per check:

- **in sync:** No change since the sync commit alters what the check describes, and the check passes.
- **updated:** Covered code changed, the verification now matches the code, and the check passes.
- **bug:** The verification accurately describes current code and the code breaks the property.
- **blocked:** The check could not be updated or executed; state why.

## Edit scope

Edit only verification artifacts (models, harnesses, property files, `formal/manifest.json`, and the formal verify skill). Never silently alter product code during maintenance, and never weaken properties to force a pass.

## Pass

1. **Find the checks:** Locate project-local formal verify skills and `formal/manifest.json` entries. Record each property, `watched_sources`/covered code, bounds/assumptions, verification command, and last verified sync commit. If none exist, stop and point to `create-formal-verification-skill`.
2. **Run it as it is:** Run each check once unchanged and record whether the old description still passes or fails.
3. **Read every change to covered code:** Diff covered files (and renamed/moved/new state-touching functions) since the sync commit. Classify each change as: no effect, verification no longer describes code, promise changed intentionally (cite tests/docs/commits), or promise possibly broken.
4. **Update from the code, not from the result:** Update models/harnesses directly from the source diff before rerunning; only change properties for documented intentional promise updates, and report any necessary bound reductions.
5. **Rerun and judge each result:** On a pass, inject a temporary break (such as removing a check or reordering a step) to prove the updated verifier still fails on violations, then drop the break. On a fail, replay the counterexample step-by-step against real code to distinguish modeling errors from real product bugs.
6. **Update the verify skill:** Update covered files, commands, bounds, assumptions, and the sync commit (never advance sync commit for a blocked check), then follow the skill once cold.

## Report

For each check, state:

- the outcome and commits inspected;
- what changed in verification and why (code shape drift vs. intentional promise change with evidence);
- the rerun outcome and the injected break proving fault sensitivity;
- any product bug as plain-English code steps, harm sentence, and introducing commit;
- remaining uncovered code or unmodeled assumptions.

State clearly which pre-update passes rested on stale descriptions, and keep verification updates in their own commit separate from product fixes.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`cursor/plugins` `maintain-formal-verification-skill`](https://github.com/cursor/plugins/tree/main/pstack/skills/maintain-formal-verification-skill).
