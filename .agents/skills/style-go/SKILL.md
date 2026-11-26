---
name: style-go
description: The authoritative Go style guide and mechanical linter rubric for Go code. Use when invoked as the Go Style Expert during Stage 4 iterative-implement reviews. Do not invoke directly as a user slash workflow.
disable-slash-command: true
---

# Go Style Guide

This skill acts as the trainable state for the Go Language-Specific Style Expert. It defines the objective anchor, the mechanical enforcer, and the empirically learned edge cases for Go code in this repository.

## 1. The Anchor (Objective Standard)
All Go code must adhere to idiomatic Go formatting and conventions.
- **Citation**: [Go Code Review Comments](https://github.com/golang/go/wiki/CodeReviewComments) and Effective Go.

## 2. The Mechanical Enforcer (Linter)
Do not manually guess style violations. Rely on automated tooling to enforce the baseline standards, and verify the parent's Bounded Pre-Flight Gate output rather than executing shell commands or creating temporary virtual environments.
- **Expected Linters**: Verify pre-flight output from `gofmt -l <file_path>` or `golangci-lint run <file_path>`.
- *Note: As a read-only Stage 4 auditor, do not install linters or spawn virtual environments; if required gate output is missing, flag it in your review so the parent runs the pre-flight gate.*

## 3. Quarantined Edge Cases & SkillOpt Protocol
1. Read companion [style-go-edge-cases.md](./style-go-edge-cases.md) via `view_file` and verify the localized diff against all recorded heuristics.
2. **Immutable `SKILL.md` Mandate**: Never append new rules directly to `SKILL.md`. If you detect a recurring Go-specific anti-pattern missed by the mechanical linter, read and execute `.agents/skills/skill-evolve/SKILL.md` to propose appending a 1-2 sentence heuristic to `style-go-edge-cases.md`.

## 4. Output Contract (VeriHarness & BARS Rubric Gate)
Emit a `<RUBRIC_SCORE>` JSON block (`"stage"`, `"role"`, `"verdict"`, and `"criteria"` items with `"id"`, `"evidence"`, `"score"`) grading at least 3 domain criteria on the `0..3` Behaviorally Anchored Rating Scale (`"evidence"` lexically before `"score"`, `min_score >= 2`, `total_score >= ceil(0.75 * 3 * n)`, `cobb_douglas >= 0.75`, validated by `rubric_grade_gate.py`) before your final verdict line. Conclude your review with `[VERDICT: APPROVE]` or `[VERDICT: REJECT]`. Every `[VERDICT: REJECT]` MUST include a `<REJECTION_EVIDENCE>` block with `FILE_AND_LINE`, `REPRODUCIBLE_CHECK`, and `FALSIFIABLE_FIX`.
