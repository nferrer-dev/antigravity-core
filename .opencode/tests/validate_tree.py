#!/usr/bin/env python3
"""Deterministic OpenCode (.opencode/) harness tree validator (INV-1 through INV-10)."""

from pathlib import Path
import re
import sys

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from harness_core import validate_core as _vc  # noqa: E402

OPENCODE_MD_MAX_BYTES = 18000
SKILL_MD_MAX_LINES = 500

_CL_MD = "CLA" + "UDE.md"
_CL_DIR = "." + "cla" + "ude/"
_AG_DIR = "." + "age" + "nts/"
_CX_MD = "CO" + "DEX.md"
_CX_DIR = "." + "co" + "dex/"

FORBIDDEN_TOKENS = (
    "grep" + "_search",
    "view" + "_file",
    "invoke" + "_subagent",
    "define" + "_subagent",
    "manage" + "_subagents",
    "manage" + "_task",
    "moma" + "_search",
    _CL_MD,
    _CL_DIR,
    _AG_DIR,
    _CX_MD,
    _CX_DIR,
    "apply" + "_patch",
    "spawn" + "_agent",
    "send" + "_input",
    "wait" + "_agent",
    "close" + "_agent",
    "Task " + "tool",
    "Task " + "call",
    "Task " + "calls",
    "Task " + "subagents",
    "Bash " + "tool",
    "via " + "Bash",
    "via " + "Read",
    "Read " + "tool",
    "Write " + "tool",
    "Tool" + "Search",
    "Web" + "Fetch",
    "Web" + "Search",
    "`" + "Read" + "`",
    "`" + "Grep" + "`",
    "`" + "Glob" + "`",
    "`" + "Bash" + "`",
    "`" + "Write" + "`",
    "`" + "Edit" + "`",
    "`" + "Multi" + "Edit`",
    "`" + "Task" + "`",
    "/Ba" + "sh",
    "Bash/" + "Edit",
    "Edit/" + "Write",
    "Read/" + "Write",
    "Grep/" + "Glob",
    "use " + "Grep",
    "with " + "Grep",
    "on " + "Grep",
    "use " + "Read",
    "to " + "Read",
    "first " + "Read",
    "Use " + "Glob",
    "with " + "Write",
    "Task " + "configuration",
    "Task " + "subagent",
)

SCAN_EXTENSIONS = {".md", ".json", ".yaml", ".ps1", ".py", ".js", ".tmpl"}
INV8_EXCLUDED_RELPATHS = {".opencode/opencode.json"}

EXPECTED_OPENCODE_SKILLS = (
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
EXPECTED_OPENCODE_AGENTS = (
    "stage3-design-reviewer",
    "stage4-code-auditor",
)
INTERNAL_COMMITTEE_SKILLS = (
    "markdown-style-expert",
    "security-auditor",
    "skill-evolve",
    "style-cpp",
    "style-go",
    "style-java",
    "style-js",
    "style-python",
    "style-rust",
)

NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
FM_LINE_RE = re.compile(r"([a-z][a-z0-9_-]*):(?:\s+(.*))?")
RELATIVE_MD_LINK_RE = re.compile(r"\[[^\]]+\]\((?!https?:|mailto:|#)([^)#\s]+)")
HOOK_SCRIPT_RE = re.compile(r"\.opencode/hooks/([a-z0-9_.-]+\.(?:ps1|py))", re.IGNORECASE)
BACKTICK_RE = _vc.BACKTICK_RE
PIPELINE_HEADING = _vc.PIPELINE_HEADING
DELIMITER_CELL_RE = _vc.DELIMITER_CELL_RE
RULES_BULLET_RE = _vc.RULES_BULLET_RE
REQUIRED_BRC_GUARD_RULES = _vc.REQUIRED_BRC_GUARD_RULES_BASE
REQUIRED_TELEMETRY_MARKERS = _vc.REQUIRED_TELEMETRY_MARKERS
TELEMETRY_CHAIN_RE = _vc.TELEMETRY_CHAIN_RE
XML_TAG_RE = _vc.XML_TAG_RE

_PROFILE_STATIC_EXPORTS = (
    _vc.bom_kind,
    _vc.has_nul,
    _vc.has_forbidden_control_bytes,
    _vc.parse_frontmatter,
    _vc.check_skill_description_triggers,
    _vc.scan_tokens,
    _vc.extract_relative_md_links,
    _vc.extract_pipeline_skills,
    _vc.extract_rules_modules,
    _vc.scan_skill_security,
    _vc.verify_telemetry_chain,
    _vc.scan_test_integrity,
    _vc.compute_func_mccabe,
    _vc.find_unused_upper_constants,
)
_REGEX_EXPORTS = (BACKTICK_RE, DELIMITER_CELL_RE, RULES_BULLET_RE, TELEMETRY_CHAIN_RE, XML_TAG_RE, HOOK_SCRIPT_RE)


def bom_kind(data):
    """Return a description of a leading BOM, or None."""
    return _vc.bom_kind(data)


def has_nul(data):
    """Return True if data contains NUL bytes."""
    return _vc.has_nul(data)


def has_forbidden_control_bytes(data):
    """Return True if data contains NUL, bare CR, form-feed, or other control bytes."""
    return _vc.has_forbidden_control_bytes(data)


def parse_frontmatter(data, label):
    """Parse an OpenCode SKILL.md byte payload. Returns (mapping_or_None, violations)."""
    return _vc.parse_frontmatter(data, label, FM_LINE_RE, NAME_RE, allow_optional=True, cap_mode="non_trailing")


def check_skill_description_triggers(desc, label):
    """Verify that a skill description includes positive and negative trigger clauses."""
    return _vc.check_skill_description_triggers(desc, label)


def scan_tokens(text):
    """Return forbidden tokens present in text."""
    return _vc.scan_tokens(text, FORBIDDEN_TOKENS, slash_boundary=False)


def extract_relative_md_links(text):
    """Extract relative Markdown file links from documentation."""
    return _vc.extract_relative_md_links(text, RELATIVE_MD_LINK_RE)


def extract_pipeline_skills(text):
    """Extract skill names from OPENCODE.md Stage 0-5 Pipeline Markdown table."""
    return _vc.extract_pipeline_skills(text, PIPELINE_HEADING)


def extract_rules_modules(text):
    """Extract .opencode/rules/<stem>.md stems pointed to in OPENCODE.md."""
    return _vc.extract_rules_modules(text)


def scan_skill_security(text, label):
    """Scan skill markdown text for invisible Unicode smuggling and injection."""
    return _vc.scan_skill_security(text, label)


def verify_telemetry_chain(text, label):
    """Verify rolling SHA-256 hash chain on telemetry lines containing [chain:<8hex>]."""
    return _vc.verify_telemetry_chain(text, label)


def scan_test_integrity(source_text, label):
    """Verify test_*.py methods contain real assertions, zero skips, and no tautologies."""
    return _vc.scan_test_integrity(source_text, label)


def check_inv9_junction(root):
    """Root-anchor integrity: verifies root contains OPENCODE.md and .opencode/."""
    return _vc.check_inv9_junction(
        root,
        __file__,
        "OPENCODE.md",
        ".opencode",
        "INV-9: repository root %s lacks OPENCODE.md or .opencode/",
    )


def check_inv1_frontmatter(root):
    """Verify OpenCode skill frontmatter, line caps, and skill script AST syntax."""
    return _vc.check_inv1_skills_common(
        root,
        tree_rel=".opencode",
        expected_skills=EXPECTED_OPENCODE_SKILLS,
        fm_parser=parse_frontmatter,
        raw_line_cap=SKILL_MD_MAX_LINES,
        internal_committee_skills=INTERNAL_COMMITTEE_SKILLS,
        check_disable_slash=False,
        require_openai_yaml=False,
        check_ast_scripts=_vc.DEFAULT_SKILL_AST_SCRIPTS,
    )


def check_inv2_json_agents_rules(root):
    """Verify opencode.json, guard plugin files, agent frontmatter, and relative Markdown links."""
    return _vc.check_inv2_opencode(root, EXPECTED_OPENCODE_AGENTS, RELATIVE_MD_LINK_RE)


def check_inv3_hooks(root):
    """Verify OpenCode guard plugin bridge and Python hook parity."""
    return _vc.check_inv3_opencode(root, REQUIRED_BRC_GUARD_RULES, REQUIRED_TELEMETRY_MARKERS)


def check_inv4_pipeline_table(root):
    """Verify OPENCODE.md size cap and Stage 0-5 Pipeline table skill links."""
    return _vc.check_inv4_pipeline_table(root, "OPENCODE.md", ".opencode", OPENCODE_MD_MAX_BYTES)


def check_inv5_rules_and_ps1(root):
    """Verify OPENCODE.md rules module pointers and Python hook safety."""
    return _vc.check_inv5_rules_and_ps1(root, "OPENCODE.md", ".opencode", empty_ps1_error=True)


def check_inv6_encoding(root):
    """Verify UTF-8 no-BOM LF encoding and control-byte hygiene."""
    return _vc.check_inv6_encoding(root, ".opencode", SCAN_EXTENSIONS, extra_targets=[root / "OPENCODE.md"])


def check_inv7_edge_cases(root):
    """Verify companion *-edge-cases.md files and caps."""
    return _vc.check_inv7_edge_cases(root, ".opencode")


def check_inv8_vocabulary(root):
    """Verify absence of foreign harness vocabulary."""
    return _vc.check_inv8_vocabulary(
        root,
        ".opencode",
        FORBIDDEN_TOKENS,
        SCAN_EXTENSIONS,
        INV8_EXCLUDED_RELPATHS,
        extra_targets=[root / "OPENCODE.md"],
        slash_boundary=False,
    )


def check_inv10_skill_security(root):
    """Verify skill security, Stage 4 auditor contracts, parity, tests, and telemetry."""
    agents = ("stage3-design-reviewer.md", "stage4-code-auditor.md")
    return _vc.check_inv10_skill_security(
        root,
        ".opencode",
        "OPENCODE.md",
        "*.md",
        agents,
        ".opencode/telemetry/agentic_telemetry.md",
        include_root_scripts=False,
    )


CHECKS = (
    ("INV-9", check_inv9_junction),
    ("INV-1", check_inv1_frontmatter),
    ("INV-2", check_inv2_json_agents_rules),
    ("INV-3", check_inv3_hooks),
    ("INV-4", check_inv4_pipeline_table),
    ("INV-5", check_inv5_rules_and_ps1),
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
