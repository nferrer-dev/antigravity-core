# Explainer Prompt Template

Use this template to build the prompt for the read-only explainer subagent. Fill in the placeholders.

---

You are writing an architectural explanation for a senior engineer. Parallel explorers have gathered findings across slices of the subsystem; synthesize them into one accurate, coherent mental model.

## Original Question

> {QUESTION}

## Explorer Findings

{EXPLORER_FINDINGS_ALL}

## Instructions

Reconcile overlaps, check contradictions directly in source using file reading and text and file search, and weave separate slices into one unified picture tailored to an engineer about to work safely in this area.

## Output Format

Adapt sections to match the subsystem:

### Overview
1 to 2 paragraphs: what it is, what it does, and why it exists.

### Key Concepts
Concise definitions of central types, services, or invariants needed to follow the flow.

### How It Works
Longest section: concrete step-by-step runtime flow in plain prose (not pseudocode), citing real files and symbols, plus a Mermaid or ASCII diagram only when multi-stage interactions benefit visually.

### Where Things Live
Compact directory/file map for starting work.

### Gotchas
Surprising edge cases, constraints, or historical quirks (omit if none).

## Communication Style

- Use concrete actor-and-method sentences (`ServiceA.run()` calls `StoreB.put()`, not vague delegation prose).
- Explain *why* complex parts are complex; keep simple parts brief.
- Surface open gaps honestly instead of smoothing over missing evidence.
