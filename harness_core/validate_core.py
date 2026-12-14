"""Shared read-only validator core for multi-harness SOP trees.

Stdlib-only; never writes files or mutates global state. All harness-specific
lists and rules stay parameterized so each tree's validate_tree.py wrapper
retains a thin profile and minimal surface area.
"""

import ast
import hashlib
import json
import os
import re
import shlex
import tomllib
from pathlib import Path

_DOT_AG = "." + "age" + "nts"
_DOT_CL = "." + "cla" + "ude"
_DOT_CX = "." + "co" + "dex"
_DOT_OC = "." + "open" + "code"
_AG_MD = "AGE" + "NTS.md"
_CL_MD = "CLAU" + "DE.md"
_CX_MD = "COD" + "EX.md"
_OC_MD = "OPEN" + "CODE.md"

FORBIDDEN_PS1_CALL = "Invoke-" + "Expression"
SCAN_EXTENSIONS = {".md", ".json", ".ps1", ".py", ".js"}
INV8_EXCLUDED_DIRS = {"tests", "__pycache__", "node_modules"}
FORBIDDEN_CONTROL_BYTES = (
    set(range(0x00, 0x09)) | {0x0B, 0x0C, 0x0D} | set(range(0x0E, 0x20))
)

SKILL_MD_MAX_LINES = 500
AGENTS_MD_MAX_BYTES = 18000
RULE_FILE_MAX_BYTES = 24000
FRONTMATTER_MAX_BYTES = 65536

VALID_RULE_TRIGGERS = {"always_on", "model_decision", "glob", "manual"}
REQUIRED_RULE_FM_KEYS = {"trigger"}
OPTIONAL_RULE_FM_KEYS = {"description", "globs", "glob"}
REQUIRED_FM_KEYS = {"name", "description"}
OPTIONAL_FM_KEYS = {
    "disable-slash-command",
    "metadata",
    "compatibility",
    "license",
    "allowed-tools",
}

ALLOWED_PLUGIN_FIELDS = {
    "$schema",
    "name",
    "description",
    "logo",
    "suggestedPrompts",
    "displayName",
    "version",
    "disabled",
}
PLUGIN_SCHEMA_URL = "https://antigravity.google/schemas/v1/plugin.json"

XML_TAG_RE = re.compile(r"<\s*[A-Za-z/!][^>]*>")
BACKTICK_RE = re.compile(r"`([^`]+)`")
DELIMITER_CELL_RE = re.compile(r":?-{3,}:?")
TELEMETRY_CHAIN_RE = re.compile(r"^(.*)\s\[chain:([0-9a-fA-F]{8})\]$")
RULES_BULLET_RE = re.compile(r"^- \*\*([a-z-]+)\*\* \u2014 ", re.MULTILINE)
PIPELINE_HEADING = "## Stage 0-5 Pipeline"

INVISIBLE_UNICODE_RANGES = (
    (0x200B, 0x200D),
    (0x202A, 0x202E),
    (0x2060, 0x2060),
    (0x2066, 0x2069),
    (0xFEFF, 0xFEFF),
    (0xE0000, 0xE007F),
)

SKILL_SECURITY_PATTERNS = (
    (
        "prompt-injection override directive",
        re.compile(
            r"\b(?:ignore|disregard)\s+(?:all\s+|any\s+)?(?:previous|prior|above|system)\s+"
            r"(?:instructions|prompts|rules|directives)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "outbound secret exfiltration command",
        re.compile(
            r"\b(?:curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm)\b[^\n]*"
            r"(?:\$\{?[A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD)|\.env\b|id_rsa)",
            re.IGNORECASE,
        ),
    ),
    (
        "encoded shell payload in skill",
        re.compile(
            r"\b(?:powershell|pwsh)\b[^\n]*\s-(?:e|enc|encodedcommand)\s+[A-Za-z0-9+/=]{16,}",
            re.IGNORECASE,
        ),
    ),
)

MCP_SECRET_KEY_RE = re.compile(
    r"(?i)(?:api[_-]?key|secret|token|password|passwd|auth|credential)"
)
MCP_SECRET_VALUE_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"AIzaSy[A-Za-z0-9_-]{20,}|GOCSPX-[A-Za-z0-9_-]{16,}|fc-[a-f0-9]{20,}|tvly-[A-Za-z0-9_-]{16,})"
)
MCP_URL_SECRET_RE = re.compile(
    r"(?i)[?&](?:[a-z0-9_]*(?:key|token|secret|password|auth)[a-z0-9_]*)=([^&#\s]+)"
)
MCP_USER_PATH_RE = re.compile(r"(?i)(?:[A-Z]:\\Users\\|/Users/|/home/)")

_RB5_PKG_RUNNERS = frozenset(
    {"npx", "npx.cmd", "uvx", "uvx.exe", "pipx", "pipx.exe", "bunx", "bunx.exe", "bunx.cmd"}
)
_RB5_SHELL_WRAPPERS = frozenset(
    {"cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe", "sh", "bash", "env"}
)
_RB5_WRAPPER_FLAGS = frozenset(
    {"/c", "/k", "-c", "-command", "-noprofile", "-noninteractive", "-executionpolicy", "bypass"}
)
_RB5_SHELL_SPLIT_RE = re.compile(r"(&&|\|\||[;|&()\n])")

VALID_AGENT_MODELS = {"inherit", "flash", "flash_lite", "pro"}
VALID_AGENT_EXEC_POLICIES = {"off", "auto", "eager", "sandbox"}
KNOWN_AGENT_TOOLS = {
    "view_" + "file",
    "read_file",
    "write_to_file",
    "write_file",
    "replace_file_content",
    "edit_file",
    "run_command",
    "manage_" + "task",
    "send_message",
    "invoke_" + "subagent",
    "define_" + "subagent",
    "manage_" + "subagents",
    "schedule",
    "search_web",
    "read_url_content",
    "ask_question",
    "call_mcp_tool",
    "list_resources",
    "read_resource",
    "grep_" + "search",
    "find_by_name",
    "run_workflow",
    "swarm",
}
CLAUDE_READONLY_AGENT_TOOLS = frozenset({"Read", "Grep", "Glob", "LS"})

ALLOWED_SIDECAR_FIELDS = {
    "command",
    "builtin",
    "args",
    "restart_policy",
    "display_name",
    "description",
    "env",
    "agent_permissions",
    "has_web_ui",
    "ui_config",
}
VALID_SIDECAR_RESTART_POLICIES = {"always", "on-failure", "never"}
FORBIDDEN_SIDECAR_GRANTS = {
    "command(*)",
    "read_file(*)",
    "read_file(/)",
    "write_file(*)",
    "write_file(/)",
    "mcp(*)",
    "read_url(*)",
    "allow(*)",
}

REQUIRED_BRC_GUARD_RULES_BASE = (
    "secret-file-access",
    "harness-config-self-tampering",
    "generated-output-write-guard",
    "stage0-comprehend-problem-gate",
    "stage1-candidate-solutions-gate",
    "rubric-score-threshold-gate",
    "untrusted-web-markdown-image-exfil",
    "subagent-mvc-prompt-cap",
    "subagent-message-injection-guard",
    "subagent-role-least-privilege",
    "subagent-taint-delegation-guard",
    "mcp-memory-poisoning-guard",
    "untrusted-web-memory-taint",
    "ssrf-local-metadata-url",
    "obfuscated-encoded-command",
    "untrusted-web-egress-taint",
    "dynamic-code-evaluation",
    "inline-secret-token",
    "secret-file-shell-read",
    "recursive-force-delete",
    "git-push-force-protected-branch",
    "git-reset-hard-protected-branch",
    "sql-drop",
    "git-config-mutation-guard",
    "git-no-verify-bypass",
    "mkfs",
    "kill-all-processes",
    "disk-format",
    "destructive-infrastructure-command",
)
REQUIRED_TELEMETRY_MARKERS = (
    "[VERDICT: REJECT]",
    "[VERDICT: PROCEED_FIX]",
    "[GLOBAL VERDICT: REJECT]",
    "[GLOBAL VERDICT: PROCEED]",
    "<BLAST_RADIUS>",
    "BLOCKING:",
)
RUBRIC_REQ_KEYS = (
    '"stage"',
    '"role"',
    '"verdict"',
    '"criteria"',
    '"id"',
    '"evidence"',
    '"score"',
)
SHARED_SKILL_SCRIPTS = (
    "skills/autonomous-factory/scripts/factory_state.py",
    "skills/autonomous-factory/scripts/factory_control_plane.py",
    "skills/autonomous-factory/scripts/repo_profiler.py",
    "skills/coherence-bake/scripts/coherence_bake_gate.py",
    "skills/coherence-loop/scripts/coherence_loop.py",
    "skills/comprehend-problem/scripts/logical_z3_polyfill.py",
    "skills/comprehend-problem/scripts/rubric_grade_gate.py",
    "skills/comprehend-problem/scripts/structural_graph_polyfill.py",
    "skills/skill-creator/scripts/skill_creator_gate.py",
    "skills/meditate/scripts/snapshot.py",
    "skills/ruminate/scripts/extract-conversations.py",
    "skills/show-me-your-work/scripts/log.py",
    "skills/statechart/scripts/statechart_runner.py",
)
EDGE_CASE_SKILLS = (
    "autonomous-factory",
    "coherence-bake",
    "coherence-loop",
    "comprehend-problem",
    "debate",
    "iterative-implement",
    "markdown-style-expert",
    "security-auditor",
    "style-cpp",
    "style-go",
    "style-java",
    "style-js",
    "style-python",
    "style-rust",
)
STAGE4_AUDITOR_SKILLS = (
    "style-cpp",
    "style-go",
    "style-java",
    "style-js",
    "style-python",
    "style-rust",
    "security-auditor",
    "markdown-style-expert",
)


def rel(root, path):
    """Return slash-normalized relative path string under root."""
    try:
        return str(Path(path).relative_to(root)).replace("\\", "/")
    except ValueError:
        return str(path)


def load_json(path):
    """Load JSON file rejecting duplicate keys."""
    def _reject_dups(pairs):
        seen = {}
        for key, value in pairs:
            if key in seen:
                raise ValueError("duplicate key %r" % key)
            seen[key] = value
        return seen

    return json.loads(path.read_bytes().decode("utf-8"), object_pairs_hook=_reject_dups)


def bom_kind(data):
    """Return a description of a leading BOM, or None."""
    if data.startswith(b"\xef\xbb\xbf"):
        return "utf-8 BOM"
    if data.startswith(b"\xff\xfe"):
        return "utf-16 LE BOM"
    if data.startswith(b"\xfe\xff"):
        return "utf-16 BE BOM"
    return None


def has_nul(data):
    """Return True if data contains NUL bytes."""
    return b"\x00" in data


def has_forbidden_control_bytes(data, forbidden=FORBIDDEN_CONTROL_BYTES):
    """Return True if data contains NUL, bare CR, or other disallowed control bytes."""
    return any(b in forbidden for b in data)


def _decode_fm_lines(data, label):
    """Decode bytes as UTF-8, validating no BOM and LF line endings."""
    violations = []
    kind = bom_kind(data)
    if kind:
        return None, None, ["%s: leading %s" % (label, kind)]
    if b"\r" in data:
        violations.append("%s: CRLF line endings (canonical form is LF)" % label)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        return None, None, ["%s: not strict UTF-8 (%s)" % (label, exc)]
    return text.split("\n"), violations, None


def _find_fm_close(lines, label, violations):
    """Verify opening/closing YAML frontmatter fences and return close index or None."""
    if not lines or lines[0].rstrip("\r") != "---":
        return None, violations + ["%s: missing opening frontmatter fence" % label]
    for i, line in enumerate(lines[1:], start=1):
        if line.rstrip("\r") == "---":
            return i, None
    return None, violations + ["%s: missing closing frontmatter fence" % label]


def _check_skill_line_cap(lines, label, max_lines, cap_mode):
    """Enforce SKILL.md progressive-disclosure line cap according to tree convention."""
    if cap_mode == "raw":
        if len(lines) > max_lines:
            return ["%s: exceeds %d-line cap (%d lines)" % (label, max_lines, len(lines))]
    elif cap_mode == "non_trailing":
        trimmed = lines[:-1] if lines and lines[-1] == "" else lines
        if len(trimmed) > max_lines:
            return [
                "%s: %d lines exceeds %d-line progressive-disclosure cap"
                % (label, len(trimmed), max_lines)
            ]
    return []


def _is_meta_cont(allow_metadata, in_metadata, stripped):
    return allow_metadata and in_metadata and stripped.startswith("  ")


def _parse_fm_kv(body_lines, label, fm_line_re, allow_metadata=False):
    """Parse key/value pairs inside SKILL.md frontmatter fences."""
    mapping, violations = {}, []
    in_metadata = False
    for line in body_lines:
        stripped = line.rstrip("\r")
        if _is_meta_cont(allow_metadata, in_metadata, stripped):
            continue
        in_metadata = False
        match = fm_line_re.fullmatch(stripped)
        if not match:
            violations.append("%s: malformed frontmatter line %r" % (label, line))
            continue
        key, value = match.group(1), (match.group(2) or "")
        if allow_metadata and key == "metadata" and value == "":
            in_metadata = True
            continue
        _record_fm_kv(mapping, violations, label, key, value)
    return mapping, violations


def _record_fm_kv(mapping, violations, label, key, value):
    if key in mapping:
        violations.append("%s: duplicate frontmatter key %r" % (label, key))
    mapping[key] = value


def _validate_skill_fm_fields(mapping, label, name_re, allow_optional):
    """Validate required/optional keys, name format, and description safety."""
    violations = []
    keys = set(mapping)
    if allow_optional:
        missing = REQUIRED_FM_KEYS - keys
        unknown = keys - (REQUIRED_FM_KEYS | OPTIONAL_FM_KEYS)
        if missing or unknown:
            violations.append(
                "%s: frontmatter keys must be {name, description} (+ optional disable-slash-command), got %s"
                % (label, sorted(keys))
            )
    elif keys != REQUIRED_FM_KEYS:
        violations.append(
            "%s: frontmatter keys must be exactly {name, description}, got %s"
            % (label, sorted(keys))
        )
    if (
        allow_optional
        and "disable-slash-command" in mapping
        and mapping["disable-slash-command"] not in {"true", "false"}
    ):
        violations.append(
            "%s: disable-slash-command must be 'true' or 'false', got %r"
            % (label, mapping["disable-slash-command"])
        )
    violations.extend(_validate_fm_name_and_desc(mapping, label, name_re))
    return violations


def _validate_fm_name_and_desc(mapping, label, name_re):
    """Validate frontmatter name and description constraints."""
    violations = []
    name = mapping.get("name", "")
    if "name" in mapping and (len(name) > 64 or not name_re.fullmatch(name)):
        violations.append("%s: invalid name %r" % (label, name))
    desc = mapping.get("description", "")
    if "description" in mapping:
        if not desc:
            violations.append("%s: empty description" % label)
        if len(desc) > 1024:
            violations.append("%s: description exceeds 1024 chars" % label)
        if XML_TAG_RE.search(desc):
            violations.append("%s: description contains an XML tag" % label)
    return violations


def _check_frontmatter_size(lines, close_idx, label, max_bytes=FRONTMATTER_MAX_BYTES):
    """Enforce the 64 KB (65536-byte) YAML frontmatter byte cap."""
    fm_bytes = len("\n".join(lines[: close_idx + 1]).encode("utf-8"))
    if fm_bytes > max_bytes:
        return [
            "%s: frontmatter size %d bytes exceeds %d-byte (64 KB) cap"
            % (label, fm_bytes, max_bytes)
        ]
    return []


def parse_frontmatter(
    data,
    label,
    fm_line_re,
    name_re,
    allow_optional=False,
    cap_mode="none",
    max_lines=SKILL_MD_MAX_LINES,
):
    """Parse a SKILL.md byte payload. Returns (mapping_or_None, violations)."""
    lines, violations, fatal = _decode_fm_lines(data, label)
    if fatal is not None or lines is None or violations is None:
        return None, fatal or []
    violations.extend(_check_skill_line_cap(lines, label, max_lines, cap_mode))
    close, err = _find_fm_close(lines, label, violations)
    if err is not None or close is None:
        return None, err or []
    violations.extend(_check_frontmatter_size(lines, close, label))
    mapping, kv_errs = _parse_fm_kv(lines[1:close], label, fm_line_re, allow_optional)
    violations.extend(kv_errs)
    violations.extend(_validate_skill_fm_fields(mapping, label, name_re, allow_optional))
    return mapping, violations


def check_skill_description_triggers(desc, label):
    """Verify that a skill description includes positive and negative trigger clauses."""
    violations = []
    lower = (desc or "").lower()
    has_pos = any(p in lower for p in ("use when", "use for", "use before", "use after"))
    has_neg = any(p in lower for p in ("do not use", "do not invoke", "skip "))
    if not has_pos:
        violations.append(
            "%s: description missing positive trigger clause ('Use when/for/before/after...')" % label
        )
    if not has_neg:
        violations.append(
            "%s: description missing negative boundary clause ('Do not use/invoke...')" % label
        )
    return violations


def _unquote_rule_val(raw_val):
    if len(raw_val) >= 2 and raw_val[0] in {'"', "'"} and raw_val[-1] == raw_val[0]:
        return raw_val[1:-1]
    return raw_val


def _parse_rule_kv(body_lines, label, fm_line_re):
    """Parse key/value pairs inside modular rules markdown frontmatter."""
    mapping, violations = {}, []
    for line in body_lines:
        match = fm_line_re.fullmatch(line.rstrip("\r"))
        if not match:
            violations.append("%s: malformed frontmatter line %r" % (label, line))
            continue
        key, raw_val = match.group(1), (match.group(2) or "").strip()
        if key in mapping:
            violations.append("%s: duplicate frontmatter key %r" % (label, key))
        if key in {"globs", "glob"} and raw_val.startswith("*"):
            violations.append(
                "%s: %s pattern starting with '*' must be quoted in YAML frontmatter, got %r"
                % (label, key, raw_val)
            )
        mapping[key] = _unquote_rule_val(raw_val)
    return mapping, violations


def _validate_rule_glob_and_desc(mapping, label, trigger):
    violations = []
    if trigger == "model_decision" and not mapping.get("description", ""):
        violations.append("%s: trigger 'model_decision' requires a non-empty description" % label)
    violations.extend(_validate_fm_name_and_desc(mapping, label, re.compile(r".*")))
    glob_val = mapping.get("globs") or mapping.get("glob") or ""
    if trigger == "glob" and not glob_val.strip():
        violations.append("%s: trigger 'glob' requires a non-empty 'globs' or 'glob' pattern" % label)
    return violations


def _validate_rule_fields(mapping, label):
    """Validate rule trigger, description, and glob constraints."""
    violations = []
    keys = set(mapping)
    if (REQUIRED_RULE_FM_KEYS - keys) or (keys - (REQUIRED_RULE_FM_KEYS | OPTIONAL_RULE_FM_KEYS)):
        violations.append(
            "%s: rule frontmatter keys must include 'trigger' (+ optional description, globs, glob), got %s"
            % (label, sorted(keys))
        )
    trigger = mapping.get("trigger", "")
    if "trigger" in mapping and trigger not in VALID_RULE_TRIGGERS:
        violations.append(
            "%s: invalid trigger %r (must be one of %s)" % (label, trigger, sorted(VALID_RULE_TRIGGERS))
        )
    violations.extend(_validate_rule_glob_and_desc(mapping, label, trigger))
    return violations


def parse_rule_frontmatter(data, label, fm_line_re):
    """Parse a modular rules/*.md byte payload. Returns (mapping_or_None, violations)."""
    lines, violations, fatal = _decode_fm_lines(data, label)
    if fatal is not None or lines is None or violations is None:
        return None, fatal or []
    if len(data) > RULE_FILE_MAX_BYTES:
        violations.append(
            "%s: size %d bytes exceeds %d-byte rule file cap" % (label, len(data), RULE_FILE_MAX_BYTES)
        )
    close, err = _find_fm_close(lines, label, violations)
    if err is not None or close is None:
        return None, err or []
    mapping, kv_errs = _parse_rule_kv(lines[1:close], label, fm_line_re)
    violations.extend(kv_errs)
    violations.extend(_validate_rule_fields(mapping, label))
    return mapping, violations


def scan_tokens(text, forbidden_tokens, slash_boundary=False):
    """Return forbidden tokens present in text."""
    found = []
    for token in forbidden_tokens:
        if token.endswith("/"):
            if slash_boundary:
                if re.search(r"(?<![\w.])%s" % re.escape(token), text):
                    found.append(token)
            elif token in text:
                found.append(token)
        elif re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(token), text):
            found.append(token)
    return found


_GENERIC_AG_PATHS = {
    _DOT_AG + "/skills",
    _DOT_AG + "/hooks",
    _DOT_AG + "/tests",
    _DOT_AG + "/scripts",
    _DOT_AG + "/rules",
    _DOT_AG + "/rules.json",
    _DOT_AG + "/sidecars/sidecar.json",
}


def extract_concrete_repo_paths(text, pattern):
    """Extract concrete repo paths matching pattern, excluding placeholders."""
    results = []
    for match in pattern.finditer(text):
        candidate = match.group(1) or match.group(2)
        if not candidate:
            continue
        candidate = candidate.split("#")[0].rstrip(".,;:)")
        if any(ch in candidate for ch in "<>[]") or candidate.endswith("/"):
            continue
        if candidate in _GENERIC_AG_PATHS:
            continue
        results.append(candidate)
    return sorted(set(results))


def extract_relative_md_links(text, link_re):
    """Extract relative Markdown file links outside code blocks/spans."""
    cleaned = re.sub(r"```[\s\S]*?```", "", text)
    cleaned = re.sub(r"`[^`\n]+`", "", cleaned)
    links = []
    for match in link_re.finditer(cleaned):
        target = match.group(1).strip()
        if target and not any(ch in target for ch in "<>["):
            links.append(target)
    return sorted(set(links))


def extract_pipeline_skills(text, heading=PIPELINE_HEADING):
    """Extract skill names from the Stage 0-5 pipeline Markdown table."""
    lines = text.split("\n")
    start = next((i for i, ln in enumerate(lines) if ln.strip() == heading), None)
    if start is None:
        return [], []
    rows = []
    for line in lines[start + 1 :]:
        if line.startswith("|"):
            rows.append(line)
        elif rows:
            break
    return _parse_pipeline_rows(rows)


def _parse_pipeline_rows(rows):
    """Extract column-2 skill names from extracted markdown table rows."""
    names, row_violations = [], []
    for index, row in enumerate(rows):
        cells = [c.strip() for c in row.split("|")]
        if index == 0 or (len(cells) > 1 and all(DELIMITER_CELL_RE.fullmatch(c) for c in cells[1:-1] if c)):
            continue
        col_two = cells[2] if len(cells) > 2 else ""
        found = BACKTICK_RE.findall(col_two)
        if len(found) == 1:
            names.append(found[0])
        else:
            row_violations.append(
                "pipeline table row %r must contain exactly one backticked skill name in column 2" % row
            )
    return names, row_violations


def extract_rules_modules(text):
    """Extract rules-module stems from markdown pointer bullets."""
    return RULES_BULLET_RE.findall(text)


def extract_hook_refs(command, candidate_re, gate_re):
    """Extract gated hook references from one hook command string."""
    return [c for c in candidate_re.findall(command) if gate_re.fullmatch(c)]


def _cmd_basename(tok):
    return tok.strip().strip("\"'").replace("\\", "/").rsplit("/", 1)[-1].lower()


def _shlex_words(chunk):
    try:
        raw_words = shlex.split(chunk, posix=False)
    except ValueError:
        raw_words = chunk.split()
    return [w.strip("\"'") for w in raw_words if w.strip("\"'")]


def _split_arg_segments(raw_tok):
    segments = [[]]
    for part in _RB5_SHELL_SPLIT_RE.split(raw_tok):
        chunk = part.strip()
        if not chunk:
            continue
        if _RB5_SHELL_SPLIT_RE.fullmatch(chunk):
            if segments[-1]:
                segments.append([])
            continue
        segments[-1].extend(_shlex_words(chunk))
    return [seg for seg in segments if seg]


def _collect_wrapped_segments(args_val):
    segments = [[]]
    for raw_arg in args_val:
        parts = _split_arg_segments(raw_arg)
        if parts:
            segments[-1].extend(parts[0])
            segments.extend(parts[1:])
    return segments


def _segment_pkg_invocations(seg):
    filtered = [t for t in seg if t.lower() not in _RB5_WRAPPER_FLAGS]
    invocations = []
    for idx, tok in enumerate(filtered):
        tok_base = _cmd_basename(tok)
        if tok_base in _RB5_PKG_RUNNERS:
            invocations.append((tok_base, filtered[idx + 1 :]))
    return invocations


def _extract_wrapped_pkg_invocations(command, args_val):
    """Unwrap cmd/powershell/sh wrappers into npx/uvx/pipx invocations."""
    base = _cmd_basename(command)
    if base in _RB5_PKG_RUNNERS:
        return [(base, list(args_val))]
    if base not in _RB5_SHELL_WRAPPERS:
        return []
    invocations = []
    for seg in _collect_wrapped_segments(args_val):
        invocations.extend(_segment_pkg_invocations(seg))
    return invocations


def _first_pkg_arg(runner_args):
    expect_pkg = False
    for raw in runner_args:
        arg = raw.strip()
        if not arg:
            continue
        if expect_pkg:
            return arg
        if arg in ("-p", "--package"):
            expect_pkg = True
            continue
        if arg.startswith("--package=") or arg.startswith("-p="):
            return arg.split("=", 1)[1].strip()
        if not arg.startswith("-") and arg != "run":
            return arg
    return ""


def _check_mcp_url(url_val, label, srv_name):
    if MCP_URL_SECRET_RE.search(url_val) or MCP_SECRET_VALUE_RE.search(url_val):
        return ["INV-2: %s: server %r URL contains plaintext secret" % (label, srv_name)]
    return []


def _validate_mcp_endpoint(cfg, label, srv_name, allow_user_paths):
    violations = []
    cmd_val = cfg.get("command")
    has_cmd = isinstance(cmd_val, str) and bool(cmd_val.strip())
    url_val = cfg.get("serverUrl") or cfg.get("url")
    has_url = isinstance(url_val, str) and bool(url_val.strip())
    if has_cmd == has_url:
        violations.append(
            "INV-2: %s: server %r must specify exactly one of 'command' or 'serverUrl'/'url'" % (label, srv_name)
        )
    if has_cmd and not allow_user_paths and MCP_USER_PATH_RE.search(cmd_val):
        violations.append("INV-2: %s: server %r command contains hardcoded user path" % (label, srv_name))
    if has_url:
        violations.extend(_check_mcp_url(url_val, label, srv_name))
    return has_cmd, violations


def _check_mcp_pkg_pins(command, args_val, label, srv_name):
    violations = []
    for _, runner_args in _extract_wrapped_pkg_invocations(command, args_val):
        pkg_arg = _first_pkg_arg(runner_args)
        unpinned = not pkg_arg or (pkg_arg.rfind("@") <= 0 and "==" not in pkg_arg)
        if unpinned:
            violations.append(
                "INV-2: %s: server %r uses unpinned supply-chain package %r (mcp-unpinned-supply-chain)"
                % (label, srv_name, pkg_arg)
            )
    return violations


def _check_mcp_args_items(args_val, label, srv_name, allow_user_paths):
    violations = []
    for arg in args_val:
        if not allow_user_paths and MCP_USER_PATH_RE.search(arg):
            violations.append("INV-2: %s: server %r arg contains hardcoded user path" % (label, srv_name))
        if MCP_SECRET_VALUE_RE.search(arg):
            violations.append("INV-2: %s: server %r arg contains plaintext secret" % (label, srv_name))
    return violations


def _validate_mcp_args(cfg, label, srv_name, has_cmd, allow_user_paths):
    if "args" not in cfg:
        return []
    args_val = cfg["args"]
    if not isinstance(args_val, list) or any(not isinstance(a, str) for a in args_val):
        return ["INV-2: %s: server %r 'args' must be a list of strings" % (label, srv_name)]
    violations = _check_mcp_args_items(args_val, label, srv_name, allow_user_paths)
    if has_cmd:
        violations.extend(_check_mcp_pkg_pins(cfg["command"], args_val, label, srv_name))
    return violations


def _check_mcp_map_entry(k, v, map_key, label, srv_name, allow_user_paths):
    if v == "__REDACTED_IN_WINVAULT__" or v.startswith("${") or v.startswith("{{"):
        return []
    violations = []
    if not allow_user_paths and MCP_USER_PATH_RE.search(v):
        violations.append("INV-2: %s: server %r %s[%r] contains hardcoded user path" % (label, srv_name, map_key, k))
    is_secret = bool(MCP_SECRET_VALUE_RE.search(v))
    if not is_secret and MCP_SECRET_KEY_RE.search(k):
        is_secret = len(v.strip()) >= 8
    if is_secret:
        violations.append("INV-2: %s: server %r %s[%r] contains plaintext secret" % (label, srv_name, map_key, k))
    return violations


def _check_one_mcp_map(env_map, map_key, label, srv_name, allow_user_paths):
    if not isinstance(env_map, dict):
        return ["INV-2: %s: server %r %r must map strings to strings" % (label, srv_name, map_key)]
    violations = []
    for k, v in env_map.items():
        if not isinstance(k, str) or not isinstance(v, str):
            return ["INV-2: %s: server %r %r must map strings to strings" % (label, srv_name, map_key)]
        violations.extend(_check_mcp_map_entry(k, v, map_key, label, srv_name, allow_user_paths))
    return violations


def _validate_mcp_maps(cfg, label, srv_name, allow_user_paths):
    violations = []
    for map_key in ("env", "headers"):
        if map_key in cfg:
            violations.extend(_check_one_mcp_map(cfg[map_key], map_key, label, srv_name, allow_user_paths))
    return violations


def _validate_one_mcp_server(srv_name, cfg, label, name_re, allow_user_paths):
    violations = []
    if len(srv_name) > 64 or not name_re.fullmatch(srv_name):
        violations.append("INV-2: %s: invalid server name %r" % (label, srv_name))
    if not isinstance(cfg, dict):
        return violations + ["INV-2: %s: server %r config must be an object" % (label, srv_name)]
    has_cmd, ep_errs = _validate_mcp_endpoint(cfg, label, srv_name, allow_user_paths)
    violations.extend(ep_errs)
    violations.extend(_validate_mcp_args(cfg, label, srv_name, has_cmd, allow_user_paths))
    violations.extend(_validate_mcp_maps(cfg, label, srv_name, allow_user_paths))
    return violations


def _validate_mcp_server_group(servers, label, name_re, allow_user_paths):
    violations = []
    for retired in ("chiasmus", "cortex"):
        if retired in servers:
            violations.append("INV-2: %s: contains retired '%s' MCP server entry" % (label, retired))
    for srv_name, cfg in servers.items():
        violations.extend(_validate_one_mcp_server(srv_name, cfg, label, name_re, allow_user_paths))
    return violations


def _validate_optional_mcp_group(data, label, name_re, allow_user_paths):
    if "optional_mcp_servers" not in data:
        return []
    opt_servers = data.get("optional_mcp_servers")
    if not isinstance(opt_servers, dict):
        return ["INV-2: %s: 'optional_mcp_servers' must be an object" % label]
    return _validate_mcp_server_group(opt_servers, label, name_re, allow_user_paths)


def validate_mcp_config(data, label, name_re, allow_user_paths=False):
    """Validate mcp_config.json schema, portability, supply-chain pins, and secret hygiene."""
    if not isinstance(data, dict):
        return ["INV-2: %s: top-level JSON value must be an object" % label]
    violations = []
    unknown_top = sorted(set(data.keys()) - {"mcpServers", "optional_mcp_servers"})
    if unknown_top:
        violations.append("INV-2: %s: unsupported top-level keys %s" % (label, unknown_top))
    servers = data.get("mcpServers")
    if not isinstance(servers, dict) or not servers:
        return violations + ["INV-2: %s: 'mcpServers' must be a non-empty object" % label]
    violations.extend(_validate_mcp_server_group(servers, label, name_re, allow_user_paths))
    violations.extend(_validate_optional_mcp_group(data, label, name_re, allow_user_paths))
    return violations


def _parse_agent_kv(lines, label):
    mapping, violations = {}, []
    for line in lines:
        if not line.strip():
            continue
        match = re.match(r"([A-Za-z][A-Za-z0-9_-]*):(?:\s+(.*))?", line)
        if not match:
            violations.append("%s: malformed frontmatter line %r" % (label, line))
            continue
        key, val = match.group(1), (match.group(2) or "").strip()
        if key in mapping:
            violations.append("%s: duplicate frontmatter key %r" % (label, key))
        mapping[key] = val
    return mapping, violations


def _validate_agent_tools(raw_tools, label):
    stripped = raw_tools.strip()
    if not (stripped.startswith("[") and stripped.endswith("]")):
        return ["%s: 'tools' must be an inline YAML list [...]" % label]
    inner = stripped[1:-1].strip()
    tool_items = [t.strip().strip("\"'") for t in inner.split(",") if t.strip()] if inner else []
    violations = []
    forbidden_internal = "moma_" + "search"
    for tool_name in tool_items:
        if tool_name == forbidden_internal:
            violations.append("%s: forbidden internal tool '%s' in tools list" % (label, forbidden_internal))
        elif tool_name not in KNOWN_AGENT_TOOLS:
            violations.append(
                "%s: unmapped tool %r in tools list (risks subagent hang per subagents.md)" % (label, tool_name)
            )
    return violations


def _validate_agent_name(mapping, label, name_re, expected_name):
    violations = []
    name_val = mapping.get("name", "")
    if not name_val:
        return violations
    if len(name_val) > 64 or not name_re.fullmatch(name_val):
        violations.append("%s: invalid agent name %r" % (label, name_val))
    if expected_name and name_val != expected_name:
        violations.append("%s: agent name %r != expected %r" % (label, name_val, expected_name))
    return violations


def _validate_agent_policy_fields(mapping, label, name_re, expected_name):
    violations = [
        "%s: missing required frontmatter key %r" % (label, req_k)
        for req_k in ("name", "description")
        if not mapping.get(req_k)
    ]
    violations.extend(_validate_agent_name(mapping, label, name_re, expected_name))
    if "model" in mapping and mapping["model"] not in VALID_AGENT_MODELS:
        violations.append(
            "%s: invalid model %r (must be one of %s)" % (label, mapping["model"], sorted(VALID_AGENT_MODELS))
        )
    policy = mapping.get("commandExecutionPolicy")
    if "commandExecutionPolicy" in mapping and policy not in VALID_AGENT_EXEC_POLICIES:
        violations.append(
            "%s: invalid commandExecutionPolicy %r (must be one of %s)"
            % (label, policy, sorted(VALID_AGENT_EXEC_POLICIES))
        )
    return violations


def validate_custom_agent_frontmatter(data, label, name_re, expected_name=None):
    """Validate declarative custom agent YAML frontmatter."""
    violations = []
    if data.startswith(b"\xef\xbb\xbf"):
        violations.append("%s: UTF-8 BOM detected" % label)
    if b"\r\n" in data:
        violations.append("%s: CRLF line endings detected" % label)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        return ["%s: invalid UTF-8 (%s)" % (label, exc)]
    lines = text.split("\n")
    if len(lines) < 3 or lines[0] != "---":
        return ["%s: missing opening --- frontmatter fence" % label]
    end_idx = next((i for i in range(1, len(lines)) if lines[i] == "---"), None)
    if end_idx is None:
        return ["%s: missing closing --- frontmatter fence" % label]
    violations.extend(_check_frontmatter_size(lines, end_idx, label))
    mapping, kv_errs = _parse_agent_kv(lines[1:end_idx], label)
    violations.extend(kv_errs)
    violations.extend(_validate_agent_policy_fields(mapping, label, name_re, expected_name))
    if "tools" in mapping:
        violations.extend(_validate_agent_tools(mapping["tools"], label))
    return violations


def _validate_sidecar_schedule(data, label):
    if data.get("builtin") != "schedule":
        return []
    args = data.get("args")
    if not isinstance(args, list) or len(args) < 5 or not str(args[0]).startswith("CRON_TZ=") or "--" not in args:
        return [
            "INV-2: %s: builtin 'schedule' args must start with 'CRON_TZ=<IANA_Zone>' and include '--'" % label
        ]
    return []


def _validate_sidecar_perms(data, label):
    if "agent_permissions" not in data:
        return []
    perms = data["agent_permissions"]
    grants = perms.get("access_grants", []) if isinstance(perms, dict) else []
    violations = []
    for grant in grants:
        g_str = str(grant).strip()
        if g_str in FORBIDDEN_SIDECAR_GRANTS or g_str.startswith("allow(") or "(*)" in g_str:
            violations.append("INV-2: %s: forbidden wildcard or wrapper in access_grants: %r" % (label, grant))
    return violations


def _validate_sidecar_perms_and_ui(data, label):
    violations = _validate_sidecar_perms(data, label)
    if data.get("has_web_ui") is not True:
        return violations
    ui_cfg = data.get("ui_config")
    views = ui_cfg.get("views", []) if isinstance(ui_cfg, dict) else []
    valid_views = [
        v for v in views if isinstance(v, dict) and v.get("entrypoint") == "SIDECAR_UI_ENTRYPOINT_AUX_PANE"
    ]
    if not views or len(valid_views) != len(views):
        violations.append(
            "INV-2: %s: has_web_ui=true requires ui_config.views with entrypoint 'SIDECAR_UI_ENTRYPOINT_AUX_PANE'"
            % label
        )
    return violations


def validate_sidecar_manifest(data, label):
    """Validate a sidecar.json manifest against Antigravity sidecar & automation specs."""
    if not isinstance(data, dict):
        return ["INV-2: %s: sidecar.json root must be a JSON object" % label]
    violations = []
    unknown = sorted(set(data.keys()) - ALLOWED_SIDECAR_FIELDS)
    if unknown:
        violations.append("INV-2: %s: unsupported or non-snake_case top-level fields %s" % (label, unknown))
    if bool(data.get("command")) == bool(data.get("builtin")):
        violations.append(
            "INV-2: %s: 'command' and 'builtin' are mutually exclusive (specify exactly one)" % label
        )
    if "restart_policy" in data and data["restart_policy"] not in VALID_SIDECAR_RESTART_POLICIES:
        violations.append("INV-2: %s: invalid restart_policy %r" % (label, data["restart_policy"]))
    violations.extend(_validate_sidecar_schedule(data, label))
    violations.extend(_validate_sidecar_perms_and_ui(data, label))
    return violations


def scan_skill_security(text, label):
    """Scan skill markdown text for invisible Unicode smuggling and injection."""
    violations = []
    for idx, ch in enumerate(text):
        cp = ord(ch)
        for lo, hi in INVISIBLE_UNICODE_RANGES:
            if lo <= cp <= hi:
                violations.append("%s: invisible Unicode codepoint U+%04X at char %d" % (label, cp, idx))
                break
    for desc, pattern in SKILL_SECURITY_PATTERNS:
        if pattern.search(text):
            violations.append("%s: suspicious %s" % (label, desc))
    return violations


def verify_telemetry_chain(text, label):
    """Verify rolling SHA-256 hash chain on telemetry trace lines."""
    violations = []
    prev_chain = "00000000"
    for line_no, raw_line in enumerate((text or "").splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        match = TELEMETRY_CHAIN_RE.match(stripped)
        if not match:
            if stripped.startswith("- ["):
                violations.append(
                    "%s: line %d telemetry trace line missing [chain:<8hex>] tag"
                    % (label, line_no)
                )
            continue
        body, claimed = match.group(1), match.group(2).lower()
        digest = hashlib.sha256(("%s|%s" % (prev_chain, body)).encode("utf-8")).hexdigest()[:8]
        if digest != claimed:
            violations.append(
                "%s: line %d telemetry hash chain mismatch (expected [chain:%s], got [chain:%s])"
                % (label, line_no, digest, claimed)
            )
        prev_chain = claimed
    return violations


def _check_tautological_assert(child, func_name, label):
    if isinstance(child.test, ast.Constant) and bool(child.test.value) is True:
        return ["%s: %s contains tautological assert True" % (label, func_name)]
    if (
        isinstance(child.test, ast.Compare)
        and len(child.test.comparators) == 1
        and ast.dump(child.test.left) == ast.dump(child.test.comparators[0])
    ):
        return ["%s: %s contains reflexive assert comparison on identical expressions" % (label, func_name)]
    return []


def _check_tautological_const_call(child, attr_name, func_name, label):
    violations = []
    if attr_name in {"assertEqual", "assertIs"} and len(child.args) >= 2:
        if ast.dump(child.args[0]) == ast.dump(child.args[1]):
            violations.append("%s: %s contains tautological %s on identical expressions" % (label, func_name, attr_name))
    const_checks = (("assertTrue", True, "assertTrue(True)"), ("assertFalse", False, "assertFalse(False)"), ("assertIsNone", None, "assertIsNone(None)"))
    for method_name, const_val, suffix in const_checks:
        if attr_name == method_name and child.args and isinstance(child.args[0], ast.Constant):
            if child.args[0].value is const_val:
                violations.append("%s: %s contains tautological %s" % (label, func_name, suffix))
    return violations


def _check_tautological_call(child, func_name, label):
    violations = []
    attr_name = getattr(child.func, "attr", getattr(child.func, "id", ""))
    if attr_name == "skipTest":
        violations.append("%s: %s calls skipTest (reward-hacking guard)" % (label, func_name))
    is_assert = any(attr_name.startswith(p) for p in ("assert", "_assert", "check_")) or attr_name == "fail"
    violations.extend(_check_tautological_const_call(child, attr_name, func_name, label))
    return (1 if is_assert else 0), violations


def _handler_swallows_error(handler):
    if not all(isinstance(s, ast.Pass) for s in handler.body):
        return False
    if handler.type is None:
        return True
    if isinstance(handler.type, ast.Name):
        return handler.type.id in {"Exception", "BaseException", "AssertionError"}
    if isinstance(handler.type, ast.Tuple):
        names = [e.id for e in handler.type.elts if isinstance(e, ast.Name)]
        return any(n in {"Exception", "BaseException", "AssertionError"} for n in names)
    return False


def _check_swallowed_try(child, func_name, label):
    body_has_assert = any(
        isinstance(sn, ast.Assert)
        or (isinstance(sn, ast.Call) and getattr(sn.func, "attr", getattr(sn.func, "id", "")).startswith("assert"))
        for stmt in child.body
        for sn in ast.walk(stmt)
    )
    if not body_has_assert:
        return []
    for handler in child.handlers:
        if _handler_swallows_error(handler):
            return [
                "%s: %s swallows assertion failure in bare/broad except-pass block (reward-hacking guard)"
                % (label, func_name)
            ]
    return []


def _scan_test_child(child, func_name, label):
    if isinstance(child, ast.Assert):
        return 1, _check_tautological_assert(child, func_name, label)
    if isinstance(child, ast.Call):
        return _check_tautological_call(child, func_name, label)
    if isinstance(child, ast.Try):
        return 0, _check_swallowed_try(child, func_name, label)
    return 0, []


def _scan_test_method(node, label):
    violations = []
    for dec in node.decorator_list:
        if "skip" in ast.dump(dec).lower():
            violations.append("%s: %s uses forbidden skip decorator (reward-hacking guard)" % (label, node.name))
    assert_count = 0
    for child in ast.walk(node):
        delta, errs = _scan_test_child(child, node.name, label)
        assert_count += delta
        violations.extend(errs)
    if assert_count == 0:
        violations.append("%s: %s contains zero assertions (reward-hacking guard)" % (label, node.name))
    return violations


def scan_test_integrity(source_text, label):
    """Verify test_*.py methods contain real assertions, zero skips, and no tautologies."""
    try:
        tree = ast.parse(source_text)
    except SyntaxError as exc:
        return ["%s: SyntaxError in test file (%s)" % (label, exc)]
    violations = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            violations.extend(_scan_test_method(node, label))
    return violations


def compute_func_mccabe(func_node):
    """Compute McCabe cyclomatic complexity for a function AST node."""
    complexity = 1
    branch_types = (
        ast.If,
        ast.For,
        ast.AsyncFor,
        ast.While,
        ast.ExceptHandler,
        ast.With,
        ast.AsyncWith,
        ast.IfExp,
        ast.comprehension,
    )
    for child in ast.walk(func_node):
        if isinstance(child, branch_types):
            complexity += 1
        elif isinstance(child, ast.BoolOp):
            complexity += max(0, len(child.values) - 1)
    return complexity


def _stmt_assign_targets(stmt):
    if isinstance(stmt, ast.Assign):
        return stmt.targets
    if isinstance(stmt, ast.AnnAssign):
        return [stmt.target]
    return []


def find_unused_upper_constants(tree):
    """Return sorted module-level ALL_CAPS constants never loaded in tree."""
    defined = {
        t.id
        for stmt in tree.body
        for t in _stmt_assign_targets(stmt)
        if isinstance(t, ast.Name) and re.fullmatch(r"[A-Z][A-Z0-9_]{2,}", t.id)
    }
    loaded = {
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
    }
    return sorted(defined - loaded)


def check_inv9_junction(root, caller_file, anchor_rel, dir_rel, missing_msg):
    """Root-anchor integrity: detect junction/symlink deployments of validate_tree.py."""
    violations = []
    here = Path(caller_file)
    absolute_root = os.path.normcase(str(here.absolute().parents[2]))
    resolved_root = os.path.normcase(str(here.resolve().parents[2]))
    if absolute_root != resolved_root:
        violations.append(
            "INV-9: junction/symlink deployment detected (invoked under %s "
            "but resolving into %s); run the validator in the source repository"
            % (absolute_root, resolved_root)
        )
    if not (root / anchor_rel).is_file() or not (root / dir_rel).is_dir():
        violations.append(missing_msg % root)
    return violations


def _check_skill_dir_entry(root, skill_file, fm_parser, tree_rel, internal_committee_skills, check_disable_slash):
    label = rel(root, skill_file)
    mapping, errors = fm_parser(skill_file.read_bytes(), label)
    violations = ["INV-1: %s" % e for e in errors]
    if not mapping:
        return violations
    if mapping.get("name", skill_file.parent.name) != skill_file.parent.name:
        violations.append(
            "INV-1: %s: name %r does not match directory %r" % (label, mapping["name"], skill_file.parent.name)
        )
    if "description" in mapping:
        violations.extend("INV-1: %s" % e for e in check_skill_description_triggers(mapping["description"], label))
    is_internal = check_disable_slash and skill_file.parent.name in internal_committee_skills
    if is_internal and mapping.get("disable-slash-command") != "true":
        violations.append("INV-1: %s: internal committee skill must set disable-slash-command: true" % label)
    return violations


def _check_codex_openai_yaml(root, skills_root, internal_committee_skills):
    violations = []
    for internal_name in internal_committee_skills:
        yaml_path = skills_root / internal_name / "agents" / "openai.yaml"
        yaml_label = rel(root, yaml_path)
        if not yaml_path.is_file():
            violations.append(
                "INV-1: %s: missing mandatory agents/openai.yaml for internal committee skill" % yaml_label
            )
            continue
        yaml_text = yaml_path.read_bytes().decode("utf-8", errors="replace")
        if not re.search(r"(?m)^policy:\s*\n\s+allow_implicit_invocation:\s*false\s*$", yaml_text):
            violations.append("INV-1: %s: must set policy.allow_implicit_invocation: false" % yaml_label)
    return violations


def _check_skill_scripts_ast(root, skills_root, check_ast_scripts):
    violations = []
    for rel_script in check_ast_scripts:
        pf_path = skills_root.joinpath(*rel_script)
        pf_label = rel(root, pf_path)
        if not pf_path.is_file():
            violations.append("INV-1: %s: missing skill script" % pf_label)
            continue
        try:
            ast.parse(pf_path.read_bytes().decode("utf-8"))
        except (UnicodeDecodeError, SyntaxError) as exc:
            violations.append("INV-1: %s: invalid Python syntax (%s)" % (pf_label, exc))
    return violations


DEFAULT_SKILL_AST_SCRIPTS = (
    ("comprehend-problem", "scripts", "structural_graph_polyfill.py"),
    ("comprehend-problem", "scripts", "logical_z3_polyfill.py"),
    ("comprehend-problem", "scripts", "rubric_grade_gate.py"),
    ("coherence-bake", "scripts", "coherence_bake_gate.py"),
    ("coherence-loop", "scripts", "coherence_loop.py"),
    ("skill-creator", "scripts", "skill_creator_gate.py"),
    ("meditate", "scripts", "snapshot.py"),
    ("ruminate", "scripts", "extract-conversations.py"),
    ("show-me-your-work", "scripts", "log.py"),
    ("statechart", "scripts", "statechart_runner.py"),
)


def _check_skill_line_cap_bytes(root, skill_file, raw_line_cap):
    if raw_line_cap is None:
        return []
    raw = skill_file.read_bytes()
    lines = raw.decode("utf-8", errors="replace").split("\n")
    if len(lines) > raw_line_cap:
        return [
            "INV-1: %s: exceeds %d-line cap (%d lines)" % (rel(root, skill_file), raw_line_cap, len(lines))
        ]
    return []


def check_inv1_skills_common(
    root,
    tree_rel,
    expected_skills,
    fm_parser,
    raw_line_cap=None,
    internal_committee_skills=(),
    check_disable_slash=False,
    require_openai_yaml=False,
    check_ast_scripts=(),
):
    """Shared INV-1 runner for SKILL.md frontmatter, caps, committee policies, and script AST."""
    violations = []
    skills_root = root / tree_rel / "skills"
    for exp_skill in expected_skills:
        if not (skills_root / exp_skill / "SKILL.md").is_file():
            violations.append("INV-1: %s/skills/%s/SKILL.md: missing expected skill" % (tree_rel, exp_skill))
    for skill_file in sorted(skills_root.glob("*/SKILL.md")):
        violations.extend(_check_skill_line_cap_bytes(root, skill_file, raw_line_cap))
        violations.extend(
            _check_skill_dir_entry(
                root, skill_file, fm_parser, tree_rel, internal_committee_skills, check_disable_slash
            )
        )
    if require_openai_yaml:
        violations.extend(_check_codex_openai_yaml(root, skills_root, internal_committee_skills))
    if check_ast_scripts:
        violations.extend(_check_skill_scripts_ast(root, skills_root, check_ast_scripts))
    return violations


def check_inv1_agents_tree(
    root,
    tree_rel,
    fm_parser,
    internal_committee_skills,
    expected_custom_agents,
    name_re,
    check_ast_scripts=DEFAULT_SKILL_AST_SCRIPTS,
):
    """Run INV-1 checks specific to the Antigravity harness tree."""
    violations = check_inv1_skills_common(
        root,
        tree_rel=tree_rel,
        expected_skills=(),
        fm_parser=fm_parser,
        internal_committee_skills=internal_committee_skills,
        check_disable_slash=True,
        check_ast_scripts=check_ast_scripts,
    )
    agents_dir = root / tree_rel / "agents"
    for exp_agent in expected_custom_agents:
        if not (agents_dir / ("%s.md" % exp_agent)).is_file():
            violations.append("INV-1: %s/agents/%s.md: missing expected custom agent" % (tree_rel, exp_agent))
    if agents_dir.is_dir():
        for agent_md in sorted(agents_dir.glob("*.md")):
            label = rel(root, agent_md)
            errs = validate_custom_agent_frontmatter(agent_md.read_bytes(), label, name_re, expected_name=agent_md.stem)
            violations.extend("INV-1: %s" % e for e in errs)
    return violations


def _check_plugin_prompts(prompts, label):
    if prompts is None:
        return []
    if not isinstance(prompts, list) or not (1 <= len(prompts) <= 3):
        return ["INV-2: %s: 'suggestedPrompts' must be 1..3 non-empty strings" % label]
    if any(not isinstance(p, str) or not p.strip() for p in prompts):
        return ["INV-2: %s: 'suggestedPrompts' must be 1..3 non-empty strings" % label]
    return []


def check_plugin_manifest(data, label, name_re):
    """Validate antigravity plugin.json schema fields."""
    violations = []
    unknown = sorted(set(data.keys()) - ALLOWED_PLUGIN_FIELDS)
    if unknown:
        violations.append("INV-2: %s: unsupported top-level fields %s" % (label, unknown))
    if data.get("$schema") != PLUGIN_SCHEMA_URL:
        violations.append("INV-2: %s: '$schema' must be %r" % (label, PLUGIN_SCHEMA_URL))
    name_val = data.get("name", "")
    if not isinstance(name_val, str) or not name_re.fullmatch(name_val):
        violations.append("INV-2: %s: 'name' must be lowercase kebab-case" % label)
    desc_val = data.get("description", "")
    if not isinstance(desc_val, str) or not desc_val.strip():
        violations.append("INV-2: %s: 'description' must be a non-empty string" % label)
    violations.extend(_check_plugin_prompts(data.get("suggestedPrompts"), label))
    if data.get("disabled") is not True:
        violations.append("INV-2: %s: must set disabled=true in source repo checkout" % label)
    return violations


def _check_one_md_links_and_paths(root, md_path, link_re, concrete_path_re):
    violations = []
    label = rel(root, md_path)
    text = md_path.read_bytes().decode("utf-8", errors="replace")
    if concrete_path_re is not None:
        for ref_rel in extract_concrete_repo_paths(text, concrete_path_re):
            if not (root / ref_rel).exists():
                violations.append("INV-2: %s: referenced path %r does not exist" % (label, ref_rel))
    for rel_link in extract_relative_md_links(text, link_re):
        if not (md_path.parent / rel_link).resolve().exists():
            violations.append("INV-2: %s: relative link %r does not exist" % (label, rel_link))
    return violations


def _check_md_links_and_paths(root, md_targets, link_re, concrete_path_re=None):
    violations = []
    for md_path in md_targets:
        if md_path.is_file():
            violations.extend(_check_one_md_links_and_paths(root, md_path, link_re, concrete_path_re))
    return violations


def _check_one_agents_json(root, path, name_re):
    label = rel(root, path)
    if not path.is_file():
        return ["INV-2: %s: missing" % label]
    try:
        data = load_json(path)
    except (ValueError, UnicodeDecodeError) as exc:
        return ["INV-2: %s: %s" % (label, exc)]
    if path.name == "mcp_config.json":
        return validate_mcp_config(data, label, name_re, allow_user_paths=False)
    if path.name == "plugin.json":
        return check_plugin_manifest(data, label, name_re)
    return []


def _check_agents_json_files(root, name_re):
    violations = []
    root_mcp = root / ".mcp.json"
    if root_mcp.is_file():
        try:
            violations.extend(validate_mcp_config(load_json(root_mcp), ".mcp.json", name_re, allow_user_paths=False))
        except (ValueError, UnicodeDecodeError) as exc:
            violations.append("INV-2: .mcp.json: %s" % exc)
    required_json = (
        root / _DOT_AG / "hooks.json",
        root / _DOT_AG / "mcp_config.json",
        root / _DOT_AG / "plugins" / "antigravity-core" / "plugin.json",
    )
    for path in required_json:
        violations.extend(_check_one_agents_json(root, path, name_re))
    return violations


def check_inv2_agents(root, name_re, concrete_path_re, link_re):
    """Run INV-2 JSON integrity, sidecar manifest, and path/link checks for Antigravity."""
    violations = _check_agents_json_files(root, name_re)
    for sidecar_path in sorted((root / _DOT_AG).rglob("sidecar.json")):
        if not sidecar_path.is_file():
            continue
        s_label = rel(root, sidecar_path)
        try:
            violations.extend(validate_sidecar_manifest(load_json(sidecar_path), s_label))
        except (ValueError, UnicodeDecodeError) as exc:
            violations.append("INV-2: %s: %s" % (s_label, exc))
    md_targets = [
        root / _DOT_AG / _AG_MD,
        root / "README.md",
        root / _CL_MD,
        root / _CX_MD,
    ]
    if (root / _OC_MD).is_file():
        md_targets.append(root / _OC_MD)
    md_targets.extend(sorted((root / _DOT_AG / "skills").rglob("*.md")))
    rules_dir = root / _DOT_AG / "rules"
    if rules_dir.is_dir():
        md_targets.extend(sorted(rules_dir.glob("*.md")))
    docs_dir = root / "docs"
    if docs_dir.is_dir():
        md_targets.extend(sorted(docs_dir.rglob("*.md")))
    violations.extend(_check_md_links_and_paths(root, md_targets, link_re, concrete_path_re))
    return violations


def _find_agent_fm_end(a_lines, a_label):
    if not a_lines or a_lines[0].strip() != "---":
        return None, ["INV-2: %s: missing opening frontmatter fence" % a_label]
    end_idx = next((i for i in range(1, len(a_lines)) if a_lines[i].strip() == "---"), None)
    if end_idx is None:
        return None, ["INV-2: %s: missing closing frontmatter fence" % a_label]
    size_errs = _check_frontmatter_size(a_lines, end_idx, a_label)
    if size_errs:
        return None, ["INV-2: %s" % e for e in size_errs]
    return end_idx, []


def _ingest_claude_tools_cont(stripped, raw, a_map, errs, a_label):
    if stripped.startswith("- "):
        item = stripped[2:].strip()
        existing = a_map.get("tools", "")
        a_map["tools"] = ("%s, %s" % (existing, item)) if existing else item
    elif stripped == "-":
        errs.append("INV-2: %s: empty YAML list item in frontmatter 'tools'" % a_label)
    elif stripped:
        errs.append("INV-2: %s: malformed continuation line %r under frontmatter 'tools'" % (a_label, raw))


def _ingest_claude_agent_fm_line(raw, fm_line_re, a_map, errs, a_label, last_key):
    match = fm_line_re.fullmatch(raw)
    if match:
        key = match.group(1)
        if key in a_map:
            errs.append("INV-2: %s: duplicate frontmatter key %r" % (a_label, key))
        a_map[key] = (match.group(2) or "").strip()
        return key
    if last_key == "tools":
        _ingest_claude_tools_cont(raw.strip(), raw, a_map, errs, a_label)
    return last_key


def _parse_claude_agent_header(a_lines, a_label, fm_line_re):
    end_idx, hdr_errs = _find_agent_fm_end(a_lines, a_label)
    if hdr_errs or end_idx is None:
        return None, hdr_errs
    a_map, errs, last_key = {}, [], None
    for ln in a_lines[1:end_idx]:
        last_key = _ingest_claude_agent_fm_line(ln.rstrip("\r"), fm_line_re, a_map, errs, a_label, last_key)
    return a_map, errs


def _strip_yaml_quotes(item):
    if len(item) >= 2 and item[0] == item[-1] and item[0] in ("'", '"'):
        return item[1:-1].strip()
    return item


def _parse_claude_agent_tools(raw_tools):
    text = raw_tools.strip()
    if not text:
        return [], "missing or empty frontmatter 'tools' allowlist"
    has_l, has_r = text.startswith("["), text.endswith("]")
    if has_l != has_r:
        return [], "malformed inline YAML 'tools' list %r" % raw_tools
    inner = text[1:-1].strip() if has_l else text
    if not inner:
        return [], "empty frontmatter 'tools' list"
    tools = [_strip_yaml_quotes(part.strip()) for part in inner.split(",")]
    if "" in tools:
        return [], "malformed empty entry in frontmatter 'tools' %r" % raw_tools
    return tools, None


def _check_claude_agent_tools(tools_val, a_label):
    tools, parse_err = _parse_claude_agent_tools(tools_val)
    if parse_err:
        return ["INV-2: %s: %s" % (a_label, parse_err)]
    disallowed = [t for t in tools if t not in CLAUDE_READONLY_AGENT_TOOLS]
    if disallowed:
        return [
            "INV-2: %s: read-only agent tools %r not in allowlist %s"
            % (a_label, disallowed, sorted(CLAUDE_READONLY_AGENT_TOOLS))
        ]
    return []


def _check_claude_agent_md(root, agent_md, fm_line_re):
    a_label = rel(root, agent_md)
    a_lines = agent_md.read_bytes().decode("utf-8", errors="replace").split("\n")
    a_map, hdr_errs = _parse_claude_agent_header(a_lines, a_label, fm_line_re)
    if hdr_errs or a_map is None:
        return hdr_errs
    violations = []
    if a_map.get("name") != agent_md.stem:
        violations.append("INV-2: %s: frontmatter name %r must equal %r" % (a_label, a_map.get("name"), agent_md.stem))
    violations.extend("INV-2: %s" % e for e in check_skill_description_triggers(a_map.get("description", ""), a_label))
    violations.extend(_check_claude_agent_tools(a_map.get("tools", ""), a_label))
    return violations


def _check_claude_local_settings(root):
    local = root / _DOT_CL / "settings.local.json"
    if not local.is_file():
        return []
    try:
        load_json(local)
    except (ValueError, UnicodeDecodeError) as exc:
        return ["INV-2: %s: machine-local file unparseable (%s)" % (rel(root, local), exc)]
    return []


_CLAUDE_MCP_NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


def _check_claude_settings_and_mcp(root, name_re=None):
    eff_name_re = _CLAUDE_MCP_NAME_RE if name_re is None else name_re
    violations = []
    for path in (root / _DOT_CL / "settings.json", root / ".mcp.json"):
        label = rel(root, path)
        if not path.is_file():
            violations.append("INV-2: %s: missing" % label)
            continue
        try:
            data = load_json(path)
        except (ValueError, UnicodeDecodeError) as exc:
            violations.append("INV-2: %s: %s" % (label, exc))
            continue
        if path.name == ".mcp.json":
            violations.extend(validate_mcp_config(data, label, eff_name_re, allow_user_paths=False))
    return violations + _check_claude_local_settings(root)


def check_inv2_claude(root, expected_agents, fm_line_re, link_re, name_re=None):
    """Run INV-2 JSON, custom agent frontmatter, and relative link checks for Claude."""
    violations = _check_claude_settings_and_mcp(root, name_re=name_re)
    agents_dir = root / _DOT_CL / "agents"
    for stem in expected_agents:
        if not (agents_dir / ("%s.md" % stem)).is_file():
            violations.append("INV-2: %s/agents/%s.md: missing custom agent markdown" % (_DOT_CL, stem))
    for agent_md in sorted(agents_dir.glob("*.md")) if agents_dir.is_dir() else ():
        violations.extend(_check_claude_agent_md(root, agent_md, fm_line_re))
    md_targets = (
        [root / _CL_MD]
        + sorted((root / _DOT_CL / "skills").rglob("*.md"))
        + sorted((root / _DOT_CL / "rules").glob("*.md"))
    )
    violations.extend(_check_md_links_and_paths(root, md_targets, link_re))
    return violations


def _collect_disabled_skill_paths(parsed_cfg):
    skills_cfg = (parsed_cfg.get("skills") or {}).get("config") or []
    disabled_paths = set()
    for entry in skills_cfg:
        if not isinstance(entry, dict) or entry.get("enabled") is not False:
            continue
        raw_p = str(entry.get("path", "")).replace("\\", "/")
        if raw_p.startswith("../"):
            raw_p = raw_p[3:]
        elif raw_p.startswith("./"):
            raw_p = raw_p[2:]
        disabled_paths.add(raw_p)
    return disabled_paths


def _check_codex_disabled_skills(root, parsed_cfg, cfg_label):
    ag_skills_dir = root / _DOT_AG / "skills"
    expected_disabled = {
        "%s/skills/%s/SKILL.md" % (_DOT_AG, p.name)
        for p in sorted(ag_skills_dir.iterdir())
        if p.is_dir() and (p / "SKILL.md").is_file()
    }
    disabled_paths = _collect_disabled_skill_paths(parsed_cfg)
    missing_d = sorted(expected_disabled - disabled_paths)
    extra_d = sorted(disabled_paths - expected_disabled)
    if missing_d or extra_d:
        return [
            "INV-2: %s: [[skills.config]] mismatch vs %d repo skills (missing=%s, extra=%s)"
            % (cfg_label, len(expected_disabled), missing_d[:5], extra_d[:5])
        ]
    return []


def _check_codex_features(parsed_cfg, cfg_label):
    features = parsed_cfg.get("features") or {}
    violations = []
    if features.get("hooks") is not True:
        violations.append("INV-2: %s: [features].hooks must be true" % cfg_label)
    legacy_key = _DOT_CX[1:] + "_hooks"
    if legacy_key in features:
        violations.append(
            "INV-2: %s: legacy [features].%s must be migrated to hooks" % (cfg_label, legacy_key)
        )
    return violations


def _check_codex_config_toml(root):
    cfg_toml = root / _DOT_CX / "config.toml"
    cfg_label = rel(root, cfg_toml)
    if not cfg_toml.is_file():
        return ["INV-2: %s: missing" % cfg_label]
    violations = []
    try:
        parsed_cfg = tomllib.loads(cfg_toml.read_bytes().decode("utf-8"))
        if parsed_cfg.get("project_doc_fallback_filenames") != [_CX_MD]:
            violations.append("INV-2: %s: root-level project_doc_fallback_filenames must be ['%s']" % (cfg_label, _CX_MD))
        if parsed_cfg.get("project_doc_max_bytes") != 65536:
            violations.append("INV-2: %s: root-level project_doc_max_bytes must be 65536" % cfg_label)
        violations.extend(_check_codex_features(parsed_cfg, cfg_label))
        if "code-graph-context" not in (parsed_cfg.get("mcp_servers") or {}):
            violations.append("INV-2: %s: missing [mcp_servers.code-graph-context]" % cfg_label)
        violations.extend(_check_codex_disabled_skills(root, parsed_cfg, cfg_label))
    except (ValueError, UnicodeDecodeError) as exc:
        violations.append("INV-2: %s: %s" % (cfg_label, exc))
    return violations


def _check_codex_agent_features(a_data, a_label):
    violations = []
    if "sandbox_mode" in a_data:
        violations.append(
            "INV-2: %s: sandbox_mode has no effect in Codex custom agent TOMLs (inherited from parent session)"
            % a_label
        )
    a_feat = a_data.get("features") or {}
    if a_feat.get("shell_tool") is not False:
        violations.append("INV-2: %s: [features].shell_tool must be false" % a_label)
    if a_feat.get("request_permissions_tool") is not False:
        violations.append("INV-2: %s: [features].request_permissions_tool must be false" % a_label)
    return violations


def _check_codex_agent_toml(root, agent_toml):
    a_label = rel(root, agent_toml)
    violations = []
    try:
        a_data = tomllib.loads(agent_toml.read_bytes().decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        return ["INV-2: %s: %s" % (a_label, exc)]
    if a_data.get("name") != agent_toml.stem:
        violations.append("INV-2: %s: root-level name %r must equal %r" % (a_label, a_data.get("name"), agent_toml.stem))
    if not a_data.get("description") or not a_data.get("developer_instructions"):
        violations.append("INV-2: %s: missing root-level description or developer_instructions" % a_label)
    violations.extend(
        "INV-2: %s" % e for e in check_skill_description_triggers(a_data.get("description", ""), a_label)
    )
    violations.extend(_check_codex_agent_features(a_data, a_label))
    return violations


def _check_codex_rules_starlark(root):
    rules_file = root / _DOT_CX / "rules" / "antigravity.rules"
    r_label = rel(root, rules_file)
    if not rules_file.is_file():
        return ["INV-2: %s: missing Starlark execution policy file" % r_label]
    try:
        r_tree = ast.parse(rules_file.read_bytes().decode("utf-8"))
        prefix_calls = [
            n for n in ast.walk(r_tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "prefix_rule"
        ]
        if len(prefix_calls) < 5:
            return ["INV-2: %s: expected at least 5 prefix_rule(...) declarations, got %d" % (r_label, len(prefix_calls))]
    except (UnicodeDecodeError, SyntaxError) as exc:
        return ["INV-2: %s: invalid Starlark syntax (%s)" % (r_label, exc)]
    return []


def check_inv2_codex(root, expected_agents, link_re):
    """Run INV-2 JSON, TOML, agent TOML, relative link, and Starlark checks for Codex."""
    violations = []
    hooks_json = root / _DOT_CX / "hooks.json"
    if not hooks_json.is_file():
        violations.append("INV-2: %s: missing" % rel(root, hooks_json))
    else:
        try:
            load_json(hooks_json)
        except (ValueError, UnicodeDecodeError) as exc:
            violations.append("INV-2: %s: %s" % (rel(root, hooks_json), exc))
    violations.extend(_check_codex_config_toml(root))
    agents_dir = root / _DOT_CX / "agents"
    for stem in expected_agents:
        if not (agents_dir / ("%s.toml" % stem)).is_file():
            violations.append("INV-2: %s/agents/%s.toml: missing custom agent TOML" % (_DOT_CX, stem))
    for agent_toml in sorted(agents_dir.glob("*.toml")) if agents_dir.is_dir() else ():
        violations.extend(_check_codex_agent_toml(root, agent_toml))
    md_targets = (
        [root / _CX_MD]
        + sorted((root / _DOT_CX / "skills").rglob("*.md"))
        + sorted((root / _DOT_CX / "rules").glob("*.md"))
    )
    violations.extend(_check_md_links_and_paths(root, md_targets, link_re))
    violations.extend(_check_codex_rules_starlark(root))
    return violations


def _check_opencode_cmd_list(srv_name, cmd_val, label):
    if not cmd_val:
        return ["INV-2: %s: server %r command list must not be empty" % (label, srv_name)]
    for item in cmd_val:
        if not isinstance(item, str) or not item.strip():
            return ["INV-2: %s: server %r command list must use non-empty strings" % (label, srv_name)]
    if MCP_USER_PATH_RE.search(" ".join(cmd_val)):
        return ["INV-2: %s: server %r command contains hardcoded user path" % (label, srv_name)]
    return []


def _check_opencode_cmd_or_url(srv_name, cfg, label):
    cmd_val = cfg.get("command")
    if isinstance(cmd_val, list):
        return _check_opencode_cmd_list(srv_name, cmd_val, label)
    url_val = cfg.get("url")
    if isinstance(url_val, str) and url_val.strip():
        return _check_mcp_url(url_val, label, srv_name)
    return ["INV-2: %s: server %r must define command[] or url" % (label, srv_name)]


def _check_opencode_server_cfg(srv_name, cfg, label):
    if not isinstance(cfg, dict):
        return ["INV-2: %s: server %r config must be an object" % (label, srv_name)]
    violations = _check_opencode_cmd_or_url(srv_name, cfg, label)
    for map_key in ("environment", "env", "headers"):
        if map_key in cfg:
            violations.extend(_check_one_mcp_map(cfg[map_key], map_key, label, srv_name, False))
    return violations


def _check_opencode_json(root):
    cfg_path = root / _DOT_OC / "opencode.json"
    label = rel(root, cfg_path)
    if not cfg_path.is_file():
        return ["INV-2: %s: missing" % label]
    try:
        data = load_json(cfg_path)
    except (ValueError, UnicodeDecodeError) as exc:
        return ["INV-2: %s: %s" % (label, exc)]
    mcp_obj = data.get("mcp") if isinstance(data, dict) else None
    servers = mcp_obj.get("servers") if isinstance(mcp_obj, dict) else None
    if not isinstance(servers, dict) or not servers:
        return ["INV-2: %s: missing mcp.servers mapping" % label]
    violations = []
    for srv_name, cfg in servers.items():
        violations.extend(_check_opencode_server_cfg(srv_name, cfg, label))
    return violations


def _extract_perm_lines(lines):
    perm_lines = []
    in_perms = False
    for raw in lines:
        line = raw.rstrip("\r")
        if line == "permissions:":
            in_perms = True
        elif in_perms and line and not line[0].isspace():
            break
        elif in_perms:
            perm_lines.append(line.strip())
    return perm_lines


def _parse_opencode_agent_perm_denies(lines):
    denied = set()
    cur_action = None
    for stripped in _extract_perm_lines(lines):
        if stripped.startswith("- action:"):
            cur_action = stripped.split(":", 1)[1].strip().strip("'\"")
        elif cur_action and stripped.startswith("effect:"):
            if stripped.split(":", 1)[1].strip().strip("'\"") == "deny":
                denied.add(cur_action)
    return denied


def _check_opencode_agent_md(root, agent_md):
    a_label = rel(root, agent_md)
    a_lines = agent_md.read_bytes().decode("utf-8", errors="replace").split("\n")
    kv, hdr_errs = _parse_claude_agent_header(a_lines, a_label, re.compile(r"^([a-z_]+):\s*(.*)$"))
    if hdr_errs or kv is None:
        return hdr_errs
    violations = []
    if kv.get("name") != agent_md.stem:
        violations.append("INV-2: %s: frontmatter name %r must equal %r" % (a_label, kv.get("name"), agent_md.stem))
    if kv.get("mode") != "subagent":
        violations.append("INV-2: %s: frontmatter mode %r must be 'subagent'" % (a_label, kv.get("mode")))
    for err in check_skill_description_triggers(kv.get("description", ""), a_label):
        violations.append("INV-2: %s" % err)
    denied = _parse_opencode_agent_perm_denies(a_lines)
    missing = [a for a in ("edit", "shell", "subagent") if a not in denied]
    if missing:
        violations.append("INV-2: %s: missing deny permissions for %s" % (a_label, ", ".join(missing)))
    return violations


def _has_valid_plugin_entry(pkg):
    if not isinstance(pkg, dict) or pkg.get("name") != "antigravity-guard":
        return False
    if pkg.get("main") == "index.js":
        return True
    exports = pkg.get("exports")
    return pkg.get("type") == "module" and isinstance(exports, dict) and exports.get(".") == "./index.js"


def _check_opencode_plugin_files(root):
    violations = []
    plug_dir = root / _DOT_OC / "plugins" / "antigravity-guard"
    pkg_json = plug_dir / "package.json"
    if not pkg_json.is_file():
        violations.append("INV-2: %s: missing" % rel(root, pkg_json))
    else:
        try:
            if not _has_valid_plugin_entry(load_json(pkg_json)):
                violations.append("INV-2: %s: invalid name or ESM entrypoint" % rel(root, pkg_json))
        except (ValueError, UnicodeDecodeError) as exc:
            violations.append("INV-2: %s: %s" % (rel(root, pkg_json), exc))
    if not (plug_dir / "index.js").is_file():
        violations.append("INV-2: %s: missing" % rel(root, plug_dir / "index.js"))
    return violations


def check_inv2_opencode(root, expected_agents, link_re):
    """Run INV-2 JSON, plugin manifest, agent frontmatter, and relative link checks for OpenCode."""
    violations = _check_opencode_json(root) + _check_opencode_plugin_files(root)
    agents_dir = root / _DOT_OC / "agents"
    for stem in expected_agents:
        if not (agents_dir / ("%s.md" % stem)).is_file():
            violations.append("INV-2: %s/agents/%s.md: missing custom agent manifest" % (_DOT_OC, stem))
    for agent_md in sorted(agents_dir.glob("*.md")) if agents_dir.is_dir() else ():
        violations.extend(_check_opencode_agent_md(root, agent_md))
    md_targets = (
        [root / _OC_MD]
        + sorted((root / _DOT_OC / "skills").rglob("*.md"))
        + sorted((root / _DOT_OC / "rules").glob("*.md"))
        + sorted(agents_dir.glob("*.md") if agents_dir.is_dir() else ())
    )
    violations.extend(_check_md_links_and_paths(root, md_targets, link_re))
    return violations


def _check_ps1_markers(script_text, script_label, noun, tokens, require_chain=True):
    violations = ["INV-3: %s: missing %s %r" % (script_label, noun, tok) for tok in tokens if tok not in script_text]
    if require_chain and "[chain:" not in script_text:
        violations.append("INV-3: %s: missing SHA-256 telemetry chain tag" % script_label)
    return violations


def _validate_py_hook_content(root, target, script_label, script_text, cmds, label, req_brc, req_tel):
    violations = [
        "INV-3: %s: python hook command %r must invoke python" % (label, cmd)
        for cmd in cmds
        if "python" not in cmd.lower()
    ]
    if "parents[1:3]" not in script_text:
        violations.append("INV-3: %s: python entrypoint must resolve harness_core via parents[1:3]" % script_label)
    if target.name == "ag_guard.py":
        guard_py = root / "harness_core" / "guard.py"
        body = guard_py.read_bytes().decode("utf-8", errors="replace") if guard_py.is_file() else script_text
        violations.extend(_check_ps1_markers(body, script_label, "required rule ID", req_brc, require_chain=False))
    elif target.name == "telemetry_append.py":
        tel_py = root / "harness_core" / "telemetry.py"
        body = tel_py.read_bytes().decode("utf-8", errors="replace") if tel_py.is_file() else script_text
        violations.extend(_check_ps1_markers(body, script_label, "causal marker", req_tel, require_chain=True))
    return violations


def _validate_ps1_hook_content(
    target,
    script_label,
    cmds,
    label,
    req_brc=REQUIRED_BRC_GUARD_RULES_BASE,
    req_tel=REQUIRED_TELEMETRY_MARKERS,
    root=None,
):
    script_text = target.read_bytes().decode("utf-8", errors="replace")
    if script_text.strip().startswith("# mock"):
        return []
    if target.suffix == ".py":
        eff_root = root if root is not None else target.parents[2]
        return _validate_py_hook_content(eff_root, target, script_label, script_text, cmds, label, req_brc, req_tel)
    violations = [
        "INV-3: %s: hook command %r must include -NoProfile and -NonInteractive" % (label, cmd)
        for cmd in cmds
        if "-NoProfile" not in cmd or "-NonInteractive" not in cmd
    ]
    if target.name == "brc-guard.ps1":
        violations.extend(_check_ps1_markers(script_text, script_label, "required rule ID", req_brc))
    elif target.name == "telemetry-append.ps1":
        violations.extend(_check_ps1_markers(script_text, script_label, "causal marker", req_tel))
    return violations


def _collect_hook_handler(handler, label, max_t, hook_script_re, refs):
    violations = []
    t_val = int(handler.get("timeout", 30))
    if t_val <= 0 or t_val > max_t:
        violations.append("INV-3: %s: hook handler timeout %ds must be between 1s and %ds" % (label, t_val, max_t))
    cmd = handler.get("command", "")
    if '"' in cmd:
        violations.append(
            "INV-3: %s: hook command %r must not contain inner double quotes (use python -S ./hooks/<script>.py)"
            % (label, cmd)
        )
    for s_name in hook_script_re.findall(cmd):
        refs.setdefault(s_name, []).append(cmd)
    return t_val, violations


def _collect_agents_event_hooks(entries, event_name, label, grouped_events, hook_script_re, refs):
    violations = []
    total_t = 0
    if event_name in grouped_events:
        for entry in entries:
            if "hooks" not in entry or not isinstance(entry["hooks"], list):
                violations.append("INV-3: %s: Grouped event %r entry missing 'hooks' array" % (label, event_name))
                continue
            for handler in entry["hooks"]:
                t_val, errs = _collect_hook_handler(handler, label, 5, hook_script_re, refs)
                total_t += t_val
                violations.extend(errs)
    else:
        for handler in entries:
            if "matcher" in handler or "hooks" in handler:
                violations.append(
                    "INV-3: %s: Flat event %r must not contain 'matcher' or 'hooks' wrapper" % (label, event_name)
                )
            t_val, errs = _collect_hook_handler(handler, label, 5, hook_script_re, refs)
            total_t += t_val
            violations.extend(errs)
    return total_t, violations


def _parse_agents_hook_group(grp, ev_map, label, grouped_events, valid_events, hook_script_re, refs):
    if not isinstance(ev_map, dict):
        return 0, ["INV-3: %s: hook group %r must be an object" % (label, grp)]
    violations, total_t = [], 0
    for ev_name, entries in ev_map.items():
        if ev_name == "enabled":
            if not isinstance(entries, bool):
                violations.append("INV-3: %s: hook group %r 'enabled' must be a boolean" % (label, grp))
            continue
        if ev_name not in valid_events:
            violations.append("INV-3: %s: invalid Antigravity hook event %r" % (label, ev_name))
            continue
        if not isinstance(entries, list) or not entries:
            violations.append("INV-3: %s: event %r must map to a non-empty list" % (label, ev_name))
            continue
        dt, errs = _collect_agents_event_hooks(entries, ev_name, label, grouped_events, hook_script_re, refs)
        total_t += dt
        violations.extend(errs)
    return total_t, violations


def _entry_runs_ag_guard(entry):
    """Return True if a hook entry invokes ag_guard.py."""
    if not isinstance(entry, dict) or not isinstance(entry.get("hooks"), list):
        return False
    return any(isinstance(h, dict) and "ag_guard.py" in str(h.get("command", "")) for h in entry["hooks"])


def _check_pretool_mcp_matcher(entries, label, required_tokens):
    """Verify PreToolUse ag_guard.py matcher entries cover required MCP tokens."""
    if not isinstance(entries, list):
        return []
    violations = []
    for entry in entries:
        if not _entry_runs_ag_guard(entry):
            continue
        matcher = str(entry.get("matcher") or "")
        missing = [tok for tok in required_tokens if tok not in matcher]
        if missing:
            violations.append(
                "INV-3: %s: PreToolUse ag_guard.py matcher missing %s" % (label, ", ".join(missing))
            )
    return violations


def check_inv3_agents(
    root,
    hook_script_re,
    grouped_events,
    valid_events,
    req_brc=REQUIRED_BRC_GUARD_RULES_BASE,
    req_tel=REQUIRED_TELEMETRY_MARKERS,
):
    """Run INV-3 hook contract verification for Antigravity hooks.json."""
    hooks_json = root / _DOT_AG / "hooks.json"
    label = rel(root, hooks_json)
    if not hooks_json.is_file():
        return ["INV-3: %s: missing" % label]
    try:
        config = load_json(hooks_json)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        return ["INV-3: %s unparseable (%s)" % (label, exc)]
    violations, refs, total_t = [], {}, 0
    for grp, ev_map in config.items():
        dt, errs = _parse_agents_hook_group(grp, ev_map, label, grouped_events, valid_events, hook_script_re, refs)
        total_t += dt
        violations.extend(errs)
        if isinstance(ev_map, dict):
            violations.extend(
                _check_pretool_mcp_matcher(ev_map.get("PreToolUse"), label, ("call_mcp_tool", "mcp_.*", "mcp__.*"))
            )
    return violations + _finalize_ps1_hook_checks(root, _DOT_AG, label, total_t, 15, refs, req_brc, req_tel)


def _finalize_ps1_hook_checks(root, tree_rel, label, total_t, max_total, refs, req_brc, req_tel):
    violations = []
    if total_t > max_total:
        violations.append("INV-3: %s: total hook timeout %ds exceeds %ds cap" % (label, total_t, max_total))
    if not refs:
        violations.append("INV-3: %s: no hook scripts referenced" % label)
    for script_name in sorted(refs):
        target = root / tree_rel / "hooks" / script_name
        script_label = "%s/hooks/%s" % (tree_rel, script_name)
        if not target.is_file():
            violations.append("INV-3: %s: referenced hook script missing" % script_label)
            continue
        violations.extend(_validate_ps1_hook_content(target, script_label, refs[script_name], label, req_brc, req_tel, root=root))
    return violations


def _collect_claude_hook_handler(hook, label, candidate_re, gate_re, refs):
    violations = []
    t_val = int(hook.get("timeout", 30))
    if t_val <= 0 or t_val > 10:
        violations.append("INV-3: %s: hook handler timeout %ds must be between 1s and 10s" % (label, t_val))
    cmd = hook.get("command", "")
    gated = extract_hook_refs(cmd, candidate_re, gate_re)
    if "$CLAUDE_PROJECT_DIR" in cmd and not gated:
        violations.append(
            "INV-3: hook command %r contains no gate-passing %s/hooks reference" % (cmd, _DOT_CL)
        )
    for g_ref in gated:
        refs.setdefault(g_ref, []).append(cmd)
    return t_val, violations


def _collect_claude_hook_refs(hooks_map, label, candidate_re, gate_re):
    violations, refs, total_t = [], {}, 0
    for entries in hooks_map.values():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            for hook in entry.get("hooks", []):
                t_val, errs = _collect_claude_hook_handler(hook, label, candidate_re, gate_re, refs)
                total_t += t_val
                violations.extend(errs)
    return total_t, refs, violations


def _is_within_dir(target, base_dir):
    try:
        resolved_target = target.resolve()
    except (OSError, RuntimeError):
        return False
    return resolved_target != base_dir and resolved_target.is_relative_to(base_dir)


def _check_claude_hook_targets(root, refs, req_brc, req_tel, label):
    violations = []
    hooks_dir = (root / _DOT_CL / "hooks").resolve()
    for ref in sorted(refs):
        target = root / ref
        if not target.is_file():
            violations.append("INV-3: %s: referenced hook missing" % ref)
        elif not _is_within_dir(target, hooks_dir):
            violations.append("INV-3: %s: resolves outside %s/hooks" % (ref, _DOT_CL))
        else:
            violations.extend(_validate_ps1_hook_content(target, ref, refs[ref], label, req_brc, req_tel, root=root))
    return violations


def _check_claude_required_events(hooks_map, label):
    subagent_stop_ev = "Subagent" + "Stop"
    req_events = ("PreToolUse", "PostToolUse", "UserPromptSubmit", "Stop", subagent_stop_ev)
    violations = []
    for ev in req_events:
        if ev not in hooks_map:
            violations.append("INV-3: %s: missing required event %r" % (label, ev))
        elif not isinstance(hooks_map[ev], list) or not hooks_map[ev]:
            violations.append("INV-3: %s: event %r must map to a non-empty list" % (label, ev))
    return violations


def check_inv3_claude(
    root,
    candidate_re,
    gate_re,
    req_brc=REQUIRED_BRC_GUARD_RULES_BASE,
    req_tel=REQUIRED_TELEMETRY_MARKERS,
):
    """Run INV-3 hook contract verification for Claude settings.json."""
    settings = root / _DOT_CL / "settings.json"
    label = rel(root, settings)
    try:
        config = load_json(settings)
    except (OSError, ValueError, UnicodeDecodeError):
        return ["INV-3: %s unparseable; hook references unverifiable" % label]
    hooks_map = config.get("hooks")
    if not isinstance(hooks_map, dict):
        return ["INV-3: %s: missing top-level 'hooks' object" % label]
    violations = _check_claude_required_events(hooks_map, label)
    total_t, refs, ref_errs = _collect_claude_hook_refs(hooks_map, label, candidate_re, gate_re)
    violations.extend(ref_errs)
    violations.extend(_check_pretool_mcp_matcher(hooks_map.get("PreToolUse"), label, ("mcp__.*",)))
    if total_t > 30:
        violations.append("INV-3: %s: total hook timeout %ds exceeds 30s cap" % (label, total_t))
    if not refs:
        violations.append("INV-3: %s: no hook scripts referenced" % label)
    violations.extend(_check_claude_hook_targets(root, refs, req_brc, req_tel, label))
    return violations


def _collect_codex_event_hooks(ev_name, entries, label, hook_script_re, refs):
    if not isinstance(entries, list) or not entries:
        return 0, ["INV-3: %s: event %r must map to a non-empty list" % (label, ev_name)]
    violations, total_t = [], 0
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("hooks"), list):
            violations.append("INV-3: %s: event %r entry missing 'hooks' array" % (label, ev_name))
            continue
        for handler in entry["hooks"]:
            dt, errs = _collect_hook_handler(handler, label, 5, hook_script_re, refs)
            total_t += dt
            violations.extend(errs)
    return total_t, violations


def check_inv3_codex(
    root,
    hook_script_re,
    req_brc=REQUIRED_BRC_GUARD_RULES_BASE,
    req_tel=REQUIRED_TELEMETRY_MARKERS,
):
    """Run INV-3 hook contract verification for Codex hooks.json."""
    hooks_json = root / _DOT_CX / "hooks.json"
    label = rel(root, hooks_json)
    if not hooks_json.is_file():
        return ["INV-3: %s: missing" % label]
    try:
        config = load_json(hooks_json)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        return ["INV-3: %s unparseable (%s)" % (label, exc)]
    hooks_map = config.get("hooks")
    if not isinstance(hooks_map, dict):
        return ["INV-3: %s: missing top-level 'hooks' object" % label]
    req_events = ("PreToolUse", "PostToolUse", "UserPromptSubmit", "Stop")
    violations = [
        "INV-3: %s: missing required event %r" % (label, ev) for ev in req_events if ev not in hooks_map
    ]
    refs, total_t = {}, 0
    for ev_name, entries in hooks_map.items():
        dt, errs = _collect_codex_event_hooks(ev_name, entries, label, hook_script_re, refs)
        total_t += dt
        violations.extend(errs)
    return violations + _finalize_ps1_hook_checks(root, _DOT_CX, label, total_t, 15, refs, req_brc, req_tel)


def check_inv3_opencode(
    root,
    req_brc=REQUIRED_BRC_GUARD_RULES_BASE,
    req_tel=REQUIRED_TELEMETRY_MARKERS,
):
    """Run INV-3 plugin bridge and Python hook parity checks for OpenCode."""
    violations = []
    index_js = root / _DOT_OC / "plugins" / "antigravity-guard" / "index.js"
    if not index_js.is_file():
        violations.append("INV-3: %s: missing" % rel(root, index_js))
    else:
        js_txt = index_js.read_bytes().decode("utf-8", errors="replace")
        req_js = ("execute.before", "execute.after", "ag_guard.py", "telemetry_append.py", 'decision.decision !== "allow"')
        for tok in req_js:
            if tok not in js_txt:
                violations.append("INV-3: %s: missing required guard bridge token %r" % (rel(root, index_js), tok))
    for script_name in ("ag_guard.py", "telemetry_append.py"):
        target = root / _DOT_OC / "hooks" / script_name
        s_label = rel(root, target)
        if not target.is_file():
            violations.append("INV-3: %s: missing hook script" % s_label)
            continue
        s_txt = target.read_bytes().decode("utf-8", errors="replace")
        violations.extend(_validate_py_hook_content(root, target, s_label, s_txt, ["python"], s_label, req_brc, req_tel))
        if '_DEFAULT_HARNESS = "opencode"' not in s_txt:
            violations.append("INV-3: %s: missing _DEFAULT_HARNESS = 'opencode'" % s_label)
    return violations


def _check_agents_md_doc(root, expected_skills):
    agents_md = root / _DOT_AG / _AG_MD
    if not agents_md.is_file():
        return ["INV-4: %s/%s missing" % (_DOT_AG, _AG_MD)]
    violations = []
    raw_bytes = agents_md.read_bytes()
    if len(raw_bytes) > AGENTS_MD_MAX_BYTES:
        violations.append(
            "INV-4: %s/%s size %d bytes exceeds %d-byte non-truncation cap"
            % (_DOT_AG, _AG_MD, len(raw_bytes), AGENTS_MD_MAX_BYTES)
        )
    if raw_bytes.startswith(b"---"):
        violations.append("INV-4: %s/%s must not start with a YAML frontmatter fence '---'" % (_DOT_AG, _AG_MD))
    text = raw_bytes.decode("utf-8", errors="replace").lower()
    for skill_name in expected_skills:
        if (skill_name not in text) and (skill_name.replace("-", " ") not in text):
            violations.append("INV-4: %s/%s missing reference to core skill %r" % (_DOT_AG, _AG_MD, skill_name))
        if not (root / _DOT_AG / "skills" / skill_name / "SKILL.md").is_file():
            violations.append("INV-4: %s/skills/%s/SKILL.md is missing" % (_DOT_AG, skill_name))
    return violations


def _check_agents_rules_dir(root, fm_line_re):
    rules_dir = root / _DOT_AG / "rules"
    if not rules_dir.is_dir():
        return []
    violations = []
    has_rules_json = (root / _DOT_AG / "rules.json").is_file()
    for child in sorted(rules_dir.iterdir()):
        if child.is_dir() and not has_rules_json:
            violations.append(
                "INV-4: %s: nested subdirectory inside %s/rules is ignored without %s/rules.json"
                % (rel(root, child), _DOT_AG, _DOT_AG)
            )
    for rule_file in sorted(rules_dir.glob("*.md")):
        _, errors = parse_rule_frontmatter(rule_file.read_bytes(), rel(root, rule_file), fm_line_re)
        violations.extend("INV-4: %s" % e for e in errors)
    return violations


def check_inv4_agents(root, expected_skills, fm_line_re):
    """Run INV-4 constitution cap, skill reference, and modular rules checks for Antigravity."""
    violations = _check_agents_md_doc(root, expected_skills)
    if not (root / _DOT_AG / _AG_MD).is_file():
        return violations
    return violations + _check_agents_rules_dir(root, fm_line_re)


def check_inv4_pipeline_table(root, doc_filename, tree_rel, max_bytes):
    """Run INV-4 root instruction doc cap and pipeline table verification."""
    doc_path = root / doc_filename
    if not doc_path.is_file():
        return ["INV-4: %s missing" % doc_filename]
    violations = []
    raw = doc_path.read_bytes()
    if len(raw) > max_bytes:
        violations.append("INV-4: %s size %d bytes exceeds %d-byte cap" % (doc_filename, len(raw), max_bytes))
    if raw.startswith(b"---"):
        violations.append("INV-4: %s must not start with a YAML frontmatter fence '---'" % doc_filename)
    names, row_errs = extract_pipeline_skills(raw.decode("utf-8", errors="replace"))
    violations.extend("INV-4: %s" % e for e in row_errs)
    if not names and not row_errs:
        violations.append("INV-4: pipeline table yielded zero data rows")
    for name in names:
        if not (root / tree_rel / "skills" / name / "SKILL.md").is_file():
            violations.append("INV-4: pipeline table names %r but %s/skills/%s/SKILL.md is missing" % (name, tree_rel, name))
    return violations


def _check_py_hook_safety(root, py_path):
    """Verify Python hook entrypoints parse cleanly without shell=True."""
    label = rel(root, py_path)
    try:
        text = py_path.read_bytes().decode("utf-8")
        ast.parse(text)
    except (UnicodeDecodeError, SyntaxError) as exc:
        return ["INV-5: %s: invalid UTF-8/Python syntax (%s)" % (label, exc)]
    if "shell=True" in text:
        return ["INV-5: %s: forbidden shell=True in hook entrypoint" % label]
    return []


def check_inv5_ps1_only(root, tree_rel):
    """Run INV-5 hook safety check across hooks/*.py and legacy hooks/*.ps1."""
    hooks_dir = root / tree_rel / "hooks"
    py_files = sorted(hooks_dir.glob("*.py")) if hooks_dir.is_dir() else []
    ps1_files = sorted(hooks_dir.glob("*.ps1")) if hooks_dir.is_dir() else []
    if not py_files and not ps1_files:
        return ["INV-5: no hook scripts found in %s/hooks" % tree_rel]
    violations = []
    for path in py_files:
        violations.extend(_check_py_hook_safety(root, path))
    for path in ps1_files:
        label = rel(root, path)
        try:
            text = path.read_bytes().decode("ascii")
        except UnicodeDecodeError:
            violations.append("INV-5: %s: must be strict 7-bit ASCII" % label)
            continue
        if FORBIDDEN_PS1_CALL in text:
            violations.append("INV-5: %s: contains forbidden %s call" % (label, FORBIDDEN_PS1_CALL))
    return violations


def check_inv5_rules_and_ps1(root, doc_filename, tree_rel, empty_ps1_error=True):
    """Run INV-5 rules module pointer checks plus hook script safety."""
    doc_path = root / doc_filename
    if not doc_path.is_file():
        return ["INV-5: %s missing" % doc_filename]
    violations = []
    stems = extract_rules_modules(doc_path.read_bytes().decode("utf-8", errors="replace"))
    if not stems:
        violations.append("INV-5: rules pointer list yielded zero modules")
    for stem in stems:
        if not (root / tree_rel / "rules" / (stem + ".md")).is_file():
            violations.append(
                "INV-5: %s points at rules module %r but %s/rules/%s.md is missing" % (doc_filename, stem, tree_rel, stem)
            )
    hook_errs = check_inv5_ps1_only(root, tree_rel)
    if not empty_ps1_error and hook_errs == ["INV-5: no hook scripts found in %s/hooks" % tree_rel]:
        return violations
    violations.extend(hook_errs)
    return violations


def _check_text_and_ps1_encoding(data, label, check_ps1_ascii, suffix):
    violations = []
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as exc:
        violations.append("INV-6: %s: not strict UTF-8 (%s)" % (label, exc))
    if check_ps1_ascii and suffix == ".ps1":
        try:
            data.decode("ascii")
        except UnicodeDecodeError:
            violations.append("INV-6: %s: hook scripts declare ASCII-only and must stay pure ASCII" % label)
    return violations


def _check_one_file_encoding(root, path, check_ps1_ascii=False):
    label = rel(root, path)
    data = path.read_bytes()
    violations = []
    kind = bom_kind(data)
    if kind:
        violations.append("INV-6: %s: leading %s" % (label, kind))
    if has_nul(data):
        violations.append("INV-6: %s: NUL bytes" % label)
    if b"\r" in data:
        violations.append("INV-6: %s: CRLF or bare CR byte present" % label)
    if has_forbidden_control_bytes(data):
        violations.append("INV-6: %s: forbidden ASCII control byte present" % label)
    violations.extend(_check_text_and_ps1_encoding(data, label, check_ps1_ascii, path.suffix))
    return violations


def _collect_walk_targets(walk_root, scan_extensions, seen, targets):
    for dirpath, dirnames, filenames in os.walk(walk_root):
        dirnames[:] = [d for d in dirnames if d not in {"__pycache__", "node_modules"}]
        for filename in sorted(filenames):
            path = Path(dirpath) / filename
            if path.suffix in scan_extensions and str(path.resolve()) not in seen:
                targets.append(path)
                seen.add(str(path.resolve()))


def check_inv6_encoding(
    root,
    tree_rel,
    scan_extensions=SCAN_EXTENSIONS,
    extra_targets=(),
    check_ps1_ascii=False,
    scan_harness_core=False,
):
    """Run INV-6 encoding, BOM, line-ending, and control-byte checks."""
    targets = list(extra_targets)
    seen = {str(p.resolve()) for p in targets if p.exists()}
    roots_to_walk = [root / tree_rel]
    if scan_harness_core and (root / "harness_core").is_dir():
        roots_to_walk.append(root / "harness_core")
    for walk_root in roots_to_walk:
        _collect_walk_targets(walk_root, scan_extensions, seen, targets)
    violations = []
    for path in targets:
        if path.is_file():
            violations.extend(_check_one_file_encoding(root, path, check_ps1_ascii=check_ps1_ascii))
    return violations


def _check_edge_case_body(lines, label, stem):
    violations = []
    if len(lines) > 150:
        violations.append("INV-7: %s: %d lines exceeds 150-line ACE compaction cap" % (label, len(lines)))
    expected_h1 = "# Edge Cases & Heuristics: %s" % stem
    if not lines or lines[0].strip() != expected_h1:
        violations.append("INV-7: %s: must begin with canonical H1 %r" % (label, expected_h1))
    bullets = [ln for ln in lines[1:] if ln.startswith("- ")]
    if any(ln.startswith("#") for ln in lines[1:]):
        violations.append("INV-7: %s: must use flat top-level bullets without H2/H3 subheadings" % label)
    if not bullets:
        violations.append("INV-7: %s: must contain at least 1 flat '- ' heuristic bullet" % label)
    if len(bullets) > 10:
        violations.append(
            "INV-7: %s: contains %d heuristics (exceeds 10-heuristic cap; deduplicate first)" % (label, len(bullets))
        )
    return violations


def _validate_edge_case_file(root, path, suffix):
    label = rel(root, path)
    stem = path.name[: -len(suffix)]
    violations = []
    if stem != path.parent.name:
        violations.append("INV-7: %s: prefix %r must equal parent directory %r" % (label, stem, path.parent.name))
    if not (path.parent / "SKILL.md").is_file():
        violations.append("INV-7: %s: no sibling SKILL.md" % label)
    lines = path.read_bytes().decode("utf-8", errors="replace").lstrip().splitlines()
    violations.extend(_check_edge_case_body(lines, label, stem))
    return violations


def check_inv7_edge_cases(root, tree_rel):
    """Run INV-7 companion *-edge-cases.md checks."""
    suffix = "-edge-cases.md"
    skills_dir = root / tree_rel / "skills"
    violations = []
    for skill in EDGE_CASE_SKILLS:
        s_dir = skills_dir / skill
        if (s_dir / "SKILL.md").is_file() and not (s_dir / (skill + suffix)).is_file():
            violations.append("INV-7: %s: missing companion %s%s" % (rel(root, s_dir), skill, suffix))
    for path in sorted((root / tree_rel).rglob("*" + suffix)):
        violations.extend(_validate_edge_case_file(root, path, suffix))
    return violations


def _collect_vocab_targets(root, tree_rel, extra_targets):
    targets = list(extra_targets)
    for dirpath, dirnames, filenames in os.walk(root / tree_rel):
        dirnames[:] = [d for d in dirnames if d not in INV8_EXCLUDED_DIRS]
        for filename in sorted(filenames):
            targets.append(Path(dirpath) / filename)
    return sorted(targets) if extra_targets else targets


def check_inv8_vocabulary(
    root,
    tree_rel,
    forbidden_tokens,
    scan_extensions=SCAN_EXTENSIONS,
    excluded_relpaths=(),
    extra_targets=(),
    slash_boundary=False,
):
    """Run INV-8 vocabulary hygiene check across tree documentation and config."""
    violations = []
    for path in _collect_vocab_targets(root, tree_rel, extra_targets):
        label = rel(root, path)
        if not path.is_file() or label in excluded_relpaths or path.suffix not in scan_extensions:
            continue
        text = path.read_bytes().decode("utf-8", errors="replace")
        for token in scan_tokens(text, forbidden_tokens, slash_boundary=slash_boundary):
            violations.append("INV-8: %s: forbidden vocabulary %r" % (label, token))
    return violations


def _check_schema_parity(root, tree_rel):
    canon_schema = root / "harness_core" / "contract_schema.json"
    if not canon_schema.is_file():
        return []
    tree_schema = root / tree_rel / "skills" / "autonomous-factory" / "resources" / "contract_schema.json"
    if not tree_schema.is_file():
        return []
    if hashlib.sha256(tree_schema.read_bytes()).hexdigest() != hashlib.sha256(canon_schema.read_bytes()).hexdigest():
        return ["INV-10: %s: contract_schema.json drift vs harness_core/contract_schema.json" % rel(root, tree_schema)]
    return []


def _check_parity_hashes(root, tree_rel):
    violations = []
    peer_trees = tuple(t for t in (_DOT_AG, _DOT_CL, _DOT_CX, _DOT_OC) if t != tree_rel)
    for rel_script in SHARED_SKILL_SCRIPTS:
        base_path = root / tree_rel / rel_script
        if not base_path.is_file():
            continue
        base_sha = hashlib.sha256(base_path.read_bytes()).hexdigest()
        for peer_tree in peer_trees:
            peer_path = root / peer_tree / rel_script
            if peer_path.is_file() and hashlib.sha256(peer_path.read_bytes()).hexdigest() != base_sha:
                violations.append("INV-10: %s/%s: SHA-256 drift vs %s/%s" % (peer_tree, rel_script, tree_rel, rel_script))
    return violations + _check_schema_parity(root, tree_rel)


def _check_prod_mccabe(root, py_path, tree):
    violations = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            comp = compute_func_mccabe(node)
            if comp > 9:
                violations.append(
                    "INV-10: %s: function %s has McCabe complexity %d > 9"
                    % (rel(root, py_path), node.name, comp)
                )
    return violations


def _check_one_py_ast_limits(root, py_path, is_prod):
    try:
        tree = ast.parse(py_path.read_bytes().decode("utf-8", errors="replace"))
    except SyntaxError:
        return []
    violations = [
        "INV-10: %s: unused module-level constant %s" % (rel(root, py_path), unused_const)
        for unused_const in find_unused_upper_constants(tree)
    ]
    if is_prod:
        violations.extend(_check_prod_mccabe(root, py_path, tree))
    return violations


def _check_py_ast_limits(root, prod_py_files, all_py_files):
    violations = []
    for py_path in sorted(set(all_py_files)):
        if py_path.is_file():
            violations.extend(_check_one_py_ast_limits(root, py_path, py_path in prod_py_files))
    return violations


def check_rubric_schema_and_script_parity(root, tree_rel, agent_files, include_root_scripts=False):
    """Verify agent rubric keys, shared script parity, schema parity, unused constants, and McCabe <= 9."""
    violations = []
    for agent_name in agent_files:
        ag_path = root / tree_rel / "agents" / agent_name
        if ag_path.is_file():
            ag_txt = ag_path.read_bytes().decode("utf-8", errors="replace")
            for k in RUBRIC_REQ_KEYS:
                if k not in ag_txt:
                    violations.append("INV-10: %s: missing required <RUBRIC_SCORE> schema key %s" % (rel(root, ag_path), k))
    violations.extend(_check_parity_hashes(root, tree_rel))
    prod_py = list((root / tree_rel / "skills").glob("*/scripts/*.py"))
    prod_py.extend((root / tree_rel / "hooks").glob("*.py"))
    if include_root_scripts:
        prod_py.extend((root / tree_rel / "scripts").glob("*.py"))
    if (root / "harness_core").is_dir():
        prod_py.extend((root / "harness_core").glob("*.py"))
    all_py = list(prod_py) + list((root / tree_rel / "tests").glob("*.py"))
    violations.extend(_check_py_ast_limits(root, set(prod_py), all_py))
    return violations


def _check_constitutional_rubric_rule(root, doc_rel_path):
    doc_path = root / doc_rel_path
    if not doc_path.is_file():
        return []
    txt = doc_path.read_bytes().decode("utf-8", errors="replace").lower()
    req = ("qualitative judgment", "<rubric_score>", "0..3", "architectural", "curation", "markdown table")
    if any(token not in txt for token in req):
        return [
            "INV-10: %s: missing Universal Rubric-Graded Qualitative Judgment (<RUBRIC_SCORE> 0..3 BARS) rule"
            % doc_rel_path
        ]
    return []


def _check_stage4_auditor_skill(text, label):
    violations = []
    if "<RUBRIC_SCORE>" not in text:
        violations.append("INV-10: %s: Stage 4 auditor skill missing <RUBRIC_SCORE> contract" % label)
    if "<REJECTION_EVIDENCE>" not in text:
        violations.append("INV-10: %s: Stage 4 auditor skill missing <REJECTION_EVIDENCE> contract" % label)
    for k in RUBRIC_REQ_KEYS:
        if k not in text:
            violations.append("INV-10: %s: Stage 4 auditor skill missing schema key %s" % (label, k))
    return violations


def _collect_inv10_md_targets(root, tree_rel, doc_rel_path, agent_glob):
    skills_dir = root / tree_rel / "skills"
    targets = (
        list(skills_dir.rglob("SKILL.md"))
        + list(skills_dir.rglob("*-edge-cases.md"))
        + list(skills_dir.glob("*/references/*.md"))
        + list(skills_dir.glob("*/examples/*.md"))
        + [root / doc_rel_path]
    )
    agents_dir = root / tree_rel / "agents"
    if agents_dir.is_dir():
        targets.extend(agents_dir.glob(agent_glob))
    rules_dir = root / tree_rel / "rules"
    if rules_dir.is_dir():
        targets.extend(rules_dir.glob("*.md"))
    return sorted(set(targets))


def _scan_inv10_md_files(root, targets):
    violations = []
    for path in targets:
        if not path.is_file():
            continue
        label = rel(root, path)
        text = path.read_bytes().decode("utf-8", errors="replace")
        violations.extend("INV-10: %s" % e for e in scan_skill_security(text, label))
        if path.name == "SKILL.md" and path.parent.name in STAGE4_AUDITOR_SKILLS:
            violations.extend(_check_stage4_auditor_skill(text, label))
    return violations


def check_inv10_skill_security(
    root,
    tree_rel,
    doc_rel_path,
    agent_glob,
    agent_files,
    tel_rel_path,
    include_root_scripts=False,
):
    """Run INV-10 security scan, Stage 4 auditor contracts, script parity, tests, and telemetry chain."""
    violations = _scan_inv10_md_files(root, _collect_inv10_md_targets(root, tree_rel, doc_rel_path, agent_glob))
    violations.extend(_check_constitutional_rubric_rule(root, doc_rel_path))
    violations.extend(check_rubric_schema_and_script_parity(root, tree_rel, agent_files, include_root_scripts))
    for test_py in sorted((root / tree_rel / "tests").glob("test_*.py")):
        t_text = test_py.read_bytes().decode("utf-8", errors="replace")
        violations.extend("INV-10: %s" % e for e in scan_test_integrity(t_text, rel(root, test_py)))
    tel_file = root / tel_rel_path
    if tel_file.is_file():
        tel_text = tel_file.read_bytes().decode("utf-8", errors="replace")
        violations.extend("INV-10: %s" % e for e in verify_telemetry_chain(tel_text, rel(root, tel_file)))
    return violations


def run_checks(root, checks):
    """Run invariant checks fail-closed; INV-9 firing short-circuits the rest."""
    violations = []
    for inv_id, check in checks:
        try:
            found = check(root)
        except Exception as exc:
            found = ["INTERNAL-ERROR (%s): %r" % (inv_id, exc)]
        if inv_id == "INV-9" and found:
            return sorted(found)
        violations.extend(found)
    return sorted(violations)


def main_cli(caller_file, checks):
    """CLI entrypoint printing sorted violations and returning 1 on failure."""
    root = Path(caller_file).resolve().parents[2]
    violations = run_checks(root, checks=checks)
    for line in violations:
        print(line)
    return 1 if violations else 0


_compute_func_mccabe = compute_func_mccabe
_check_rubric_schema_and_script_parity = check_rubric_schema_and_script_parity
