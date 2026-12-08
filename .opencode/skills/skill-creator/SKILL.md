---
name: skill-creator
description: Designs, scaffolds, compiles domain corpora for, and mechanically validates Type-1 and Type-2 Progressive Disclosure agent skills across multi-harness repositories. Use when creating a new skill, upgrading an existing skill, or synthesizing domain extractions into reference playbooks and JSON resources. Do not use for reactive post-failure patches to existing skill edge-cases (use skill-evolve instead).
---

# Best-Practices Skill Creator & Corpus Compiler (`skill-creator`)

Author, upgrade, and deterministically verify Type-1 and Type-2 Progressive Disclosure skills following [`docs/best-practices/02-skills-and-progressive-disclosure.md`](../../../docs/best-practices/02-skills-and-progressive-disclosure.md).

## 1. Progressive Disclosure Architecture Decision Matrix

Before creating or upgrading a skill under `.opencode/skills/<skill-name>/`, classify its target complexity tier:

| Tier | Structure | Line & Byte Budgets | When to Select |
| :--- | :--- | :--- | :--- |
| **Type-1 (Instruction-Only)** | `SKILL.md` + optional sibling `<skill-name>-edge-cases.md` | `SKILL.md <= 500` lines (`<= 80` lines in compact plugin trees); `edge-cases <= 150` lines (`1..10` flat bullets; optional `--max-edge-bullets 5` for compact Type-1 skills) | Bounded workflow or style rubric with no large external reference tables or verification scripts. |
| **Type-2 (Reference + Resource + Verifier)** | `SKILL.md`, sibling `<skill-name>-edge-cases.md`, `references/*.md`, `resources/*.json`, `scripts/*.py` | `SKILL.md <= 500` lines; modular `references/*.md <= 800` lines (`<= 80` lines when `--modular-ref-max-lines 80` is enforced); `scripts/*.py` McCabe `<= 7` | Domain-heavy engineering or studio skills backed by multi-book corpora, quantitative JSON templates, and deterministic CLI gates. |

## 2. Structural & Frontmatter Invariants (`INV-1`, `INV-6`, `INV-7`, `INV-8`, `INV-10`)

1. **YAML Frontmatter (`INV-1`)**:
   - Enclose between `---` fences on line 1 with LF-only (`\n`) line endings and UTF-8 without BOM (`INV-6`).
   - `name`: Must match `^[a-z0-9-]{1,64}$` and equal the parent directory `<skill-name>`.
   - `description`: `1..1024` characters, zero XML `<tag>` tokens, and mandatory **3-part trigger structure**:
     `[What the skill does]. Use when [positive trigger conditions]. Do not use for [negative exclusion boundaries].`
2. **Sibling Edge-Case Companion (`INV-7`)**:
   - Place `<skill-name>-edge-cases.md` directly inside `.opencode/skills/<skill-name>/<skill-name>-edge-cases.md` as a sibling of `SKILL.md` (**never** inside `references/`).
   - Line 1 MUST be `# Edge Cases & Heuristics: <skill-name>`, followed by `1..10` flat top-level `- **<Rule Name>**: <Actionable heuristic>` bullets (`0` nested sub-bullets, `0` `##` subheadings, `<= 150` lines; pass `--max-edge-bullets 5` when enforcing compact Type-1 caps).
3. **Harness Vocabulary & Split-Literal Isolation (`INV-8` & `INV-10`)**:
   - Author `.opencode/skills/<skill-name>/SKILL.md` using OpenCode native tools (`read`, `write`, `edit`, `patch`, `grep`, `glob`, `shell`, `webfetch`, `websearch`, `subagent`, `skill`, omitting `sessionID` for fresh isolation).
   - Any Python verifier placed in `scripts/*.py` that is shared byte-for-byte across harness trees (`INV-10`) must **never** contain literal cross-harness contraband strings in code, comments, or docstrings; assemble harness tokens dynamically from string fragments at runtime.

## 3. Domain Corpus Compilation Workflow (OCR/OMR & Multi-Book Synthesis)

When synthesizing a Type-2 skill playbook or JSON resource from structured book extractions (`extracted_rules.json`, `sections.jsonl`, `symbolic_figures.jsonl`):

1. **Compile & Sanitize the Ground-Truth Manifest**:
   - Run `.opencode/skills/skill-creator/scripts/skill_creator_gate.py` via `shell`:
     ```powershell
     python .opencode/skills/skill-creator/scripts/skill_creator_gate.py --compile-corpus-manifest <extractions_dir> --require-slots <SLOT_1,SLOT_2,...> --output <scratch_manifest.json>
     ```
   - The compiler strips invisible OCR/OMR artifacts (`U+200B` zero-width space, `U+00AD` soft hyphen, BiDi overrides `U+202A..U+202E`, and Unicode tags `U+E0000..U+E007F`) and automatically synthesizes slots with `rule_count == 0` from `sections.jsonl` and `symbolic_figures.jsonl`.
2. **Synthesize Modular References & Additive JSON Resources**:
   - Map every required slot ID (`<SLOT_1..SLOT_N>`) into the target `references/<playbook>.md` (and `references/<skill-name>-domain-canon.md` when deep masterclass sections are used).
   - Additively extend `resources/<templates>.json` (`source_books`, integer `semitones_from_root` or quantitative parameter bounds) without breaking existing `--self-test` contracts.
   - If the target repository tracks reference SHA-256 digests in `<repo>/.opencode/skills/<sub_skill_index.json>`, update the changed entry's `sha256` and synchronize harness mirrors.

## 4. Mandatory Pre-Completion Verification Gate

Before marking any skill creation or corpus synthesis task complete, execute both deterministic checks via `shell`:

```powershell
python .opencode/skills/skill-creator/scripts/skill_creator_gate.py --self-test
python .opencode/skills/skill-creator/scripts/skill_creator_gate.py --audit-skill <path/to/skill-dir> --harness opencode --max-skill-lines <500|80> --modular-ref-max-lines <800|80> --max-edge-bullets <5|10> [--playbook <ref.md>] [--canon <canon.md>] [--templates-json <res.json>] [--require-slots <SLOT_1,SLOT_2,...>]
```
