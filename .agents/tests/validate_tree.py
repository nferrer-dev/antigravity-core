"""Antigravity (.agents/) harness tree validator (read-only).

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
    "CLAUDE" + ".md",
    ".claude" + "/",
    "Subagent" + "Stop",
    "multi_replace_" + "file_content",
    "list_" + "dir",
)
FORBIDDEN_PS1_CALL = _vc.FORBIDDEN_PS1_CALL
SCAN_EXTENSIONS = _vc.SCAN_EXTENSIONS
INV8_EXCLUDED_DIRS = _vc.INV8_EXCLUDED_DIRS
FORBIDDEN_CONTROL_BYTES = _vc.FORBIDDEN_CONTROL_BYTES
AGENTS_MD_MAX_BYTES = _vc.AGENTS_MD_MAX_BYTES
RULE_FILE_MAX_BYTES = _vc.RULE_FILE_MAX_BYTES
VALID_RULE_TRIGGERS = _vc.VALID_RULE_TRIGGERS
REQUIRED_RULE_FM_KEYS = _vc.REQUIRED_RULE_FM_KEYS
OPTIONAL_RULE_FM_KEYS = _vc.OPTIONAL_RULE_FM_KEYS
ALLOWED_PLUGIN_FIELDS = _vc.ALLOWED_PLUGIN_FIELDS
PLUGIN_SCHEMA_URL = _vc.PLUGIN_SCHEMA_URL
VALID_AGENT_MODELS = _vc.VALID_AGENT_MODELS
VALID_AGENT_EXEC_POLICIES = _vc.VALID_AGENT_EXEC_POLICIES
KNOWN_AGENT_TOOLS = _vc.KNOWN_AGENT_TOOLS
ALLOWED_SIDECAR_FIELDS = _vc.ALLOWED_SIDECAR_FIELDS
VALID_SIDECAR_RESTART_POLICIES = _vc.VALID_SIDECAR_RESTART_POLICIES
FORBIDDEN_SIDECAR_GRANTS = _vc.FORBIDDEN_SIDECAR_GRANTS
INVISIBLE_UNICODE_RANGES = _vc.INVISIBLE_UNICODE_RANGES
SKILL_SECURITY_PATTERNS = _vc.SKILL_SECURITY_PATTERNS
REQUIRED_TELEMETRY_MARKERS = _vc.REQUIRED_TELEMETRY_MARKERS

_PROFILE_STATIC_EXPORTS = (
    FORBIDDEN_PS1_CALL,
    INV8_EXCLUDED_DIRS,
    FORBIDDEN_CONTROL_BYTES,
    AGENTS_MD_MAX_BYTES,
    RULE_FILE_MAX_BYTES,
    VALID_RULE_TRIGGERS,
    REQUIRED_RULE_FM_KEYS,
    OPTIONAL_RULE_FM_KEYS,
    ALLOWED_PLUGIN_FIELDS,
    PLUGIN_SCHEMA_URL,
    VALID_AGENT_MODELS,
    VALID_AGENT_EXEC_POLICIES,
    KNOWN_AGENT_TOOLS,
    ALLOWED_SIDECAR_FIELDS,
    VALID_SIDECAR_RESTART_POLICIES,
    FORBIDDEN_SIDECAR_GRANTS,
    INVISIBLE_UNICODE_RANGES,
    SKILL_SECURITY_PATTERNS,
)

NAME_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
FM_LINE_RE = re.compile(r"([a-z][a-z0-9_-]*):(?:\s+(.*))?")
HOOK_SCRIPT_RE = re.compile(r"(?:\./hooks|\.agents/hooks)/([A-Za-z0-9._-]+\.(?:py|ps1))")
CONCRETE_PATH_RE = re.compile(
    r"(?:^|[\s(`\"'])(?:(\.agents/[A-Za-z0-9._/-]+)|file:///C:/Projects/antigravity-core/(\.agents/[A-Za-z0-9._/-]+))"
)
RELATIVE_MD_LINK_RE = re.compile(
    r"\[[^\]]+\]\((?!https?:|mailto:|file:|sidecar:|customization:|conversation:|#)([^)#\s]+)"
)

GROUPED_HOOK_EVENTS = {"PreToolUse", "PostToolUse"}
FLAT_HOOK_EVENTS = {"SessionStart", "PreInvocation", "PostInvocation", "Stop"}
VALID_HOOK_EVENTS = GROUPED_HOOK_EVENTS | FLAT_HOOK_EVENTS

REQUIRED_BRC_GUARD_RULES = _vc.REQUIRED_BRC_GUARD_RULES_BASE + (
    "stage3-premature-execution-lock",
    "schedule-patience-timer-condition",
)

EXPECTED_AGENTS_SKILLS = (
    "comprehend-problem",
    "brainstorm-solutions",
    "technical-debate",
    "debate",
    "design-validate",
    "iterative-implement",
    "skill-evolve",
    "security-auditor",
    "style-python",
    "style-go",
    "style-js",
    "style-cpp",
    "style-java",
    "style-rust",
    "markdown-style-expert",
    "harness-scaffold",
    "reverse-engineer-anything",
    "coherence-bake",
    "coherence-loop",
    "skill-creator",
    "plain-writing",
    "iso-24495",
    "autonomous-factory",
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
INTERNAL_COMMITTEE_SKILLS = (
    "style-python",
    "style-go",
    "style-js",
    "style-cpp",
    "style-java",
    "style-rust",
    "markdown-style-expert",
    "security-auditor",
    "skill-evolve",
)
EXPECTED_AGENTS_CUSTOM_AGENTS = (
    "stage3-design-reviewer",
    "stage4-code-auditor",
)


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
    """Parse a SKILL.md byte payload. Returns (mapping_or_None, violations)."""
    return _vc.parse_frontmatter(data, label, FM_LINE_RE, NAME_RE, allow_optional=True, cap_mode="raw")


def check_skill_description_triggers(desc, label):
    """Verify that a skill description includes positive and negative trigger clauses."""
    return _vc.check_skill_description_triggers(desc, label)


def parse_rule_frontmatter(data, label):
    """Parse a modular .agents/rules/*.md byte payload. Returns (mapping_or_None, violations)."""
    return _vc.parse_rule_frontmatter(data, label, FM_LINE_RE)


def scan_tokens(text):
    """Return forbidden tokens present in text."""
    return _vc.scan_tokens(text, FORBIDDEN_TOKENS, slash_boundary=False)


def extract_concrete_repo_paths(text):
    """Extract concrete .agents/... repo paths, excluding template placeholders."""
    return _vc.extract_concrete_repo_paths(text, CONCRETE_PATH_RE)


def extract_relative_md_links(text):
    """Extract relative Markdown file links from documentation (outside code blocks/spans)."""
    return _vc.extract_relative_md_links(text, RELATIVE_MD_LINK_RE)


def validate_mcp_config(data, label, allow_user_paths=False):
    """Validate mcp_config.json schema, portability, and absence of plaintext secrets."""
    return _vc.validate_mcp_config(data, label, NAME_RE, allow_user_paths=allow_user_paths)


def validate_custom_agent_frontmatter(data, label, expected_name=None):
    """Validate declarative .agents/agents/<name>.md YAML frontmatter against subagents.md."""
    return _vc.validate_custom_agent_frontmatter(data, label, NAME_RE, expected_name=expected_name)


def validate_sidecar_manifest(data, label):
    """Validate a sidecar.json manifest against Antigravity sidecar & automation specs."""
    return _vc.validate_sidecar_manifest(data, label)


def scan_skill_security(text, label):
    """Scan skill markdown text for invisible Unicode smuggling and injection."""
    return _vc.scan_skill_security(text, label)


def verify_telemetry_chain(text, label):
    """Verify rolling SHA-256 hash chain on telemetry lines containing [chain:<8hex>]."""
    return _vc.verify_telemetry_chain(text, label)


def scan_test_integrity(source_text, label):
    """Verify test_*.py methods contain real assertions, zero skips, and no tautologies."""
    return _vc.scan_test_integrity(source_text, label)


def _compute_func_mccabe(func_node):
    return _vc.compute_func_mccabe(func_node)


def _find_unused_upper_constants(tree):
    return _vc.find_unused_upper_constants(tree)


def _check_constitutional_qualitative_rubric_rule(root):
    return _vc._check_constitutional_rubric_rule(root, ".agents/AGENTS.md")


def _check_rubric_schema_and_script_parity(root):
    agents = ("stage3-design-reviewer.md", "stage4-code-auditor.md")
    return _vc.check_rubric_schema_and_script_parity(root, ".agents", agents, include_root_scripts=True)


def check_inv9_junction(root):
    """Root-anchor integrity: repo-self-contained junction check."""
    return _vc.check_inv9_junction(
        root,
        __file__,
        ".agents/AGENTS.md",
        ".agents",
        "INV-9: repository root %s lacks .agents/AGENTS.md or .agents/",
    )


def check_inv1_frontmatter(root):
    """Verify skill frontmatter, custom agents, and skill script AST syntax."""
    return _vc.check_inv1_agents_tree(
        root,
        ".agents",
        parse_frontmatter,
        INTERNAL_COMMITTEE_SKILLS,
        EXPECTED_AGENTS_CUSTOM_AGENTS,
        NAME_RE,
        _vc.DEFAULT_SKILL_AST_SCRIPTS,
    )


def check_inv2_json_and_paths(root):
    """Verify JSON configs, sidecar manifests, and Markdown path/link integrity."""
    return _vc.check_inv2_agents(root, NAME_RE, CONCRETE_PATH_RE, RELATIVE_MD_LINK_RE)


def check_inv3_hooks(root):
    """Verify .agents/hooks.json event schema, timeouts, and hook scripts."""
    return _vc.check_inv3_agents(
        root,
        HOOK_SCRIPT_RE,
        GROUPED_HOOK_EVENTS,
        VALID_HOOK_EVENTS,
        REQUIRED_BRC_GUARD_RULES,
        REQUIRED_TELEMETRY_MARKERS,
    )


def check_inv4_pipeline_skills(root):
    """Verify .agents/AGENTS.md cap, expected skills, and modular rules."""
    return _vc.check_inv4_agents(root, EXPECTED_AGENTS_SKILLS, FM_LINE_RE)


def check_inv5_ps1_safety(root):
    """Verify 7-bit ASCII and zero Invoke-Expression across hooks/*.ps1."""
    return _vc.check_inv5_ps1_only(root, ".agents")


def check_inv6_encoding(root):
    """Verify encoding, BOM, LF, and control-byte hygiene."""
    root_docs = (
        ".gitattributes",
        ".gitignore",
        "README.md",
        ".pre-commit-config.yaml",
        "pyproject.toml",
        ".gitleaks.toml",
    )
    extra = [root / name for name in root_docs]
    docs_dir = root / "docs"
    if docs_dir.is_dir():
        extra.extend(sorted(docs_dir.rglob("*.md")))
    return _vc.check_inv6_encoding(
        root,
        ".agents",
        SCAN_EXTENSIONS,
        extra_targets=extra,
        scan_harness_core=True,
    )


def check_inv7_edge_cases(root):
    """Verify companion *-edge-cases.md files and caps."""
    return _vc.check_inv7_edge_cases(root, ".agents")


def check_inv8_vocabulary(root):
    """Verify absence of deprecated or foreign harness vocabulary."""
    return _vc.check_inv8_vocabulary(root, ".agents", FORBIDDEN_TOKENS, SCAN_EXTENSIONS)


def check_inv10_skill_security(root):
    """Verify skill security, Stage 4 auditor contracts, parity, tests, and telemetry."""
    agents = ("stage3-design-reviewer.md", "stage4-code-auditor.md")
    return _vc.check_inv10_skill_security(
        root,
        ".agents",
        ".agents/AGENTS.md",
        "*.md",
        agents,
        ".agents/agentic_telemetry.md",
        include_root_scripts=True,
    )


CHECKS = (
    ("INV-9", check_inv9_junction),
    ("INV-1", check_inv1_frontmatter),
    ("INV-2", check_inv2_json_and_paths),
    ("INV-3", check_inv3_hooks),
    ("INV-4", check_inv4_pipeline_skills),
    ("INV-5", check_inv5_ps1_safety),
    ("INV-6", check_inv6_encoding),
    ("INV-7", check_inv7_edge_cases),
    ("INV-8", check_inv8_vocabulary),
    ("INV-10", check_inv10_skill_security),
)


def run_checks(root, checks=CHECKS):
    """Run checks fail-closed; INV-9 firing short-circuits the rest."""
    assert _PROFILE_STATIC_EXPORTS
    return _vc.run_checks(root, checks=checks)


def main():
    """CLI entrypoint."""
    return _vc.main_cli(__file__, CHECKS)


if __name__ == "__main__":
    sys.exit(main())
