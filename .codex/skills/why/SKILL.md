---
name: why
description: Explains why code, thresholds, or design decisions exist by reading git history, commit messages, PR records, and ADRs. Use for design rationale, regression origins, historical tradeoffs, or data-backed thresholds. Do not use for current runtime mechanics (use how).
license: MIT
---

# Why

Answer from the historical record, not by guessing from current code alone: inspect the git commits (`git log`, `git blame`, `git show`), PR discussions, issues, and architecture records that introduced the target and each subsequent change using file reading and text and file search.

## Method

1. **Trace the record:** Locate the introducing commit and significant follow-up commits or design docs for the target lines or threshold.
2. **Cite primary sources:** Quote or reference what the original authors recorded (commit SHAs, PR/issue numbers, benchmarks, incident reports).
3. **Separate fact from inference:** Label every inference clearly as an inference rather than a documented fact, and state plainly what the historical record does not answer.
4. **Cross-reference runtime behavior:** Point to [how](../how/SKILL.md) when the caller needs current runtime execution details, or [teach](../teach/SKILL.md) for a combined walkthrough.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`cursor/plugins` `why`](https://github.com/cursor/plugins/tree/main/pstack/skills/why).
