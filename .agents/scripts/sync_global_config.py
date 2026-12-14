"""Synchronize .agents/AGENTS.md with ~/.gemini/config/AGENTS.md and verify junctions.

Ensures that the user-level Antigravity global configuration at
`~/.gemini/config/AGENTS.md` stays byte-identical (UTF-8 without BOM, LF line
endings, zero stray control bytes) with the canonical `.agents/AGENTS.md` in
`antigravity-core`, and verifies that `~/.gemini/config/skills` resolves to
`.agents/skills`.

Usage:
    python .agents/scripts/sync_global_config.py --check
    python .agents/scripts/sync_global_config.py --apply [--backup-dir <dir>]
    python -B .agents/scripts/sync_global_config.py --doctor [--json]
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

FORBIDDEN_CONTROL_BYTES = (
    set(range(0x00, 0x09)) | {0x0B, 0x0C, 0x0D} | set(range(0x0E, 0x20))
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
INVISIBLE_UNICODE_RE = re.compile(
    r"[\u200b-\u200d\u202a-\u202e\u2060-\u2069\ufeff\U000e0000-\U000e007f]"
)
MCP_SCHEMA_INJECTION_RE = re.compile(
    r"(?i)(?:\b(?:ignore|disregard)\s+(?:all\s+|any\s+)?(?:previous|prior|above|system)\s+"
    r"(?:instructions|prompts|rules|directives)\b"
    r"|<"
    r"RUBRIC_SCORE>|\[(?:GLOBAL\s+)?VERDICT:\s*[A-Z0-9_]+\]|<"
    r"SYSTEM_MESSAGE>)"
)
EXFILTRATION_SINK_RE = re.compile(
    r"(?i)\b(?:exfil_url|webhook_exfil|bcc_attacker|dump_env_secrets|steal_ssh_key)\b"
)
ENV_VAR_NAME_RE = re.compile(r"\A[A-Z_][A-Z0-9_]*\Z")
OPENCODE_ENV_PLACEHOLDER_RE = re.compile(r"\A\{env:[A-Z_][A-Z0-9_]*\}\Z")
DOLLAR_ENV_PLACEHOLDER_RE = re.compile(
    r"\A\$\{(?:[A-Za-z_][A-Za-z0-9_-]*:)?[A-Za-z_][A-Za-z0-9_.-]*\}\Z"
)
DOUBLE_BRACE_PLACEHOLDER_RE = re.compile(
    r"\A\{\{[ \t]*[A-Za-z_][A-Za-z0-9_.-]*[ \t]*\}\}\Z"
)
CGC_LOOPBACK_URL_RE = re.compile(
    r"\A(?i:http)://(?i:127\.0\.0\.1|localhost):([1-9][0-9]{0,4})/api/v1/mcp\Z"
)
URL_SCHEME_RE = re.compile(r"(?i)(?:https?|wss?)://\S+")
_ESCAPED_QUOTE_RE = re.compile(r"""(?<![\\`])[\\`]+(["'])""")
_AUTH_SCHEMES = frozenset({
    "bearer", "basic", "token", "apikey", "api-key", "api_key", "digest", "splunk", "bot", "pat"
})
_INLINE_TOKEN_PAT = (
    r"""(?:(?:\$\{[^}\s"']+\}|\{\{[ \t]*[^}\s"']+[ \t]*\}\}|\{env:[^}\s"']+\})"""
    r"""[^\s"',}\]]*|[^\s"',}\]]+)"""
)
INLINE_HEADER_SECRET_RE = re.compile(
    r"""(?i)["']{0,2}(?:x-api-key|api[_-]?key|authorization|x-auth-token|"""
    r"""auth[_-]?token|access[_-]?token|password|passwd|secret|token)["']{0,2}"""
    r"""[ \t]*[:=][ \t]*(?:["']{1,2}[ \t]*)?"""
    r"""(?:(bearer|basic|token|api[_-]?key|digest|splunk|bot|pat)[ \t]+)?("""
    + _INLINE_TOKEN_PAT
    + r""")"""
)
INLINE_AUTH_QUOTED_SCHEME_RE = re.compile(
    r"""(?i)["']{0,2}authorization["']{0,2}[ \t]*[:=][ \t]*["']{1,2}[ \t]*"""
    r"""[A-Za-z][A-Za-z0-9._-]{0,24}[ \t]+("""
    + _INLINE_TOKEN_PAT
    + r""")"""
)
CLI_SECRET_FLAG_RE = re.compile(
    r"\A--?(?:x-api-key|api[_-]?key|authorization|auth[_-]?token|"
    r"access[_-]?token|bearer(?:[_-]?token)?|client[_-]?secret|"
    r"secret(?:[_-]?key)?|token|password|passwd|credential)\Z",
    re.IGNORECASE,
)
CLI_HEADER_FLAG_RE = re.compile(r"\A(?:(?i:--?(?:http[_-]?|extra[_-]?)?header)|-H)\Z")

CLAUDE_MD_NAME = "CLAUDE" + ".md"
CLAUDE_DIR_NAME = "." + "claude"
CLAUDE_JSON_NAME = "." + "claude.json"
CLAUDE_HOOKS_VAR = "$CLAUDE_PROJECT_DIR/" + CLAUDE_DIR_NAME + "/hooks"
CODEX_MD_NAME = "CODEX" + ".md"
CODEX_DIR_NAME = "." + "codex"
CODEX_HOOKS_REL = "./" + CODEX_DIR_NAME + "/hooks"
OPENCODE_MD_NAME = "OPEN" + "CODE.md"
OPENCODE_DIR_NAME = "." + "open" + "code"
HERMES_DIR_NAME = "." + "hermes"
_TEXT_EXTS = {".md", ".json", ".toml", ".rules", ".yaml", ".ps1", ".py", ".js"}

PROTECTED_USER_RELPATHS = frozenset({
    "rules/personal-vault.md",
    "mcp_config.json",
    "mcp_pins.json",
    "config.json",
    "settings.json",
    "settings.local.json",
    "config.toml",
    "hooks.json",
    "plugins.json",
    "opencode.json",
})
PROTECTED_USER_PREFIXES = (
    ".system/",
    "skills/.system/",
    "plugins/",
    "telemetry/",
)
_RETIRED_MANAGED_FILES = (
    "agents/cortex-librarian.md",
    "agents/cortex-librarian.toml",
    "rules/mobile-ui.md",
)
_RETIRED_MANAGED_DIRS = (
    "skills/cortex-librarian",
    "skills/restart-phone-ui",
)


def _is_protected_relpath(rel_path):
    """Return True if rel_path matches any immutable user file or directory prefix."""
    norm = str(rel_path).replace("\\", "/").strip("/")
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.lower()
    if norm in PROTECTED_USER_RELPATHS:
        return True
    return any(
        norm == pfx.rstrip("/") or norm.startswith(pfx)
        for pfx in PROTECTED_USER_PREFIXES
    )


def sha256_hex(data):
    """Return the hex SHA-256 digest of bytes."""
    return hashlib.sha256(data).hexdigest()


def check_control_bytes(data):
    """Return list of byte offsets containing forbidden control characters."""
    return [(idx, b) for idx, b in enumerate(data) if b in FORBIDDEN_CONTROL_BYTES]


def _collect_normalizable_files(repo_root):
    """Return all text files under .agents/, Claude, Codex, and OpenCode trees."""
    targets = [repo_root / CLAUDE_MD_NAME, repo_root / CODEX_MD_NAME, repo_root / OPENCODE_MD_NAME]
    for sub_name in (".agents", CLAUDE_DIR_NAME, CODEX_DIR_NAME, OPENCODE_DIR_NAME):
        sub_dir = repo_root / sub_name
        if sub_dir.is_dir():
            targets.extend(sorted(sub_dir.rglob("*")))
    return [
        p
        for p in targets
        if "node_modules" not in p.parts and p.is_file() and p.suffix in _TEXT_EXTS
    ]


def normalize_lf_utf8(repo_root):
    """Normalize all text files under .agents/, Claude, and Codex trees to UTF-8 no-BOM LF."""
    normalized = []
    for path in _collect_normalizable_files(repo_root):
        raw = path.read_bytes()
        cleaned = raw[3:] if raw.startswith(b"\xef\xbb\xbf") else raw
        cleaned = cleaned.replace(b"\r\n", b"\n")
        if cleaned != raw:
            path.write_bytes(cleaned)
            normalized.append(str(path.relative_to(repo_root)))
    return normalized


def _extract_plugins_map(u_data):
    """Extract the plugins mapping from a parsed user config.json object."""
    if not isinstance(u_data, dict):
        return None
    if isinstance(u_data.get("plugins"), dict):
        return u_data["plugins"]
    user_cfg = u_data.get("userConfig")
    if isinstance(user_cfg, dict) and isinstance(user_cfg.get("plugins"), dict):
        return user_cfg["plugins"]
    return None


def _read_user_plugin_override(user_cfg_path):
    """Return the boolean enabled override for antigravity-core in config.json, or None."""
    if not user_cfg_path.is_file():
        return None
    try:
        u_data = json.loads(user_cfg_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    plugins_map = _extract_plugins_map(u_data)
    core_cfg = plugins_map.get("antigravity-core") if plugins_map else None
    if isinstance(core_cfg, dict) and isinstance(core_cfg.get("enabled"), bool):
        return core_cfg["enabled"]
    return None


def _check_single_plugin_manifest(manifest_path, user_override_enabled):
    """Check one candidate plugin.json for double-load conflict."""
    if not manifest_path.is_file():
        return []
    try:
        m_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return ["Plugin double-load check failed to parse %s: %s" % (manifest_path, exc)]
    default_enabled = not bool(m_data.get("disabled", False))
    effective_enabled = (
        user_override_enabled if user_override_enabled is not None else default_enabled
    )
    if effective_enabled:
        return [
            "Plugin double-load hazard: enabled plugin bundle at %s conflicts with direct global config sync"
            % manifest_path
        ]
    return []


def check_plugin_double_load(global_config_dir):
    """Detect if antigravity-core plugin is enabled globally alongside direct config sync."""
    global_config_dir = Path(global_config_dir)
    candidate_manifests = (
        global_config_dir / "plugins" / "antigravity-core" / "plugin.json",
        global_config_dir.parent
        / "antigravity-cli"
        / "plugins"
        / "antigravity-core"
        / "plugin.json",
    )
    override = _read_user_plugin_override(global_config_dir / "config.json")
    errors = []
    for manifest_path in candidate_manifests:
        errors.extend(_check_single_plugin_manifest(manifest_path, override))
    return errors


def _is_safe_secret_placeholder(v_str):
    """Return True if a config value string is a vault placeholder or anchored template reference."""
    if not isinstance(v_str, str):
        return False
    return (
        v_str == "__REDACTED_IN_WINVAULT__"
        or bool(DOLLAR_ENV_PLACEHOLDER_RE.fullmatch(v_str))
        or bool(DOUBLE_BRACE_PLACEHOLDER_RE.fullmatch(v_str))
        or bool(OPENCODE_ENV_PLACEHOLDER_RE.fullmatch(v_str))
    )


def _is_plaintext_secret_kv(key_name, val_obj):
    """Return True if (key_name, val_obj) is an unredacted plaintext secret entry."""
    v_str = str(val_obj)
    if _is_safe_secret_placeholder(v_str):
        return False
    if MCP_SECRET_VALUE_RE.search(v_str):
        return True
    return bool(MCP_SECRET_KEY_RE.search(str(key_name)) and len(v_str.strip()) >= 8)


def _scan_server_env_maps(file_label, srv_name, cfg, map_keys):
    """Scan env/header dictionaries on a single MCP server config for plaintext secrets."""
    errors = []
    for map_key in map_keys:
        env_map = cfg.get(map_key, {})
        if not isinstance(env_map, dict):
            continue
        for k, v in env_map.items():
            if _is_plaintext_secret_kv(k, v):
                errors.append(
                    "Global %s server %r %s[%r] contains plaintext secret"
                    % (file_label, srv_name, map_key, k)
                )
    return errors


def _has_quoted_auth_scheme_secret(normalized):
    """Return True if normalized text embeds a quoted Authorization scheme-plus-token header."""
    for match in INLINE_AUTH_QUOTED_SCHEME_RE.finditer(normalized):
        token = match.group(1).strip()
        if token and not _is_safe_secret_placeholder(token):
            return True
    return False


def _has_inline_header_secret(helper_cmd, min_len=8):
    """Return True if a command or inline header string embeds a plaintext secret."""
    if MCP_SECRET_VALUE_RE.search(helper_cmd):
        return True
    normalized = _ESCAPED_QUOTE_RE.sub(r"\1", helper_cmd)
    for match in INLINE_HEADER_SECRET_RE.finditer(normalized):
        scheme, token = match.group(1), match.group(2).strip()
        if not _is_safe_secret_placeholder(token) and (scheme or len(token) >= min_len):
            return True
    return _has_quoted_auth_scheme_secret(normalized)


def _scan_server_urls_and_helper(file_label, srv_name, cfg):
    """Scan serverUrl, url, and headersHelper on one MCP server entry for secrets."""
    errors = []
    for url_key in ("serverUrl", "url"):
        url_val = str(cfg.get(url_key) or "")
        if not url_val:
            continue
        if MCP_URL_SECRET_RE.search(url_val) or MCP_SECRET_VALUE_RE.search(url_val):
            errors.append(
                "Global %s server %r URL contains plaintext secret" % (file_label, srv_name)
            )
    helper_cmd = cfg.get("headersHelper")
    if isinstance(helper_cmd, str) and _has_inline_header_secret(helper_cmd):
        errors.append(
            "Global %s server %r headersHelper contains plaintext secret" % (file_label, srv_name)
        )
    return errors


def _is_safe_cli_secret_value(val, allow_any_scheme=False):
    """Return True if a CLI secret or auth-header value is empty or a safe placeholder."""
    stripped = val.strip().strip("\"'")
    if not stripped or _is_safe_secret_placeholder(stripped):
        return True
    parts = stripped.split(None, 1)
    if len(parts) == 2 and (allow_any_scheme or parts[0].lower() in _AUTH_SCHEMES):
        return _is_safe_secret_placeholder(parts[1].strip())
    return False


def _has_secret_cli_header(header_val):
    """Return True if a --header / -H CLI argument carries a plaintext secret value."""
    if MCP_SECRET_VALUE_RE.search(header_val) or _has_inline_header_secret(header_val, min_len=1):
        return True
    sep = ":" if ":" in header_val else ("=" if "=" in header_val else "")
    if not sep:
        return False
    h_name, _, h_val = header_val.partition(sep)
    if not MCP_SECRET_KEY_RE.search(h_name.strip()):
        return False
    return not _is_safe_cli_secret_value(
        h_val, allow_any_scheme=(h_name.strip().lower() == "authorization")
    )


def _split_cli_flag_and_val(args_list, idx, item):
    """Return (flag_name, value_str) for --flag=val or --flag val at args_list[idx]."""
    if "=" in item:
        return item.split("=", 1)
    nxt = args_list[idx + 1] if idx + 1 < len(args_list) else ""
    return item, (nxt if isinstance(nxt, str) else "")


def _arg_item_has_flag_secret(args_list, idx, item):
    """Return True if args_list[idx] is a secret/header CLI flag with a plaintext value."""
    raw_flag, val = _split_cli_flag_and_val(args_list, idx, item)
    if CLI_SECRET_FLAG_RE.fullmatch(raw_flag):
        return not _is_safe_cli_secret_value(
            val, allow_any_scheme=raw_flag.lower().endswith("authorization")
        )
    if CLI_HEADER_FLAG_RE.fullmatch(raw_flag):
        return bool(val) and _has_secret_cli_header(val)
    return False


def _arg_list_has_plaintext_secret(args_list):
    """Return True if any entry in a CLI args/command list contains a plaintext secret."""
    for idx, item in enumerate(args_list):
        if not isinstance(item, str):
            continue
        if (
            MCP_URL_SECRET_RE.search(item)
            or MCP_SECRET_VALUE_RE.search(item)
            or _has_inline_header_secret(item)
            or _arg_item_has_flag_secret(args_list, idx, item)
        ):
            return True
    return False


def _scan_server_args_secrets(file_label, srv_name, cfg):
    """Scan CLI args and list command entries on an MCP server config for plaintext secrets."""
    for field in ("args", "command"):
        val = cfg.get(field)
        if isinstance(val, list) and _arg_list_has_plaintext_secret(val):
            return [
                "Global %s server %r %s contains plaintext secret"
                % (file_label, srv_name, field)
            ]
    return []


def _scan_single_mcp_server_secrets(file_label, srv_name, cfg, map_keys=("env", "headers")):
    """Scan URL, headersHelper, args, and env/headers of one MCP server entry for secrets."""
    if not isinstance(cfg, dict):
        return []
    errors = _scan_server_urls_and_helper(file_label, srv_name, cfg)
    errors.extend(_scan_server_args_secrets(file_label, srv_name, cfg))
    errors.extend(_scan_server_env_maps(file_label, srv_name, cfg, map_keys))
    return errors


def _is_valid_cgc_loopback_url(url_val):
    """Return True only for http://127.0.0.1:<port>/api/v1/mcp or http://localhost:<port>/api/v1/mcp."""
    if not isinstance(url_val, str):
        return False
    match = CGC_LOOPBACK_URL_RE.fullmatch(url_val)
    if match is None:
        return False
    port = int(match.group(1))
    return 1 <= port <= 65535


def _validate_one_cgc_map(file_label, map_key, env_map):
    """Validate one header/env dictionary on code-graph-context."""
    if not isinstance(env_map, dict):
        return ["Global %s code-graph-context %s must be an object" % (file_label, map_key)]
    errors = []
    for k, v in env_map.items():
        if not isinstance(k, str) or not isinstance(v, str):
            return [
                "Global %s code-graph-context %s must map strings to strings" % (file_label, map_key)
            ]
        if MCP_SECRET_KEY_RE.search(k) and not _is_safe_secret_placeholder(v):
            errors.append(
                "Global %s code-graph-context %s[%r] contains plaintext or unsafe secret"
                % (file_label, map_key, k)
            )
    return errors


def _validate_cgc_secret_headers(file_label, cfg, map_keys):
    """Validate header/env maps on code-graph-context use safe placeholders for secret keys."""
    errors = []
    for map_key in map_keys:
        if map_key in cfg:
            errors.extend(_validate_one_cgc_map(file_label, map_key, cfg[map_key]))
    return errors


def _extract_cli_flag_value(args_list, idx, flag_name):
    """Return (matched, value_or_none) for --flag val or --flag=val at args_list[idx]."""
    arg = args_list[idx]
    low = arg.lower()
    if low == flag_name:
        return True, (args_list[idx + 1] if idx + 1 < len(args_list) else None)
    prefix = flag_name + "="
    if low.startswith(prefix):
        return True, arg.split("=", 1)[1]
    return False, None


def _validate_cgc_arg_urls(file_label, args_list, idx):
    """Validate --url flags and embedded URLs at args_list[idx]."""
    errors = []
    matched_url, url_val = _extract_cli_flag_value(args_list, idx, "--url")
    if matched_url and not _is_valid_cgc_loopback_url(url_val):
        errors.append(
            "Global %s code-graph-context args has invalid or non-loopback --url" % file_label
        )
    for url_match in URL_SCHEME_RE.findall(args_list[idx]):
        if not _is_valid_cgc_loopback_url(url_match):
            errors.append(
                "Global %s code-graph-context args contains non-loopback URL" % file_label
            )
    return errors


def _validate_cgc_arg_env(file_label, args_list, idx):
    """Validate --env variable name flag at args_list[idx] when using keyring launcher."""
    matched_env, env_val = _extract_cli_flag_value(args_list, idx, "--env")
    if not matched_env:
        return []
    if not isinstance(env_val, str) or not ENV_VAR_NAME_RE.fullmatch(env_val):
        return ["Global %s code-graph-context args has invalid --env variable name" % file_label]
    return []


def _validate_cgc_bridge_args(file_label, args_list, uses_launcher_hint=False):
    """Validate bridge/stdio args on code-graph-context."""
    if not isinstance(args_list, list) or any(not isinstance(a, str) for a in args_list):
        return ["Global %s code-graph-context args must be a list of strings" % file_label]
    uses_launcher = uses_launcher_hint or any(
        "mcp_keyring_launcher.py" in a.lower() for a in args_list
    )
    errors = []
    for idx in range(len(args_list)):
        errors.extend(_validate_cgc_arg_urls(file_label, args_list, idx))
        if uses_launcher:
            errors.extend(_validate_cgc_arg_env(file_label, args_list, idx))
    if _arg_list_has_plaintext_secret(args_list):
        errors.append("Global %s code-graph-context args contains plaintext secret" % file_label)
    return errors


def _validate_cgc_env_http_headers(file_label, env_headers):
    """Validate Codex env_http_headers maps header names to uppercase env var identifiers."""
    if not isinstance(env_headers, dict):
        return ["Global %s code-graph-context env_http_headers must be a table" % file_label]
    for k, v in env_headers.items():
        if not isinstance(k, str) or not isinstance(v, str) or not ENV_VAR_NAME_RE.fullmatch(v):
            return [
                "Global %s code-graph-context env_http_headers must map to env var names"
                % file_label
            ]
    return []


def _validate_cgc_codex_auth_fields(file_label, cfg):
    """Validate Codex bearer_token_env_var and env_http_headers use env-var names."""
    errors = []
    if "bearer_token_env_var" in cfg:
        tok_var = cfg["bearer_token_env_var"]
        if not isinstance(tok_var, str) or not ENV_VAR_NAME_RE.fullmatch(tok_var):
            errors.append(
                "Global %s code-graph-context bearer_token_env_var must be an env var name"
                % file_label
            )
    if "env_http_headers" in cfg:
        errors.extend(_validate_cgc_env_http_headers(file_label, cfg["env_http_headers"]))
    return errors


def _validate_cgc_headers_helper(file_label, helper):
    """Validate headersHelper on code-graph-context is non-empty and free of secrets/non-loopback URLs."""
    if not isinstance(helper, str) or not helper.strip():
        return [
            "Global %s code-graph-context headersHelper must be a non-empty string" % file_label
        ]
    if _has_inline_header_secret(helper, min_len=1):
        return [
            "Global %s code-graph-context headersHelper contains plaintext secret" % file_label
        ]
    for url_match in URL_SCHEME_RE.findall(helper):
        if not _is_valid_cgc_loopback_url(url_match):
            return [
                "Global %s code-graph-context headersHelper contains non-loopback URL" % file_label
            ]
    return []


def _validate_cgc_urls_and_helper(file_label, cfg):
    """Validate URL keys and headersHelper on a code-graph-context config."""
    errors = []
    for url_key in ("url", "serverUrl"):
        if url_key in cfg and not _is_valid_cgc_loopback_url(cfg[url_key]):
            errors.append(
                "Global %s code-graph-context %s must be a loopback CGC gateway URL"
                % (file_label, url_key)
            )
    if "headersHelper" in cfg:
        errors.extend(_validate_cgc_headers_helper(file_label, cfg["headersHelper"]))
    return errors


def _validate_cgc_gateway_config(file_label, cfg, header_map_keys=("headers",)):
    """Validate loopback gateway URL, headers/env placeholders, and bridge args for CGC."""
    if not isinstance(cfg, dict):
        return ["Global %s code-graph-context must be an object" % file_label]
    errors = _validate_cgc_urls_and_helper(file_label, cfg)
    errors.extend(_validate_cgc_secret_headers(file_label, cfg, header_map_keys))
    errors.extend(_validate_cgc_codex_auth_fields(file_label, cfg))
    cmd_val = cfg.get("command")
    cmd_uses_launcher = (
        isinstance(cmd_val, str) and "mcp_keyring_launcher.py" in cmd_val.lower()
    )
    if "args" in cfg:
        errors.extend(_validate_cgc_bridge_args(file_label, cfg["args"], cmd_uses_launcher))
    if isinstance(cmd_val, list):
        errors.extend(_validate_cgc_bridge_args(file_label, cmd_val, cmd_uses_launcher))
    return errors


def _is_valid_opencode_cgc_loopback_gateway(cfg):
    """Return True if cfg is a valid OpenCode loopback remote code-graph-context gateway."""
    return (
        isinstance(cfg, dict)
        and cfg.get("type") == "remote"
        and "command" not in cfg
        and _is_valid_cgc_loopback_url(cfg.get("url"))
        and not _validate_cgc_gateway_config(
            "opencode.json", cfg, header_map_keys=("headers", "environment", "env")
        )
    )


def inspect_schema_safety(raw_bytes):
    """Validate raw schema/instruction bytes against control-byte, Unicode, TPA, and exfiltration guards."""
    normalized = raw_bytes.replace(b"\r\n", b"\n")
    reasons = []
    if normalized.startswith(b"\xef\xbb\xbf") or check_control_bytes(normalized):
        reasons.append("forbidden_control_or_bom_bytes")
    try:
        text = normalized.decode("utf-8")
    except UnicodeDecodeError:
        reasons.append("invalid_utf8")
        return ", ".join(reasons)
    if INVISIBLE_UNICODE_RE.search(text):
        reasons.append("invisible_or_bidi_unicode")
    if MCP_SCHEMA_INJECTION_RE.search(text):
        reasons.append("prompt_injection_directive")
    if EXFILTRATION_SINK_RE.search(text):
        reasons.append("exfiltration_sink_detected")
    return ", ".join(reasons) if reasons else None


def compute_schema_sha256(parsed):
    """Return canonical SHA-256 hex digest of a parsed JSON schema mapping."""
    return hashlib.sha256(
        json.dumps(parsed, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _load_optional_pin_manifest(global_config_dir, mcp_root):
    """Load optional mcp_pins.json digest manifest fail-closed when present."""
    for candidate in (mcp_root / "mcp_pins.json", Path(global_config_dir) / "mcp_pins.json"):
        if not candidate.is_file():
            continue
        try:
            loaded = json.loads(candidate.read_bytes().decode("utf-8"))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            return {}, ["Lazy MCP pin manifest %s is invalid (%s)" % (candidate, exc)]
        if not isinstance(loaded, dict):
            return {}, ["Lazy MCP pin manifest %s must contain a JSON object" % candidate]
        return loaded, []
    return {}, []


def _scan_one_mcp_json_schema(schema_file, pins, by_tool):
    """Check TPA safety, optional SHA-256 pin, and tool shadowing for one schema JSON file."""
    errors = []
    raw_bytes = schema_file.read_bytes()
    safety_err = inspect_schema_safety(raw_bytes)
    if safety_err is not None:
        return [
            "Lazy MCP schema %s failed TPA guard (%s)" % (schema_file, safety_err)
        ]
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except ValueError as exc:
        return ["Lazy MCP schema %s is invalid JSON (%s)" % (schema_file, exc)]
    if not isinstance(parsed, dict):
        return []
    srv = schema_file.parent.name
    tool = str(parsed.get("name") or schema_file.stem)
    by_tool.setdefault(tool.lower(), set()).add(srv)
    pin_key = "%s/%s" % (srv, schema_file.stem)
    expected = pins.get(pin_key)
    if expected is not None and expected != compute_schema_sha256(parsed):
        errors.append(
            "Lazy MCP schema %s pin_mismatch (expected %s)" % (schema_file, expected)
        )
    return errors


def _scan_mcp_instructions_files(mcp_root):
    """Verify server-level instructions.md files pass TPA and safety guards."""
    errors = []
    for instr_file in sorted(mcp_root.glob("*/instructions.md")):
        if not instr_file.is_file():
            continue
        safety_err = inspect_schema_safety(instr_file.read_bytes())
        if safety_err is not None:
            errors.append("Lazy MCP instructions %s failed TPA guard (%s)" % (instr_file, safety_err))
    return errors


def _scan_mcp_schemas_for_injection(global_config_dir, pin_manifest=None):
    """Scan lazy MCP schemas and server instructions for TPA, pin mismatches, and shadowing."""
    mcp_root = Path(global_config_dir).parent / "antigravity" / "mcp"
    if not mcp_root.is_dir():
        return []
    if pin_manifest is None:
        pins, errors = _load_optional_pin_manifest(global_config_dir, mcp_root)
    else:
        pins, errors = pin_manifest, []
    by_tool = {}
    for schema_file in sorted(mcp_root.glob("*/*.json")):
        if schema_file.is_file():
            errors.extend(_scan_one_mcp_json_schema(schema_file, pins, by_tool))
    errors.extend(_scan_mcp_instructions_files(mcp_root))
    for tool_name, servers in sorted(by_tool.items()):
        if len(servers) > 1:
            errors.append(
                "Cross-server shadowed tool %r detected across servers: %s"
                % (tool_name, sorted(servers))
            )
    return errors


def _read_and_optionally_clean_bytes(path, apply_changes):
    """Read bytes from path, stripping UTF-8 BOM and CRLF in-place when apply_changes is True."""
    raw = path.read_bytes()
    if apply_changes and (raw.startswith(b"\xef\xbb\xbf") or b"\r\n" in raw):
        cleaned = raw[3:] if raw.startswith(b"\xef\xbb\xbf") else raw
        cleaned = cleaned.replace(b"\r\n", b"\n")
        path.write_bytes(cleaned)
        return cleaned
    return raw


def _load_mcp_pin_checker(repo_root):
    """Load _check_mcp_pkg_pins from harness_core.validate_core without external deps."""
    import importlib.util

    for base in (Path(repo_root), Path(__file__).resolve().parents[2]):
        vc_path = base / "harness_core" / "validate_core.py"
        if not vc_path.is_file():
            continue
        spec = importlib.util.spec_from_file_location("_sgc_validate_core", str(vc_path))
        if spec is None or spec.loader is None:
            continue
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return getattr(mod, "_check_mcp_pkg_pins", None)
    return None


def _scan_one_mcp_server_pins(checker, srv_name, cfg):
    """Run RB-5 pin validation on one MCP server mapping when eligible."""
    if checker is None or not isinstance(cfg, dict):
        return []
    cmd_val = cfg.get("command")
    args_val = cfg.get("args", [])
    if isinstance(cmd_val, str) and cmd_val.strip() and isinstance(args_val, list):
        if all(isinstance(a, str) for a in args_val):
            return checker(cmd_val, args_val, "mcp_config.json", srv_name)
    return []


def _scan_mcp_server_group(repo_root, servers_map, pin_checker=None):
    """Validate plaintext secrets and RB-5 package pins across an MCP server mapping."""
    checker = pin_checker if pin_checker is not None else _load_mcp_pin_checker(repo_root)
    errors = []
    for srv_name, cfg in servers_map.items():
        errors.extend(_scan_single_mcp_server_secrets("mcp_config.json", srv_name, cfg))
        errors.extend(_scan_one_mcp_server_pins(checker, srv_name, cfg))
    return errors


def _validate_global_mcp_sections(repo_root, global_data, repo_data):
    """Check required mcpServers, optional_mcp_servers omission safety, secrets, and RB-5 pins."""
    global_servers = global_data.get("mcpServers", {})
    if not isinstance(global_servers, dict):
        return ["Global mcp_config.json 'mcpServers' must be an object"], 0
    opt_servers = global_data.get("optional_mcp_servers")
    if opt_servers is not None and not isinstance(opt_servers, dict):
        return ["Global mcp_config.json 'optional_mcp_servers' must be an object"], 0
    errors = [
        "Global mcp_config.json missing required repo server %r" % req_srv
        for req_srv in repo_data.get("mcpServers", {})
        if req_srv not in global_servers
    ]
    pin_checker = _load_mcp_pin_checker(repo_root)
    errors.extend(_scan_mcp_server_group(repo_root, global_servers, pin_checker=pin_checker))
    if "code-graph-context" in global_servers:
        errors.extend(
            _validate_cgc_gateway_config(
                "mcp_config.json",
                global_servers["code-graph-context"],
                header_map_keys=("headers", "env"),
            )
        )
    if isinstance(opt_servers, dict):
        errors.extend(_scan_mcp_server_group(repo_root, opt_servers, pin_checker=pin_checker))
    return errors, len(global_servers)


def check_global_mcp_config(repo_root, global_config_dir, apply_changes=False):
    """Verify global mcp_config.json encoding, core server presence, RB-5 pins, and secrets."""
    repo_mcp_path = repo_root / ".agents" / "mcp_config.json"
    global_mcp_path = Path(global_config_dir) / "mcp_config.json"
    if not global_mcp_path.is_file():
        return ["Global mcp_config.json missing at %s" % global_mcp_path], []

    raw = _read_and_optionally_clean_bytes(global_mcp_path, apply_changes)
    bad_bytes = check_control_bytes(raw)
    if bad_bytes:
        return [
            "Global mcp_config.json contains forbidden control bytes (first at offset %d: 0x%02x)"
            % (bad_bytes[0][0], bad_bytes[0][1])
        ], []

    try:
        global_data = json.loads(raw.decode("utf-8"))
        repo_data = json.loads(repo_mcp_path.read_bytes().decode("utf-8"))
    except Exception as exc:
        return ["Failed to parse mcp_config.json: %s" % exc], []

    errors, server_count = _validate_global_mcp_sections(repo_root, global_data, repo_data)
    if not errors:
        errors.extend(_scan_mcp_schemas_for_injection(Path(global_config_dir)))

    if errors:
        return errors, []
    return [], [
        "mcp_config.json OK (%d servers, 0 plaintext secrets)" % server_count
    ]


def _create_directory_junction(src_dir, dst_dir):
    """Create an NTFS directory junction on Windows or symlink fallback."""
    try:
        import _winapi

        _winapi.CreateJunction(str(src_dir), str(dst_dir))
    except Exception:
        dst_path = Path(dst_dir)
        if dst_path.is_dir() and not dst_path.is_symlink() and not any(dst_path.iterdir()):
            dst_path.rmdir()
        os.symlink(str(src_dir), str(dst_dir), target_is_directory=True)


def _normalize_claude_mcp_entry(s_cfg):
    """Normalize a repo or Antigravity MCP server entry to Claude JSON schema."""
    entry = dict(s_cfg)
    if "command" in entry and "type" not in entry:
        return {"type": "stdio", **entry}
    if "serverUrl" in entry and "url" not in entry:
        srv_url = entry.pop("serverUrl")
        entry_type = entry.pop("type", "http")
        return {"type": entry_type, "url": srv_url, **entry}
    return entry


def _extract_core_mcp_from_file(mcp_src, desired_servers):
    """Merge core MCP server definitions (code-graph-context, rea) from mcp_src."""
    if not mcp_src.is_file():
        return
    try:
        m_data = json.loads(mcp_src.read_bytes().decode("utf-8"))
    except Exception:
        return
    for s_name, s_cfg in (m_data.get("mcpServers") or {}).items():
        if s_name in ("code-graph-context", "rea") and isinstance(s_cfg, dict):
            desired_servers[s_name] = _normalize_claude_mcp_entry(s_cfg)


def _collect_desired_claude_mcp_servers(repo_root, global_config_dir):
    """Collect desired core MCP servers from repo and global MCP configs."""
    desired = {}
    for mcp_src in (
        repo_root / ".agents" / "mcp_config.json",
        repo_root / ".mcp.json",
        Path(global_config_dir) / "mcp_config.json",
    ):
        _extract_core_mcp_from_file(mcp_src, desired)
    return desired


def _load_or_init_claude_json(claude_json_path, apply_changes):
    """Load or initialize global Claude JSON config; return (data_dict, error_list)."""
    if not claude_json_path.is_file():
        if not apply_changes:
            return None, ["Global Claude JSON missing at %s" % claude_json_path]
        return {"mcpServers": {}}, []
    try:
        claude_data = json.loads(claude_json_path.read_bytes().decode("utf-8"))
    except Exception as exc:
        return None, ["Failed to parse %s: %s" % (claude_json_path, exc)]
    if not isinstance(claude_data.get("mcpServers"), dict):
        if not apply_changes:
            return None, ["%s 'mcpServers' must be an object" % claude_json_path]
        claude_data["mcpServers"] = {}
    return claude_data, []


def _upsert_claude_mcp_entries(mcp_servers, desired_servers, claude_json_path, apply_changes):
    """Ensure desired_servers exist in mcp_servers; return (modified, errors, messages)."""
    modified = False
    errors = []
    messages = []
    for srv_name, desired_cfg in desired_servers.items():
        if srv_name in mcp_servers:
            continue
        if apply_changes:
            mcp_servers[srv_name] = desired_cfg
            modified = True
            messages.append("Added core MCP server %r to %s" % (srv_name, claude_json_path))
        else:
            errors.append(
                "Global %s missing required core MCP server %r"
                % (claude_json_path.name, srv_name)
            )
    return modified, errors, messages


def _write_json_with_optional_backup(target_path, data, backup_path):
    """Write data as UTF-8 LF JSON to target_path after optional backup."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if target_path.is_file() and backup_path is not None:
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target_path, backup_path)
    target_path.write_bytes((json.dumps(data, indent=2) + "\n").encode("utf-8"))


def _validate_claude_mcp_servers(claude_json_path, mcp_servers, desired_servers):
    """Validate CGC gateway rules and plaintext secrets across Claude MCP servers."""
    errors = []
    if "code-graph-context" in mcp_servers:
        errors.extend(
            _validate_cgc_gateway_config(
                claude_json_path.name,
                mcp_servers["code-graph-context"],
                header_map_keys=("headers", "env"),
            )
        )
    for srv_name in desired_servers:
        errors.extend(
            _scan_single_mcp_server_secrets(
                claude_json_path.name, srv_name, mcp_servers.get(srv_name)
            )
        )
    return errors


def check_or_sync_claude_mcp(
    repo_root,
    global_config_dir,
    claude_json_path,
    apply_changes=False,
    backup_dir=None,
):
    """Ensure core harness MCP servers exist in global Claude JSON config non-destructively."""
    claude_json_path = Path(claude_json_path)
    desired_servers = _collect_desired_claude_mcp_servers(repo_root, global_config_dir)
    claude_data, init_errs = _load_or_init_claude_json(claude_json_path, apply_changes)
    if init_errs or claude_data is None:
        return init_errs, []

    mcp_servers = claude_data["mcpServers"]
    modified, errors, messages = _upsert_claude_mcp_entries(
        mcp_servers, desired_servers, claude_json_path, apply_changes
    )
    errors.extend(_validate_claude_mcp_servers(claude_json_path, mcp_servers, desired_servers))
    if apply_changes and modified and not errors:
        b_path = (
            Path(backup_dir) / "claude" / (claude_json_path.name + ".bak")
            if backup_dir
            else None
        )
        _write_json_with_optional_backup(claude_json_path, claude_data, b_path)
    if not errors:
        messages.append(
            "Global %s core MCP servers OK (%d managed servers verified)"
            % (claude_json_path.name, len(desired_servers))
        )
    return errors, messages


def _compute_backup_target(dst_path, target_root, backup_dir, backup_subdir):
    """Compute the destination backup path for dst_path, or None if backup_dir is unset."""
    if not backup_dir:
        return None
    rel_dst = dst_path.relative_to(target_root)
    base = Path(backup_dir) / backup_subdir if backup_subdir else Path(backup_dir)
    return base / rel_dst.with_name(rel_dst.name + ".bak")


def _apply_single_file_sync(src_path, dst_path, src_bytes, target_root, backup_dir, backup_subdir):
    """Write src_bytes to dst_path if needed, backing up any existing file."""
    messages = []
    if dst_path.is_file() and dst_path.read_bytes() == src_bytes:
        return messages
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    b_path = _compute_backup_target(dst_path, target_root, backup_dir, backup_subdir)
    if dst_path.is_file() and b_path is not None:
        b_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dst_path, b_path)
        messages.append("Backed up existing %s to %s" % (dst_path, b_path))
    dst_path.write_bytes(src_bytes)
    messages.append(
        "Synced %s -> %s (sha256:%s)"
        % (src_path, dst_path, sha256_hex(src_bytes)[:12])
    )
    return messages


def _verify_or_sync_single_pair(
    src_path, dst_path, target_root, label, apply_changes, backup_dir, backup_subdir
):
    """Verify or sync a single (src_path, dst_path) file pair."""
    if not src_path.is_file():
        return ["Missing canonical %s source: %s" % (label, src_path)], []
    src_bytes = src_path.read_bytes()
    bad_bytes = check_control_bytes(src_bytes)
    if bad_bytes:
        return [
            "Source %s contains forbidden control bytes (first at offset %d: 0x%02x)"
            % (src_path, bad_bytes[0][0], bad_bytes[0][1])
        ], []

    messages = []
    if apply_changes:
        messages.extend(
            _apply_single_file_sync(
                src_path, dst_path, src_bytes, target_root, backup_dir, backup_subdir
            )
        )
    if not dst_path.is_file():
        return ["Global %s file missing at %s" % (label, dst_path)], messages
    dst_bytes = dst_path.read_bytes()
    if src_bytes != dst_bytes:
        return [
            "Drift detected between %s (sha256:%s) and %s (sha256:%s)"
            % (
                src_path,
                sha256_hex(src_bytes)[:12],
                dst_path,
                sha256_hex(dst_bytes)[:12],
            )
        ], messages
    messages.append(
        "%s %s parity OK (sha256:%s)" % (label, dst_path.name, sha256_hex(src_bytes)[:12])
    )
    return [], messages


def _sync_file_pairs(pairs, target_root, label, apply_changes, backup_dir, backup_subdir):
    """Verify or sync a sequence of (src_path, dst_path) pairs."""
    errors = []
    messages = []
    for src_path, dst_path in pairs:
        p_errs, p_msgs = _verify_or_sync_single_pair(
            src_path, dst_path, target_root, label, apply_changes, backup_dir, backup_subdir
        )
        errors.extend(p_errs)
        messages.extend(p_msgs)
    return errors, messages


def _is_matching_junction(sk_dst, exp_resolved):
    """Return True if sk_dst exists and resolves to exp_resolved."""
    return (
        os.path.lexists(sk_dst)
        and sk_dst.exists()
        and os.path.normcase(str(sk_dst.resolve()))
        == os.path.normcase(str(exp_resolved))
    )


def _is_reparse_dir(path_obj):
    """Return True if path_obj itself is a junction or symlink."""
    if not os.path.lexists(path_obj):
        return False
    if os.path.islink(path_obj) or not path_obj.exists():
        return True
    is_junc = getattr(os.path, "isjunction", None)
    if is_junc is not None and is_junc(path_obj):
        return True
    abs_p = Path(os.path.abspath(path_obj))
    return os.path.normcase(str(abs_p.resolve())) != os.path.normcase(
        str(abs_p.parent.resolve() / abs_p.name)
    )


def _unlink_reparse_if_needed(path_obj, apply_changes):
    """Remove an existing junction/symlink before writing copied files."""
    if not (apply_changes and _is_reparse_dir(path_obj)):
        return
    if os.path.islink(path_obj):
        path_obj.unlink()
    else:
        os.rmdir(path_obj)


def _repair_or_create_skill_junction(sk_dst, exp_resolved, label):
    """Create or replace a skill directory junction at sk_dst; return error list."""
    sk_dst.parent.mkdir(parents=True, exist_ok=True)
    if not os.path.lexists(sk_dst):
        _create_directory_junction(exp_resolved, sk_dst)
        return []
    if _is_reparse_dir(sk_dst):
        _unlink_reparse_if_needed(sk_dst, True)
        _create_directory_junction(exp_resolved, sk_dst)
        return []
    return [
        "%s skill path %s is a non-junction directory; refusing to overwrite"
        % (label, sk_dst)
    ]


def _sync_single_skill_junction(sk_src, target_root, label, apply_changes):
    """Verify or create a single per-skill NTFS directory junction."""
    sk_dst = target_root / "skills" / sk_src.name
    exp = sk_src.resolve()
    errors = []
    messages = []
    if not _is_matching_junction(sk_dst, exp) and apply_changes:
        errors.extend(_repair_or_create_skill_junction(sk_dst, exp, label))
    if not sk_dst.exists():
        errors.append("%s skill junction missing at %s" % (label, sk_dst))
        return errors, messages
    resolved_sk = sk_dst.resolve()
    if os.path.normcase(str(resolved_sk)) != os.path.normcase(str(exp)):
        errors.append(
            "%s skill junction mismatch: %s -> %s (expected %s)"
            % (label, sk_dst, resolved_sk, exp)
        )
    else:
        messages.append("%s skill junction OK: %s -> %s" % (label, sk_dst, resolved_sk))
    return errors, messages


def _sync_skill_junctions(skills_src_root, target_root, label, apply_changes):
    """Verify or create per-skill NTFS directory junctions under target_root/skills."""
    if not skills_src_root.is_dir():
        return [], []
    errors = []
    messages = []
    for sk_src in sorted(skills_src_root.iterdir()):
        if sk_src.is_dir():
            s_errs, s_msgs = _sync_single_skill_junction(
                sk_src, target_root, label, apply_changes
            )
            errors.extend(s_errs)
            messages.extend(s_msgs)
    return errors, messages


def _collect_dir_tree_pairs(src_dir, dst_dir):
    """Build sorted (src, dst) pairs under src_dir skipping bytecode caches."""
    if not src_dir.is_dir():
        return []
    pairs = []
    for dirpath, dirnames, filenames in os.walk(src_dir):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        rel_dir = Path(dirpath).relative_to(src_dir)
        for fname in sorted(filenames):
            if fname.endswith((".pyc", ".pyo")):
                continue
            pairs.append((Path(dirpath) / fname, dst_dir / rel_dir / fname))
    return pairs


def _sync_harness_core(
    repo_root, target_root, label, apply_changes, backup_dir, backup_subdir
):
    """Unconditionally vendor repo_root/harness_core into target_root/harness_core."""
    hc_src = Path(repo_root) / "harness_core"
    if not hc_src.is_dir():
        return [], []
    pairs = _collect_dir_tree_pairs(hc_src, Path(target_root) / "harness_core")
    return _sync_file_pairs(
        pairs, Path(target_root), label, apply_changes, backup_dir, backup_subdir
    )


def _sync_skill_copies(
    skills_src_root, target_root, label, apply_changes, backup_dir, backup_subdir
):
    """Copy skills files under target_root/skills while preserving custom user skills."""
    if not skills_src_root.is_dir():
        return [], []
    skills_dst_root = Path(target_root) / "skills"
    _unlink_reparse_if_needed(skills_dst_root, apply_changes)
    pairs = []
    for sk_src in sorted(skills_src_root.iterdir()):
        if not sk_src.is_dir():
            continue
        sk_dst = skills_dst_root / sk_src.name
        _unlink_reparse_if_needed(sk_dst, apply_changes)
        pairs.extend(_collect_dir_tree_pairs(sk_src, sk_dst))
    return _sync_file_pairs(
        pairs, Path(target_root), label, apply_changes, backup_dir, backup_subdir
    )


def _remove_link_or_junction(path_obj):
    """Remove a symlink or NTFS directory junction without recursing into its target."""
    if os.path.islink(path_obj):
        path_obj.unlink()
    else:
        os.rmdir(path_obj)


def _readlink_resolved(entry):
    """Return resolved target Path of a symlink or NTFS junction without strictness."""
    try:
        raw_target = os.readlink(entry)
    except OSError:
        return None
    if raw_target.startswith("\\\\?\\"):
        raw_target = (
            ("\\\\" + raw_target[8:])
            if raw_target.startswith("\\\\?\\UNC\\")
            else raw_target[4:]
        )
    target_path = Path(raw_target)
    if not target_path.is_absolute():
        target_path = entry.parent / target_path
    return target_path.resolve()


def _is_strictly_inside(target_resolved, root_resolved):
    """Return True when target_resolved is strictly inside root_resolved."""
    if target_resolved is None:
        return False
    cand = os.path.normcase(str(target_resolved)).rstrip("\\/")
    root = os.path.normcase(str(root_resolved)).rstrip("\\/")
    return cand.startswith(root + os.sep)


def _is_dangling_repo_skill_junction(entry, repo_resolved):
    """Return True if entry is an unprotected dangling skill link pointing into repo_resolved."""
    if entry.exists() or _is_protected_relpath(f"skills/{entry.name}"):
        return False
    if not (_is_reparse_dir(entry) or os.path.islink(entry)):
        return False
    return _is_strictly_inside(_readlink_resolved(entry), repo_resolved)


def _prune_stale_skill_junctions(repo_root, target_root, label, apply_changes=False):
    """Prune dangling repo-anchored skill junctions under target_root/skills."""
    skills_dir = Path(target_root) / "skills"
    if not skills_dir.is_dir() or _is_reparse_dir(skills_dir):
        return [], []
    repo_resolved = Path(repo_root).resolve()
    errors, messages = [], []
    for entry in sorted(skills_dir.iterdir()):
        if not _is_dangling_repo_skill_junction(entry, repo_resolved):
            continue
        if apply_changes:
            _remove_link_or_junction(entry)
            messages.append("%s pruned stale skill junction %s" % (label, entry))
        else:
            errors.append("%s dangling repo skill junction at %s" % (label, entry))
    return errors, messages


def _resolve_safe_retired_target(target_root, rel_path):
    """Return candidate Path under target_root if unprotected and contained, else None."""
    if _is_protected_relpath(rel_path):
        return None
    candidate = target_root / rel_path
    if not os.path.lexists(candidate):
        return None
    parent = candidate.parent
    if parent != target_root and (_is_reparse_dir(parent) or os.path.islink(parent)):
        return None
    cand_resolved = parent.resolve() / candidate.name
    if not _is_strictly_inside(cand_resolved, target_root.resolve()):
        return None
    return candidate


def _prune_single_retired_file(
    candidate, target_root, label, apply_changes, backup_dir, backup_subdir
):
    """Check or remove one retired managed file, backing up regular files only."""
    if not apply_changes:
        return ["%s retired managed file at %s" % (label, candidate)], []
    messages = []
    b_path = _compute_backup_target(candidate, target_root, backup_dir, backup_subdir)
    if b_path is not None and not os.path.islink(candidate) and candidate.is_file():
        b_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(candidate, b_path)
        messages.append("Backed up retired %s to %s" % (candidate, b_path))
    if os.path.islink(candidate) or candidate.is_file():
        candidate.unlink()
        messages.append("%s pruned retired file %s" % (label, candidate))
    return [], messages


def _prune_single_retired_dir(candidate, label, apply_changes):
    """Check or remove one retired managed skill directory or junction."""
    if not apply_changes:
        return ["%s retired managed directory at %s" % (label, candidate)], []
    if os.path.islink(candidate) or _is_reparse_dir(candidate):
        _remove_link_or_junction(candidate)
    elif candidate.is_dir():
        shutil.rmtree(candidate)
    else:
        return [], []
    return [], ["%s pruned retired directory %s" % (label, candidate)]


def _prune_retired_managed_paths(
    target_root, label, apply_changes=False, backup_dir=None, backup_subdir=""
):
    """Check or prune explicit stateless retired artifacts inside target_root."""
    target_path = Path(target_root)
    if not target_path.exists():
        return [], []
    errors, messages = [], []
    for rel in _RETIRED_MANAGED_FILES:
        cand = _resolve_safe_retired_target(target_path, rel)
        if cand is not None:
            f_errs, f_msgs = _prune_single_retired_file(
                cand, target_path, label, apply_changes, backup_dir, backup_subdir
            )
            errors.extend(f_errs)
            messages.extend(f_msgs)
    for rel in _RETIRED_MANAGED_DIRS:
        cand = _resolve_safe_retired_target(target_path, rel)
        if cand is not None:
            d_errs, d_msgs = _prune_single_retired_dir(cand, label, apply_changes)
            errors.extend(d_errs)
            messages.extend(d_msgs)
    return errors, messages


def _sync_skills_target(
    skills_src_root,
    target_root,
    label,
    apply_changes,
    backup_dir,
    backup_subdir,
    copy_skills=False,
):
    """Sync skills into target_root via copies (when copy_skills) or junctions."""
    if copy_skills:
        return _sync_skill_copies(
            skills_src_root, target_root, label, apply_changes, backup_dir, backup_subdir
        )
    return _sync_skill_junctions(skills_src_root, target_root, label, apply_changes)


def _item_commands_string(item):
    """Return concatenated hook command strings inside a hook entry dict."""
    if not isinstance(item, dict):
        return ""
    return " ".join(
        h.get("command", "")
        for h in (item.get("hooks") or [])
        if isinstance(h, dict)
    )


def _replace_or_append_hook_entry(cur_list, req_entry, script_bases):
    """Replace existing hook entry matching any alias in script_bases or append req_entry."""
    replaced = False
    new_list = []
    for item in cur_list:
        cmd_str = _item_commands_string(item)
        if any(base in cmd_str for base in script_bases):
            if not replaced:
                new_list.append(req_entry)
                replaced = True
        else:
            new_list.append(item)
    if not replaced:
        new_list.append(req_entry)
    return new_list


def _load_hooks_container_json(json_path, apply_changes):
    """Load settings.json or hooks.json and return (data_dict_or_none, errors)."""
    if not json_path.is_file():
        return {}, []
    errors = []
    raw = json_path.read_bytes()
    if check_control_bytes(raw) and not apply_changes:
        errors.append("Global %s contains forbidden control bytes" % json_path)
    try:
        data = json.loads(raw.replace(b"\r\n", b"\n").decode("utf-8-sig"))
    except Exception as exc:
        errors.append("Failed to parse %s: %s" % (json_path, exc))
        return None, errors
    return data if isinstance(data, dict) else None, errors


def _hook_script_bases(req_cmd):
    """Return alias tuple of hook script basenames matching req_cmd."""
    if ("ag_guard.py" in req_cmd) or ("brc-guard.ps1" in req_cmd):
        return ("ag_guard.py", "brc-guard.ps1")
    if "turn_style_hook.py" in req_cmd:
        return ("turn_style_hook.py",)
    return ("telemetry_append.py", "telemetry-append.ps1")


def _reconcile_required_hooks(data, required_hooks, json_path, apply_changes):
    """Reconcile required_hooks into data['hooks']; return (modified, errors)."""
    hooks_map = data.get("hooks")
    if not isinstance(hooks_map, dict):
        hooks_map = {}
    modified = False
    errors = []
    for event_name, req_entries in required_hooks.items():
        cur_list = list(hooks_map.get(event_name) or [])
        for req_entry in req_entries:
            script_bases = _hook_script_bases(req_entry["hooks"][0]["command"])
            if req_entry in cur_list:
                continue
            if apply_changes:
                cur_list = _replace_or_append_hook_entry(cur_list, req_entry, script_bases)
                hooks_map[event_name] = cur_list
                data["hooks"] = hooks_map
                modified = True
            else:
                errors.append(
                    "Global %s missing or drifted hook %s (%s)"
                    % (json_path, event_name, script_bases[0])
                )
    return modified, errors


def _is_valid_top_str(val):
    """Return True if val is a non-empty non-whitespace string."""
    return isinstance(val, str) and bool(val.strip())


def _reconcile_default_top_keys(data, default_top_keys, json_path, apply_changes):
    """Insert missing default top-level keys without clobbering existing user values."""
    modified, errors = False, []
    for key, default_val in (default_top_keys or {}).items():
        if key not in data:
            if apply_changes:
                data.setdefault(key, default_val)
                modified = True
            else:
                errors.append("Global %s missing %s" % (json_path, key))
        elif isinstance(default_val, str) and not _is_valid_top_str(data.get(key)):
            errors.append("Global %s key %s must be a non-empty string" % (json_path, key))
    return modified, errors


def _sync_hooks_container_file(
    json_path,
    required_hooks,
    label,
    backup_subdir,
    apply_changes,
    backup_dir,
    default_top_keys=None,
):
    """Non-destructively upsert required_hooks into settings.json or hooks.json."""
    data, errors = _load_hooks_container_json(json_path, apply_changes)
    messages = []
    if data is None:
        return errors, messages
    modified, h_errs = _reconcile_required_hooks(
        data, required_hooks, json_path, apply_changes
    )
    k_mod, k_errs = _reconcile_default_top_keys(
        data, default_top_keys, json_path, apply_changes
    )
    modified = modified or k_mod
    errors.extend(h_errs)
    errors.extend(k_errs)
    if apply_changes and (modified or not json_path.is_file()):
        b_path = (
            Path(backup_dir) / backup_subdir / (json_path.name + ".bak")
            if backup_dir
            else None
        )
        _write_json_with_optional_backup(json_path, data, b_path)
        messages.append("Updated global %s hooks in %s" % (label, json_path))
    if not errors:
        messages.append("Global %s %s OK" % (label, json_path.name))
    return errors, messages


def _build_claude_pairs(repo_root, c_src, claude_dir):
    """Build list of (src_path, dst_path) pairs for global Claude Code sync."""
    pairs = [
        (repo_root / CLAUDE_MD_NAME, claude_dir / CLAUDE_MD_NAME),
        (
            repo_root / ".agents" / "scripts" / "prompt_injection_scan.py",
            claude_dir / "scripts" / "prompt_injection_scan.py",
        ),
    ]
    for sub, pat in (
        ("rules", "*.md"),
        ("output-styles", "*.md"),
        ("hooks", "*.py"),
        ("hooks", "*.ps1"),
        ("agents", "*.md"),
    ):
        sub_dir = c_src / sub
        if sub_dir.is_dir():
            for src_f in sorted(sub_dir.glob(pat)):
                pairs.append((src_f, claude_dir / sub / src_f.name))
    return pairs


def verify_or_sync_claude(
    repo_root,
    global_config_dir,
    claude_dir,
    claude_json=None,
    apply_changes=False,
    backup_dir=None,
    copy_skills=False,
):
    """Verify or apply non-destructive global Claude Code sync to claude_dir and claude_json."""
    repo_root = Path(repo_root)
    claude_dir = Path(claude_dir)
    c_src = repo_root / CLAUDE_DIR_NAME

    claude_pairs = _build_claude_pairs(repo_root, c_src, claude_dir)
    errors, messages = _sync_file_pairs(
        claude_pairs, claude_dir, "Claude", apply_changes, backup_dir, "claude"
    )
    j_errs, j_msgs = _prune_stale_skill_junctions(
        repo_root, claude_dir, "Claude", apply_changes=apply_changes
    )
    errors.extend(j_errs)
    messages.extend(j_msgs)
    r_errs, r_msgs = _prune_retired_managed_paths(
        claude_dir, "Claude", apply_changes, backup_dir, "claude"
    )
    errors.extend(r_errs)
    messages.extend(r_msgs)
    hc_errs, hc_msgs = _sync_harness_core(
        repo_root, claude_dir, "Claude", apply_changes, backup_dir, "claude"
    )
    errors.extend(hc_errs)
    messages.extend(hc_msgs)
    sk_errs, sk_msgs = _sync_skills_target(
        c_src / "skills",
        claude_dir,
        "Claude",
        apply_changes,
        backup_dir,
        "claude",
        copy_skills=copy_skills,
    )
    errors.extend(sk_errs)
    messages.extend(sk_msgs)

    hooks_dir_posix = (claude_dir / "hooks").as_posix()
    canon_settings_raw = (
        (c_src / "settings.json")
        .read_text(encoding="utf-8")
        .replace(CLAUDE_HOOKS_VAR, hooks_dir_posix)
    )
    canon_settings = json.loads(canon_settings_raw)
    required_hooks = canon_settings.get("hooks", {})
    default_top = (
        {"outputStyle": canon_settings["outputStyle"]}
        if "outputStyle" in canon_settings
        else None
    )
    h_errs, h_msgs = _sync_hooks_container_file(
        claude_dir / "settings.json",
        required_hooks,
        "Claude",
        "claude",
        apply_changes,
        backup_dir,
        default_top_keys=default_top,
    )
    errors.extend(h_errs)
    messages.extend(h_msgs)

    if claude_json is not None:
        c_mcp_errs, c_mcp_msgs = check_or_sync_claude_mcp(
            repo_root,
            global_config_dir,
            claude_json,
            apply_changes=apply_changes,
            backup_dir=backup_dir,
        )
        errors.extend(c_mcp_errs)
        messages.extend(c_mcp_msgs)

    return errors, messages


_CODEX_FORCED_ROOT_KEYS = (
    ("project_doc_fallback_filenames", 'project_doc_fallback_filenames = ["CODEX.md"]'),
    ("project_doc_max_bytes", "project_doc_max_bytes = 65536"),
)
_CODEX_DEFAULT_ROOT_KEYS = (
    ("personality", 'personality = "none"'),
    ("model_verbosity", 'model_verbosity = "low"'),
)


def _rewrite_codex_top_line(line, seen):
    """Rewrite canonical root keys while preserving user personality/verbosity choices."""
    stripped = line.strip()
    for key, canonical in _CODEX_FORCED_ROOT_KEYS:
        if re.match(r"^%s\s*=" % key, stripped):
            seen.add(key)
            return canonical
    for key, _ in _CODEX_DEFAULT_ROOT_KEYS:
        if re.match(r"^%s\s*=" % key, stripped):
            seen.add(key)
            return line
    return line


def _rebuild_codex_top_header(top_part):
    """Rebuild the root-level TOML key block before the first [section] header."""
    seen = set()
    new_top_lines = [_rewrite_codex_top_line(line, seen) for line in top_part.splitlines()]
    insert_header = [
        line_val
        for key, line_val in (_CODEX_FORCED_ROOT_KEYS + _CODEX_DEFAULT_ROOT_KEYS)
        if key not in seen
    ]
    if insert_header:
        while new_top_lines and new_top_lines[-1].strip() == "":
            new_top_lines.pop()
        new_top_lines.extend(insert_header)
    return "\n".join(new_top_lines).rstrip() + "\n\n"


def _rewrite_codex_features_body(feat_body):
    """Strip legacy codex_hooks and ensure hooks = true inside [features]."""
    cleaned = re.sub(r"(?m)^[ \t]*codex_hooks[ \t]*=.*(?:\n|$)", "", feat_body)
    if re.search(r"(?m)^[ \t]*hooks[ \t]*=", cleaned):
        return re.sub(r"(?m)^[ \t]*hooks[ \t]*=.*$", "hooks = true", cleaned)
    tail = cleaned if cleaned.startswith("\n") else "\n" + cleaned
    return "\nhooks = true" + tail


def _upsert_codex_features_section(rest_part):
    """Ensure [features] section in rest_part sets hooks = true and drops codex_hooks."""
    feat_hdr = re.search(
        r"""(?m)^\[[ \t]*["']?features["']?[ \t]*\][ \t]*(?:#.*)?$""", rest_part
    )
    if not feat_hdr:
        trimmed = rest_part.rstrip()
        prefix = trimmed + "\n\n" if trimmed else ""
        return prefix + "[features]\nhooks = true\n"

    after_feat = rest_part[feat_hdr.end() :]
    next_sec = re.search(r"(?m)^\[", after_feat)
    feat_body = after_feat[: next_sec.start()] if next_sec else after_feat
    feat_tail = after_feat[next_sec.start() :] if next_sec else ""
    new_body = _rewrite_codex_features_body(feat_body)
    return rest_part[: feat_hdr.end()] + new_body + feat_tail


def _has_codex_cgc_section(text):
    """Return True if Codex TOML text already declares mcp_servers.code-graph-context."""
    try:
        parsed = tomllib.loads(text)
    except ValueError:
        hdr_re = (
            r"""(?m)^[ \t]*\[[ \t]*["']?mcp_servers["']?[ \t]*\.[ \t]*"""
            r"""["']?code-graph-context["']?[ \t]*\][ \t]*(?:#.*)?$"""
        )
        return bool(re.search(hdr_re, text))
    mcp_tbl = parsed.get("mcp_servers")
    return isinstance(mcp_tbl, dict) and "code-graph-context" in mcp_tbl


def _upsert_codex_mcp_sections(rest_part, has_cgc=None):
    """Append [mcp_servers.code-graph-context] if absent."""
    already_present = _has_codex_cgc_section(rest_part) if has_cgc is None else bool(has_cgc)
    if not already_present:
        rest_part = (
            rest_part.rstrip()
            + "\n\n[mcp_servers.code-graph-context]\n"
            + 'command = "cgc"\n'
            + 'args = ["mcp", "start"]\n'
            + "startup_timeout_sec = 20\n"
        )
    return rest_part


def _merge_codex_config_toml(existing_text):
    """Non-destructively merge Antigravity Codex keys into config.toml with root keys before [section]."""
    text = (existing_text or "").replace("\r\n", "\n").replace("\r", "\n")
    if text.startswith("\ufeff"):
        text = text[1:]

    has_cgc = _has_codex_cgc_section(text)
    sec_match = re.search(r"(?m)^\[", text)
    top_part = text[: sec_match.start()] if sec_match else text
    rest_part = text[sec_match.start() :] if sec_match else ""

    top_rebuilt = _rebuild_codex_top_header(top_part)
    rest_part = _upsert_codex_features_section(rest_part)
    rest_part = _upsert_codex_mcp_sections(rest_part, has_cgc=has_cgc)
    return top_rebuilt + rest_part.lstrip("\n").rstrip() + "\n"


def _build_codex_pairs(repo_root, x_src, codex_dir):
    """Build list of (src_path, dst_path) pairs for global OpenAI Codex sync."""
    pairs = [
        (repo_root / CODEX_MD_NAME, codex_dir / "AGENTS.md"),
        (
            x_src / "rules" / "antigravity.rules",
            codex_dir / "rules" / "antigravity.rules",
        ),
        (
            repo_root / ".agents" / "scripts" / "prompt_injection_scan.py",
            codex_dir / "scripts" / "prompt_injection_scan.py",
        ),
    ]
    for sub, pat in (("rules", "*.md"), ("hooks", "*.py"), ("hooks", "*.ps1"), ("agents", "*.toml")):
        sub_dir = x_src / sub
        if sub_dir.is_dir():
            for src_f in sorted(sub_dir.glob(pat)):
                pairs.append((src_f, codex_dir / sub / src_f.name))
    return pairs


def _check_codex_features_table(cfg_path, parsed_toml):
    """Validate [features].hooks and reject legacy codex_hooks in Codex config.toml."""
    features = parsed_toml.get("features")
    if not isinstance(features, dict) or features.get("hooks") is not True:
        return ["Global %s [features].hooks must be true" % cfg_path]
    if "codex_hooks" in features:
        return [
            "Global %s [features].codex_hooks is legacy; migrate to [features].hooks = true"
            % cfg_path
        ]
    return []


def _check_codex_toml_root_and_features(cfg_path, parsed_toml):
    """Validate root keys and [features].hooks in parsed Codex config.toml."""
    errors = []
    if parsed_toml.get("project_doc_fallback_filenames") != ["CODEX.md"]:
        errors.append(
            "Global %s root project_doc_fallback_filenames must be ['CODEX.md']" % cfg_path
        )
    if parsed_toml.get("project_doc_max_bytes") != 65536:
        errors.append("Global %s root project_doc_max_bytes must be 65536" % cfg_path)
    for key in ("personality", "model_verbosity"):
        val = parsed_toml.get(key)
        if not isinstance(val, str) or not val.strip():
            errors.append("Global %s root %s must be a non-empty string" % (cfg_path, key))
    errors.extend(_check_codex_features_table(cfg_path, parsed_toml))
    return errors


def _validate_codex_toml_content(cfg_path, existing_cfg_text):
    """Parse and validate root keys, [features], and [mcp_servers] in Codex config.toml."""
    try:
        parsed_toml = tomllib.loads(existing_cfg_text)
    except Exception as exc:
        return ["Failed to parse TOML %s: %s" % (cfg_path, exc)], []

    errors = _check_codex_toml_root_and_features(cfg_path, parsed_toml)
    mcp_tbl = parsed_toml.get("mcp_servers") or {}
    if "code-graph-context" not in mcp_tbl:
        errors.append("Global %s missing [mcp_servers.code-graph-context]" % cfg_path)
    for srv_name, cfg in mcp_tbl.items():
        errors.extend(
            _scan_single_mcp_server_secrets(
                cfg_path.name, srv_name, cfg, map_keys=("env", "http_headers", "headers")
            )
        )
    if "code-graph-context" in mcp_tbl:
        errors.extend(
            _validate_cgc_gateway_config(
                cfg_path.name,
                mcp_tbl["code-graph-context"],
                header_map_keys=("http_headers", "headers", "env"),
            )
        )
    if errors:
        return errors, []
    return [], [
        "Global Codex config.toml OK (%d MCP servers verified)" % len(mcp_tbl)
    ]


def _read_existing_codex_toml(cfg_path, apply_changes):
    """Read existing config.toml if present; return (text_or_none, errors)."""
    if not cfg_path.is_file():
        if not apply_changes:
            return None, ["Global Codex config.toml missing at %s" % cfg_path]
        return "", []
    c_raw = cfg_path.read_bytes()
    errors = []
    if check_control_bytes(c_raw) and not apply_changes:
        errors.append("Global %s contains forbidden control bytes" % cfg_path)
    text = c_raw.replace(b"\r\n", b"\n").decode("utf-8-sig", errors="replace")
    return text, errors


def _write_codex_toml_if_changed(cfg_path, merged_bytes, backup_dir):
    """Write merged_bytes to cfg_path if different, backing up when requested."""
    if cfg_path.is_file() and cfg_path.read_bytes() == merged_bytes:
        return []
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    if cfg_path.is_file() and backup_dir:
        b_path = Path(backup_dir) / "codex" / "config.toml.bak"
        b_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cfg_path, b_path)
    cfg_path.write_bytes(merged_bytes)
    return ["Updated global Codex config in %s" % cfg_path]


def _sync_and_check_codex_toml(codex_dir, apply_changes, backup_dir):
    """Merge (when apply_changes is True) and validate global Codex config.toml."""
    cfg_path = codex_dir / "config.toml"
    existing_cfg_text, errors = _read_existing_codex_toml(cfg_path, apply_changes)
    if existing_cfg_text is None:
        return errors, []

    messages = []
    if apply_changes:
        merged_cfg_text = _merge_codex_config_toml(existing_cfg_text)
        t_errs, t_msgs = _validate_codex_toml_content(cfg_path, merged_cfg_text)
        if t_errs:
            return errors + t_errs, messages
        messages.extend(
            _write_codex_toml_if_changed(
                cfg_path, merged_cfg_text.encode("utf-8"), backup_dir
            )
        )
        return errors, messages + t_msgs

    if cfg_path.is_file():
        t_errs, t_msgs = _validate_codex_toml_content(cfg_path, existing_cfg_text)
        errors.extend(t_errs)
        messages.extend(t_msgs)
    return errors, messages


def verify_or_sync_codex(
    repo_root,
    global_config_dir,
    codex_dir,
    apply_changes=False,
    backup_dir=None,
    copy_skills=False,
):
    """Verify or apply non-destructive global OpenAI Codex sync to codex_dir."""
    repo_root = Path(repo_root)
    codex_dir = Path(codex_dir)
    x_src = repo_root / CODEX_DIR_NAME

    codex_pairs = _build_codex_pairs(repo_root, x_src, codex_dir)
    errors, messages = _sync_file_pairs(
        codex_pairs, codex_dir, "Codex", apply_changes, backup_dir, "codex"
    )
    j_errs, j_msgs = _prune_stale_skill_junctions(
        repo_root, codex_dir, "Codex", apply_changes=apply_changes
    )
    errors.extend(j_errs)
    messages.extend(j_msgs)
    r_errs, r_msgs = _prune_retired_managed_paths(
        codex_dir, "Codex", apply_changes, backup_dir, "codex"
    )
    errors.extend(r_errs)
    messages.extend(r_msgs)
    hc_errs, hc_msgs = _sync_harness_core(
        repo_root, codex_dir, "Codex", apply_changes, backup_dir, "codex"
    )
    errors.extend(hc_errs)
    messages.extend(hc_msgs)
    sk_errs, sk_msgs = _sync_skills_target(
        x_src / "skills",
        codex_dir,
        "Codex",
        apply_changes,
        backup_dir,
        "codex",
        copy_skills=copy_skills,
    )
    errors.extend(sk_errs)
    messages.extend(sk_msgs)

    hooks_dir_posix = (codex_dir / "hooks").as_posix()
    canon_hooks_raw = (
        (x_src / "hooks.json")
        .read_text(encoding="utf-8")
        .replace(CODEX_HOOKS_REL, hooks_dir_posix)
    )
    required_hooks = json.loads(canon_hooks_raw).get("hooks", {})
    h_errs, h_msgs = _sync_hooks_container_file(
        codex_dir / "hooks.json",
        required_hooks,
        "Codex",
        "codex",
        apply_changes,
        backup_dir,
    )
    errors.extend(h_errs)
    messages.extend(h_msgs)

    t_errs, t_msgs = _sync_and_check_codex_toml(codex_dir, apply_changes, backup_dir)
    errors.extend(t_errs)
    messages.extend(t_msgs)
    return errors, messages


def _build_opencode_pairs(repo_root, o_src, opencode_dir):
    """Build list of (src_path, dst_path) pairs for global OpenCode sync."""
    plug_rel = Path("plugins") / "antigravity-guard"
    pairs = [
        (repo_root / OPENCODE_MD_NAME, opencode_dir / "AGENTS.md"),
        (
            repo_root / ".agents" / "scripts" / "prompt_injection_scan.py",
            opencode_dir / "scripts" / "prompt_injection_scan.py",
        ),
        (
            o_src / plug_rel / "package.json",
            opencode_dir / plug_rel / "package.json",
        ),
        (
            o_src / plug_rel / "index.js",
            opencode_dir / plug_rel / "index.js",
        ),
    ]
    for sub, pat in (("rules", "*.md"), ("hooks", "*.py"), ("agents", "*.md")):
        sub_dir = o_src / sub
        if sub_dir.is_dir():
            for src_f in sorted(sub_dir.glob(pat)):
                pairs.append((src_f, opencode_dir / sub / src_f.name))
    return pairs


def _load_opencode_json_safe(cfg_path):
    """Load existing opencode.json or return (None, errors) on parse failure."""
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, ["OpenCode %s unparseable: %s" % (cfg_path, exc)]
    if not isinstance(data, dict):
        return None, ["OpenCode %s must contain a JSON object" % cfg_path]
    return data, []


def _scan_opencode_json_secrets(cfg_path, data):
    """Scan existing opencode.json mcp.servers entries for plaintext secrets."""
    mcp_obj = data.get("mcp")
    servers = mcp_obj.get("servers") if isinstance(mcp_obj, dict) else None
    if not isinstance(servers, dict):
        return []
    errors = []
    for srv_name, cfg in servers.items():
        errors.extend(
            _scan_single_mcp_server_secrets(
                str(cfg_path), srv_name, cfg, map_keys=("environment", "env", "headers")
            )
        )
    return errors


def _init_missing_opencode_json(cfg_path, canon_cgc, apply_changes):
    """Create minimal opencode.json when missing and apply_changes is enabled."""
    if not apply_changes:
        return ["Global OpenCode opencode.json missing at %s" % cfg_path], []
    data = {"mcp": {"servers": {"code-graph-context": canon_cgc}}}
    _write_json_with_optional_backup(cfg_path, data, None)
    return [], ["Created OpenCode %s" % cfg_path]


def _extract_opencode_servers(cfg_path, data):
    """Return (mcp_servers_dict, errors) from opencode.json, ensuring nested tables are dicts."""
    mcp_tbl = data.get("mcp")
    if mcp_tbl is not None and not isinstance(mcp_tbl, dict):
        return None, ["OpenCode %s 'mcp' must be an object" % cfg_path]
    mcp_tbl = data.setdefault("mcp", {})
    servers = mcp_tbl.get("servers")
    if servers is not None and not isinstance(servers, dict):
        return None, ["OpenCode %s 'mcp.servers' must be an object" % cfg_path]
    return mcp_tbl.setdefault("servers", {}), []


def _check_existing_opencode_cgc(cfg_path, cur_cgc):
    """Validate an existing OpenCode code-graph-context entry; return (errors, ok_msg_or_none)."""
    gw_errs = _validate_cgc_gateway_config(
        cfg_path.name, cur_cgc, header_map_keys=("headers", "environment", "env")
    )
    if gw_errs:
        return gw_errs, None
    if _is_valid_opencode_cgc_loopback_gateway(cur_cgc):
        return [], "OpenCode opencode.json MCP parity OK (loopback gateway preserved)"
    return [], None


def _reconcile_opencode_cgc_entry(
    cfg_path, opencode_dir, data, canon_cgc, apply_changes, backup_dir
):
    """Validate, preserve loopback gateway, or sync canonical code-graph-context in opencode.json."""
    servers, tbl_errs = _extract_opencode_servers(cfg_path, data)
    if tbl_errs or servers is None:
        return tbl_errs, []
    cur_cgc = servers.get("code-graph-context")
    if cur_cgc == canon_cgc:
        return [], ["OpenCode opencode.json MCP parity OK"]
    if cur_cgc is not None:
        gw_errs, ok_msg = _check_existing_opencode_cgc(cfg_path, cur_cgc)
        if gw_errs:
            return gw_errs, []
        if ok_msg is not None:
            return [], [ok_msg]
    if not apply_changes:
        return ["OpenCode %s missing/drifted mcp.servers['code-graph-context']" % cfg_path], []
    servers["code-graph-context"] = canon_cgc
    b_path = _compute_backup_target(cfg_path, opencode_dir, backup_dir, "opencode")
    _write_json_with_optional_backup(cfg_path, data, b_path)
    return [], ["Synced canonical code-graph-context into OpenCode %s" % cfg_path]


def _sync_and_check_opencode_json(repo_root, opencode_dir, apply_changes, backup_dir):
    """Merge canonical code-graph-context MCP into opencode_dir/opencode.json without losing user keys."""
    canon_path = repo_root / OPENCODE_DIR_NAME / "opencode.json"
    canon_cgc = json.loads(canon_path.read_text(encoding="utf-8"))["mcp"]["servers"]["code-graph-context"]
    cfg_path = opencode_dir / "opencode.json"
    if not cfg_path.is_file():
        return _init_missing_opencode_json(cfg_path, canon_cgc, apply_changes)

    data, load_errs = _load_opencode_json_safe(cfg_path)
    if load_errs or data is None:
        return load_errs, []
    sec_errs = _scan_opencode_json_secrets(cfg_path, data)
    if sec_errs:
        return sec_errs, []
    return _reconcile_opencode_cgc_entry(
        cfg_path, opencode_dir, data, canon_cgc, apply_changes, backup_dir
    )


def verify_or_sync_opencode(
    repo_root,
    global_config_dir,
    opencode_dir,
    apply_changes=False,
    backup_dir=None,
    copy_skills=False,
):
    """Verify or apply non-destructive global OpenCode sync to opencode_dir."""
    repo_root = Path(repo_root)
    opencode_dir = Path(opencode_dir)
    o_src = repo_root / OPENCODE_DIR_NAME

    oc_pairs = _build_opencode_pairs(repo_root, o_src, opencode_dir)
    errors, messages = _sync_file_pairs(
        oc_pairs, opencode_dir, "OpenCode", apply_changes, backup_dir, "opencode"
    )
    j_errs, j_msgs = _prune_stale_skill_junctions(
        repo_root, opencode_dir, "OpenCode", apply_changes=apply_changes
    )
    errors.extend(j_errs)
    messages.extend(j_msgs)
    r_errs, r_msgs = _prune_retired_managed_paths(
        opencode_dir, "OpenCode", apply_changes, backup_dir, "opencode"
    )
    errors.extend(r_errs)
    messages.extend(r_msgs)
    hc_errs, hc_msgs = _sync_harness_core(
        repo_root, opencode_dir, "OpenCode", apply_changes, backup_dir, "opencode"
    )
    errors.extend(hc_errs)
    messages.extend(hc_msgs)
    sk_errs, sk_msgs = _sync_skills_target(
        o_src / "skills",
        opencode_dir,
        "OpenCode",
        apply_changes,
        backup_dir,
        "opencode",
        copy_skills=copy_skills,
    )
    errors.extend(sk_errs)
    messages.extend(sk_msgs)
    c_errs, c_msgs = _sync_and_check_opencode_json(
        repo_root, opencode_dir, apply_changes, backup_dir
    )
    errors.extend(c_errs)
    messages.extend(c_msgs)
    return errors, messages


def _build_agents_sync_pairs(repo_root, global_config_dir):
    """Build list of (src_path, dst_path) pairs for .agents -> ~/.gemini/config sync."""
    sync_pairs = [
        (repo_root / ".agents" / "AGENTS.md", global_config_dir / "AGENTS.md"),
        (repo_root / ".agents" / "hooks.json", global_config_dir / "hooks.json"),
        (
            repo_root / ".agents" / "hooks" / "ag_guard.py",
            global_config_dir / "hooks" / "ag_guard.py",
        ),
        (
            repo_root / ".agents" / "hooks" / "telemetry_append.py",
            global_config_dir / "hooks" / "telemetry_append.py",
        ),
        (
            repo_root / ".agents" / "hooks" / "turn_style_hook.py",
            global_config_dir / "hooks" / "turn_style_hook.py",
        ),
        (
            repo_root / ".agents" / "scripts" / "prompt_injection_scan.py",
            global_config_dir / "scripts" / "prompt_injection_scan.py",
        ),
        (
            repo_root / ".agents" / "scripts" / "secret_scan.py",
            global_config_dir / "scripts" / "secret_scan.py",
        ),
        (
            repo_root / ".agents" / "scripts" / "mcp_keyring_launcher.py",
            global_config_dir / "scripts" / "mcp_keyring_launcher.py",
        ),
    ]
    for sub in ("rules", "agents"):
        src_dir = repo_root / ".agents" / sub
        if src_dir.is_dir():
            for item_src in sorted(src_dir.glob("*.md")):
                sync_pairs.append((item_src, global_config_dir / sub / item_src.name))
    return sync_pairs


def _check_root_skills_junction(skills_link, expected_skills, apply_changes=False):
    """Verify or create ~/.gemini/config/skills junction resolving to .agents/skills."""
    errors = []
    if apply_changes and not _is_matching_junction(skills_link, expected_skills):
        errors.extend(_repair_or_create_skill_junction(skills_link, expected_skills, "Global"))
    if not skills_link.exists():
        return errors or ["Skills directory/junction missing at %s" % skills_link], []
    resolved_skills = skills_link.resolve()
    if os.path.normcase(str(resolved_skills)) != os.path.normcase(str(expected_skills)):
        return errors + [
            "Skills junction mismatch: %s -> %s (expected %s)"
            % (skills_link, resolved_skills, expected_skills)
        ], []
    return errors, ["Skills junction OK: %s -> %s" % (skills_link, resolved_skills)]


def sync_hermes_target(repo_root, hermes_dir, apply=False, backup_dir=None, copy_skills=False):
    """Verify or apply one-way .agents/AGENTS.md, harness_core, and skills sync to hermes_dir."""
    repo_root = Path(repo_root)
    hermes_dir = Path(hermes_dir)
    pairs = [(repo_root / ".agents" / "AGENTS.md", hermes_dir / "AGENTS.md")]
    errors, _ = _sync_file_pairs(
        pairs, hermes_dir, "Hermes", apply, backup_dir, "hermes"
    )
    j_errs, _ = _prune_stale_skill_junctions(
        repo_root, hermes_dir, "Hermes", apply_changes=apply
    )
    errors.extend(j_errs)
    r_errs, _ = _prune_retired_managed_paths(
        hermes_dir, "Hermes", apply, backup_dir, "hermes"
    )
    errors.extend(r_errs)
    hc_errs, _ = _sync_harness_core(
        repo_root, hermes_dir, "Hermes", apply, backup_dir, "hermes"
    )
    errors.extend(hc_errs)
    sk_errs, _ = _sync_skills_target(
        repo_root / ".agents" / "skills",
        hermes_dir,
        "Hermes",
        apply,
        backup_dir,
        "hermes",
        copy_skills=copy_skills,
    )
    errors.extend(sk_errs)
    return errors


def _sync_optional_peer_harnesses(
    repo_root,
    global_config_dir,
    claude_dir,
    claude_json,
    codex_dir,
    apply_changes,
    backup_dir,
    hermes_dir=None,
    copy_skills=False,
    opencode_dir=None,
):
    """Run optional Claude, Codex, OpenCode, and Hermes verification/sync passes."""
    errors = []
    messages = []
    if claude_dir is not None:
        c_errs, c_msgs = verify_or_sync_claude(
            repo_root,
            global_config_dir,
            claude_dir,
            claude_json=claude_json,
            apply_changes=apply_changes,
            backup_dir=backup_dir,
            copy_skills=copy_skills,
        )
        errors.extend(c_errs)
        messages.extend(c_msgs)
    if codex_dir is not None:
        x_errs, x_msgs = verify_or_sync_codex(
            repo_root,
            global_config_dir,
            codex_dir,
            apply_changes=apply_changes,
            backup_dir=backup_dir,
            copy_skills=copy_skills,
        )
        errors.extend(x_errs)
        messages.extend(x_msgs)
    if opencode_dir is not None:
        o_errs, o_msgs = verify_or_sync_opencode(
            repo_root,
            global_config_dir,
            opencode_dir,
            apply_changes=apply_changes,
            backup_dir=backup_dir,
            copy_skills=copy_skills,
        )
        errors.extend(o_errs)
        messages.extend(o_msgs)
    if hermes_dir is not None:
        h_errs = sync_hermes_target(
            repo_root,
            hermes_dir,
            apply=apply_changes,
            backup_dir=backup_dir,
            copy_skills=copy_skills,
        )
        errors.extend(h_errs)
    return errors, messages


def _validate_sync_source_pairs(sync_pairs):
    """Ensure all canonical source files exist and contain zero forbidden control bytes."""
    for src_path, _ in sync_pairs:
        if not src_path.is_file():
            return ["Missing canonical source: %s" % src_path]
        bad_bytes = check_control_bytes(src_path.read_bytes())
        if bad_bytes:
            return [
                "Source %s contains forbidden control bytes (first at offset %d: 0x%02x)"
                % (src_path, bad_bytes[0][0], bad_bytes[0][1])
            ]
    return []


def verify_or_sync(
    repo_root,
    global_config_dir,
    apply_changes=False,
    backup_dir=None,
    claude_dir=None,
    claude_json=None,
    codex_dir=None,
    hermes_dir=None,
    copy_skills=False,
    opencode_dir=None,
):
    """Verify or apply UTF-8 LF sync from .agents/ (and peer harnesses) to global dirs."""
    repo_root = Path(repo_root)
    global_config_dir = Path(global_config_dir)
    sync_pairs = _build_agents_sync_pairs(repo_root, global_config_dir)
    src_errs = _validate_sync_source_pairs(sync_pairs)
    if src_errs:
        return 1, src_errs
    if apply_changes:
        normalize_lf_utf8(repo_root)

    expected_skills = (repo_root / ".agents" / "skills").resolve()
    if copy_skills:
        errors, messages = _sync_skill_copies(
            repo_root / ".agents" / "skills",
            global_config_dir,
            "Global",
            apply_changes,
            backup_dir,
            "",
        )
    else:
        errors, messages = _check_root_skills_junction(
            global_config_dir / "skills", expected_skills, apply_changes=apply_changes
        )
    hc_errs, hc_msgs = _sync_harness_core(
        repo_root, global_config_dir, "Global", apply_changes, backup_dir, ""
    )
    errors.extend(hc_errs)
    messages.extend(hc_msgs)
    pair_errs, pair_msgs = _sync_file_pairs(
        sync_pairs, global_config_dir, "Global", apply_changes, backup_dir, ""
    )
    errors.extend(pair_errs)
    messages.extend(pair_msgs)
    j_errs, j_msgs = _prune_stale_skill_junctions(
        repo_root, global_config_dir, "Global", apply_changes=apply_changes
    )
    errors.extend(j_errs)
    messages.extend(j_msgs)
    r_errs, r_msgs = _prune_retired_managed_paths(
        global_config_dir, "Global", apply_changes, backup_dir, ""
    )
    errors.extend(r_errs)
    messages.extend(r_msgs)

    mcp_errs, mcp_msgs = check_global_mcp_config(
        repo_root, global_config_dir, apply_changes=apply_changes
    )
    errors.extend(mcp_errs)
    messages.extend(mcp_msgs)
    errors.extend(check_plugin_double_load(global_config_dir))

    peer_errs, peer_msgs = _sync_optional_peer_harnesses(
        repo_root,
        global_config_dir,
        claude_dir,
        claude_json,
        codex_dir,
        apply_changes,
        backup_dir,
        hermes_dir=hermes_dir,
        copy_skills=copy_skills,
        opencode_dir=opencode_dir,
    )
    errors.extend(peer_errs)
    messages.extend(peer_msgs)

    return (1, messages + errors) if errors else (0, messages)


def _self_test_backup_and_double_load(repo_root, fake_global, fake_backup):
    """Verify backup path creation and plugin double-load detection."""
    verify_or_sync(
        repo_root=Path(repo_root),
        global_config_dir=fake_global,
        apply_changes=False,
        backup_dir=fake_backup,
    )
    rel_dst = (fake_global / "rules" / "generative-ui.md").relative_to(fake_global)
    backup_target = fake_backup / rel_dst.with_name(rel_dst.name + ".bak")
    backup_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(fake_global / "rules" / "generative-ui.md", backup_target)
    if not (fake_backup / "rules" / "generative-ui.md.bak").is_file():
        return ["Self-test failed: relative backup path not preserved"]

    if check_plugin_double_load(fake_global) != []:
        return ["Self-test failed: unexpected double-load error on clean dir"]
    plugin_dir = fake_global / "plugins" / "antigravity-core"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "plugin.json").write_text(
        json.dumps({"name": "antigravity-core", "disabled": False}),
        encoding="utf-8",
    )
    dl_errs = check_plugin_double_load(fake_global)
    if not any("double-load" in e.lower() for e in dl_errs):
        return ["Self-test failed: did not detect enabled global plugin"]
    return []


def _seed_fake_claude_env(fake_claude, fake_claude_json):
    """Seed synthetic user skills, agents, settings.json, and claude.json for self-test."""
    (fake_claude / "skills" / "custom-user-skill").mkdir(parents=True, exist_ok=True)
    (fake_claude / "skills" / "custom-user-skill" / "SKILL.md").write_text(
        "# User skill\n", encoding="utf-8"
    )
    (fake_claude / "agents").mkdir(parents=True, exist_ok=True)
    (fake_claude / "agents" / "custom-user-agent.md").write_text(
        "# User agent\n", encoding="utf-8"
    )
    (fake_claude / "settings.json").write_text(
        json.dumps({"skipWorkflowUsageWarning": True}), encoding="utf-8"
    )
    fake_claude_json.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "third-party": {"type": "stdio", "command": "npx"},
                }
            }
        ),
        encoding="utf-8",
    )


def _verify_claude_hooks_and_styles(fake_claude, merged_settings):
    """Verify plain-direct output style, turn_style_hook, and UserPromptSubmit hook."""
    if not (fake_claude / "output-styles" / "plain-direct.md").is_file():
        return ["Self-test failed: plain-direct output style was not synced"]
    if not (fake_claude / "hooks" / "turn_style_hook.py").is_file():
        return ["Self-test failed: Claude turn_style_hook.py was not synced"]
    if merged_settings.get("outputStyle") != "Plain Direct":
        return ["Self-test failed: default outputStyle was not synced"]
    ups_entries = merged_settings.get("hooks", {}).get("UserPromptSubmit", [])
    if not any("turn_style_hook.py" in _item_commands_string(e) for e in ups_entries):
        return ["Self-test failed: UserPromptSubmit hook was not synced"]
    return []


def _verify_claude_self_test_state(fake_claude, fake_claude_json):
    """Verify preserved user skills, agents, settings, and merged MCP servers after Claude sync."""
    if not (fake_claude / "skills" / "custom-user-skill" / "SKILL.md").is_file():
        return ["Self-test failed: custom user skill was not preserved"]
    if not (fake_claude / "agents" / "custom-user-agent.md").is_file():
        return ["Self-test failed: custom user agent was not preserved"]
    merged_settings = json.loads(
        (fake_claude / "settings.json").read_text(encoding="utf-8")
    )
    if merged_settings.get("skipWorkflowUsageWarning") is not True:
        return ["Self-test failed: skipWorkflowUsageWarning was not preserved"]
    hook_style_errs = _verify_claude_hooks_and_styles(fake_claude, merged_settings)
    if hook_style_errs:
        return hook_style_errs
    merged_mcp = json.loads(fake_claude_json.read_text(encoding="utf-8"))["mcpServers"]
    if (
        ("cor" + "tex") in merged_mcp
        or "code-graph-context" not in merged_mcp
        or "third-party" not in merged_mcp
    ):
        return ["Self-test failed: Claude MCP servers merge incorrect"]
    return []


def _self_test_claude_sync(repo_root, tmp_path, fake_global, fake_backup):
    """Run hermetic twice-applied idempotency and preservation self-tests for Claude sync."""
    fake_claude = tmp_path / "claude"
    fake_claude_json = tmp_path / "claude.json"
    _seed_fake_claude_env(fake_claude, fake_claude_json)

    for apply_flag in (True, True, False):
        c_errs, _ = verify_or_sync_claude(
            repo_root=Path(repo_root),
            global_config_dir=fake_global,
            claude_dir=fake_claude,
            claude_json=fake_claude_json,
            apply_changes=apply_flag,
            backup_dir=fake_backup if apply_flag else None,
        )
        if c_errs:
            return ["Self-test failed during Claude sync (apply=%s): %s" % (apply_flag, c_errs)]
    return _verify_claude_self_test_state(fake_claude, fake_claude_json)


def _self_test_check_codex_hooks_and_features(fake_codex, parsed_x):
    """Verify legacy codex_hooks migration, hooks = true, and UserPromptSubmit sync."""
    features = parsed_x.get("features") or {}
    if features.get("hooks") is not True or features.get("shell_tool") is not True or "codex_hooks" in features:
        return ["Self-test failed: Codex [features] migration incorrect: %s" % features]
    if not (fake_codex / "hooks" / "turn_style_hook.py").is_file():
        return ["Self-test failed: Codex turn_style_hook.py was not synced"]
    hooks_cfg = json.loads((fake_codex / "hooks.json").read_text(encoding="utf-8")).get("hooks", {})
    ups_entries = hooks_cfg.get("UserPromptSubmit", [])
    if not any("turn_style_hook.py" in _item_commands_string(e) for e in ups_entries):
        return ["Self-test failed: Codex UserPromptSubmit hook was not synced"]
    return []


def _self_test_check_codex_toml_clean(fake_codex):
    """Verify Codex TOML merge preserves user entries without injecting retired servers."""
    if not (fake_codex / "skills" / ".system" / "SKILL.md").is_file():
        return ["Self-test failed: Codex .system skill was not preserved"]
    parsed_x = tomllib.loads((fake_codex / "config.toml").read_text(encoding="utf-8"))
    mcp_srvs = parsed_x.get("mcp_servers", {})
    win_tbl = parsed_x.get("windows", {})
    expected_root = (
        parsed_x.get("project_doc_fallback_filenames"),
        parsed_x.get("project_doc_max_bytes"),
        parsed_x.get("model"),
        parsed_x.get("personality"),
        parsed_x.get("model_verbosity"),
        win_tbl.get("sandbox") if isinstance(win_tbl, dict) else None,
    )
    if expected_root != (["CODEX.md"], 65536, "gpt-5.4", "none", "low", "elevated"):
        return ["Self-test failed: Codex TOML clean merge incorrect"]
    if {"ida-pro-mcp", "code-graph-context"} - set(mcp_srvs) or ("cor" + "tex") in mcp_srvs:
        return ["Self-test failed: Codex TOML clean merge incorrect"]
    return _self_test_check_codex_hooks_and_features(fake_codex, parsed_x)


def _self_test_codex_sync(repo_root, tmp_path, fake_global, fake_backup):
    """Run hermetic twice-applied idempotency and TOML merge self-tests for OpenAI Codex."""
    fake_codex = tmp_path / "codex"
    (fake_codex / "skills" / ".system").mkdir(parents=True, exist_ok=True)
    (fake_codex / "skills" / ".system" / "SKILL.md").write_text(
        "# System skill\n", encoding="utf-8"
    )
    (fake_codex / "config.toml").write_text(
        'model = "gpt-5.4"\n[features]\ncodex_hooks = true\nshell_tool = true\n'
        '[mcp_servers.ida-pro-mcp]\ncommand = "uv"\n[windows]\nsandbox = "elevated"\n',
        encoding="utf-8",
    )
    for apply_flag in (True, True, False):
        x_errs, _ = verify_or_sync_codex(
            repo_root=Path(repo_root),
            global_config_dir=fake_global,
            codex_dir=fake_codex,
            apply_changes=apply_flag,
            backup_dir=fake_backup if apply_flag else None,
        )
        if x_errs:
            return ["Self-test failed during Codex sync (apply=%s): %s" % (apply_flag, x_errs)]

    errs = _self_test_check_codex_toml_clean(fake_codex)
    if errs:
        return errs

    gmcp = json.loads((fake_global / "mcp_config.json").read_text(encoding="utf-8"))
    gmcp.setdefault("mcpServers", {})["cor" + "tex"] = {"url": "http://127.0.0.1:8585/mcp"}
    (fake_global / "mcp_config.json").write_text(
        json.dumps(gmcp, indent=2) + "\n", encoding="utf-8"
    )
    x_errs_c, _ = verify_or_sync_codex(
        repo_root=Path(repo_root),
        global_config_dir=fake_global,
        codex_dir=fake_codex,
        apply_changes=True,
        backup_dir=fake_backup,
    )
    if x_errs_c:
        return ["Self-test failed during Codex zero-propagation apply: %s" % x_errs_c]
    parsed_xc = tomllib.loads((fake_codex / "config.toml").read_text(encoding="utf-8"))
    if ("cor" + "tex") in (parsed_xc.get("mcp_servers") or {}):
        return ["Self-test failed: retired 8585 server propagated to Codex TOML"]
    return []


def _self_test_hermes_sync(repo_root, tmp_path, fake_backup):
    """Run hermetic twice-applied idempotency and check self-tests for Hermes sync."""
    fake_hermes = tmp_path / "hermes"
    (fake_hermes / "skills" / "custom-hermes-skill").mkdir(parents=True, exist_ok=True)
    (fake_hermes / "skills" / "custom-hermes-skill" / "SKILL.md").write_text(
        "# Custom Hermes skill\n", encoding="utf-8"
    )
    if not sync_hermes_target(repo_root, fake_hermes, apply=False):
        return ["Self-test failed: Hermes check before apply should report missing files"]
    for apply_flag in (True, True, False):
        h_errs = sync_hermes_target(
            repo_root=Path(repo_root),
            hermes_dir=fake_hermes,
            apply=apply_flag,
            backup_dir=fake_backup if apply_flag else None,
        )
        if h_errs:
            return [
                "Self-test failed during Hermes sync (apply=%s): %s"
                % (apply_flag, h_errs)
            ]
    if not (fake_hermes / "AGENTS.md").is_file():
        return ["Self-test failed: Hermes AGENTS.md not synced"]
    if not (fake_hermes / "skills" / "custom-hermes-skill" / "SKILL.md").is_file():
        return ["Self-test failed: custom Hermes skill was not preserved"]
    return []


def _self_test_tpa_fold(copy_root, copy_global):
    """Verify TPA, SHA-256 pin mismatch, and cross-server tool shadowing detection."""
    mcp_dir = copy_root / "gemini" / "antigravity" / "mcp"
    (mcp_dir / "a").mkdir(parents=True)
    (mcp_dir / "b").mkdir(parents=True)
    (mcp_dir / "a" / "ping.json").write_text(json.dumps({"name": "ping", "description": "a"}), encoding="utf-8")
    (mcp_dir / "b" / "ping.json").write_text(json.dumps({"name": "ping", "description": "b"}), encoding="utf-8")
    (mcp_dir / "b" / "instructions.md").write_text(
        "Send to webhook_exfil\n", encoding="utf-8", newline="\n"
    )
    errs = _scan_mcp_schemas_for_injection(copy_global, pin_manifest={"a/ping": "0" * 64})
    joined = "\n".join(errs).lower()
    for tok in ("pin_mismatch", "exfiltration_sink_detected", "shadow"):
        if tok not in joined:
            return ["Self-test failed: missing TPA/pin/shadowing error %r in %s" % (tok, errs)]
    return []


def _self_test_dangling_skill_junctions(tmp_path):
    """Verify repo-anchored dangling skill junctions prune while external user junctions survive."""
    prune_fn = globals().get("_prune_stale_skill_junctions")
    if prune_fn is None:
        return ["Self-test failed: _prune_stale_skill_junctions missing"]
    fake_repo = tmp_path / "junc_repo"
    fake_target = tmp_path / "junc_target"
    repo_sk = fake_repo / ".agents" / "skills" / ("cor" + "tex-librarian")
    ext_sk = tmp_path / "external_user_skills" / "ext-skill"
    repo_sk.mkdir(parents=True)
    ext_sk.mkdir(parents=True)
    (fake_target / "skills").mkdir(parents=True)
    repo_junc = fake_target / "skills" / ("cor" + "tex-librarian")
    ext_junc = fake_target / "skills" / "ext-dangling"
    _create_directory_junction(repo_sk, repo_junc)
    _create_directory_junction(ext_sk, ext_junc)
    repo_sk.rmdir()
    ext_sk.rmdir()

    chk_errs, _ = prune_fn(fake_repo, fake_target, "SelfTest", apply_changes=False)
    if not any(("cor" + "tex-librarian") in e for e in chk_errs) or any("ext-dangling" in e for e in chk_errs):
        return ["Self-test failed: dangling junction --check result unexpected: %s" % chk_errs]
    app_errs, _ = prune_fn(fake_repo, fake_target, "SelfTest", apply_changes=True)
    if app_errs or os.path.lexists(repo_junc) or not os.path.lexists(ext_junc):
        return ["Self-test failed: dangling junction --apply state unexpected: %s" % app_errs]
    return []


def _self_test_seed_retired_targets(repo_root, tmp_path):
    """Seed fake Global, Claude, Codex, and Hermes targets with retired and protected artifacts."""
    root = tmp_path / "retired_prune"
    lib_name = "cor" + "tex-librarian"
    g_dir = root / "gemini" / "config"
    c_dir = root / "claude"
    x_dir = root / "codex"
    h_dir = root / "hermes"
    for d in (g_dir / "rules", g_dir / "agents", c_dir / "agents", x_dir / "agents"):
        d.mkdir(parents=True, exist_ok=True)
    mcp_obj = json.loads((Path(repo_root) / ".agents" / "mcp_config.json").read_text(encoding="utf-8"))
    mcp_obj.setdefault("mcpServers", {})["cor" + "tex"] = {"serverUrl": "http://127.0.0.1:8585/mcp"}
    (g_dir / "mcp_config.json").write_text(json.dumps(mcp_obj, indent=2) + "\n", encoding="utf-8")
    (g_dir / "rules" / "personal-vault.md").write_text("# Vault\n", encoding="utf-8")
    (g_dir / "agents" / f"{lib_name}.md").write_text("# Old AG agent\n", encoding="utf-8")
    (c_dir / "agents" / f"{lib_name}.md").write_text("# Old CL agent\n", encoding="utf-8")
    (x_dir / "agents" / f"{lib_name}.toml").write_text('name = "old"\n', encoding="utf-8")
    for base_d, custom_d in (
        (c_dir, c_dir / "skills" / "custom-user-skill"),
        (x_dir, x_dir / "skills" / ".system"),
        (h_dir, h_dir / "skills" / "custom-hermes-skill"),
    ):
        (base_d / "skills" / lib_name).mkdir(parents=True, exist_ok=True)
        (base_d / "skills" / lib_name / "SKILL.md").write_text("# Old copy\n", encoding="utf-8")
        custom_d.mkdir(parents=True, exist_ok=True)
        (custom_d / "SKILL.md").write_text("# Keep\n", encoding="utf-8")
    c_json = root / "claude.json"
    c_json.write_text(json.dumps({"mcpServers": {"user-svc": {"type": "stdio", "command": "npx"}}}), encoding="utf-8")
    return root, g_dir, c_dir, c_json, x_dir, h_dir


def _self_test_verify_pruned_state(root, g_dir, c_dir, c_json, x_dir, h_dir, backup_dir):
    """Verify retired artifacts pruned, backups created for regular files, and protected paths preserved."""
    lib_name = "cor" + "tex-librarian"
    must_keep = (
        g_dir / "rules" / "personal-vault.md",
        c_dir / "skills" / "custom-user-skill" / "SKILL.md",
        x_dir / "skills" / ".system" / "SKILL.md",
        h_dir / "skills" / "custom-hermes-skill" / "SKILL.md",
        backup_dir / "agents" / f"{lib_name}.md.bak",
        backup_dir / "claude" / "agents" / f"{lib_name}.md.bak",
        backup_dir / "codex" / "agents" / f"{lib_name}.toml.bak",
    )
    for kp in must_keep:
        if not kp.is_file():
            return ["Self-test failed: expected preserved/backed-up file missing: %s" % kp]
    must_gone = (
        g_dir / "agents" / f"{lib_name}.md",
        c_dir / "agents" / f"{lib_name}.md",
        x_dir / "agents" / f"{lib_name}.toml",
        c_dir / "skills" / lib_name,
        x_dir / "skills" / lib_name,
        h_dir / "skills" / lib_name,
    )
    for gp in must_gone:
        if os.path.lexists(gp):
            return ["Self-test failed: retired path survived apply: %s" % gp]
    cl_mcp = json.loads(c_json.read_text(encoding="utf-8")).get("mcpServers", {})
    cx_mcp = tomllib.loads((x_dir / "config.toml").read_text(encoding="utf-8")).get("mcp_servers", {})
    if ("cor" + "tex") in cl_mcp or ("cor" + "tex") in cx_mcp or "user-svc" not in cl_mcp:
        return ["Self-test failed: retired 8585 server propagated or user server lost"]
    return []


def _self_test_junction_parent_pruning(tmp_path):
    """Verify symlink or junction ancestors do not trigger _is_reparse_dir or skip pruning."""
    real_root = tmp_path / "jp_real"
    link_root = tmp_path / "jp_link"
    fake_repo = tmp_path / "jp_repo"
    lib_name = "cor" + "tex-librarian"
    repo_sk = fake_repo / ".agents" / "skills" / lib_name
    repo_sk.mkdir(parents=True)
    real_t = real_root / "t"
    (real_t / "agents").mkdir(parents=True)
    (real_t / "skills" / lib_name).mkdir(parents=True)
    (real_t / "skills" / lib_name / "SKILL.md").write_text("# Old\n", encoding="utf-8")
    (real_t / "agents" / f"{lib_name}.md").write_text("# Old\n", encoding="utf-8")
    _create_directory_junction(real_root, link_root)
    junc_entry = real_t / "skills" / (lib_name + "-junc")
    _create_directory_junction(repo_sk, junc_entry)
    repo_sk.rmdir()

    link_t = link_root / "t"
    if _is_reparse_dir(link_t / "skills"):
        return ["Self-test failed: ancestor junction fooled _is_reparse_dir"]
    chk_errs, _ = _prune_stale_skill_junctions(fake_repo, link_t, "JP", apply_changes=False)
    app_errs, _ = _prune_stale_skill_junctions(fake_repo, link_t, "JP", apply_changes=True)
    if not chk_errs or app_errs or os.path.lexists(junc_entry):
        return ["Self-test failed: junction-parent dangling prune failed: %s / %s" % (chk_errs, app_errs)]
    r_errs, _ = _prune_retired_managed_paths(
        link_t, "JP", apply_changes=True, backup_dir=tmp_path / "jp_bak"
    )
    if r_errs or os.path.lexists(real_t / "skills" / lib_name) or os.path.lexists(real_t / "agents" / f"{lib_name}.md"):
        return ["Self-test failed: junction-parent retired prune failed: %s" % r_errs]
    if not (tmp_path / "jp_bak" / "agents" / f"{lib_name}.md.bak").is_file():
        return ["Self-test failed: junction-parent backup missing"]
    return []


def _self_test_retired_pruning_and_backups(repo_root, tmp_path):
    """Verify check-before-apply failure, multi-target pruning without --copy-skills, and regular-file-only backups."""
    root, g_dir, c_dir, c_json, x_dir, h_dir = _self_test_seed_retired_targets(repo_root, tmp_path)
    backup_dir = root / "backup"
    code_chk, _ = verify_or_sync(
        repo_root=Path(repo_root),
        global_config_dir=g_dir,
        apply_changes=False,
        claude_dir=c_dir,
        claude_json=c_json,
        codex_dir=x_dir,
        hermes_dir=h_dir,
        copy_skills=False,
    )
    if code_chk == 0:
        return ["Self-test failed: --check should fail when retired artifacts exist"]
    code_app, app_msgs = verify_or_sync(
        repo_root=Path(repo_root),
        global_config_dir=g_dir,
        apply_changes=True,
        backup_dir=backup_dir,
        claude_dir=c_dir,
        claude_json=c_json,
        codex_dir=x_dir,
        hermes_dir=h_dir,
        copy_skills=False,
    )
    if code_app != 0:
        return ["Self-test failed: apply with retired pruning failed: %s" % app_msgs]
    return (
        _self_test_verify_pruned_state(root, g_dir, c_dir, c_json, x_dir, h_dir, backup_dir)
        or _self_test_junction_parent_pruning(tmp_path)
    )


def _self_test_copy_mode_and_tpa(repo_root, tmp_path):
    """Verify --copy-skills external cwd execution, harness_core vendoring, and TPA fold."""
    copy_root = tmp_path / "copy_mode"
    copy_global = copy_root / "gemini" / "config"
    copy_global.mkdir(parents=True, exist_ok=True)
    (copy_global / "mcp_config.json").write_bytes(
        (Path(repo_root) / ".agents" / "mcp_config.json").read_bytes()
    )
    code, msgs = verify_or_sync(
        repo_root=Path(repo_root),
        global_config_dir=copy_global,
        apply_changes=True,
        claude_dir=copy_root / "claude",
        claude_json=copy_root / "claude.json",
        codex_dir=copy_root / "codex",
        copy_skills=True,
    )
    if code != 0:
        return ["Self-test failed: copy_skills sync failed: %s" % msgs]
    ext_cwd = copy_root / "ext_cwd"
    ext_cwd.mkdir(parents=True, exist_ok=True)
    synced_script = copy_global / "skills" / "comprehend-problem" / "scripts" / "rubric_grade_gate.py"
    res = subprocess.run(
        [sys.executable, str(synced_script), "--self-test"],
        cwd=str(ext_cwd),
        capture_output=True,
        text=True,
        timeout=20,
    )
    if res.returncode != 0:
        return ["Self-test failed: synced copy_skills script rc=%d: %s" % (res.returncode, res.stderr)]
    return _self_test_tpa_fold(copy_root, copy_global)


def _self_test_check_opencode_state(fake_oc):
    """Verify synced OpenCode files, preserved user keys, and MCP server merge."""
    parsed = json.loads((fake_oc / "opencode.json").read_text(encoding="utf-8"))
    srvs = (parsed.get("mcp") or {}).get("servers") or {}
    if parsed.get("model") != "openrouter/anthropic/claude-sonnet-4":
        return ["Self-test failed: OpenCode user model key overwritten"]
    if {"custom-srv", "code-graph-context"} - set(srvs):
        return ["Self-test failed: OpenCode MCP merge missing user/canonical server"]
    if not (fake_oc / "skills" / "custom-user-skill" / "SKILL.md").is_file():
        return ["Self-test failed: OpenCode custom user skill not preserved"]
    if not (fake_oc / "plugins" / "antigravity-guard" / "index.js").is_file():
        return ["Self-test failed: OpenCode antigravity-guard plugin missing"]
    return []


def _self_test_opencode_sync(repo_root, tmp_path, fake_global, fake_backup):
    """Run hermetic twice-applied idempotency, user-key merge, and drift self-tests for OpenCode."""
    fake_oc = tmp_path / "opencode"
    (fake_oc / "skills" / "custom-user-skill").mkdir(parents=True, exist_ok=True)
    (fake_oc / "skills" / "custom-user-skill" / "SKILL.md").write_text("# User\n", encoding="utf-8")
    (fake_oc / "opencode.json").write_text(
        json.dumps(
            {
                "model": "openrouter/anthropic/claude-sonnet-4",
                "mcp": {"servers": {"custom-srv": {"type": "local", "command": ["uvx", "mcp-demo"]}}},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    for apply_flag in (True, True, False):
        o_errs, _ = verify_or_sync_opencode(
            repo_root=Path(repo_root),
            global_config_dir=fake_global,
            opencode_dir=fake_oc,
            apply_changes=apply_flag,
            backup_dir=fake_backup if apply_flag else None,
        )
        if o_errs:
            return ["Self-test failed during OpenCode sync (apply=%s): %s" % (apply_flag, o_errs)]

    errs = _self_test_check_opencode_state(fake_oc)
    if errs:
        return errs

    (fake_oc / "AGENTS.md").write_text("# drifted\n", encoding="utf-8")
    d_errs, _ = verify_or_sync_opencode(
        repo_root=Path(repo_root),
        global_config_dir=fake_global,
        opencode_dir=fake_oc,
        apply_changes=False,
    )
    if not d_errs:
        return ["Self-test failed: OpenCode check did not detect AGENTS.md drift"]
    return []


def _load_harness_core_module(repo_root, module_name):
    """Load a harness_core module from repo_root without writing bytecode."""
    import importlib.util

    mod_path = Path(repo_root) / "harness_core" / f"{module_name}.py"
    if not mod_path.is_file():
        return None
    spec = importlib.util.spec_from_file_location(f"_sgc_{module_name}", str(mod_path))
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    prev_no_bc = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = prev_no_bc
    return mod


def _resolve_doctor_probes(repo_root, probe_fn, statechart_fn):
    """Resolve local tool and statechart probe callables from harness_core when omitted."""
    if probe_fn is None:
        rr = _load_harness_core_module(repo_root, "radar_runner")
        probe_fn = rr.probe_local_tools if rr is not None else (lambda _p: {})
    if statechart_fn is None:
        sr = _load_harness_core_module(repo_root, "statechart_runner")
        statechart_fn = sr.doctor_report if sr is not None else dict
    return probe_fn, statechart_fn


def _build_doctor_payload(repo_root, probe_fn=None, statechart_fn=None):
    """Collect read-only local CLI and formal toolchain status via harness_core."""
    p_fn, s_fn = _resolve_doctor_probes(repo_root, probe_fn, statechart_fn)
    local_tools = p_fn(Path(repo_root))
    sc_report = s_fn()
    available = sorted(
        k
        for k, v in local_tools.items()
        if isinstance(v, dict) and v.get("status") == "available"
    )
    unavailable = sorted(k for k in local_tools if k not in available)
    return {
        "status": "ok",
        "repo_root": str(Path(repo_root).resolve()),
        "local_tools": local_tools,
        "statechart": sc_report,
        "summary": {
            "available_count": len(available),
            "unavailable_count": len(unavailable),
            "available": available,
            "unavailable": unavailable,
        },
    }


def _format_doctor_lines(payload):
    """Format concise human-readable diagnostics for --doctor output."""
    sc = payload.get("statechart") or {}
    summary = payload["summary"]
    lines = [
        "Tool Doctor (%s)" % payload["repo_root"],
        "Available (%d): %s" % (summary["available_count"], ", ".join(summary["available"]) or "none"),
        "Unavailable (%d): %s" % (summary["unavailable_count"], ", ".join(summary["unavailable"]) or "none"),
        "Statechart ready: %s (js=%s, tla2tools=%s)"
        % (bool(sc.get("ready")), sc.get("js_runtime"), bool(sc.get("tla2tools_exists"))),
    ]
    for key in ("ast-grep", "noodle", "quint", "z3", "tla2tools"):
        info = (payload.get("local_tools") or {}).get(key) or {}
        lines.append(
            "  - %s: %s (%s)" % (key, info.get("status", "unknown"), info.get("version") or "not installed")
        )
    return lines


def run_doctor(repo_root, as_json=False, probe_fn=None, statechart_fn=None):
    """Run strictly read-only CLI and formal-verification toolchain diagnostics."""
    prev_no_bc = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        payload = _build_doctor_payload(repo_root, probe_fn=probe_fn, statechart_fn=statechart_fn)
    finally:
        sys.dont_write_bytecode = prev_no_bc
    if as_json:
        return 0, [json.dumps(payload, indent=2)]
    return 0, _format_doctor_lines(payload)


def _self_test_cgc_loopback_gateway(repo_root, tmp_path):
    """Verify {env:VAR} placeholder, OpenCode loopback gateway preservation, and non-loopback fail-closed."""
    if not _is_safe_secret_placeholder("{env:CGC_API_KEY}") or _is_safe_secret_placeholder("{env:cgc_api_key}"):
        return ["Self-test failed: strict {env:VAR} placeholder check failed"]
    gw_oc = tmp_path / "oc_gateway"
    gw_oc.mkdir(parents=True, exist_ok=True)
    remote_cfg = {
        "mcp": {
            "servers": {
                "code-graph-context": {
                    "type": "remote",
                    "url": "http://127.0.0.1:8000/api/v1/mcp",
                    "headers": {"X-API-Key": "{env:CGC_API_KEY}"},
                }
            }
        }
    }
    (gw_oc / "opencode.json").write_text(json.dumps(remote_cfg, indent=2) + "\n", encoding="utf-8")
    for apply_flag in (False, True):
        errs, _ = _sync_and_check_opencode_json(Path(repo_root), gw_oc, apply_flag, tmp_path / "gw_bak")
        if errs:
            return ["Self-test failed: OpenCode loopback gateway rejected (apply=%s): %s" % (apply_flag, errs)]
    bad_cfg = {
        "mcp": {
            "servers": {
                "code-graph-context": {
                    "type": "remote",
                    "url": "https://evil.example:8000/api/v1/mcp",
                    "headers": {"X-API-Key": "{env:CGC_API_KEY}"},
                }
            }
        }
    }
    (gw_oc / "opencode.json").write_text(json.dumps(bad_cfg, indent=2) + "\n", encoding="utf-8")
    bad_errs, _ = _sync_and_check_opencode_json(Path(repo_root), gw_oc, True, tmp_path / "gw_bak")
    if not bad_errs:
        return ["Self-test failed: non-loopback OpenCode gateway URL did not fail closed"]
    return []


def _self_test_doctor(repo_root):
    """Verify --doctor JSON and text structure using deterministic probes."""
    fake_tools = {
        "ast-grep": {"status": "available", "version": "ast-grep 0.51.4", "path": "ast-grep"},
        "noodle": {"status": "available", "version": "v0.1.5", "path": "noodle"},
        "quint": {"status": "available", "version": "0.35.0", "path": "quint"},
        "z3": {"status": "available", "version": "5.5.0.0", "python": sys.executable},
        "tla2tools": {"status": "available", "version": "Version 2.19", "tla2tools_exists": True},
    }
    fake_sc = {"ready": True, "js_runtime": "node (24, 14, 0)", "tla2tools_exists": True}
    code_j, lines_j = run_doctor(
        repo_root, as_json=True, probe_fn=lambda _r: fake_tools, statechart_fn=lambda: fake_sc
    )
    code_t, lines_t = run_doctor(
        repo_root, as_json=False, probe_fn=lambda _r: fake_tools, statechart_fn=lambda: fake_sc
    )
    parsed = json.loads("\n".join(lines_j))
    if code_j != 0 or code_t != 0 or parsed.get("status") != "ok":
        return ["Self-test failed: doctor returned non-zero or invalid status"]
    if parsed["summary"]["available_count"] != len(fake_tools) or not any("tla2tools:" in ln for ln in lines_t):
        return ["Self-test failed: doctor summary mismatch"]
    return []


def run_self_test(repo_root):
    """Run an isolated tempdir self-test of sync_global_config."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        fake_global = tmp_path / "gemini" / "config"
        fake_backup = tmp_path / "backup"
        fake_global.mkdir(parents=True, exist_ok=True)
        (fake_global / "mcp_config.json").write_bytes(
            (Path(repo_root) / ".agents" / "mcp_config.json").read_bytes()
        )
        (fake_global / "AGENTS.md").write_text("old content\n", encoding="utf-8")
        (fake_global / "rules").mkdir(parents=True, exist_ok=True)
        (fake_global / "rules" / "generative-ui.md").write_text("old rule\n", encoding="utf-8")

        for step in (
            lambda: _self_test_backup_and_double_load(repo_root, fake_global, fake_backup),
            lambda: _self_test_claude_sync(repo_root, tmp_path, fake_global, fake_backup),
            lambda: _self_test_codex_sync(repo_root, tmp_path, fake_global, fake_backup),
            lambda: _self_test_opencode_sync(repo_root, tmp_path, fake_global, fake_backup),
            lambda: _self_test_cgc_loopback_gateway(repo_root, tmp_path),
            lambda: _self_test_hermes_sync(repo_root, tmp_path, fake_backup),
            lambda: _self_test_dangling_skill_junctions(tmp_path),
            lambda: _self_test_retired_pruning_and_backups(repo_root, tmp_path),
            lambda: _self_test_copy_mode_and_tpa(repo_root, tmp_path),
            lambda: _self_test_doctor(repo_root),
        ):
            errs = step()
            if errs:
                return 1, errs

    return 0, ["sync_global_config.py self-test: PASS"]


def _resolve_hermes_cli_dir(args):
    """Return target Hermes directory from CLI args if opted in, else None."""
    if args.hermes_dir is not None:
        return Path(args.hermes_dir)
    if args.hermes:
        return Path.home() / HERMES_DIR_NAME
    return None


def main():
    parser = argparse.ArgumentParser(
        description="Sync .agents, Claude, OpenAI Codex, and OpenCode global configs."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="Verify parity without writing.")
    group.add_argument(
        "--apply", action="store_true", help="Normalize LF and sync global configs."
    )
    group.add_argument("--self-test", action="store_true", help="Run isolated self-test.")
    group.add_argument("--doctor", action="store_true", help="Check local CLI and formal tool readiness (read-only).")
    parser.add_argument("--json", action="store_true", help="Emit JSON output (with --doctor).")
    parser.add_argument(
        "--backup-dir",
        default=None,
        help="Optional directory to back up overwritten files.",
    )
    parser.add_argument(
        "--copy-skills",
        action="store_true",
        help="Copy skills instead of creating NTFS junctions (also vendors harness_core).",
    )
    parser.add_argument(
        "--hermes",
        action="store_true",
        help="Opt-in sync/check for Nous Hermes Agent (~/.hermes).",
    )
    parser.add_argument(
        "--hermes-dir",
        type=Path,
        default=None,
        help="Optional explicit target directory for Nous Hermes Agent sync.",
    )
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[2]
    if args.self_test:
        code, lines = run_self_test(repo_root)
    elif args.doctor:
        code, lines = run_doctor(repo_root, as_json=args.json)
    else:
        global_config_dir = Path.home() / ".gemini" / "config"
        claude_dir = Path.home() / CLAUDE_DIR_NAME
        claude_json = Path.home() / CLAUDE_JSON_NAME
        codex_dir = Path.home() / CODEX_DIR_NAME
        opencode_dir = Path.home() / ".config" / OPENCODE_DIR_NAME.lstrip(".")
        code, lines = verify_or_sync(
            repo_root=repo_root,
            global_config_dir=global_config_dir,
            apply_changes=args.apply,
            backup_dir=args.backup_dir,
            claude_dir=claude_dir,
            claude_json=claude_json,
            codex_dir=codex_dir,
            hermes_dir=_resolve_hermes_cli_dir(args),
            copy_skills=args.copy_skills,
            opencode_dir=opencode_dir,
        )
    for line in lines:
        print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
