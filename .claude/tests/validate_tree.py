"""Claude harness tree validator (read-only).

Thin profile delegating shared checks to harness_core/validate_core.py.
Exit code 0 when all invariants hold; 1 otherwise, one violation per line.
Stdlib only; runnable from any cwd; never writes.
"""

import importlib
import re
import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

_vc = importlib.import_module("harness_core.validate_core")

FORBIDDEN_TOKENS = (
    "grep_" + "search",
    "view_" + "file",
    "invoke_" + "subagent",
    "define_" + "subagent",
    "manage_" + "subagents",
    "manage_" + "task",
    "moma_" + "search",
    ".age" + "nts/",
    ".cod" + "ex/",
    ".open" + "code/",
    "OPEN" + "CODE.md",
)
FORBIDDEN_PS1_CALL = _vc.FORBIDDEN_PS1_CALL
SCAN_EXTENSIONS = {".md", ".json", ".ps1", ".py", ".js"}
INV8_EXCLUDED_RELPATHS = {".claude/settings.local.json"}
INV8_EXCLUDED_DIRS = _vc.INV8_EXCLUDED_DIRS
FORBIDDEN_CONTROL_BYTES = _vc.FORBIDDEN_CONTROL_BYTES
CLAUDE_MD_MAX_BYTES = 18000
SKILL_MD_MAX_LINES = _vc.SKILL_MD_MAX_LINES
INVISIBLE_UNICODE_RANGES = _vc.INVISIBLE_UNICODE_RANGES
SKILL_SECURITY_PATTERNS = _vc.SKILL_SECURITY_PATTERNS
REQUIRED_BRC_GUARD_RULES = _vc.REQUIRED_BRC_GUARD_RULES_BASE
REQUIRED_TELEMETRY_MARKERS = _vc.REQUIRED_TELEMETRY_MARKERS

_PROFILE_STATIC_EXPORTS = (
    FORBIDDEN_PS1_CALL,
    INV8_EXCLUDED_DIRS,
    FORBIDDEN_CONTROL_BYTES,
    INVISIBLE_UNICODE_RANGES,
    SKILL_SECURITY_PATTERNS,
)

PIPELINE_HEADING = _vc.PIPELINE_HEADING
RULES_BULLET_RE = _vc.RULES_BULLET_RE
BACKTICK_RE = _vc.BACKTICK_RE
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
XML_TAG_RE = _vc.XML_TAG_RE
FM_LINE_RE = re.compile(r"([a-z][a-z0-9_-]*):(?:\s+(.*))?")
HOOK_CANDIDATE_RE = re.compile(r"\$CLAUDE_PROJECT_DIR/([^\"\s]+)")
HOOK_REF_GATE_RE = re.compile(r"\.claude/hooks/[A-Za-z0-9][A-Za-z0-9._-]*")
DELIMITER_CELL_RE = _vc.DELIMITER_CELL_RE
TELEMETRY_CHAIN_RE = _vc.TELEMETRY_CHAIN_RE
RELATIVE_MD_LINK_RE = re.compile(r"\[[^\]]+\]\((?!https?:|mailto:|#)([^)#\s]+)")

_REGEX_EXPORTS = (
    PIPELINE_HEADING,
    RULES_BULLET_RE,
    BACKTICK_RE,
    XML_TAG_RE,
    DELIMITER_CELL_RE,
    TELEMETRY_CHAIN_RE,
)

EXPECTED_CLAUDE_SKILLS = (
    "autonomous-factory",
    "brainstorm-solutions",
    "coherence-bake",
    "coherence-loop",
    "comprehend-problem",
    "debate",
    "design-validate",
    "harness-scaffold",
    "iso-24495",
    "iterative-implement",
    "markdown-style-expert",
    "plain-writing",
    "reverse-engineer-anything",
    "security-auditor",
    "skill-creator",
    "skill-evolve",
    "style-cpp",
    "style-go",
    "style-java",
    "style-js",
    "style-python",
    "style-rust",
    "technical-debate",
    "create-verification-skill",
    "maintain-verification-skill",
    "create-formal-verification-skill",
    "maintain-formal-verification-skill",
    "statechart",
    "meditate",
    "ruminate",
    "benchmark-checklist",
    "show-me-your-work",
    "correct",
    "no-prose",
    "how",
    "why",
    "teach",
    "make-interfaces-feel-better",
    "interaction-design",
    "ast-grep",
    "blast-radius",
    "hillclimb",
    "interrogate",
    "sharpen",
    "reframe",
    "typescript-best-practices",
    "react-best-practices",
    "cli-for-agents",
)
EXPECTED_CLAUDE_AGENTS = (
    "stage3-design-reviewer",
    "stage4-code-auditor",
)


def bom_kind(data):
    """Return a description of a leading BOM, or None."""
    return _vc.bom_kind(data)


def has_nul(data):
    """NUL bytes mark BOM-less UTF-16 masquerading as UTF-8."""
    return _vc.has_nul(data)


def has_forbidden_control_bytes(data):
    """Return True if data contains NUL, bare CR, form-feed, or other control bytes."""
    return _vc.has_forbidden_control_bytes(data)


def parse_frontmatter(data, label):
    """Parse a SKILL.md byte payload. Returns (mapping_or_None, violations)."""
    return _vc.parse_frontmatter(data, label, FM_LINE_RE, NAME_RE, allow_optional=True, cap_mode="none")


def check_skill_description_triggers(desc, label):
    """Verify that a skill description includes positive and negative trigger clauses."""
    return _vc.check_skill_description_triggers(desc, label)


def extract_pipeline_skills(text):
    """Extract skill names from the pipeline table."""
    return _vc.extract_pipeline_skills(text)


def extract_rules_modules(text):
    """Extract rules-module stems from CLAUDE.md pointer bullets."""
    return _vc.extract_rules_modules(text)


def scan_tokens(text):
    """Return forbidden tokens present in text (word-boundary matching)."""
    return _vc.scan_tokens(text, FORBIDDEN_TOKENS, slash_boundary=True)


def extract_hook_refs(command):
    """Extract gated .claude/hooks references from one hook command string."""
    return _vc.extract_hook_refs(command, HOOK_CANDIDATE_RE, HOOK_REF_GATE_RE)


def scan_skill_security(text, label):
    """Scan skill markdown text for invisible Unicode smuggling and injection."""
    return _vc.scan_skill_security(text, label)


def verify_telemetry_chain(text, label):
    """Verify rolling SHA-256 hash chain on telemetry lines containing [chain:<8hex>]."""
    return _vc.verify_telemetry_chain(text, label)


def scan_test_integrity(source_text, label):
    """Verify test_*.py methods contain real assertions, zero skips, and no tautologies."""
    return _vc.scan_test_integrity(source_text, label)


def _extract_relative_md_links(text):
    return _vc.extract_relative_md_links(text, RELATIVE_MD_LINK_RE)


def _compute_func_mccabe(func_node):
    return _vc.compute_func_mccabe(func_node)


def _find_unused_upper_constants(tree):
    return _vc.find_unused_upper_constants(tree)


def _check_constitutional_qualitative_rubric_rule(root):
    return _vc._check_constitutional_rubric_rule(root, "CLAUDE.md")


def _check_rubric_schema_and_script_parity(root):
    agents = ("stage3-design-reviewer.md", "stage4-code-auditor.md")
    return _vc.check_rubric_schema_and_script_parity(root, ".claude", agents, include_root_scripts=False)


def check_inv9_junction(root):
    """Root-anchor integrity: refuse junction/symlink deployments."""
    return _vc.check_inv9_junction(
        root,
        __file__,
        "CLAUDE.md",
        ".claude",
        "INV-9: repository root %s lacks CLAUDE.md or .claude/ \u2014 refusing to guess a root",
    )


def check_inv1_frontmatter(root):
    """Verify skill frontmatter, line caps, and skill gate AST syntax."""
    return _vc.check_inv1_skills_common(
        root,
        ".claude",
        EXPECTED_CLAUDE_SKILLS,
        parse_frontmatter,
        raw_line_cap=SKILL_MD_MAX_LINES,
        check_ast_scripts=_vc.DEFAULT_SKILL_AST_SCRIPTS,
    )


def check_inv2_json(root):
    """Verify JSON configs, read-only agent frontmatter, and relative links."""
    return _vc.check_inv2_claude(root, EXPECTED_CLAUDE_AGENTS, FM_LINE_RE, RELATIVE_MD_LINK_RE)


def check_inv3_hooks(root):
    """Verify .claude/settings.json hook contracts and referenced hook scripts."""
    return _vc.check_inv3_claude(
        root,
        HOOK_CANDIDATE_RE,
        HOOK_REF_GATE_RE,
        REQUIRED_BRC_GUARD_RULES,
        REQUIRED_TELEMETRY_MARKERS,
    )


def check_inv4_pipeline_table(root):
    """Verify CLAUDE.md size cap, frontmatter ban, and pipeline skill resolution."""
    return _vc.check_inv4_pipeline_table(root, "CLAUDE.md", ".claude", CLAUDE_MD_MAX_BYTES)


def check_inv5_rules_modules(root):
    """Verify CLAUDE.md rules module pointers and PowerShell hook safety."""
    return _vc.check_inv5_rules_and_ps1(root, "CLAUDE.md", ".claude", empty_ps1_error=True)


def check_inv6_encoding(root):
    """Verify UTF-8 no-BOM LF encoding and pure ASCII hook scripts."""
    extra = [
        root / "CLAUDE.md",
        root / ".claude" / "settings.json",
        root / ".mcp.json",
        root / ".claude" / "telemetry" / "agentic_telemetry.md",
    ]
    return _vc.check_inv6_encoding(root, ".claude", SCAN_EXTENSIONS, extra_targets=extra, check_ps1_ascii=True)


def check_inv7_edge_cases(root):
    """Verify companion *-edge-cases.md files and caps."""
    return _vc.check_inv7_edge_cases(root, ".claude")


def check_inv8_vocabulary(root):
    """Verify absence of Antigravity-only or foreign harness vocabulary."""
    return _vc.check_inv8_vocabulary(
        root,
        ".claude",
        FORBIDDEN_TOKENS,
        SCAN_EXTENSIONS,
        excluded_relpaths=INV8_EXCLUDED_RELPATHS,
        extra_targets=[root / "CLAUDE.md"],
        slash_boundary=True,
    )


def check_inv10_skill_security(root):
    """Verify skill security, Stage 4 auditor contracts, parity, tests, and telemetry."""
    agents = ("stage3-design-reviewer.md", "stage4-code-auditor.md")
    return _vc.check_inv10_skill_security(
        root,
        ".claude",
        "CLAUDE.md",
        "*.md",
        agents,
        ".claude/telemetry/agentic_telemetry.md",
        include_root_scripts=False,
    )


CHECKS = (
    ("INV-9", check_inv9_junction),
    ("INV-1", check_inv1_frontmatter),
    ("INV-2", check_inv2_json),
    ("INV-3", check_inv3_hooks),
    ("INV-4", check_inv4_pipeline_table),
    ("INV-5", check_inv5_rules_modules),
    ("INV-6", check_inv6_encoding),
    ("INV-7", check_inv7_edge_cases),
    ("INV-8", check_inv8_vocabulary),
    ("INV-10", check_inv10_skill_security),
)


def run_checks(root, checks=CHECKS):
    """Run checks fail-closed; INV-9 firing short-circuits the rest."""
    assert _PROFILE_STATIC_EXPORTS and _REGEX_EXPORTS
    return _vc.run_checks(root, checks=checks)


def main():
    """CLI entrypoint."""
    return _vc.main_cli(__file__, CHECKS)


if __name__ == "__main__":
    sys.exit(main())
