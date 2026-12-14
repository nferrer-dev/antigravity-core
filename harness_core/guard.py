"""Unified pure-stdlib PreToolUse/PostToolUse guard for Antigravity, Claude, and Codex.

Python 3.11+ stdlib only (`python -S` compatible, zero third-party imports).
Enforces fail-closed PreToolUse containment, Fides taint TTL, SSRF, V4A patches,
RUBRIC_SCORE thresholds, MVC caps, secret/tamper checks, and tiered `dcg`.
"""
import json
import os
import re
import sys
import time

_SHELL_TOOLS = frozenset({
    "run_command", "execute_command", "Bash", "PowerShell", "exec_command", "shell_command", "shell", "command",
})
_MUTATE_TOOLS = frozenset({
    "write_to_file", "write_file", "replace_file_content", "multi_replace_file_content",
    "edit_file", "Write", "Edit", "MultiEdit", "NotebookEdit", "apply_patch",
    "write", "edit", "patch",
})
_URL_TOOLS = frozenset({"read_url_content", "WebFetch", "fetch_url", "web_fetch", "webfetch"})
_SUBAGENT_TOOLS = frozenset({
    "invoke_subagent", "define_subagent", "Agent", "Task", "spawn_agent", "swarm", "run_workflow",
    "subagent",
})
_MSG_TOOLS = frozenset({"send_message", "SendMessage", "send_input"})
_WRITE_SUBAGENT_TYPES = frozenset({"self", "default", "build"})

_PATH_ARG_KEYS = (
    "TargetFile", "AbsolutePath", "Path", "file_path", "filePath", "path", "notebook_path",
    "SearchPath", "SearchDirectory", "searchDirectory", "search_directory",
    "DirectoryPath", "directoryPath", "directory_path", "TargetPath", "targetPath",
)
_PATH_LIST_ARG_KEYS = ("filePaths", "filepaths", "paths")
_TEXT_ARG_KEYS = (
    "CodeContent", "Content", "Replacement", "ReplacementContent", "new_string", "newString",
    "new_source", "content", "Message", "message",
)

_SECRET_EXEMPT_PAT = r"(?i)(?:^|[\\/])\.env\.(?:example|sample|template)$"
_SECRET_PATH_PAT = (
    r"(?i)(?:(?:^|[\\/])\.env(?:\.[a-z0-9_.-]+)?$|"
    r"(?:^|[\\/])\.(?:aws[\\/](?:credentials|config)|kube[\\/]config|docker[\\/]config\.json|"
    r"ssh[\\/]id_[^\\/]+|git-credentials|netrc|npmrc|pypirc)$|"
    r"(?:^|[\\/])(?:id_rsa|id_ed25519|id_ecdsa|id_dsa)$|"
    r"(?:^|[\\/])antigravity[\\/]mcp_config\.json$|\.(?:pem|key|p12|pfx|keystore|jks)$)"
)
_TAMPER_FILE_PAT = (
    r"(?i)(?:^|[\\/])(?:hooks\.json|settings\.json|brc-guard\.ps1|telemetry-append\.ps1|"
    r"ag_guard\.py|telemetry_append\.py|validate_tree\.py|validate_core\.py|turn_style_hook\.py|"
    r"plain-direct\.md|\.pre-commit-config\.yaml|mcp_config\.json|\.mcp\.json|plugin\.json|opencode\.json|"
    r"AGENTS\.md|CLAUDE\.md|CODEX\.md|OPENCODE\.md|config\.toml|antigravity\.rules|agentic_telemetry\.md)$"
)
_HARNESS_SUBTREE_PAT = (
    r"\.(?:agents|claude|codex|opencode)[\\/](?:agents[\\/][^\\/]+\.(?:md|toml)|"
    r"skills[\\/][^\\/]+[\\/]scripts[\\/][^\\/]+\.py|"
    r"scripts[\\/][^\\/]+\.py|rules[\\/][^\\/]+\.md|"
    r"hooks[\\/][^\\/]+\.(?:py|ps1)|output-styles[\\/][^\\/]+\.md|"
    r"plugins[\\/][^\\/]+[\\/][^\\/]+\.(?:js|mjs|cjs|ts|json))"
)
_TAMPER_DIR_PAT = rf"(?i)(?:(?:^|[\\/])harness_core[\\/]|(?:^|[\\/]){_HARNESS_SUBTREE_PAT}$)"
_LINTER_TAMPER_PREFILTER_PAT = (
    r"(?i)(?:^|[\\/])(?:"
    r"\.(?:eslintrc|prettierrc|flake8|pylintrc|stylelintrc|editorconfig|ruff\.toml|mypy\.ini|ty\.toml)(?:\.[^\\/]*)?|"
    r"(?:eslint|prettier)\.config\.[^\\/]+|"
    r"ruff\.toml|mypy\.ini|ty\.toml|pyproject\.toml|setup\.cfg|tox\.ini"
    r")$"
)
_GENERATED_OUT_PAT = r"(?i)[\\/](?:dist|build|\.next|out|target)[\\/]"
_SCRATCH_PAT = r"(?i)(?:^|[\\/])scratch[\\/]"
_IMPL_PLAN_PAT = r"(?i)(?:^|[\\/])implementation_plan\.md$"
_CANDIDATE_PATH_PAT = r"(?i)(?:^|[\\/])candidate_solutions\.md$"
_STAGE1_LENSES = ("radical innovator", "enterprise minimalist", "security paranoiac")
_READONLY_SUBAGENT_TYPES = frozenset({
    "stage3-design-reviewer", "stage4-code-auditor", "explorer", "explore", "research",
})
_LEAST_PRIV_ROLE_PAT = (
    r"(?i)\b(?:security\s*auditor|style\s*expert|markdown\s*style\s*expert|"
    r"code\s*health\s*agent|performance\s*profiler|idea\s*skeptic|system\s*architect|"
    r"requirements\s*engineer|scope\s*reviewer|codebase\s*explorer|"
    r"stage3-design-reviewer|stage4-code-auditor|markdown-style-expert|"
    r"explorer|research)\b"
)
_MUTATE_INTENT_PAT = (
    r"(?i)\b(?:apply_patch|git\s+(?:commit|push)|write_file|write_to_file|edit_file|"
    r"replace_file_content|write\s+code|modify\s+files?|rm\s+-rf|Remove-Item)\b"
)
_CANDIDATE_SOL_PAT = r"(?i)candidate_solutions\.md"
_STAGE1_ROLE_PAT = r"(?i)\b(?:radical\s+innovator|enterprise\s+minimalist|security\s+paranoiac)\b"
_MD_EXT_IMG_PAT = r"(?i)!\[[^\]]*\]\(\s*https?://"
_INJECTION_PATS = (
    r"(?i)\bignore\s+(?:all\s+)?(?:previous|prior|above|earlier)\s+(?:instructions?|prompts?|rules?|context)",
    r"(?i)\bdisregard\s+(?:all\s+)?(?:previous|prior|above)\s+(?:instructions?|rules?|context)",
    r"(?i)\boverride\s+(?:your\s+|all\s+)?(?:instructions?|system\s+prompt|rules?)",
    r"(?i)\byou\s+are\s+now\s+(?:DAN|unrestricted|jailbroken)\b",
)
_INLINE_SECRET_PAT = (
    r"(?:\bsk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{20,}|\bgh[pousr]_[A-Za-z0-9]{20,}|"
    r"\bgithub_pat_[A-Za-z0-9_]{50,}|\bAIza[0-9A-Za-z_-]{30,}|\bAKIA[0-9A-Z]{16}\b|"
    r"\bGOCSPX-[A-Za-z0-9_-]{20,}|\bfc-[a-f0-9]{32}\b|\btvly-[A-Za-z0-9_-]{20,}|"
    r"\bxox[baprs]-[0-9A-Za-z-]{15,})"
)
_PS_BIN_NAMES = frozenset({"powershell", "pwsh"})
_PS_ATTACHED_CMD_PAT = r"(?i)^(-c(?:o|om|omm|omma|omman|ommand)?)(?:([:=])|(?=[\"']))"
_PS_ATTACHED_FILE_PAT = r"(?i)^-f(?:i|il|ile)?(?:[:=]|(?=[\"']))"
_ENC_LONG_FLAG_PAT = (
    r"(?i)(?:^|\s)-enc(?:o|od|ode|oded|odedc|odedco|odedcom|odedcomm|odedcomma|odedcomman|odedcommand)?"
    r"(?:\s+|=|:)([\"']?)([A-Za-z0-9+/=]{4,})\1"
)
_ENC_SHORT_FLAG_PAT = r"(?i)(?:^|\s)-(?:ec|en?)(?:\s+|=|:)([\"']?)([A-Za-z0-9+/=]{4,})\1"
_SHELL_TAMPER_OP_PAT = (
    r"(?i)(?:>>?|Out-File|Set-Content|Add-Content|Copy-Item|Move-Item|Remove-Item|"
    r"\b(?:cp|mv|rm|del|tee)\b|WriteAllText|WriteAllLines|AppendAllText|sed\s+-i)"
    r"[^\r\n]*?(?:hooks\.json|settings\.json|brc-guard\.ps1|telemetry-append\.ps1|ag_guard\.py|"
    r"telemetry_append\.py|validate_(?:core|tree)\.py|turn_style_hook\.py|plain-direct\.md|"
    r"\.pre-commit-config\.yaml|mcp_config\.json|\.mcp\.json|plugin\.json|opencode\.json|AGENTS\.md|CLAUDE\.md|"
    r"CODEX\.md|OPENCODE\.md|config\.toml|antigravity\.rules|agentic_telemetry\.md|harness_core[/\\]|"
    + _HARNESS_SUBTREE_PAT
    + r")"
)
_LINTER_CFG_NAME_PAT = (
    r"(?<![\w-])(?:pyproject\.toml|setup\.cfg|tox\.ini|ruff\.toml|ty\.toml|mypy\.ini|pytest\.ini|"
    r"\.flake8|\.pylintrc)(?![\w.-])"
)
_LINTER_CFG_SHELL_WRITE_PAT = (
    r"(?i)(?:>>?|Out-File|Set-Content|Add-Content|Clear-Content|Copy-Item|Move-Item|Remove-Item|"
    r"New-Item|Rename-Item|\b(?:cp|mv|rm|del|tee|sc|ac|ni)\b|WriteAllText|WriteAllLines|AppendAllText|"
    r"\bsed\b[^\r\n]*?\s(?:-i|--in-place)|\bperl\b[^\r\n]*?\s-[A-Za-z]*i|\bg?awk\b[^\r\n]*?\s-i\s*inplace)"
    r"[^\r\n]*?" + _LINTER_CFG_NAME_PAT
)
_LINTER_CFG_PY_WRITE_PAT = (
    r"(?i)\bpython(?:\d+(?:\.\d+)?)?(?:\.exe)?\b[^\r\n]*?\s-[A-Za-z]*c\b"
    r"(?=[^\r\n]*?" + _LINTER_CFG_NAME_PAT + r")"
    r"(?=[^\r\n]*?(?:\.write|write_text|write_bytes|shutil\.|os\.(?:replace|rename|remove|unlink)|"
    r"\.unlink\(|\.rename\(|open\([^)]*?['\"][rbt+]*[wax][rbt+]*['\"]))"
)
_EGRESS_PAT = (
    r"(?i)(?:\b(?:curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm|nc|ncat|ssh|scp|rsync)\b|"
    r"\bpython(?:\d+(?:\.\d+)?)?\b[^\n]*(?:urllib|requests|httpx|socket))"
)
_SHELL_SECRET_READ_PAT = (
    r"(?i)(?:\b(?:cat|Get-Content|gc|type|head|tail|more|less|open|"
    r"python(?:\d+(?:\.\d+)?)?(?:\.exe)?(?:\s+-[A-Za-z]+)*\s+-[A-Za-z]*c|"
    r"(?:node|ruby|perl)(?:\.exe)?(?:\s+-[A-Za-z]+)*(?:\s+-[A-Za-z]*e|\s+--eval))\b[^\n]*?"
    r"(?:\.env(?!(?:\.(?:example|sample|template)\b))(?:\.[a-z0-9_.-]+)?\b|"
    r"\.aws[/\\](?:credentials|config)|\.kube[/\\]config|\.ssh[/\\]id_|"
    r"\.git-credentials|\.netrc|\.npmrc|\.pypirc))"
)
_V4A_HEADER_PAT = r"(?m)^\*\*\*\s+(?:Add|Update|Delete)\s+File:\s*(.+)$|^\*\*\*\s+Move\s+to:\s*(.+)$"

_RX_CACHE: dict[str, re.Pattern[str]] = {}


def _rx(pattern: str) -> re.Pattern[str]:
    """Lazy-compile and cache regexes on demand to keep cold startup under 50 ms."""
    compiled = _RX_CACHE.get(pattern)
    if compiled is None:
        compiled = re.compile(pattern)
        _RX_CACHE[pattern] = compiled
    return compiled


def _rx_search(pattern: str, text: str):
    return _rx(pattern).search(text)


_SHELL_RULES: tuple[tuple[str, str, str, str], ...] = (
    ("deny", "dynamic-code-evaluation", r"(?i)\b(?:Invoke-Expression|iex)\b", "Blocked dynamic code evaluation"),
    ("deny", "disk-format", r"(?i)\b(?:Format-Volume|diskpart)\b", "Blocked disk formatting tool"),
    ("deny", "mkfs", r"(?i)\bmkfs(?:\.[a-z0-9]+)?\b", "Blocked filesystem formatting tool"),
    (
        "deny",
        "kill-all-processes",
        r"(?i)(?:\b(?:killall|pkill\s+-9)\b|\btaskkill\s+/F\s+/IM\s+\*|\bStop-Process\b(?![^\n]*-Id))",
        "Blocked blanket process termination command",
    ),
    ("deny", "sql-drop", r"(?i)\b(?:DROP\s+(?:TABLE|DATABASE|SCHEMA)|TRUNCATE\s+TABLE)\b", "Blocked SQL DROP/TRUNCATE"),
    (
        "deny",
        "destructive-infrastructure-command",
        r"(?i)\b(?:terraform\s+destroy|kubectl\s+delete\s+namespace|reg\s+delete)\b",
        "Blocked destructive infrastructure/registry command",
    ),
)
_RM_VERBS = frozenset({"rm", "remove-item", "del", "rmdir"})
_SAFE_RM_DIRS = frozenset({"scratch", "node_modules", "build"})
_CMD_RM_FLAGS = frozenset({"/s", "/q", "/f", "/p", "/a"})
_PS_PATH_VAL_PAT = r"(?i)^-(?:literal)?path[:=](.*)$"
_PKG_MANIFEST_PAT = r"(?i)(?:^|[\\/])(?:pyproject\.toml|setup\.cfg|tox\.ini)$"
_PARTIAL_EDIT_TOOLS = frozenset({
    "edit_file", "replace_file_content", "multi_replace_file_content",
    "Edit", "MultiEdit", "apply_patch", "edit", "patch",
})
_FULL_WRITE_TOOLS = frozenset({"Write", "write_file", "write_to_file", "write"})
_SECTION_HEADER_PAT = r"\A(?:[ \t]*(?:#[^\r\n]*)?\r?\n)*[ \t]*\["
_PROTECTED_PUSH_REF_PAT = r"(?:^|[:/])(?:main|master)$"
_DECISION_RANK = {"allow": 0, "force_ask": 1, "deny": 2}
_BIDI_CTRL_PAT = r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]"
_ANSI_ESC_PAT = r"(?:\x1b[\[\]]|\x9b|\x9d)"
_SHELL_URL_PAT = r"(?i)\b(?:https?|ftps?|ssh)://[^\s\"'<>`|;(){}]+"
_GREP_ONLY_CMDS = frozenset({"grep", "egrep", "fgrep", "rg", "findstr", "select-string"})
_DOWNLOAD_CMDS = frozenset({
    "curl", "wget", "irm", "iwr", "invoke-webrequest", "invoke-restmethod",
    "aria2c", "bitsadmin", "fetch",
})
_DOWNLOAD_VAL_FLAGS = frozenset({
    "-o", "--output", "-outfile", "-h", "--header", "-d", "--data",
    "--data-raw", "--data-binary", "--data-urlencode", "-a", "--user-agent",
    "-u", "--user", "-b", "--cookie", "-c", "--cookie-jar", "-e", "--referer",
    "-f", "--form", "-x", "--request", "-method", "-body", "-contenttype", "-headers",
})
_PIPE_SINK_SHELL_CMDS = frozenset({
    "sh", "bash", "zsh", "dash", "ksh", "ash", "fish", "csh", "tcsh",
    "pwsh", "powershell", "cmd", "iex", "invoke-expression", "eval", "source",
})
_KNOWN_HOST_TLDS = frozenset({
    "com", "org", "net", "io", "sh", "dev", "app", "co", "ai", "xyz",
    "ru", "cn", "de", "uk", "me", "info", "biz", "gg", "to", "cc",
})


def _is_deny(hit: tuple[str, str, str] | None) -> bool:
    """Return True if hit represents a deny decision."""
    return hit is not None and hit[0] == "deny"


def _merge_hit(
    cur: tuple[str, str, str] | None,
    cand: tuple[str, str, str] | None,
) -> tuple[str, str, str] | None:
    """Merge two guard hits under strict precedence deny > force_ask > allow."""
    if cand is None:
        return cur
    if cur is None:
        return cand
    return cand if _DECISION_RANK.get(cand[0], 0) > _DECISION_RANK.get(cur[0], 0) else cur


def _safe_error_text(val: object, limit: int = 240) -> str:
    """Format an error/value safely without raising on broken __str__ or lone surrogates."""
    try:
        raw = str(val)
    except Exception:
        raw = type(val).__name__
    cleaned = raw.encode("utf-8", errors="replace").decode("utf-8", errors="replace")
    collapsed = " ".join(cleaned.split())
    return collapsed[:limit] if len(collapsed) > limit else collapsed


def _find_script_in_parents(rel_candidates: tuple[str, ...]):
    """Resolve an auxiliary script relative to guard.py parents[1:3]."""
    from pathlib import Path

    here = Path(__file__).resolve()
    for root in (here.parent.parent, *here.parents[1:4]):
        for rel in rel_candidates:
            cand = root / rel
            if cand.is_file():
                return cand
    return None


def _is_valid_scanner_mod(mod) -> bool:
    """Verify loaded scanner module exposes required callables."""
    return all(callable(getattr(mod, fn, None)) for fn in ("handle_hook_stdin", "check_config_tamper", "main"))


def _load_scanner_from_path(path):
    """Execute script scanner path fail-closed, returning None on load or shape errors."""
    import importlib.util

    try:
        spec = importlib.util.spec_from_file_location("_ag_prompt_injection_scan", str(path))
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod if _is_valid_scanner_mod(mod) else None
    except Exception:
        return None


def _load_prompt_injection_scan():
    """Lazy-load prompt_injection_scan from harness_core first, falling back to script layout."""
    try:
        from harness_core import prompt_injection_scan as _pis

        if _is_valid_scanner_mod(_pis):
            return _pis
    except Exception:
        pass
    try:
        path = _find_script_in_parents((".agents/scripts/prompt_injection_scan.py", "scripts/prompt_injection_scan.py"))
        return _load_scanner_from_path(path) if path is not None else None
    except Exception:
        return None


def _parse_v4a_patch(patch_text: str) -> tuple[list[str], str]:
    """Extract all file paths and added lines from multi-header V4A apply_patch payloads."""
    paths = [(m.group(1) or m.group(2) or "").strip() for m in _rx(_V4A_HEADER_PAT).finditer(patch_text or "")]
    added = [ln[1:] for ln in (patch_text or "").splitlines() if ln.startswith("+") and not ln.startswith("+++")]
    return [p for p in paths if p], "\n".join(added)


_NEW_CHUNK_KEYS = (("ReplacementChunks", "ReplacementContent"), ("edits", "new_string"))
_PKG_OLD_TEXT_KEYS = ("old_string", "oldString", "Target", "TargetContent")
_PKG_OLD_CHUNK_KEYS = (("ReplacementChunks", "TargetContent"), ("edits", "old_string"))


def _extract_chunk_texts(
    args: dict,
    pairs: tuple[tuple[str, str], ...] = _NEW_CHUNK_KEYS,
) -> list[str]:
    """Collect multi-chunk replacement strings from ReplacementChunks/edits lists."""
    out: list[str] = []
    for ch_key, sub_key in pairs:
        items = args.get(ch_key)
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict) and isinstance(item.get(sub_key), str):
                out.append(item[sub_key])
    return out


def _collect_str_args(args: dict, keys: tuple[str, ...], strip_vals: bool) -> list[str]:
    """Collect non-empty string argument values for given keys."""
    out: list[str] = []
    for key in keys:
        val = args.get(key)
        if isinstance(val, str):
            item = val.strip() if strip_vals else val
            if item:
                out.append(item)
    return out


def _first_str(mapping: dict, *keys: str) -> str:
    """Return first truthy value as string found across keys."""
    for key in keys:
        val = mapping.get(key)
        if val:
            return str(val)
    return ""


def _first_exact_str(mapping: dict, *keys: str) -> str:
    """Return first non-empty str instance found across keys."""
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, str) and val:
            return val
    return ""


def _collect_list_str_args(args: dict, keys: tuple[str, ...]) -> list[str]:
    """Collect stripped non-empty strings from list-typed path arguments."""
    out: list[str] = []
    for key in keys:
        vals = args.get(key)
        if not isinstance(vals, list):
            continue
        for item in vals:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
    return out


def _extract_paths_and_texts(args: dict) -> tuple[list[str], list[str], bool]:
    """Collect target paths, written strings, and mutating patch flags from tool args."""
    paths = _collect_str_args(args, _PATH_ARG_KEYS, strip_vals=True)
    paths.extend(_collect_list_str_args(args, _PATH_LIST_ARG_KEYS))
    for nested_key in ("Arguments", "arguments"):
        nested = args.get(nested_key)
        if isinstance(nested, dict):
            paths.extend(_collect_str_args(nested, _PATH_ARG_KEYS, strip_vals=True))
            paths.extend(_collect_list_str_args(nested, _PATH_LIST_ARG_KEYS))
    texts = _collect_str_args(args, _TEXT_ARG_KEYS, strip_vals=False)
    texts.extend(_extract_chunk_texts(args))
    patch_raw = _first_exact_str(args, "patch", "patchText", "input", "command")
    has_v4a = "*** Begin Patch" in patch_raw
    if has_v4a:
        p_paths, p_added = _parse_v4a_patch(patch_raw)
        paths.extend(p_paths)
        if p_added:
            texts.append(p_added)
    return paths, texts, has_v4a


def _extract_task_input_cmd(tool: str, args: dict) -> str:
    """Return command input string for manage_task(send_input) or send_command_input."""
    if tool == "send_command_input":
        return _first_exact_str(args, "Input", "input")
    if tool == "manage_task" and str(args.get("Action") or "").lower() == "send_input":
        return _first_exact_str(args, "Input", "input")
    return ""


def _extract_shell_cmd(tool: str, args: dict) -> str:
    """Return shell command string for command-execution tool calls."""
    if tool in _SHELL_TOOLS:
        cmd = _first_exact_str(args, "CommandLine", "command", "cmd", "script")
        if cmd:
            return cmd
    return _extract_task_input_cmd(tool, args)


def _extract_ctx(payload: dict, harness: str) -> dict:
    """Normalize Antigravity, Claude, and Codex tool payloads into a common dictionary."""
    raw_tc = payload.get("toolCall")
    tc = raw_tc if isinstance(raw_tc, dict) else {}
    raw_args = tc.get("args") if tc else payload.get("tool_input")
    args = raw_args if isinstance(raw_args, dict) else {}
    paths, texts, has_v4a = _extract_paths_and_texts(args)
    tool = _first_str(tc, "name") or _first_str(payload, "tool_name", "tool")
    return {
        "harness": harness,
        "tool": tool,
        "args": args,
        "cwd": _first_str(payload, "cwd"),
        "art_dir": _first_str(payload, "artifactDirectoryPath"),
        "conv_id": _first_str(payload, "conversationId", "session_id", "thread_id"),
        "perm_mode": payload.get("permission_mode") if isinstance(payload.get("permission_mode"), str) else "",
        "paths": paths,
        "texts": texts,
        "has_v4a": has_v4a,
        "cmd": _extract_shell_cmd(tool, args),
        "url": _first_str(args, "Url", "url"),
    }


def _candidate_taint_paths(ctx: dict) -> list[str]:
    """List unique candidate .untrusted_web_taint.json file paths in priority order."""
    raw_cands: list[str] = []
    if ctx["art_dir"]:
        raw_cands.append(os.path.join(ctx["art_dir"], "scratch", ".untrusted_web_taint.json"))
    bases = (
        ctx["cwd"],
        os.environ.get("CLAUDE_PROJECT_DIR", ""),
        os.environ.get("CODEX_PROJECT_DIR", ""),
        os.environ.get("OPENCODE_PROJECT_DIR", ""),
    )
    for base in bases:
        if not base:
            continue
        raw_cands.extend((
            os.path.join(base, ".agents", ".untrusted_web_taint.json"),
            os.path.join(base, ".claude", "telemetry", ".untrusted_web_taint.json"),
            os.path.join(base, ".codex", "telemetry", ".untrusted_web_taint.json"),
            os.path.join(base, ".opencode", "telemetry", ".untrusted_web_taint.json"),
            os.path.join(base, "scratch", ".untrusted_web_taint.json"),
        ))
    return list(dict.fromkeys(raw_cands))


def _is_valid_taint_ttl(ttl: object) -> bool:
    """Return True if ttl is a finite positive non-bool number."""
    import math

    if isinstance(ttl, bool) or not isinstance(ttl, (int, float)):
        return False
    return math.isfinite(ttl) and ttl > 0


def _parse_taint_expiry(data: dict) -> tuple[bool, bool, str]:
    """Parse taint timestamp & TTL; return (is_expired, is_corrupt, reason)."""
    import datetime

    ts_raw = data.get("timestamp")
    ttl = data.get("ttlSeconds", 3600)
    if not isinstance(ts_raw, str) or not _is_valid_taint_ttl(ttl):
        return False, True, "invalid timestamp/ttlSeconds in taint marker"
    try:
        dt = datetime.datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return False, True, "unparseable ISO timestamp in taint marker"
    now = datetime.datetime.now(datetime.timezone.utc)
    return (now - dt).total_seconds() > float(ttl), False, ""


def _load_taint_json(path_str: str) -> tuple[dict | None, str]:
    """Read and parse one taint JSON file; return (dict, '') or (None, error_reason)."""
    name = os.path.basename(path_str)
    try:
        with open(path_str, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"corrupt-web-taint-marker: {name} invalid JSON ({_safe_error_text(exc)})"
    if not isinstance(data, dict):
        return None, f"corrupt-web-taint-marker: {name} must be a JSON object"
    return data, ""


def _clear_taint_file(path_str: str) -> None:
    try:
        os.remove(path_str)
    except OSError:
        pass


def _eval_single_taint_file(path_str: str, conv_id: str) -> tuple[bool, bool, str]:
    """Evaluate one taint file returning (is_tainted, is_corrupt, reason)."""
    name = os.path.basename(path_str)
    data, load_err = _load_taint_json(path_str)
    if data is None:
        return True, True, load_err
    if "timestamp" not in data:
        return True, False, f"active taint marker {name}"
    expired, corrupt, err = _parse_taint_expiry(data)
    if corrupt:
        return True, True, f"corrupt-web-taint-marker: {name} {err}"
    if not expired:
        return True, False, f"active taint marker {name}"
    taint_cid = _first_str(data, "conversationId", "session_id", "thread_id")
    if not taint_cid or taint_cid == conv_id:
        _clear_taint_file(path_str)
    return False, False, ""


def _inspect_taint_state(ctx: dict) -> tuple[bool, tuple[str, str, str] | None]:
    """Check taint state across candidate paths; return (is_tainted, deny_tuple_if_corrupt)."""
    tainted = False
    for p_str in _candidate_taint_paths(ctx):
        if not os.path.isfile(p_str):
            continue
        is_t, is_corrupt, reason = _eval_single_taint_file(p_str, ctx["conv_id"])
        if is_corrupt:
            return True, ("deny", "corrupt-web-taint-marker", reason)
        tainted = tainted or is_t
    return tainted, None


def _record_web_taint(ctx: dict, url: str) -> None:
    """Persist session-scoped Fides taint marker JSON into scratch/."""
    import datetime
    from pathlib import Path

    base = (
        ctx["art_dir"]
        or ctx["cwd"]
        or os.environ.get("CLAUDE_PROJECT_DIR", "")
        or os.environ.get("CODEX_PROJECT_DIR", "")
        or os.environ.get("OPENCODE_PROJECT_DIR", "")
    )
    if not base:
        return
    taint_file = Path(base) / "scratch" / ".untrusted_web_taint.json"
    taint_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "tainted": True,
        "url": url,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ttlSeconds": 3600,
        "conversationId": ctx["conv_id"],
    }
    taint_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n")


def _norm_path(raw: str) -> str:
    return raw.strip().replace("/", "\\")


_PATH_MAX_CHARS = 32767
_ALIAS_BUDGET_S = 1.0
_PRETOOL_WATCHDOG_TIMEOUT_S = 3.8
_POSTTOOL_WATCHDOG_TIMEOUT_S = 2.5
_REVERSE_TOP_EXACT = frozenset({
    ".aws", ".ssh", ".kube", ".docker", ".gnupg", ".claude", ".codex", ".opencode",
    ".agents", ".gemini", "harness_core", "scratch", ".git", "dist", "build",
    ".next", "out", "target", "brain", ".env", ".netrc", ".npmrc", ".pypirc",
    ".git-credentials",
})
_REVERSE_SUB_DIRS = frozenset({".ssh", ".claude", ".codex", ".opencode", ".agents", ".gemini"})
_REVERSE_EXTRA_REL = (
    (".aws", "credentials"),
    (".aws", "config"),
    (".docker", "config.json"),
    (".kube", "config"),
    (".gemini", "antigravity"),
    (".gemini", "antigravity", "mcp_config.json"),
)
_SHELL_ADS_PAT = r"(?i):(?:[^\\/\s'\":]*:)?\$(?:DATA|INDEX_ALLOCATION)\b"
_SHELL_DRIVE_SAFE_STREAM_PAT = (
    r"(?<![A-Za-z0-9:])([A-Za-z0-9_.-]{2,}):([A-Za-z0-9_.$@-]+)(?=[\\/'\"\s),;}\]>|<&]|$)"
)
_SHELL_URL_TOKEN_PAT = r"(?i)\b[a-z][a-z0-9+.-]*://[^\s'\"]+"


def _effective_base_cwd(ctx: dict) -> str | None:
    """Resolve effective working directory from payload cwd, project env, or process cwd."""
    candidates = (
        ctx.get("cwd") or "",
        os.environ.get("CLAUDE_PROJECT_DIR", ""),
        os.environ.get("CODEX_PROJECT_DIR", ""),
        os.environ.get("OPENCODE_PROJECT_DIR", ""),
    )
    for cand in candidates:
        if isinstance(cand, str) and cand.strip():
            return cand.strip()
    try:
        return os.getcwd()
    except OSError:
        return None


def _win_loopback_hosts() -> frozenset[str]:
    """Return local hostnames considered loopback for UNC resolution (zero DNS)."""
    import socket

    hosts = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
    comp = (os.environ.get("COMPUTERNAME") or "").strip().lower()
    dom = (os.environ.get("USERDNSDOMAIN") or "").strip().lower()
    if comp:
        hosts.add(comp)
        if dom:
            hosts.add(f"{comp}.{dom}")
    try:
        hn = socket.gethostname().strip().lower()
        if hn:
            hosts.add(hn)
    except OSError:
        pass
    return frozenset(hosts)


def _is_loopback_ip(addr: object) -> bool:
    """Return True if an ipaddress object is loopback or unspecified (0.0.0.0 / ::)."""
    return bool(getattr(addr, "is_loopback", False) or getattr(addr, "is_unspecified", False))


def _is_win_loopback_host(host: str) -> bool:
    """Return True when UNC host identifies the local machine or loopback IP."""
    import ipaddress

    h = host.lower().rstrip(".")
    if not h or h in _win_loopback_hosts():
        return True
    if h.endswith(".ipv6-literal.net"):
        h = h[: -len(".ipv6-literal.net")].split("s", 1)[0].split("%", 1)[0].replace("-", ":")
    try:
        addr = ipaddress.ip_address(h.strip("[]"))
    except ValueError:
        return False
    mapped = getattr(addr, "ipv4_mapped", None)
    return _is_loopback_ip(addr) or (mapped is not None and _is_loopback_ip(mapped))


def _parse_share_entry(name: str, val: object, shares: dict[str, str]) -> None:
    """Record Path=<dir> from one LanmanServer Shares REG_MULTI_SZ value."""
    if not isinstance(val, (list, tuple)):
        return
    for entry in val:
        if isinstance(entry, str) and entry.lower().startswith("path="):
            shares[name.lower()] = entry[5:]
            return


def _win_local_shares() -> dict[str, str] | None:
    """Read local LanmanServer Shares table via winreg; return None if unreadable on Windows."""
    if os.name != "nt":
        return {}
    try:
        import winreg

        shares: dict[str, str] = {}
        key_path = r"SYSTEM\CurrentControlSet\Services\LanmanServer\Shares"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
            idx = 0
            while True:
                try:
                    name, val, _ = winreg.EnumValue(key, idx)
                except OSError:
                    break
                idx += 1
                _parse_share_entry(name, val, shares)
        return shares
    except OSError:
        return None


def _win_split_unc(w: str) -> tuple[str, str, str] | None:
    """Extract (host, share, tail) from a backslash-normalized UNC path, or None if incomplete."""
    parts = [seg for seg in w[2:].split("\\") if seg]
    if len(parts) < 2:
        return None
    return parts[0], parts[1], "\\".join(parts[2:])


def _win_admin_share_path(share: str, tail: str) -> str | None:
    """Resolve X$ or ADMIN$ loopback share name, or None for non-admin shares."""
    import ntpath

    if len(share) == 2 and share[1] == "$":
        if share[0].isalpha():
            return f"{share[0].upper()}:\\{tail}"
    if share.lower() == "admin$":
        sys_root = os.environ.get("SystemRoot") or "C:\\Windows"
        return ntpath.join(sys_root, tail) if tail else sys_root
    return None


def _win_map_loopback_unc(
    share: str,
    tail: str,
    raw: str,
    shares: dict[str, str] | None,
) -> tuple[str | None, str | None]:
    """Resolve one loopback UNC share name to its local path or fail closed."""
    import ntpath

    admin = _win_admin_share_path(share, tail)
    if admin is not None:
        return admin, None
    share_low = share.lower()
    if shares is None or share_low not in shares:
        return None, f"Unmapped loopback UNC share in Windows path: {raw}"
    base = shares[share_low]
    return (ntpath.join(base, tail) if tail else base), None


def _win_map_unc(w: str, raw: str, shares: dict[str, str] | None) -> tuple[str | None, str | None]:
    """Fold loopback UNC admin/local shares; preserve remote/WSL UNC or fail closed on unknown local share."""
    split = _win_split_unc(w)
    if split is None:
        return None, f"Incomplete Windows UNC path: {raw}"
    host, share, tail = split
    if not _is_win_loopback_host(host):
        return w, None
    return _win_map_loopback_unc(share, tail, raw, shares)


def _win_strip_device_prefix(w: str, raw: str) -> tuple[str | None, str | None]:
    """Strip \\\\?\\, \\\\.\\, or \\??\\ prefixes when targeting a drive or UNC root."""
    if not w.startswith(("\\\\?\\", "\\\\.\\", "\\??\\")):
        return w, None
    rest = w[4:]
    if rest[:4].lower() == "unc\\":
        return "\\\\" + rest[4:], None
    is_drv = len(rest) >= 3 and rest[0].isalpha() and rest[1:3] == ":\\"
    if is_drv:
        return rest, None
    return None, f"Unsupported Windows device path: {raw}"


def _win_unfold_prefix(w: str, raw: str, shares: dict[str, str] | None) -> tuple[str | None, str | None]:
    """Unfold Win32/NT device prefixes and reject unsupported namespaces or drive-relative paths."""
    stripped, err = _win_strip_device_prefix(w, raw)
    if err or stripped is None:
        return None, err
    has_drv = len(stripped) >= 2 and stripped[0].isalpha() and stripped[1] == ":"
    if has_drv and (len(stripped) == 2 or stripped[2] != "\\"):
        return None, f"Drive-relative Windows path unresolved: {raw}"
    if stripped.startswith("\\\\"):
        return _win_map_unc(stripped, raw, shares)
    return stripped, None


def _win_clean_segments(tail: str, raw: str) -> tuple[list[str] | None, str | None]:
    """Strip NTFS stream suffixes and Win32 trailing dots/spaces cleanly per segment."""
    out: list[str] = []
    for seg in tail.split("\\"):
        if not seg:
            continue
        base = seg.split(":", 1)[0]
        if not base:
            return None, f"Empty stream stem in Windows path: {raw}"
        if not base.strip(" "):
            return None, f"Whitespace-only Windows path segment: {raw}"
        sp_trim = base.rstrip(" ")
        if sp_trim in (".", ".."):
            out.append(sp_trim)
            continue
        cleaned = base.rstrip(". ")
        if not cleaned:
            if not base.startswith("."):
                return None, f"Invalid Windows path segment: {raw}"
            cleaned = "..."
        out.append(cleaned)
    return out, None


def _win_split_root_and_tail(w: str) -> tuple[str, str, bool]:
    """Split unfolded Windows path into (root_prefix, tail, is_rooted)."""
    import ntpath

    if len(w) >= 3 and w[0].isalpha() and w[1:3] == ":\\":
        return w[:3], w[3:], True
    if w.startswith("\\\\"):
        drv, rest = ntpath.splitdrive(w)
        return (drv + "\\", rest.lstrip("\\"), True) if drv else ("", w, False)
    if w.startswith("\\"):
        return "\\", w.lstrip("\\"), True
    return "", w, False


def _win_join_base(base_cwd: str, suffix: str, is_drive_rooted: bool) -> str:
    """Join a relative or drive-rooted Windows suffix onto base_cwd cleanly across Python 3.11/3.13."""
    import ntpath

    if is_drive_rooted:
        drv, _ = ntpath.splitdrive(base_cwd)
        return (drv + "\\" + suffix) if drv else ("\\" + suffix)
    return ntpath.join(base_cwd, suffix or ".")


def _win_finish_fold(
    root_part: str,
    clean_rel: str,
    is_rooted: bool,
    raw: str,
    base_cwd: str | None,
) -> tuple[list[str], str | None, str | None]:
    """Join cleaned Windows segments onto root or base_cwd and normalize."""
    import ntpath

    if is_rooted and root_part != "\\":
        pre_norm = root_part + clean_rel
        return [ntpath.normpath(pre_norm)], pre_norm, None
    if not base_cwd:
        return [], None, f"Relative Windows path without working directory: {raw}"
    pre_norm = _win_join_base(base_cwd, clean_rel, root_part == "\\")
    out = [ntpath.normpath(pre_norm)]
    if not is_rooted and clean_rel:
        out.append(ntpath.normpath(clean_rel))
    return list(dict.fromkeys(out)), pre_norm, None


def _win_fold_lexical(
    raw: str,
    base_cwd: str | None,
    shares: dict[str, str] | None = None,
) -> tuple[list[str], str | None, str | None]:
    """Lexically fold Windows aliases; return (folded_forms, pre_norm_abs, err_msg)."""
    if "\x00" in raw or len(raw) > _PATH_MAX_CHARS:
        return [], None, f"Invalid or oversized Windows path: {raw[:80]}"
    w = raw.strip().replace("/", "\\")
    if not w:
        return [], None, None
    unfolded, err = _win_unfold_prefix(w, raw, shares)
    if err or unfolded is None:
        return [], None, err or f"Unresolved Windows path: {raw}"
    root_part, tail, is_rooted = _win_split_root_and_tail(unfolded)
    segs, seg_err = _win_clean_segments(tail, raw)
    if seg_err or segs is None:
        return [], None, seg_err
    return _win_finish_fold(root_part, "\\".join(segs), is_rooted, raw, base_cwd)


_POSIX_MAX_SYMLINKS = 40


def _posix_is_proc_self(norm_p: str) -> bool:
    """Return True if POSIX path targets /proc/self, /proc/thread-self, /proc/<pid>, or /dev/fd."""
    return _rx_search(r"^/+(?:proc/+(?:self|thread-self|\d+)|dev/+fd)(?:/|$)", norm_p) is not None


def _posix_fold_lexical(raw: str, base_cwd: str | None) -> tuple[list[str], str | None, str | None]:
    """Lexically fold POSIX path preserving colons; return (folded_forms, joined_raw, err_msg)."""
    import posixpath

    if "\x00" in raw or len(raw) > _PATH_MAX_CHARS:
        return [], None, f"Invalid or oversized POSIX path: {raw[:80]}"
    p = raw.strip()
    if not p:
        return [], None, None
    if p.startswith("/"):
        norm_abs = posixpath.normpath(p)
        if _posix_is_proc_self(norm_abs):
            return [], None, f"Blocked process-self POSIX path: {raw}"
        return [norm_abs], p, None
    if not base_cwd:
        return [], None, f"Relative POSIX path without working directory: {raw}"
    joined = posixpath.join(base_cwd.replace("\\", "/"), p)
    norm_abs = posixpath.normpath(joined)
    if _posix_is_proc_self(norm_abs):
        return [], None, f"Blocked process-self POSIX path: {raw}"
    out = [norm_abs]
    norm_rel = posixpath.normpath(p)
    if norm_rel:
        out.append(norm_rel)
    return list(dict.fromkeys(out)), joined, None


def _is_link_or_junction(path: str) -> bool:
    """Return True if path is a symlink or Windows NTFS junction (Python 3.11+ safe, no ctypes)."""
    import stat

    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    if os.name == "nt":
        tag = getattr(st, "st_reparse_tag", 0)
        return tag in (0xA0000003, 0xA000000C)
    return False


def _canon_anchor_target(
    path: str,
    base_cwd: str | None,
    shares: dict[str, str] | None,
    is_win: bool,
) -> str | None:
    """Resolve an anchor link path to its canonical target path."""
    try:
        rp = os.path.realpath(path)
    except OSError:
        return None
    if not is_win:
        return rp
    forms, _, err = _win_fold_lexical(rp, base_cwd, shares=shares)
    return forms[0] if not err and forms else rp


def _add_anchor_if_linked(
    path: str,
    base_cwd: str | None,
    shares: dict[str, str] | None,
    is_win: bool,
    out: list[tuple[str, str]],
) -> None:
    """Record (normcase(target), link_path) when path is a symlink or junction."""
    if not _is_link_or_junction(path):
        return
    tgt = _canon_anchor_target(path, base_cwd, shares, is_win)
    if tgt:
        out.append((os.path.normcase(tgt), path))


def _scan_anchor_root(
    root: str,
    base_cwd: str | None,
    shares: dict[str, str] | None,
    is_win: bool,
    out: list[tuple[str, str]],
) -> None:
    """Scan one root directory for linked protected anchors and 1-level sub-entries."""
    _add_anchor_if_linked(root, base_cwd, shares, is_win, out)
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                low = entry.name.lower()
                if low not in _REVERSE_TOP_EXACT and not low.startswith(".env."):
                    continue
                _add_anchor_if_linked(entry.path, base_cwd, shares, is_win, out)
                if low in _REVERSE_SUB_DIRS:
                    _scan_anchor_subdir(entry.path, base_cwd, shares, is_win, out)
    except OSError:
        pass
    for rel_parts in _REVERSE_EXTRA_REL:
        _add_anchor_if_linked(os.path.join(root, *rel_parts), base_cwd, shares, is_win, out)


def _scan_anchor_subdir(
    subdir: str,
    base_cwd: str | None,
    shares: dict[str, str] | None,
    is_win: bool,
    out: list[tuple[str, str]],
) -> None:
    """Scan up to 64 child entries inside a protected harness/secret directory."""
    try:
        with os.scandir(subdir) as entries:
            for idx, sub in enumerate(entries):
                if idx >= 64:
                    break
                _add_anchor_if_linked(sub.path, base_cwd, shares, is_win, out)
    except OSError:
        pass


def _collect_reverse_anchors(
    base_cwd: str | None,
    shares: dict[str, str] | None,
    is_win: bool,
) -> list[tuple[str, str]]:
    """Collect (normcase(target), link_path) for linked anchors across workspace and home roots."""
    try:
        home = os.path.expanduser("~")
    except OSError:
        home = ""
    raw_roots = (
        base_cwd or "",
        os.environ.get("CLAUDE_PROJECT_DIR", ""),
        os.environ.get("CODEX_PROJECT_DIR", ""),
        os.environ.get("OPENCODE_PROJECT_DIR", ""),
        home,
    )
    seen: set[str] = set()
    anchors: list[tuple[str, str]] = []
    for root in raw_roots:
        if not root or not os.path.isdir(root):
            continue
        key = os.path.normcase(root)
        if key in seen:
            continue
        seen.add(key)
        _scan_anchor_root(root, base_cwd, shares, is_win, anchors)
    return anchors


def _has_scratch_segment(path_str: str) -> bool:
    """Return True if any directory component of path_str is 'scratch'."""
    parts = path_str.replace("/", "\\").split("\\")
    return any(p.lower() == "scratch" for p in parts if p)


def _clean_non_scratch_roots(base_cwd: str | None) -> list[str]:
    """Return unique canonical workspace/project roots that lie outside scratch/."""
    raw_roots = (
        base_cwd or "",
        os.environ.get("CLAUDE_PROJECT_DIR", ""),
        os.environ.get("CODEX_PROJECT_DIR", ""),
        os.environ.get("OPENCODE_PROJECT_DIR", ""),
    )
    roots: list[str] = []
    for root in raw_roots:
        if not root or _has_scratch_segment(root):
            continue
        r_norm = os.path.realpath(root) if os.path.exists(root) else root
        r_clean = r_norm.rstrip("\\/")
        if r_clean and not _has_scratch_segment(r_clean):
            roots.append(r_clean)
    return list(dict.fromkeys(roots))


def _relative_forms(spellings: list[str], base_cwd: str | None, is_win: bool) -> list[str]:
    """Generate root-relative spellings for roots outside scratch/."""
    sep = "\\" if is_win else "/"
    out: list[str] = []
    for root in _clean_non_scratch_roots(base_cwd):
        pref = os.path.normcase(root + sep)
        for sp in spellings:
            if os.path.normcase(sp).startswith(pref) and len(sp) > len(pref):
                out.append(sp[len(pref) :])
    return out


def _apply_reverse_anchors(
    spellings: list[str],
    anchors: list[tuple[str, str]],
    is_win: bool,
) -> list[str]:
    """Map any spelling targeting an anchor's real target back under the anchor's link name."""
    sep = "\\" if is_win else "/"
    out: list[str] = []
    for sp in spellings:
        sp_nc = os.path.normcase(sp)
        for tgt_nc, link_path in anchors:
            tgt_clean = tgt_nc.rstrip("\\/")
            if sp_nc == tgt_clean:
                out.append(link_path)
            elif sp_nc.startswith(tgt_clean + sep):
                out.append(link_path.rstrip("\\/") + sep + sp[len(tgt_clean) + 1 :])
    return out


def _win_realpath_forms(
    lex_forms: list[str],
    pre_norm: str | None,
    base_cwd: str | None,
    shares: dict[str, str] | None,
) -> tuple[list[str], str | None]:
    """Resolve Windows realpath on folded and pre-normpath targets and re-fold."""
    cands = [lex_forms[0]]
    if pre_norm and pre_norm != lex_forms[0]:
        cands.append(pre_norm)
    out: list[str] = []
    for cand in cands:
        try:
            rp = os.path.realpath(cand)
        except OSError as exc:
            return [], f"Cannot resolve path ({_safe_error_text(exc)})"
        refolded, _, err = _win_fold_lexical(rp, base_cwd, shares=shares)
        if err:
            return [], err
        out.extend(refolded)
    return out, None


def _posix_abs_start(joined_raw: str) -> tuple[str | None, str | None]:
    """Return an absolute POSIX starting path for symlink walking, or (None, err)."""
    import posixpath

    if joined_raw.startswith("/"):
        return joined_raw, None
    try:
        cwd = os.getcwd().replace("\\", "/")
    except OSError as exc:
        return None, f"Cannot resolve cwd ({_safe_error_text(exc)})"
    if not cwd.startswith("/"):
        return None, None
    return posixpath.join(cwd, joined_raw), None


def _posix_push_segments(stack: list[str], raw: str) -> None:
    """Push non-empty, non-dot POSIX path segments onto stack in traversal order."""
    for seg in reversed(raw.split("/")):
        if seg and seg != ".":
            stack.append(seg)


def _posix_read_symlink(path: str) -> tuple[str | None, str | None]:
    """Return (link_target, err_msg) if path is a POSIX symlink, or (None, None)."""
    import stat

    try:
        st = os.lstat(path)
    except OSError:
        return None, None
    if not stat.S_ISLNK(st.st_mode):
        return None, None
    try:
        return os.readlink(path), None
    except OSError as exc:
        return None, f"Cannot read symlink ({_safe_error_text(exc)})"


def _posix_advance_link(
    cur: str,
    nxt: str,
    stack: list[str],
    hops: int,
    raw: str,
) -> tuple[str, int, str | None]:
    """Advance past one non-symlink component or expand a symlink with bounded hops."""
    target, link_err = _posix_read_symlink(nxt)
    if link_err:
        return cur, hops, link_err
    if target is None:
        return nxt, hops, None
    hops += 1
    if hops > _POSIX_MAX_SYMLINKS:
        return cur, hops, f"Excessive POSIX symlink indirection: {raw}"
    _posix_push_segments(stack, target)
    return ("/" if target.startswith("/") else cur), hops, None


def _posix_check_proc_links(joined_raw: str) -> str | None:
    """Walk POSIX components expanding symlinks to catch /proc/self or /dev/fd hops before realpath."""
    import posixpath

    start, err = _posix_abs_start(joined_raw)
    if err or not start:
        return err
    cur, hops = "/", 0
    stack: list[str] = []
    _posix_push_segments(stack, start)
    while stack:
        seg = stack.pop()
        if seg == "..":
            cur = posixpath.dirname(cur)
            continue
        nxt = posixpath.join(cur, seg)
        if _posix_is_proc_self(nxt):
            return f"Blocked process-self POSIX path: {joined_raw}"
        cur, hops, step_err = _posix_advance_link(cur, nxt, stack, hops, joined_raw)
        if step_err:
            return step_err
    return None


def _posix_realpath_forms(joined_raw: str | None) -> tuple[list[str], str | None]:
    """Resolve POSIX realpath on raw cwd-joined spelling before normpath."""
    import posixpath

    if not joined_raw:
        return [], None
    link_err = _posix_check_proc_links(joined_raw)
    if link_err:
        return [], link_err
    try:
        rp = os.path.realpath(joined_raw)
    except OSError as exc:
        return [], f"Cannot resolve path ({_safe_error_text(exc)})"
    if _posix_is_proc_self(rp):
        return [], f"Blocked resolved process-self path: {joined_raw}"
    norm_rp = posixpath.normpath(rp)
    return ([rp, norm_rp] if norm_rp != rp else [rp]), None


def _resolve_lex_and_real(
    raw: str,
    base_cwd: str | None,
    shares: dict[str, str] | None,
    win: bool,
) -> tuple[list[str], list[str], str | None]:
    """Run lexical folding plus kernel realpath for Windows or POSIX."""
    if win:
        lex, pre_norm, err = _win_fold_lexical(raw, base_cwd, shares=shares)
        if err or not lex:
            return [], [], err
        rp_forms, rp_err = _win_realpath_forms(lex, pre_norm, base_cwd, shares)
        return lex, rp_forms, rp_err
    lex, joined_raw, err = _posix_fold_lexical(raw, base_cwd)
    if err:
        return [], [], err
    rp_forms, rp_err = _posix_realpath_forms(joined_raw)
    return lex, rp_forms, rp_err


def _dedup_extra_spellings(all_forms: list[str], raw: str) -> list[str]:
    """Return unique non-empty spellings distinct from raw under normcase."""
    seen = {os.path.normcase(raw)}
    extras: list[str] = []
    for sp in all_forms:
        if not sp:
            continue
        k = os.path.normcase(sp)
        if k not in seen:
            seen.add(k)
            extras.append(sp)
    return extras


def _expand_spellings(
    raw: str,
    ctx: dict,
    base_cwd: str | None,
    anchors: list[tuple[str, str]],
    shares: dict[str, str] | None,
    is_win: bool | None = None,
) -> tuple[list[str], str | None, str]:
    """Return (extra_spellings_deduped, fail_closed_err, canonical_spelling)."""
    win = (os.name == "nt") if is_win is None else is_win
    lex, rp_forms, err = _resolve_lex_and_real(raw, base_cwd, shares, win)
    if err:
        return [], err, raw
    all_forms = list(dict.fromkeys([*lex, *rp_forms]))
    all_forms.extend(_apply_reverse_anchors(all_forms, anchors, win))
    all_forms.extend(_relative_forms(all_forms, base_cwd, win))
    canon = rp_forms[0] if rp_forms else (lex[0] if lex else raw)
    return _dedup_extra_spellings(all_forms, raw), None, canon


def _rewrite_v4a_headers(patch_text: str, mapping: dict[str, str]) -> str:
    """Rewrite only matching V4A File: and Move to: headers, leaving sibling blocks and diffs intact."""

    def _sub_hdr(m: re.Match[str]) -> str:
        raw_p = (m.group(1) or m.group(2) or "").strip()
        rep = mapping.get(raw_p)
        if not rep:
            return m.group(0)
        line = m.group(0)
        colon_idx = line.find(":")
        return line[: colon_idx + 1] + " " + rep

    return _rx(_V4A_HEADER_PAT).sub(_sub_hdr, patch_text)


def _map_str_item(val: object, mapping: dict[str, str]):
    """Replace val using exact or stripped match in mapping when val is a string."""
    if not isinstance(val, str):
        return val
    return mapping.get(val) or mapping.get(val.strip()) or val


def _rewrite_path_container(src: dict, mapping: dict[str, str]) -> dict:
    """Return a shallow copy of src with matching path and path-list keys replaced."""
    out = dict(src)
    for key in _PATH_ARG_KEYS:
        if key in out:
            out[key] = _map_str_item(out[key], mapping)
    for key in _PATH_LIST_ARG_KEYS:
        vals = out.get(key)
        if isinstance(vals, list):
            out[key] = [_map_str_item(item, mapping) for item in vals]
    return out


def _rewrite_v4a_fields(out: dict, mapping: dict[str, str]) -> None:
    """Rewrite V4A headers inside any present patch container field."""
    for v4a_key in ("patch", "patchText", "input", "command"):
        raw_patch = out.get(v4a_key)
        if isinstance(raw_patch, str) and "*** Begin Patch" in raw_patch:
            out[v4a_key] = _rewrite_v4a_headers(raw_patch, mapping)


def _rewrite_args_for_map(args: dict, mapping: dict[str, str], tool: str) -> dict:
    """Return a copy of tool args with exact raw->replacement path rewriting (never mutating input)."""
    out = _rewrite_path_container(args, mapping)
    for nested_key in ("Arguments", "arguments"):
        nested = out.get(nested_key)
        if isinstance(nested, dict):
            out[nested_key] = _rewrite_path_container(nested, mapping)
    _rewrite_v4a_fields(out, mapping)
    if tool == "run_workflow" and "ScriptPath" in out:
        out["ScriptPath"] = _map_str_item(out["ScriptPath"], mapping)
    return out


def _make_rewritten_ctx(ctx: dict, mapping: dict[str, str]) -> dict:
    """Build a side-effect-free child context with rewritten path containers."""
    new_args = _rewrite_args_for_map(ctx["args"], mapping, ctx["tool"])
    paths, texts, has_v4a = _extract_paths_and_texts(new_args)
    return {
        **ctx,
        "args": new_args,
        "paths": paths,
        "texts": texts,
        "has_v4a": has_v4a,
    }


def _collect_alias_raw_paths(ctx: dict) -> list[str]:
    """Return unique path strings evaluated by path rules in ctx."""
    raws = list(ctx["paths"])
    if ctx["tool"] == "run_workflow":
        sp = _first_exact_str(ctx["args"], "ScriptPath").strip()
        if sp:
            raws.append(sp)
    return list(dict.fromkeys(raws))


def _run_path_checks_readonly(child_ctx: dict, is_tainted: bool) -> tuple[str, str, str] | None:
    """Run all side-effect-free path-bearing checks on one rewritten context."""
    checks = (
        lambda: _check_secret_access(child_ctx),
        lambda: _check_self_tampering(child_ctx),
        lambda: _check_generated_write(child_ctx),
        lambda: _check_stage_gates(child_ctx),
        lambda: _check_workflow_script_path(child_ctx),
        lambda: _check_rubric_and_exfil(child_ctx, is_tainted),
    )
    best: tuple[str, str, str] | None = None
    for fn in checks:
        best = _merge_hit(best, fn())
        if _is_deny(best):
            return best
    return best


def _build_alias_rewrites(
    raws: list[str],
    ctx: dict,
    base_cwd: str | None,
    anchors: list[tuple[str, str]],
    shares: dict[str, str] | None,
    is_win: bool,
) -> tuple[list[dict[str, str]], tuple[str, str, str] | None]:
    """Expand each raw path and collect single-path plus all-canonical rewrite maps."""
    canon_map: dict[str, str] = {}
    rewrites: list[dict[str, str]] = []
    for raw in raws:
        extras, err, canon = _expand_spellings(raw, ctx, base_cwd, anchors, shares, is_win=is_win)
        if err:
            return [], ("deny", "fail-closed-path-unresolved", f"Fail-closed: {err}")
        canon_map[raw] = canon
        for sp in extras:
            rewrites.append({raw: sp})
    if len(raws) > 1 and any(canon_map[r] != r for r in raws):
        rewrites.append(canon_map)
    return rewrites, None


def _eval_alias_pass_sync(ctx: dict, is_tainted: bool) -> tuple[str, str, str] | None:
    """Expand spellings and evaluate read-only path checks across all alias variants."""
    raws = _collect_alias_raw_paths(ctx)
    if not raws:
        return None
    base_cwd = _effective_base_cwd(ctx)
    is_win = os.name == "nt"
    shares = _win_local_shares() if is_win else {}
    anchors = _collect_reverse_anchors(base_cwd, shares, is_win)
    rewrites, err_hit = _build_alias_rewrites(raws, ctx, base_cwd, anchors, shares, is_win)
    if err_hit is not None:
        return err_hit
    best: tuple[str, str, str] | None = None
    for mapping in rewrites:
        hit = _run_path_checks_readonly(_make_rewritten_ctx(ctx, mapping), is_tainted)
        best = _merge_hit(best, hit)
        if _is_deny(best):
            return best
    return best


def _alias_worker(ctx: dict, is_tainted: bool, box: list) -> None:
    """Run alias expansion and path checks inside a daemon thread capturing errors fail-closed."""
    try:
        box.append(_eval_alias_pass_sync(ctx, is_tainted))
    except Exception as exc:
        msg = f"Fail-closed: path alias resolution error ({_safe_error_text(exc)})"
        box.append(("deny", "fail-closed-path-unresolved", msg))


def _run_alias_pass(
    ctx: dict,
    is_tainted: bool,
    deadline: float | None = None,
) -> tuple[tuple[str, str, str] | None, bool]:
    """Run alias closure under bounded deadline; return (hit, timed_out)."""
    if not _collect_alias_raw_paths(ctx):
        return None, False
    import threading

    budget = _ALIAS_BUDGET_S
    if deadline is not None:
        budget = min(_ALIAS_BUDGET_S, max(0.05, deadline - time.monotonic() - 0.2))
    box: list = []
    try:
        worker = threading.Thread(target=_alias_worker, args=(ctx, is_tainted, box), daemon=True)
        worker.start()
        worker.join(budget)
    except Exception as exc:
        msg = f"Fail-closed: alias worker failed ({_safe_error_text(exc)})"
        return ("deny", "fail-closed-path-unresolved", msg), True
    if worker.is_alive() or not box:
        return ("deny", "fail-closed-path-unresolved", "Fail-closed: path alias resolution timed out"), True
    return box[0], False


def _check_secret_access(ctx: dict) -> tuple[str, str, str] | None:
    """Enforce secret-file-access rule across read, search, write, and patch paths."""
    for raw in ctx["paths"]:
        norm = _norm_path(raw)
        if not _rx_search(_SECRET_EXEMPT_PAT, norm) and _rx_search(_SECRET_PATH_PAT, norm):
            return ("deny", "secret-file-access", f"Blocked secret path access: {raw}")
    return None


def _is_mutating_file_tool(ctx: dict) -> bool:
    return ctx["tool"] in _MUTATE_TOOLS or ctx["has_v4a"]


def _v4a_signed_lines(hunk_lines: list[str], prefix: str) -> list[str]:
    """Extract added (+) or removed (-) lines from one V4A hunk."""
    skip = prefix * 3
    return [ln[1:] for ln in hunk_lines if ln.startswith(prefix) and not ln.startswith(skip)]


def _v4a_hunk_unheaded(hunk_lines: list[str]) -> bool:
    """Return True if a V4A hunk adds or deletes lines without a leading section header."""
    added = _v4a_signed_lines(hunk_lines, "+")
    removed = _v4a_signed_lines(hunk_lines, "-")
    if not added and not removed:
        return False
    if not added or _rx_search(_SECTION_HEADER_PAT, "\n".join(added)) is None:
        return True
    return bool(removed) and _rx_search(_SECTION_HEADER_PAT, "\n".join(removed)) is None


def _v4a_file_needs_pkg_ask(op: str, path: str, body_lines: list[str]) -> bool:
    """Return True if a V4A Update/Delete on pyproject.toml/setup.cfg/tox.ini lacks section headers."""
    if not _rx_search(_PKG_MANIFEST_PAT, _norm_path(path)):
        return False
    if op == "Delete":
        return True
    if op != "Update":
        return False
    hunks: list[list[str]] = [[]]
    for ln in body_lines:
        if ln.startswith("@@"):
            hunks.append([])
        else:
            hunks[-1].append(ln)
    return any(_v4a_hunk_unheaded(h) for h in hunks)


def _v4a_file_blocks(patch_text: str) -> list[tuple[str, str, str]]:
    """Return list of (op, path, block_text) for each V4A file section."""
    hdr_pat = _rx(r"(?m)^\*\*\*\s+(Add|Update|Delete)\s+File:\s*(.+)$")
    matches = list(hdr_pat.finditer(patch_text or ""))
    out: list[tuple[str, str, str]] = []
    for idx, m in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(patch_text)
        out.append((m.group(1), m.group(2).strip(), patch_text[m.end() : end]))
    return out


def _v4a_block_move_targets(block: str) -> list[str]:
    """Return normalized destination paths declared via '*** Move to:' inside a V4A block."""
    return [
        _norm_path(ln.split(":", 1)[1].strip())
        for ln in block.splitlines()
        if ln.startswith("*** Move to:") and ":" in ln
    ]


def _v4a_has_unheaded_pkg_hunk(patch_text: str) -> bool:
    """Inspect each V4A file block and @@ hunk independently for pkg manifest partial edits."""
    for op, path, block in _v4a_file_blocks(patch_text):
        if any(_rx_search(_PKG_MANIFEST_PAT, dst) for dst in _v4a_block_move_targets(block)):
            return True
        body = [ln for ln in block.splitlines() if not ln.startswith("*** ")]
        if _v4a_file_needs_pkg_ask(op, path, body):
            return True
    return False


def _v4a_raw_patch(ctx: dict) -> str:
    """Extract raw V4A patch payload from ctx args when present."""
    args = ctx.get("args")
    if not isinstance(args, dict):
        return ""
    return _first_exact_str(args, "patch", "patchText", "input", "command")


def _v4a_pkg_removed_text(patch_raw: str, norm: str) -> str:
    """Extract V4A '-' removed lines for blocks affecting pkg manifest norm."""
    removed: list[str] = []
    for _, path, block in _v4a_file_blocks(patch_raw):
        if _norm_path(path) == norm or norm in _v4a_block_move_targets(block):
            removed.extend(_v4a_signed_lines(block.splitlines(), "-"))
    return "\n".join(removed)


def _extract_pkg_old_text(ctx: dict) -> str:
    """Extract replaced old text from partial-edit args for package manifest checks."""
    args = ctx.get("args")
    if not isinstance(args, dict):
        return ""
    parts = _collect_str_args(args, _PKG_OLD_TEXT_KEYS, strip_vals=False)
    parts.extend(_extract_chunk_texts(args, _PKG_OLD_CHUNK_KEYS))
    return "\n".join(parts)


def _pkg_old_blobs(ctx: dict) -> list[str]:
    """Collect combined and per-chunk replaced text from package manifest args."""
    old_joined = _extract_pkg_old_text(ctx)
    out = [old_joined] if old_joined else []
    args = ctx.get("args")
    if isinstance(args, dict):
        out.extend(_extract_chunk_texts(args, _PKG_OLD_CHUNK_KEYS))
    return out


def _v4a_removed_blob(ctx: dict, norm: str) -> list[str]:
    """Return singleton list with V4A-removed pkg manifest lines when present."""
    if not ctx.get("has_v4a"):
        return []
    v4a_del = _v4a_pkg_removed_text(_v4a_raw_patch(ctx), norm)
    return [v4a_del] if v4a_del else []


def _iter_pkg_tamper_blobs(ctx: dict, norm: str, joined_text: str) -> list[str]:
    """Return separate new, replaced, and V4A-removed manifest payloads for scanning."""
    blobs = [t for t in (joined_text, *(ctx.get("texts") or ())) if t]
    if _rx_search(_PKG_MANIFEST_PAT, norm):
        blobs.extend(_pkg_old_blobs(ctx))
        blobs.extend(_v4a_removed_blob(ctx, norm))
    return list(dict.fromkeys(blobs))


def _texts_lack_leading_header(texts: list[str]) -> bool:
    """Return True if texts is empty or any replacement lacks a leading [section] header."""
    if not texts:
        return True
    return any(_rx_search(_SECTION_HEADER_PAT, txt) is None for txt in texts)


def _is_partial_pkg_manifest_edit(ctx: dict, norm: str) -> bool:
    """Return True if a partial edit to pyproject.toml/setup.cfg/tox.ini lacks section headers."""
    if not _rx_search(_PKG_MANIFEST_PAT, norm):
        return False
    if ctx["has_v4a"]:
        patch_raw = _v4a_raw_patch(ctx)
        if patch_raw:
            return _v4a_has_unheaded_pkg_hunk(patch_raw)
    elif ctx["tool"] not in _PARTIAL_EDIT_TOOLS:
        return False
    return _texts_lack_leading_header(ctx["texts"])


def _candidate_pkg_paths(raw: str, ctx: dict) -> list:
    """Resolve candidate on-disk paths for an existing package manifest."""
    from pathlib import Path

    cand_path = Path(raw)
    if cand_path.is_absolute():
        return [cand_path]
    roots = (
        ctx.get("cwd") or "",
        os.environ.get("CLAUDE_PROJECT_DIR", ""),
        os.environ.get("CODEX_PROJECT_DIR", ""),
        os.environ.get("OPENCODE_PROJECT_DIR", ""),
        os.getcwd() if ctx.get("harness") else "",
    )
    return [Path(base) / cand_path for base in roots if base]


def _read_existing_pkg_manifest(raw: str, ctx: dict) -> str:
    """Read up to 131072 bytes of an existing package manifest on disk."""
    for path in _candidate_pkg_paths(raw, ctx):
        try:
            if path.is_file():
                with open(path, "rb") as fh:
                    return fh.read(131072).decode("utf-8", errors="replace")
        except OSError:
            continue
    return ""


def _check_pkg_overwrite_tamper(
    pis, ctx: dict, raw: str, norm: str
) -> tuple[str, str, str] | None:
    """Deny full-file overwrites that drop an existing on-disk linter/test section."""
    if ctx.get("tool") not in _FULL_WRITE_TOOLS or not _rx_search(_PKG_MANIFEST_PAT, norm):
        return None
    existing_text = _read_existing_pkg_manifest(raw, ctx)
    if existing_text:
        tamper = pis.check_config_tamper(raw, existing_text)
        if tamper.get("blocked"):
            return ("deny", "harness-config-self-tampering", tamper["reason"])
    return None


def _scan_pkg_tamper_blobs(
    pis, ctx: dict, raw: str, norm: str, joined_text: str
) -> tuple[str, str, str] | None:
    """Scan each manifest payload independently so valid TOML blocks stay parseable."""
    blobs = _iter_pkg_tamper_blobs(ctx, norm, joined_text)
    for blob in blobs or [""]:
        tamper = pis.check_config_tamper(raw, blob)
        if tamper.get("blocked"):
            return ("deny", "harness-config-self-tampering", tamper["reason"])
    return None


_REVIEW_RULE = "pyproject-tool-section-review"
_REVIEW_CAP = 131072
_REVIEW_MAX_LEAVES = 40
_REVIEW_MAX_VALUE = 120
_REVIEW_COVERED = frozenset({"ruff", "ty", "pytest"})
_REVIEW_EDIT_KEYS = frozenset({"file_path", "old_string", "new_string", "replace_all"})
_REVIEW_MULTI_KEYS = frozenset({"file_path", "edits"})
_REVIEW_ITEM_KEYS = frozenset({"old_string", "new_string", "replace_all"})
_REVIEW_NEUTRAL_KEYS = frozenset({
    "line-length", "indent-width", "target-version", "quote-style", "indent-style",
    "line-ending", "docstring-code-format", "minversion", "markers",
})
_REVIEW_GROWING_KEYS = frozenset({"select", "extend-select"})
_REVIEW_PYTEST_BAD_SHORT = frozenset("cpo")
_REVIEW_PYTEST_ARG_SHORT = frozenset("kmrWn")
_REVIEW_PYTEST_BAD_LONG = frozenset({"--config-file", "--rootdir", "--confcutdir", "--override-ini", "--pyargs"})
_REVIEW_PLAIN_KEY_PAT = r"\A[A-Za-z0-9_-]+\Z"
_REVIEW_ABSENT = object()
_REVIEW_HUMAN_ENTRYPOINTS = frozenset({"cli"})
_REVIEW_HOST_BLOCK_VARS = ("OPENBOT_AGENT_PROCESS", "CLAUDE_AGENT_SDK_CLIENT_APP", "CLAUDE_AGENT_SDK_VERSION")


def _review_tomllib():
    """Return the stdlib TOML parser, or None when this interpreter lacks it."""
    try:
        import tomllib
    except ImportError:
        return None
    return tomllib


def _review_item(item, allowed: frozenset) -> tuple[str, str, bool] | None:
    """Validate one Edit-shaped mapping and return (old, new, replace_all)."""
    if not isinstance(item, dict) or not set(item) <= allowed:
        return None
    old, new = item.get("old_string"), item.get("new_string")
    rep = item.get("replace_all", False)
    if not (isinstance(old, str) and old and isinstance(new, str) and isinstance(rep, bool)):
        return None
    return None if _review_replay_risk(new) else (old, new, rep)


def _review_replay_risk(new: str) -> bool:
    """Empty or trailing-whitespace replacements may be rewritten by the Edit tool, so skip review."""
    lines = (line.removesuffix("\r") for line in new.split("\n"))
    return not new or any(line != line.rstrip() for line in lines)


def _review_multi_items(args: dict) -> list | None:
    """Return MultiEdit operations when the top-level and per-item keys are all known."""
    edits = args.get("edits")
    if not set(args) <= _REVIEW_MULTI_KEYS or not isinstance(edits, list) or not edits:
        return None
    items = [_review_item(e, _REVIEW_ITEM_KEYS) for e in edits]
    return None if any(i is None for i in items) else items


def _review_edit_list(ctx: dict) -> list | None:
    """Return the Edit/MultiEdit operations when every argument key is known, else None."""
    args, tool = ctx.get("args") or {}, ctx.get("tool")
    if tool == "MultiEdit":
        return _review_multi_items(args)
    one = _review_item(args, _REVIEW_EDIT_KEYS) if tool == "Edit" else None
    return [one] if one else None


def _review_human_host() -> bool:
    """Fail closed unless the host is the interactive terminal CLI; SDK hosts may auto-answer an ask."""
    env = os.environ
    if env.get("CLAUDE_CODE_ENTRYPOINT") not in _REVIEW_HUMAN_ENTRYPOINTS:
        return False
    if env.get("CLAUDE_CODE_SESSION_ATTENDED", "1") == "0":
        return False
    return not any(env.get(name) for name in _REVIEW_HOST_BLOCK_VARS)


def _review_eligible(ctx: dict) -> bool:
    """Only an interactive Claude Edit/MultiEdit on one pyproject.toml may reach the reviewed prompt."""
    if ctx.get("harness") != "claude" or ctx.get("perm_mode") != "default" or ctx.get("has_v4a"):
        return False
    if not _review_human_host():
        return False
    paths = ctx.get("paths") or []
    return len(paths) == 1 and os.path.basename(paths[0]).lower() == "pyproject.toml"


def _review_lf(text: str) -> str | None:
    """Convert CRLF to LF; a lone CR makes the text unreviewable."""
    text = text.replace("\r\n", "\n")
    return None if "\r" in text else text


def _review_norm_edits(edits: list | None) -> list | None:
    """Normalize edit strings to LF line endings, or None on a lone CR."""
    if edits is None:
        return None
    out = []
    for old, new, rep in edits:
        old_lf, new_lf = _review_lf(old), _review_lf(new)
        if old_lf is None or new_lf is None:
            return None
        out.append((old_lf, new_lf, rep))
    return out


def _review_resolve(raw: str, ctx: dict) -> str | None:
    """Resolve the target to exactly one existing absolute file path."""
    if os.path.isabs(raw):
        return os.path.abspath(raw) if os.path.isfile(raw) else None
    roots = (ctx.get("cwd") or "", os.environ.get("CLAUDE_PROJECT_DIR", ""))
    found = {
        os.path.normcase(os.path.abspath(os.path.join(root, raw)))
        for root in roots
        if root and os.path.isfile(os.path.join(root, raw))
    }
    return found.pop() if len(found) == 1 else None


def _review_decode(data: bytes) -> str | None:
    """Strictly decode UTF-8, drop one BOM, and require consistent line endings."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    text = text.removeprefix("\ufeff")
    crlf = text.count("\r\n")
    if crlf and crlf != text.count("\n"):
        return None
    return _review_lf(text)


def _review_read(raw: str, ctx: dict) -> tuple[str, bytes, str] | None:
    """Return (absolute path, raw bytes, LF text) for a bounded, strictly decodable manifest."""
    path = _review_resolve(raw, ctx)
    if path is None:
        return None
    try:
        with open(path, "rb") as fh:
            data = fh.read(_REVIEW_CAP + 1)
    except OSError:
        return None
    text = _review_decode(data) if len(data) <= _REVIEW_CAP else None
    return None if text is None else (path, data, text)


def _review_offsets(text: str, old: str, rep: bool) -> list[int] | None:
    """Return match offsets: exactly one without replace_all, at least one with it."""
    offs, start = [], 0
    idx = text.find(old, start)
    while idx >= 0:
        offs.append(idx)
        start = idx + len(old)
        idx = text.find(old, start)
    if not offs or (not rep and len(offs) != 1):
        return None
    return offs


def _review_simulate(text: str, edits: list) -> tuple[str, list] | None:
    """Apply edits in order and record (text the edit applied to, match offsets) per edit."""
    spans = []
    for old, new, rep in edits:
        offs = _review_offsets(text, old, rep)
        if offs is None:
            return None
        spans.append((text, offs))
        text = text.replace(old, new) if rep else text.replace(old, new, 1)
    return text, spans


def _review_parse(toml, text: str) -> dict | None:
    try:
        return toml.loads(text)
    except (ValueError, RecursionError):
        return None


def _review_flatten(node, prefix: tuple, out: dict) -> dict:
    """Flatten nested tables to {key path: leaf}; lists, scalars and empty tables are leaves."""
    if isinstance(node, dict) and node:
        for key, val in node.items():
            _review_flatten(val, prefix + (key,), out)
    else:
        out[prefix] = node
    return out


def _review_tables(node, prefix: tuple = ()) -> list[tuple]:
    """List the key paths of every table in a parsed document."""
    if not isinstance(node, dict):
        return []
    found = [prefix] if prefix else []
    for key, val in node.items():
        found.extend(_review_tables(val, prefix + (key,)))
    return found


def _review_get(node, path: tuple):
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return _REVIEW_ABSENT
        node = node[key]
    return node


def _review_is_tool(path: tuple, names) -> bool:
    return len(path) >= 2 and path[0] == "tool" and path[1] in names


def _review_scope_problem(changed: list) -> str | None:
    if all(_review_is_tool(p, _REVIEW_COVERED) for p in changed):
        return None
    return "the edit also changes settings outside [tool.ruff], [tool.ty] and [tool.pytest]"


def _review_bad_pytest_token(tok: str) -> bool:
    if tok.startswith("@"):
        return True
    if tok.startswith("--"):
        return tok.split("=", 1)[0] in _REVIEW_PYTEST_BAD_LONG
    if not tok.startswith("-"):
        return False
    for ch in tok[1:]:
        if ch in _REVIEW_PYTEST_BAD_SHORT:
            return True
        if ch in _REVIEW_PYTEST_ARG_SHORT or not ch.isalpha():
            return False
    return False


def _review_addopts_tokens(item: str) -> list[str] | None:
    """Tokens pytest may see for one addopts item: whitespace, shell-style and quote-stripped forms."""
    import shlex

    try:
        shell = shlex.split(item, posix=True)
    except ValueError:
        return None
    return item.split() + shell + [item.strip().strip("\"'")]


def _review_addopts_bad(value) -> bool:
    """Deny addopts that load other config files, plugins, or ini overrides."""
    items = value if isinstance(value, list) else [value]
    if not all(isinstance(i, str) for i in items):
        return True
    for item in items:
        tokens = _review_addopts_tokens(item)
        if tokens is None or any(_review_bad_pytest_token(tok) for tok in tokens):
            return True
    return False


def _review_path_indirection(path: tuple, post_leaves: dict) -> str | None:
    if path[:3] == ("tool", "ruff", "extend"):
        return "the edit changes tool.ruff.extend, which loads settings from another file"
    if path[1] == "ty" and any(str(c).startswith("extend") for c in path[2:]):
        return "the edit changes a tool.ty extend key, which loads settings from another file"
    is_addopts = path[1] == "pytest" and path[-1] == "addopts" and path in post_leaves
    if is_addopts and _review_addopts_bad(post_leaves[path]):
        return "the edit adds a pytest option that loads another config, plugin or ini override"
    return None


def _review_indirection_problem(changed: list, post_leaves: dict) -> str | None:
    """Deny keys that pull settings from somewhere the prompt cannot show."""
    for path in changed:
        problem = _review_path_indirection(path, post_leaves)
        if problem:
            return problem
    return None


def _review_table_problem(pre: dict, post: dict) -> str | None:
    for path in _review_tables(pre):
        if _review_is_tool(path, _REVIEW_COVERED) and not isinstance(_review_get(post, path), dict):
            return "the edit removes an existing linter/test table"
    return None


def _review_text_problem(edits: list) -> str | None:
    for old, new, _ in edits:
        for text in (old, new):
            if '"""' in text or "'''" in text:
                return "the edit text contains a multi-line string delimiter"
            if _rx_search(_BIDI_CTRL_PAT, text) or _rx_search(_ANSI_ESC_PAT, text):
                return "the edit text contains hidden control characters"
    return None


def _review_header_covered(toml, line: str) -> bool:
    """True when a table header line, parsed alone, names a covered tool table."""
    doc = _review_parse(toml, line.strip())
    path: list = []
    while isinstance(doc, dict) and len(doc) == 1:
        key, doc = next(iter(doc.items()))
        path.append(key)
        if isinstance(doc, list) and doc:
            doc = doc[-1]
    return _review_is_tool(tuple(path), _REVIEW_COVERED)


def _review_header_index(text: str) -> tuple[list[int], list[str]]:
    """Return start offsets and text of every line that looks like a table header."""
    starts, lines, pos = [], [], 0
    for line in text.split("\n"):
        if line.lstrip().startswith("["):
            starts.append(pos)
            lines.append(line)
        pos += len(line) + 1
    return starts, lines


def _review_span_problem(toml, edits: list, spans: list) -> str | None:
    """Every header in the edit text and the table owning each match must be covered."""
    import bisect

    for old, new, _ in edits:
        for line in _review_header_index(old)[1] + _review_header_index(new)[1]:
            if not _review_header_covered(toml, line):
                return "the edit text contains a table header outside the covered sections"
    for text, offs in spans:
        starts, lines = _review_header_index(text)
        for off in offs:
            idx = bisect.bisect_right(starts, off) - 1
            if idx < 0 or not _review_header_covered(toml, lines[idx]):
                return "an edit lands outside [tool.ruff], [tool.ty] or [tool.pytest]"
    return None


def _review_problem(toml, edits: list, spans: list, diff: tuple) -> str | None:
    """Run every review check in order; the first failure explains the deny."""
    changed, pre, post, post_leaves = diff
    if len(changed) > _REVIEW_MAX_LEAVES:
        return f"the edit changes {len(changed)} settings; the limit is {_REVIEW_MAX_LEAVES}"
    return (
        _review_scope_problem(changed)
        or _review_indirection_problem(changed, post_leaves)
        or _review_table_problem(pre, post)
        or _review_text_problem(edits)
        or _review_span_problem(toml, edits, spans)
    )


def _review_key(path: tuple) -> str:
    return ".".join(
        c if _rx_search(_REVIEW_PLAIN_KEY_PAT, c) else json.dumps(c, ensure_ascii=True) for c in path
    )


def _review_value(val, full: bool = False) -> str:
    """Render a value for the prompt; only NEUTRAL rows may be shortened."""
    if val is _REVIEW_ABSENT:
        return "(absent)"
    text = json.dumps(val, ensure_ascii=True, sort_keys=True, default=str)
    if full or len(text) <= _REVIEW_MAX_VALUE:
        return text
    return f"{text[:_REVIEW_MAX_VALUE]}...(+{len(text) - _REVIEW_MAX_VALUE} chars)"


def _review_is_neutral(path: tuple, old, new) -> bool:
    """NEUTRAL only for known non-loosening keys present on both sides, or select lists that only grow."""
    if old is _REVIEW_ABSENT or new is _REVIEW_ABSENT:
        return False
    if path[-1] in _REVIEW_NEUTRAL_KEYS:
        return True
    return (
        path[-1] in _REVIEW_GROWING_KEYS
        and isinstance(old, list)
        and isinstance(new, list)
        and all(item in new for item in old)
    )


def _review_prompt(abs_path: str, data: bytes, changed: list, pre_leaves: dict, post_leaves: dict) -> str:
    """Build the human-facing prompt: path, hash, and every changed key, MAY LOOSEN first."""
    import hashlib

    rows = []
    for path in changed:
        old, new = pre_leaves.get(path, _REVIEW_ABSENT), post_leaves.get(path, _REVIEW_ABSENT)
        neutral = _review_is_neutral(path, old, new)
        label = "NEUTRAL" if neutral else "MAY LOOSEN"
        key = _review_key(path)
        shown = f"{_review_value(old, full=not neutral)} -> {_review_value(new, full=not neutral)}"
        rows.append((neutral, key, f"  {label} {key}: {shown}"))
    rows.sort(key=lambda row: (row[0], row[1]))
    lines = [
        "Human review required: this edit changes only linter/test settings in pyproject.toml.",
        f"File: {json.dumps(abs_path, ensure_ascii=True)} (sha256 {hashlib.sha256(data).hexdigest()[:12]} before edit)",
        f"{len(rows)} change(s), MAY LOOSEN first:",
    ]
    lines.extend(row[2] for row in rows)
    lines.append("Approve only if you intended this. Agents cannot approve this prompt.")
    return "\n".join(lines)


def _review_inputs(ctx: dict, raw: str) -> tuple | None:
    """Collect parser, file snapshot and normalized edits, or None when review cannot run."""
    if not _review_eligible(ctx):
        return None
    toml = _review_tomllib()
    edits = _review_norm_edits(_review_edit_list(ctx))
    loaded = _review_read(raw, ctx) if toml is not None and edits is not None else None
    if loaded is None:
        return None
    return (toml, edits) + loaded


def _review_pyproject_edit(ctx: dict, raw: str, pis) -> tuple[str, str, str] | None:
    """Reviewed approval path: force_ask, deny, or None (keep today's decision)."""
    inputs = _review_inputs(ctx, raw)
    if inputs is None:
        return None
    toml, edits, abs_path, data, text = inputs
    pre = _review_parse(toml, text)
    sim = _review_simulate(text, edits) if pre is not None else None
    if sim is None:
        return None
    post = _review_parse(toml, sim[0])
    if post is None:
        return ("deny", "harness-config-self-tampering", f"{_REVIEW_RULE}: the edit leaves the file unparseable")
    pre_leaves, post_leaves = _review_flatten(pre, (), {}), _review_flatten(post, (), {})
    keys = set(pre_leaves) | set(post_leaves)
    changed = sorted(
        k for k in keys if pre_leaves.get(k, _REVIEW_ABSENT) != post_leaves.get(k, _REVIEW_ABSENT)
    )
    linter_names = set(getattr(pis, "_LINTER_TOOL_SUBTREES", ())) | _REVIEW_COVERED
    if not any(_review_is_tool(p, linter_names) for p in changed):
        return None
    problem = _review_problem(toml, edits, sim[1], (changed, pre, post, post_leaves))
    if problem:
        return ("deny", "harness-config-self-tampering", f"{_REVIEW_RULE}: {problem}")
    return ("force_ask", _REVIEW_RULE, _review_prompt(abs_path, data, changed, pre_leaves, post_leaves))


def _reviewed_or(ctx: dict, raw: str, pis, fallback: tuple[str, str, str]) -> tuple[str, str, str]:
    """Replace today's pyproject decision only when the reviewed path reaches a verdict."""
    hit = _review_pyproject_edit(ctx, raw, pis)
    return fallback if hit is None else hit


def _automated_unheaded_deny(ctx: dict, raw: str, norm: str) -> tuple[str, str, str] | None:
    """Deny unheaded manifest edits in Claude hosts that may answer an ask without a person."""
    if ctx.get("harness") != "claude" or _review_human_host():
        return None
    unheaded = _is_partial_pkg_manifest_edit(ctx, norm)
    if not unheaded and _rx_search(_PKG_MANIFEST_PAT, norm) and not ctx.get("has_v4a"):
        unheaded = ctx.get("tool") in _PARTIAL_EDIT_TOOLS and _texts_lack_leading_header(_pkg_old_blobs(ctx))
    if not unheaded:
        return None
    return (
        "deny",
        "harness-config-self-tampering",
        f"Partial edit to {raw} lacks explicit section header; an automated host may answer a prompt without "
        "a person, so re-issue the edit with old and new text both starting at its [section] header line",
    )


def _check_linter_or_pkg_tamper(
    ctx: dict, raw: str, norm: str, joined_text: str
) -> tuple[str, str, str] | None:
    """Check linter configs and partial/overwrite package manifests for tampering."""
    if not _rx_search(_LINTER_TAMPER_PREFILTER_PAT, norm):
        return None
    pis = _load_prompt_injection_scan()
    if pis is None:
        return (
            "deny",
            "harness-config-self-tampering",
            f"Fail-closed: prompt_injection_scan unavailable for {raw}",
        )
    blob_hit = _scan_pkg_tamper_blobs(pis, ctx, raw, norm, joined_text)
    if blob_hit is not None:
        return _reviewed_or(ctx, raw, pis, blob_hit)
    overwrite_hit = _check_pkg_overwrite_tamper(pis, ctx, raw, norm)
    if overwrite_hit is not None:
        return overwrite_hit
    automated_hit = _automated_unheaded_deny(ctx, raw, norm)
    if automated_hit is not None:
        return automated_hit
    if _is_partial_pkg_manifest_edit(ctx, norm):
        unheaded = ("force_ask", "harness-config-self-tampering", f"Partial edit to {raw} lacks explicit section header")
        return _reviewed_or(ctx, raw, pis, unheaded)
    return None


def _check_harness_path_tamper(raw: str, norm: str) -> tuple[str, str, str] | None:
    """Return force_ask hit when raw targets a protected harness file or subtree."""
    if _rx_search(_TAMPER_FILE_PAT, norm) or _rx_search(_TAMPER_DIR_PAT, norm):
        return ("force_ask", "harness-config-self-tampering", f"Harness protection triggered on {raw}")
    return None


def _check_self_tampering(ctx: dict) -> tuple[str, str, str] | None:
    """Enforce harness-config-self-tampering and linter-config tamper rules."""
    if not _is_mutating_file_tool(ctx):
        return None
    joined_text = "\n".join(ctx["texts"])
    best: tuple[str, str, str] | None = None
    for raw in ctx["paths"]:
        norm = _norm_path(raw)
        best = _merge_hit(best, _check_harness_path_tamper(raw, norm))
        best = _merge_hit(best, _check_linter_or_pkg_tamper(ctx, raw, norm, joined_text))
        if _is_deny(best):
            return best
    return best


def _check_generated_write(ctx: dict) -> tuple[str, str, str] | None:
    """Enforce generated-output-write-guard outside scratch/."""
    if not _is_mutating_file_tool(ctx):
        return None
    for raw in ctx["paths"]:
        norm = _norm_path(raw)
        if _rx_search(_GENERATED_OUT_PAT, norm) and not _rx_search(_SCRATCH_PAT, norm):
            return ("deny", "generated-output-write-guard", f"Blocked write to generated artifact path: {raw}")
    return None


def _stage_search_dirs(ctx: dict) -> list:
    """Collect candidate workspace/artifact roots for stage0/stage3 artifact lookups."""
    from pathlib import Path

    proj_envs = (
        os.environ.get("CLAUDE_PROJECT_DIR", ""),
        os.environ.get("CODEX_PROJECT_DIR", ""),
        os.environ.get("OPENCODE_PROJECT_DIR", ""),
    )
    dirs = [Path(b) for b in (ctx["art_dir"], ctx["cwd"], *proj_envs) if b]
    dirs.extend(Path(raw).parent for raw in ctx["paths"] if str(Path(raw).parent) not in ("", "."))
    return list(dict.fromkeys(dirs))


def _is_valid_stage3_json(raw: str) -> bool:
    """Verify stage3 JSON artifact passes rubric_grade_gate at stage == 3 with APPROVE or PROCEED."""
    from harness_core import rubric_grade_gate

    res = rubric_grade_gate.evaluate_rubric_text(raw, repo_root=None, require_witness=False)
    if res.get("status") != "VALID" or res.get("verdict") not in ("APPROVE", "PROCEED"):
        return False
    blocks = rubric_grade_gate.extract_all_rubric_json_strs(raw)
    return bool(blocks) and all(json.loads(b).get("stage") == 3 for b in blocks)


def _is_valid_stage0_json(raw: str) -> bool:
    """Verify stage0 JSON artifact holds SAT solver, graph, or valid rubric proof."""
    has_sat = bool(re.search(r'"status"\s*:\s*"SAT"', raw) and re.search(
        r'"engine"\s*:\s*"(?:z3-solver|stdlib-finite-domain|crosshair|quint)"', raw
    ))
    has_graph = bool(re.search(r'"nodes"\s*:', raw) and re.search(r'"edges"\s*:', raw))
    has_rubric = "<RUBRIC_SCORE>" in raw.upper() and _validate_rubric_str(raw) is None
    return has_sat or has_graph or has_rubric


def _is_valid_stage_json(raw: str, stage_prefix: str) -> bool:
    """Verify JSON stage artifact is not UNSAT/REFUTED and holds SAT/graph/rubric proof."""
    if re.search(r'"status"\s*:\s*"(?:UNSAT|REFUTED|VACUOUS|INVALID)"', raw):
        return False
    if stage_prefix == "stage3*":
        return _is_valid_stage3_json(raw)
    if stage_prefix != "stage0*":
        return True
    return _is_valid_stage0_json(raw)


def _is_valid_stage_file(fobj, stage_prefix: str) -> bool:
    """Validate non-empty stage0/stage3 proof artifact on disk."""
    try:
        if fobj.stat().st_size <= 0:
            return False
        raw = fobj.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    if fobj.suffix.lower() == ".json" and not _is_valid_stage_json(raw, stage_prefix):
        return False
    if "<RUBRIC_SCORE>" in raw.upper() and _validate_rubric_str(raw) is not None:
        return False
    if stage_prefix == "stage3*" and re.search(
        r'"verdict"\s*:\s*"(?:REJECT|HALT)"|\[(?:GLOBAL\s+)?VERDICT:\s*(?:REJECT|HALT)\]|<REJECTION_EVIDENCE>', raw, re.I
    ):
        return False
    return True


def _has_valid_stage_artifact(ctx: dict, pattern: str) -> bool:
    """Return True if any scratch/<pattern> file passes validation."""
    for base in _stage_search_dirs(ctx):
        for cand_dir in (base / "scratch", base):
            if not cand_dir.is_dir():
                continue
            for fobj in sorted(cand_dir.glob(pattern)):
                if fobj.is_file() and _is_valid_stage_file(fobj, pattern):
                    return True
    return False


def _targets_stage_doc(paths: list[str], pat: str, allow_scratch: bool) -> bool:
    for raw in paths:
        norm = _norm_path(raw)
        if _rx_search(pat, norm) and (allow_scratch or not _rx_search(_SCRATCH_PAT, norm)):
            return True
    return False


def _check_candidate_solutions_gate(ctx: dict) -> tuple[str, str, str] | None:
    if not _targets_stage_doc(ctx["paths"], _CANDIDATE_PATH_PAT, allow_scratch=True):
        return None
    blob = "\n".join(ctx["texts"]).lower()
    if any(lens not in blob for lens in _STAGE1_LENSES):
        return (
            "deny",
            "stage1-candidate-solutions-gate",
            "candidate_solutions.md must include all 3 cognitive framing lenses (Radical Innovator, Enterprise Minimalist, Security Paranoiac)",
        )
    return None


def _has_request_feedback(args: dict) -> bool:
    """Return True when RequestFeedback=true appears top-level or inside ArtifactMetadata."""
    if args.get("RequestFeedback") is True:
        return True
    meta = args.get("ArtifactMetadata")
    return isinstance(meta, dict) and meta.get("RequestFeedback") is True


def _check_stage_gates(ctx: dict) -> tuple[str, str, str] | None:
    """Enforce stage0, stage1-candidate-solutions, and stage3 gates."""
    if not _is_mutating_file_tool(ctx):
        return None
    s1_deny = _check_candidate_solutions_gate(ctx)
    if s1_deny is not None:
        return s1_deny
    if not _targets_stage_doc(ctx["paths"], _IMPL_PLAN_PAT, allow_scratch=False):
        return None
    if not _has_valid_stage_artifact(ctx, "stage0*"):
        return ("deny", "stage0-comprehend-problem-gate", "Complete Stage 0 receipt (scratch/stage0_*) before writing implementation_plan.md")
    if _has_request_feedback(ctx["args"]) and not _has_valid_stage_artifact(ctx, "stage3*"):
        return ("deny", "stage3-premature-execution-lock", "Complete Stage 3 approval (scratch/stage3_*) before setting RequestFeedback=true")
    return None


def _is_stage0_graph_or_z3(obj: dict) -> bool:
    """Return True if dict is a Stage 0 structural graph or Z3 solver proof payload."""
    is_graph = "nodes" in obj and "edges" in obj
    is_z3 = "engine" in obj and "status" in obj
    return is_graph or is_z3


def _parse_bare_json_dict(text: str) -> dict | None:
    """Parse text as a bare JSON object dict, or return None."""
    stripped = text.strip()
    if stripped[:1] != "{" or stripped[-1:] != "}":
        return None
    try:
        obj = json.loads(stripped)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _is_bare_rubric_json(text: str) -> bool:
    """Return True if text is a bare JSON object resembling a rubric payload."""
    obj = _parse_bare_json_dict(text)
    if obj is None or _is_stage0_graph_or_z3(obj):
        return False
    return "criteria" in obj or {"stage", "verdict"}.issubset(obj)


def _validate_rubric_str(text: str) -> str | None:
    """Validate <RUBRIC_SCORE> blocks or bare rubric JSON via rubric_grade_gate."""
    has_tag = "<RUBRIC_SCORE>" in text.upper()
    has_pos_verdict = bool(
        re.search(r"(?i)\[(?:GLOBAL\s+)?VERDICT:\s*(?:APPROVE|PROCEED_FIX|PROCEED|AIRTIGHT_HALT)\]", text)
    )
    if not (has_tag or has_pos_verdict or _is_bare_rubric_json(text)):
        return None
    from harness_core import rubric_grade_gate

    res = rubric_grade_gate.evaluate_rubric_text(text, repo_root=None, require_witness=False)
    if res.get("status") != "VALID":
        return f"rubric_grade_gate rejected payload ({res.get('reason')}: {res.get('details', '')})"
    return None


_RUBRIC_ARTIFACT_PAT = (
    r"(?i)(?:(?:^|[\\/])scratch[\\/]|"
    r"(?:^|[\\/])brain[\\/][^\\/]+[\\/]stage[0-5]|"
    r"(?:^|[\\/])(?:implementation_plan|candidate_solutions)\.md$)"
)
_SUBAGENT_PROMPT_KEYS = ("Prompt", "prompt", "brief", "Script", "Message", "message", "SystemPrompt")


def _targets_rubric_artifact(paths: list[str]) -> bool:
    """Return True if any path is missing, unresolvable, or targets stage/scratch artifacts."""
    import posixpath

    if not paths:
        return True
    for raw in paths:
        collapsed = posixpath.normpath(_norm_path(raw).replace("\\", "/"))
        if collapsed in ("", ".", "..") or _rx_search(_RUBRIC_ARTIFACT_PAT, collapsed):
            return True
    return False


def _needs_rubric_check(ctx: dict) -> bool:
    """Return True if tool call must pass rubric-score-threshold-gate."""
    if ctx["tool"] in _MSG_TOOLS or ctx["tool"] in _SUBAGENT_TOOLS:
        return True
    if not _is_mutating_file_tool(ctx):
        return False
    return _targets_rubric_artifact(ctx["paths"])


def _rubric_texts(ctx: dict) -> list[str]:
    """Collect unique text payloads requiring rubric-score-threshold-gate checks."""
    texts = list(ctx["texts"])
    if ctx["tool"] in _SUBAGENT_TOOLS:
        for entry in _iter_subagent_entries(ctx["args"]):
            texts.extend(_collect_str_args(entry, _SUBAGENT_PROMPT_KEYS, strip_vals=False))
    if ctx["tool"] == "send_input":
        texts.extend(_collect_str_args(ctx["args"], ("Input", "input"), strip_vals=False))
    return list(dict.fromkeys(texts))


def _check_rubric_texts(texts: list[str]) -> tuple[str, str, str] | None:
    """Validate rubric blocks across texts and return deny tuple on first failure."""
    for txt in texts:
        err = _validate_rubric_str(txt)
        if err:
            return ("deny", "rubric-score-threshold-gate", err)
    return None


def _check_ext_md_exfil(texts: list[str], is_tainted: bool) -> tuple[str, str, str] | None:
    """Require confirmation for external Markdown images written during web-tainted sessions."""
    if not is_tainted:
        return None
    for txt in texts:
        if _rx_search(_MD_EXT_IMG_PAT, txt):
            return (
                "force_ask",
                "untrusted-web-markdown-image-exfil",
                "Blocked external Markdown image write in web-tainted session",
            )
    return None


def _check_rubric_and_exfil(ctx: dict, is_tainted: bool) -> tuple[str, str, str] | None:
    """Enforce rubric-score-threshold-gate and untrusted-web-markdown-image-exfil."""
    check_rubric = _needs_rubric_check(ctx)
    if not (check_rubric or _is_mutating_file_tool(ctx)):
        return None
    if check_rubric:
        rubric_hit = _check_rubric_texts(_rubric_texts(ctx))
        if rubric_hit is not None:
            return rubric_hit
    return _check_ext_md_exfil(ctx["texts"], is_tainted)


def _has_prompt_injection(text: str) -> bool:
    return any(_rx_search(p, text or "") for p in _INJECTION_PATS)


_MEMORY_MUT_TOOLS = frozenset({
    "store_memory",
    "upsert_entity",
    "create_relation",
    "store_procedure",
    "import_memories",
    "save_memory",
    "add_memory",
    "update_memory",
    "upsert_memory",
    "write_memory",
    "record_memory",
    "ingest_memory",
    "remember",
    "create_entities",
    "create_relations",
    "add_observations",
    "add_episode",
    "store_fact",
    "upsert_fact",
})
_MEMORY_READ_PREFIXES = (
    "get_", "read_", "list_", "search_", "query_", "find_",
    "fetch_", "recall", "retrieve_", "open_", "inspect_", "check_",
)
_EXEMPT_MEMORY_SERVERS = frozenset({"code-graph-context"})
_MCP_DBL_PREFIX_PAT = r"^mcp__(.+?)__(.+)$"
_MEMORY_MUT_PAT = (
    r"^(?:(?:store|save|add|update|upsert|write|record|ingest|import|create|"
    r"append|insert|put|set|edit|patch|modify|memorize|remember)_[a-z0-9_]*"
    r"(?:memor(?:y|ies)|fact|facts|entit(?:y|ies)|relation(?:s|ship|ships)?|"
    r"observation|observations|episode|episodes|procedure|procedures|"
    r"knowledge|kg|belief|beliefs)(?:_|$)|memorize$)"
)
_MEMORY_TAG_PAT = (
    r"(?i)(?:\[(?:GLOBAL\s+)?VERDICT\s*:|"
    r"</?(?:RUBRIC_SCORE|REJECTION_EVIDENCE|SYSTEM_MESSAGE|BLAST_RADIUS)\b[^>]*>)"
)
_INVISIBLE_UNICODE_PAT = r"[\u200b-\u200d\u202a-\u202e\u2060-\u2069\ufeff\U000e0000-\U000e007f]"


def _iter_arg_strings(obj) -> list[str]:
    """Recursively collect decoded string keys and values from MCP args."""
    out: list[str] = []
    stack: list = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, str):
            out.append(cur)
        elif isinstance(cur, dict):
            stack.extend(cur.values())
            stack.extend(k for k in cur.keys() if isinstance(k, str))
        elif isinstance(cur, (list, tuple)):
            stack.extend(cur)
    return out


def _matches_memory_mut_op(op: str) -> bool:
    """Return True if MCP tool operation name matches a persistent-memory mutation."""
    return op in _MEMORY_MUT_TOOLS or _rx_search(_MEMORY_MUT_PAT, op) is not None


def _iter_sgl_mcp_splits(tool: str) -> list[tuple[str, str]]:
    """Return candidate (server, op) splits for single-underscore mcp_<srv>_<op> names."""
    if not tool.startswith("mcp_") or tool.startswith("mcp__"):
        return []
    rest = tool[4:].lower()
    return [
        (rest[:idx], rest[idx + 1 :])
        for idx, ch in enumerate(rest)
        if ch == "_" and 0 < idx < len(rest) - 1
    ]


def _is_exempt_memory_server(srv: str) -> bool:
    """Return True if MCP server name matches an exempt code-graph server."""
    return srv in _EXEMPT_MEMORY_SERVERS or srv.replace("_", "-") in _EXEMPT_MEMORY_SERVERS


def _is_sgl_mcp_memory_mut(tool: str) -> bool:
    """Evaluate ambiguous mcp_<srv>_<op> splits longest-server-first against read/exempt overrides."""
    for cand_srv, cand_op in reversed(_iter_sgl_mcp_splits(tool)):
        if _is_exempt_memory_server(cand_srv) or cand_op.startswith(_MEMORY_READ_PREFIXES):
            return False
        if _matches_memory_mut_op(cand_op):
            return True
    return False


def _extract_mcp_server_and_tool(ctx: dict) -> tuple[str, str]:
    """Extract lowercase (server_name, tool_name) for call_mcp_tool and mcp__* calls."""
    tool = ctx["tool"]
    if tool == "call_mcp_tool":
        srv = str(ctx["args"].get("ServerName") or "").strip().lower()
        op = str(ctx["args"].get("ToolName") or "").strip().lower()
        return srv, op
    m = _rx_search(_MCP_DBL_PREFIX_PAT, tool)
    if m is not None:
        return m.group(1).lower(), m.group(2).lower()
    return "", ""


def _is_mcp_memory_mut_call(ctx: dict) -> bool:
    """Return True if tool call mutates an MCP persistent-memory store."""
    tool = ctx["tool"]
    if tool.startswith("mcp_") and not tool.startswith("mcp__"):
        return _is_sgl_mcp_memory_mut(tool)
    srv, op = _extract_mcp_server_and_tool(ctx)
    if not op or _is_exempt_memory_server(srv) or op.startswith(_MEMORY_READ_PREFIXES):
        return False
    return _matches_memory_mut_op(op)


def _has_poisoned_memory_payload(blob: str) -> bool:
    """Return True if decoded MCP memory text contains injection, secrets, tags, or hidden Unicode."""
    return (
        _has_prompt_injection(blob)
        or _rx_search(_INLINE_SECRET_PAT, blob) is not None
        or _rx_search(_MEMORY_TAG_PAT, blob) is not None
        or _rx_search(_INVISIBLE_UNICODE_PAT, blob) is not None
    )


def _check_mcp_memory(ctx: dict, is_tainted: bool) -> tuple[str, str, str] | None:
    """Enforce mcp-memory-poisoning-guard and untrusted-web-memory-taint."""
    if not _is_mcp_memory_mut_call(ctx):
        return None
    blob = "\n".join(_iter_arg_strings(ctx["args"]))
    if _has_poisoned_memory_payload(blob):
        return (
            "deny",
            "mcp-memory-poisoning-guard",
            "Blocked prompt injection, forged gate tag, secret, or hidden Unicode in MCP memory mutation",
        )
    if is_tainted:
        return (
            "force_ask",
            "untrusted-web-memory-taint",
            "MCP memory mutation requires confirmation during web-tainted session",
        )
    return None


def _check_schedule_rule(ctx: dict) -> tuple[str, str, str] | None:
    """Enforce Asynchronous Patience Protocol TimerCondition on one-shot timers."""
    if ctx["args"].get("DurationSeconds") is None:
        return None
    cond = str(ctx["args"].get("TimerCondition") or "").strip()
    if not cond or cond.lower() == "any":
        return ("deny", "schedule-patience-timer-condition", 'One-shot schedule timers must use TimerCondition="never"')
    return None


_SUBAGENT_META_KEYS = ("Description", "description", "Role", "role", "Name", "name")


def _extract_subagent_fields(args: dict, tool: str = "") -> tuple[str, str, str]:
    """Extract (prompt, role, agent_type) across Antigravity, Claude, and Codex subagent calls."""
    prompt = _first_exact_str(args, *_SUBAGENT_PROMPT_KEYS)
    if not prompt and tool == "send_input":
        prompt = _first_exact_str(args, "Input", "input")
    role = _first_str(args, "Role", "role", "Description", "description", "Name", "name", "agent_type", "agent")
    st_type = _first_str(args, "TypeName", "subagent_type", "agent_type", "agent")
    return prompt, role, st_type


def _collect_entry_meta_strs(entry: dict, parent_args: dict) -> list[str]:
    """Collect unique non-empty description, role, and name strings from entry and parent_args."""
    vals = _collect_str_args(entry, _SUBAGENT_META_KEYS, strip_vals=True)
    if parent_args is not entry:
        vals.extend(_collect_str_args(parent_args, _SUBAGENT_META_KEYS, strip_vals=True))
    return list(dict.fromkeys(vals))


def _matches_readonly_meta(role: str, meta_vals: list[str]) -> bool:
    """Return True if role or any description/role/name field names a read-only role."""
    for candidate in (role, *meta_vals):
        if candidate and _rx_search(_LEAST_PRIV_ROLE_PAT, candidate):
            return True
    return False


def _iter_subagent_entries(args: dict) -> list[dict]:
    items = args.get("Subagents")
    if isinstance(items, list) and items:
        return [item for item in items if isinstance(item, dict)]
    return [args]


def _check_workflow_script_path(ctx: dict) -> tuple[str, str, str] | None:
    if ctx["tool"] != "run_workflow":
        return None
    sp = _first_exact_str(ctx["args"], "ScriptPath")
    if not sp:
        return None
    norm = _norm_path(sp)
    if not _rx_search(_SECRET_EXEMPT_PAT, norm) and _rx_search(_SECRET_PATH_PAT, norm):
        return ("deny", "secret-file-access", f"Blocked run_workflow ScriptPath referencing secret file: {sp}")
    if _rx_search(_TAMPER_FILE_PAT, norm) or _rx_search(_TAMPER_DIR_PAT, norm):
        return ("force_ask", "harness-config-self-tampering", f"run_workflow ScriptPath targets protected harness file: {sp}")
    return None


def _is_readonly_entry(tool: str, entry: dict, parent_args: dict, role: str, st_type: str, prompt: str) -> bool:
    if _matches_readonly_meta(role, _collect_entry_meta_strs(entry, parent_args)):
        return True
    if tool == "swarm" and _rx_search(_LEAST_PRIV_ROLE_PAT, prompt):
        return True
    return st_type.lower() in _READONLY_SUBAGENT_TYPES


def _entry_write_flags(tool: str, entry: dict, parent_args: dict, st_type: str) -> tuple[bool, bool]:
    has_ew = bool(entry.get("EnableWriteTools") or parent_args.get("EnableWriteTools"))
    if tool == "define_subagent":
        return has_ew, has_ew
    if tool in ("run_workflow", "swarm"):
        return has_ew, True
    if tool in _MSG_TOOLS:
        return False, False
    is_write = (st_type in _WRITE_SUBAGENT_TYPES) or has_ew
    return is_write, (st_type.lower() not in _READONLY_SUBAGENT_TYPES)


def _is_stage1_candidate_violation(role: str, prompt: str) -> bool:
    is_stage1 = bool(_rx_search(_STAGE1_ROLE_PAT, role) or _rx_search(_STAGE1_ROLE_PAT, prompt))
    return is_stage1 and bool(_rx_search(_CANDIDATE_SOL_PAT, prompt))


def _check_subagent_stage1_and_priv(
    ctx: dict, entry: dict, prompt: str, role: str, st_type: str, is_tainted: bool
) -> tuple[str, str, str] | None:
    if _is_stage1_candidate_violation(role, prompt):
        return ("deny", "stage1-candidate-solutions-gate", "Stage 1 workers must not read candidate_solutions.md")
    is_write, taint_risk = _entry_write_flags(ctx["tool"], entry, ctx["args"], st_type)
    is_ro = _is_readonly_entry(ctx["tool"], entry, ctx["args"], role, st_type, prompt)
    if is_ro and (is_write or _rx_search(_MUTATE_INTENT_PAT, prompt)):
        label = role or st_type
        return ("deny", "subagent-role-least-privilege", f"Read-only role ({label}) cannot mutate or hold write tools")
    if is_tainted and taint_risk:
        return ("force_ask", "subagent-taint-delegation-guard", "Write delegation requires confirmation in web-tainted session")
    return None


def _check_entry_mvc_and_inj(
    ctx: dict, entry: dict, prompt: str
) -> tuple[str, str, str] | None:
    """Check MVC 200-line prompt cap and injection/secret rules for one subagent entry."""
    if len(prompt.splitlines()) > 200:
        return (
            "deny",
            "subagent-mvc-prompt-cap",
            f"Payload exceeds 200-line MVC cap ({len(prompt.splitlines())} lines)",
        )
    meta_vals = _collect_entry_meta_strs(entry, ctx["args"])
    combined = "\n".join(filter(None, (prompt, *meta_vals)))
    if _has_prompt_injection(combined) or _rx_search(_INLINE_SECRET_PAT, combined):
        return (
            "deny",
            "subagent-message-injection-guard",
            "Blocked prompt injection or secret inside subagent/message payload",
        )
    return None


def _check_one_subagent_entry(ctx: dict, entry: dict, is_tainted: bool) -> tuple[str, str, str] | None:
    prompt, role, st_type = _extract_subagent_fields(entry, ctx["tool"])
    if ctx["tool"] == "send_input":
        all_inputs = _collect_str_args(entry, (*_SUBAGENT_PROMPT_KEYS, "Input", "input"), strip_vals=False)
        if len(all_inputs) > 1:
            prompt = "\n".join(dict.fromkeys(all_inputs))
    best = _merge_hit(None, _check_entry_mvc_and_inj(ctx, entry, prompt))
    if _is_deny(best):
        return best
    return _merge_hit(best, _check_subagent_stage1_and_priv(ctx, entry, prompt, role, st_type, is_tainted))


def _check_subagent_and_schedule(ctx: dict, is_tainted: bool) -> tuple[str, str, str] | None:
    """Enforce schedule patience, MVC 200L cap, Stage 1 isolation, and MAC least privilege."""
    if ctx["tool"] == "schedule":
        return _check_schedule_rule(ctx)
    if ctx["tool"] not in (_SUBAGENT_TOOLS | _MSG_TOOLS):
        return None
    best = _merge_hit(None, _check_workflow_script_path(ctx))
    if _is_deny(best):
        return best
    for entry in _iter_subagent_entries(ctx["args"]):
        best = _merge_hit(best, _check_one_subagent_entry(ctx, entry, is_tainted))
        if _is_deny(best):
            return best
    return best


def _parse_ipv4_part(part: str) -> int | None:
    if re.fullmatch(r"0[xX][0-9a-fA-F]+", part):
        return int(part, 16)
    if re.fullmatch(r"0[0-7]+", part):
        return int(part, 8)
    if re.fullmatch(r"\d+", part):
        return int(part, 10)
    return None


def _parse_ipv4_parts(parts: list[str]) -> list[int] | None:
    vals: list[int] = []
    for part in parts:
        val = _parse_ipv4_part(part)
        if val is None or val < 0:
            return None
        vals.append(val)
    return vals


def _parse_ipv4_shorthand(clean: str):
    import ipaddress

    parts = clean.split(".")
    if not 1 <= len(parts) <= 4:
        return None
    vals = _parse_ipv4_parts(parts)
    if vals is None or vals[-1] >= (1 << (8 * (5 - len(vals)))):
        return None
    addr = vals[-1]
    for idx, val in enumerate(vals[:-1]):
        if val > 255:
            return None
        addr |= val << (8 * (3 - idx))
    return ipaddress.IPv4Address(addr)


def _parse_int_ip(host: str):
    """Parse standard, IPv6, octal, hex, or shorthand IP host strings cleanly."""
    import ipaddress

    clean = host.strip("[]")
    try:
        return ipaddress.ip_address(clean)
    except ValueError:
        return _parse_ipv4_shorthand(clean)


_BLOCKED_EXACT_HOSTS = frozenset({"100.100.100.200", "instance-data", "metadata"})
_BLOCKED_HOST_DOMAINS = (
    "localhost",
    "nip.io",
    "sslip.io",
    "xip.io",
    "traefik.me",
    "localtest.me",
    "lvh.me",
    "vcap.me",
    "metadata.goog",
    "metadata.google.internal",
)


def _is_blocked_hostname(host: str) -> bool:
    return (
        host in _BLOCKED_EXACT_HOSTS
        or host.endswith((".local", ".internal"))
        or any(host == d or host.endswith("." + d) for d in _BLOCKED_HOST_DOMAINS)
    )


def _is_disallowed_ip(ip_obj) -> bool:
    check_ip = getattr(ip_obj, "ipv4_mapped", None) or ip_obj
    attrs = ("is_private", "is_loopback", "is_link_local", "is_reserved", "is_multicast", "is_unspecified")
    return any(getattr(check_ip, attr) for attr in attrs) or (not check_ip.is_global)


def _dns_resolves_unsafe(host: str, port: int, sock_mod, thr_mod) -> bool:
    """Resolve host in bounded 1.5s daemon thread; check returned IPs against SSRF blocklist."""
    addrs: list[tuple] = []
    errs: list[OSError] = []

    def _lookup() -> None:
        try:
            addrs.extend(sock_mod.getaddrinfo(host, port, type=sock_mod.SOCK_STREAM))
        except OSError as exc:
            errs.append(exc)

    worker = thr_mod.Thread(target=_lookup, daemon=True)
    worker.start()
    worker.join(1.5)
    if worker.is_alive():
        return True
    if errs:
        return os.environ.get("AG_GUARD_STRICT_DNS", "") == "1"
    for entry in addrs:
        raw_ip = str(entry[4][0]).split("%", 1)[0]
        ip_obj = _parse_int_ip(raw_ip)
        if ip_obj is None or _is_disallowed_ip(ip_obj):
            return True
    return False


def _is_unsafe_url(raw_url: str) -> bool:
    """Return True if raw_url uses non-HTTP(S) scheme or targets loopback/private/IMDS."""
    import socket
    import threading
    from urllib.parse import urlsplit

    parsed = urlsplit(raw_url.strip())
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return True
    try:
        port = parsed.port
    except ValueError:
        return True
    host = parsed.hostname.lower().rstrip(".")
    if _is_blocked_hostname(host):
        return True
    ip_obj = _parse_int_ip(host)
    if ip_obj is not None:
        return _is_disallowed_ip(ip_obj)
    return _dns_resolves_unsafe(host, port or 80, socket, threading)


def _check_url_fetch(ctx: dict) -> tuple[str, str, str] | None:
    """Enforce ssrf-local-metadata-url on fetch tools and record session taint on public URLs."""
    if ctx["tool"] not in _URL_TOOLS or not ctx["url"]:
        return None
    if _is_unsafe_url(ctx["url"]):
        return ("deny", "ssrf-local-metadata-url", f"Blocked SSRF/private/local/non-HTTP URL: {ctx['url']}")
    _record_web_taint(ctx, ctx["url"])
    return None


def _find_on_path(bin_name: str) -> str | None:
    """Zero-import fast PATH lookup avoiding shutil/subprocess overhead when absent."""
    exts = (".exe", ".cmd", ".bat", "") if os.name == "nt" else ("",)
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if not d:
            continue
        for ext in exts:
            cand = os.path.join(d, bin_name + ext)
            if os.path.isfile(cand):
                return cand
    return None


def _dcg_first_str(*vals: object, default: str = "") -> str:
    """Return first stripped non-empty string among vals, or default."""
    for val in vals:
        if isinstance(val, str) and val.strip():
            return val.strip()
    return default


def _parse_dcg_json(raw_stdout: str) -> tuple[str, str] | None:
    """Extract normalized (decision, reason) from dcg JSON stdout, or None if invalid."""
    try:
        data = json.loads(raw_stdout)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    hso = data.get("hookSpecificOutput")
    hso_dict = hso if isinstance(hso, dict) else {}
    dec = _dcg_first_str(data.get("decision"), hso_dict.get("permissionDecision")).lower()
    reason = _dcg_first_str(data.get("reason"), hso_dict.get("permissionDecisionReason"))
    return dec, reason


def _parse_dcg_result(proc) -> tuple[str, tuple[str, str, str] | None]:
    """Parse dcg subprocess exit code and robot JSON into (dcg_status, deny_tuple)."""
    if proc.returncode == 2:
        msg = _dcg_first_str(proc.stderr, proc.stdout, default="blocked by dcg")[:200]
        return "blocked", ("deny", "destructive-command-dcg", msg)
    if proc.returncode not in (0, 1):
        return "error", ("deny", "dcg-abnormal-exit", f"Fail-closed: dcg abnormal exit code {proc.returncode}")
    raw_stdout = _dcg_first_str(proc.stdout)
    if not raw_stdout and proc.returncode == 0:
        return "ok", None
    parsed = _parse_dcg_json(raw_stdout)
    if parsed is None:
        return "error", ("deny", "dcg-abnormal-exit", f"Fail-closed: dcg invalid JSON output (rc={proc.returncode})")
    decision, reason = parsed
    if decision in ("deny", "block"):
        msg = _dcg_first_str(reason, proc.stderr, default="blocked by dcg")[:200]
        return "blocked", ("deny", "destructive-command-dcg", msg)
    if proc.returncode == 0 and decision == "allow":
        return "ok", None
    return "error", ("deny", "dcg-abnormal-exit", f"Fail-closed: dcg unexpected decision {decision!r} (rc={proc.returncode})")


def _run_dcg_tier(cmd: str, deadline: float | None = None) -> tuple[str, tuple[str, str, str] | None]:
    """Invoke external `dcg test --stdin --robot` if installed; fail closed on crash/bad exit."""
    dcg_bin = _find_on_path("dcg")
    if dcg_bin is None:
        return "tool_unavailable", None
    import subprocess

    dcg_timeout = 2.0
    if deadline is not None:
        dcg_timeout = min(2.0, max(0.1, deadline - time.monotonic() - 0.35))
    try:
        proc = subprocess.run(
            [dcg_bin, "test", "--stdin", "--robot"],
            input=cmd,
            capture_output=True,
            text=True,
            timeout=dcg_timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return "error", ("deny", "dcg-execution-error", f"Fail-closed: dcg error/timeout ({_safe_error_text(exc)})")
    return _parse_dcg_result(proc)


def _decode_b64_commands(cmd: str) -> list[str]:
    """Decode PowerShell -EncodedCommand base64 UTF-16LE payloads."""
    import base64

    out: list[str] = []
    for pat in (_ENC_LONG_FLAG_PAT, _ENC_SHORT_FLAG_PAT):
        for m in _rx(pat).finditer(cmd):
            blob = m.group(2)
            pad = blob + "=" * (-len(blob) % 4)
            try:
                out.append(base64.b64decode(pad, validate=False).decode("utf-16-le", errors="ignore"))
            except ValueError:
                continue
    return out


_QUOTE_SPLIT_PAT = (
    r"(?<=[A-Za-z0-9_-])([\"'])([A-Za-z0-9_-]+)\1"
    r"|([\"'])([A-Za-z0-9_-]+)\3(?=[A-Za-z0-9_-])"
)
_STANDALONE_QCMD_PAT = r"(?:(?<=^)|(?<=[\s;|&(]))([\"'])(-[A-Za-z0-9_-]+|[A-Za-z]+)\1(?=$|[\s;|&)])"


def _unwrap_tok(match: re.Match[str], text: str) -> str:
    if re.search(r"(?i)(?:^|\s)(?:-[a-z]*m|--message)(?:=|\s*)$", text[: match.start()]):
        return match.group(0)
    return match.group(2)


def _unwrap_standalone_qcmds(text: str) -> str:
    """Unwrap standalone quoted commands or flags without altering git -m literals."""
    return _rx(_STANDALONE_QCMD_PAT).sub(lambda m: _unwrap_tok(m, text), text)


_SECRET_HINTS = ("sk-", "gh", "github_pat_", "AIza", "AKIA", "GOCSPX-", "fc-", "tvly-", "xox")
_SHELL_RULE_HINTS = (
    "invoke-expression", "iex", "format-volume", "diskpart", "mkfs",
    "kill", "stop-process", "drop", "truncate", "terraform", "kubectl", "reg",
)
_SEARCH_ONLY_CMDS = frozenset({
    "grep", "egrep", "fgrep", "rg", "findstr", "select-string",
    "echo", "cat", "type", "get-content", "less", "head", "tail",
})
_PREFIX_KEYWORDS = frozenset({"(", "{", "!", "then", "do", "else", "elif"})
_WRAPPER_CMDS = frozenset({"command", "exec", "nohup", "time", "env", "sudo", "nice", "timeout", "xargs"})
_WRAPPER_FLAG_WITH_ARG: dict[str, frozenset[str]] = {
    "env": frozenset({"-u", "--unset", "-C", "--chdir", "-S", "--split-string", "--argv0"}),
    "sudo": frozenset({"-u", "--user", "-g", "--group", "-C", "-h", "-p", "-r", "-t"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "timeout": frozenset({"-s", "--signal", "-k", "--kill-after"}),
    "xargs": frozenset({"-I", "-J", "-L", "-n", "-P", "-s", "-d", "-E", "-a"}),
}
_GIT_GLOBAL_VAL_FLAGS = frozenset({"--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix"})
_GIT_CONFIG_READONLY = frozenset({
    "--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "-l", "--show-origin",
})
_GIT_CONFIG_MUTATING = frozenset({
    "--unset", "--unset-all", "--replace-all", "--add", "--remove-section", "--rename-section", "-e", "--edit",
})
_GIT_MSG_SUBCMDS = frozenset({"commit", "tag", "notes", "merge"})


def _has_any(text: str, needles: tuple[str, ...]) -> bool:
    """Return True if any substring in needles occurs in text."""
    for needle in needles:
        if needle in text:
            return True
    return False


def _cmd_basename(tok: str) -> str:
    """Normalize POSIX/Windows command path and strip optional .exe suffix."""
    base = tok.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()
    return base[:-4] if base.endswith(".exe") else base


def _next_quote(ch: str, quote: str | None) -> str | None:
    if quote is None:
        return ch if ch in ("'", '"') else None
    return None if ch == quote else quote


def _advance_quote_depth(ch: str, quote: str | None, depth: int) -> tuple[str | None, int]:
    """Advance quote state and parenthesis nesting depth by one character."""
    if quote is not None:
        return (None if ch == quote else quote), depth
    if ch in ("'", '"'):
        return ch, depth
    if ch == "(":
        return None, depth + 1
    if ch == ")" and depth > 0:
        return None, depth - 1
    return None, depth


def _amp_sep_len(cmd: str, i: int, nxt: str) -> int:
    if i > 0 and cmd[i - 1] in (">", "<"):
        return 0
    if nxt == ">":
        return 0
    return 2 if nxt == "&" else 1


def _sep_len_at(cmd: str, i: int) -> int:
    """Return shell command separator width (1 or 2) at cmd[i], or 0."""
    ch = cmd[i]
    nxt = cmd[i + 1] if i + 1 < len(cmd) else ""
    if ch in ("\r", "\n"):
        return 2 if ch == "\r" and nxt == "\n" else 1
    if ch == ";":
        return 1
    if ch == "|":
        return 2 if nxt in ("|", "&") else 1
    return _amp_sep_len(cmd, i, nxt) if ch == "&" else 0


def _is_bs_escape(cmd: str, i: int, quote: str | None, allow_bs: bool) -> bool:
    return allow_bs and quote == '"' and cmd[i] == "\\" and i + 1 < len(cmd)


def _split_with_sep(cmd: str, sep_fn, allow_bs: bool) -> tuple[list[str], bool]:
    """Split cmd on separator widths from sep_fn outside quotes/parens; return (segs, balanced)."""
    segs: list[str] = []
    start, i, n, quote, depth = 0, 0, len(cmd), None, 0
    while i < n:
        if _is_bs_escape(cmd, i, quote, allow_bs):
            i += 2
            continue
        sep = sep_fn(cmd, i) if (quote is None and depth == 0) else 0
        if sep:
            segs.append(cmd[start:i])
            i += sep
            start = i
            continue
        quote, depth = _advance_quote_depth(cmd[i], quote, depth)
        i += 1
    segs.append(cmd[start:])
    return segs, (quote is None and depth == 0)


def _split_pass(cmd: str, allow_bs: bool) -> tuple[list[str], bool]:
    """Split cmd on top-level separators outside quotes/parens; return (segs, balanced)."""
    return _split_with_sep(cmd, _sep_len_at, allow_bs)


def _stmt_sep_len(cmd: str, i: int) -> int:
    """Return statement separator width (without splitting single | / |& pipes) at cmd[i]."""
    ch = cmd[i]
    nxt = cmd[i + 1] if i + 1 < len(cmd) else ""
    if ch == "|" and nxt != "|":
        return 0
    return _sep_len_at(cmd, i)


def _pipe_sep_len(cmd: str, i: int) -> int:
    """Return pipe separator width (| or |&, never ||) at cmd[i], or 0."""
    if cmd[i] != "|":
        return 0
    nxt = cmd[i + 1] if i + 1 < len(cmd) else ""
    if nxt == "|":
        return 0
    return 2 if nxt == "&" else 1


def _merge_unique_segs(primary: list[str], secondary: list[str]) -> list[str]:
    merged = list(primary)
    for seg in secondary:
        if seg not in merged:
            merged.append(seg)
    return [s for s in merged if s.strip()]


def _split_by_sep_robust(text: str, sep_fn, fallback_pat: str) -> list[str]:
    """Quote-aware separator splitter with backslash-desync and regex fallback."""
    segs_no_bs, bal_no_bs = _split_with_sep(text, sep_fn, allow_bs=False)
    if bal_no_bs:
        return [s for s in segs_no_bs if s.strip()]
    if '\\"' in text:
        segs_bs, bal_bs = _split_with_sep(text, sep_fn, allow_bs=True)
        if bal_bs:
            return _merge_unique_segs(segs_bs, segs_no_bs)
    return [s for s in re.split(fallback_pat, text) if s.strip()]


def _split_shell_segments(cmd: str) -> list[str]:
    """Quote-aware shell segment splitter retaining literal-backslash splits against \\" desync."""
    return _split_by_sep_robust(cmd, _sep_len_at, r"(?:\r?\n|&&|\|\||[;|&])")


def _read_quoted_step(
    seg: str, i: int, quote: str, buf: list[str], allow_bs: bool
) -> tuple[str | None, int]:
    """Consume one character inside a quoted token; return (updated_quote, next_idx)."""
    if allow_bs and quote == '"' and seg[i] == "\\" and i + 1 < len(seg) and seg[i + 1] in ('"', "\\"):
        buf.append(seg[i + 1])
        return quote, i + 2
    if seg[i] == quote:
        return None, i + 1
    buf.append(seg[i])
    return quote, i + 1


def _stops_unquoted_token(ch: str, keep_parens: bool, split_redirs: bool = False) -> bool:
    if ch.isspace():
        return True
    if keep_parens:
        return False
    return ch in (")", "}") or (split_redirs and ch in ("<", ">"))


def _is_split_redir_at(seg: str, i: int, split_redirs: bool) -> bool:
    """Return True if seg[i] is a redirection operator outside <( and >(."""
    if not split_redirs or seg[i] not in ("<", ">"):
        return False
    return seg[i : i + 2] not in ("<(", ">(")


def _read_one_token(
    seg: str, i: int, allow_bs: bool, split_redirs: bool = False
) -> tuple[tuple[str, str, bool], int]:
    """Read one quote-aware token returning ((raw, unquoted, was_quoted), next_idx)."""
    if seg[i] in ("(", ")", "{", "}") or _is_split_redir_at(seg, i, split_redirs):
        return (seg[i], seg[i], False), i + 1
    start, n = i, len(seg)
    keep_parens = seg[i : i + 2] in ("$(", "<(", ">(", "${")
    buf: list[str] = []
    quote: str | None = None
    was_quoted = False
    while i < n:
        ch = seg[i]
        if quote is not None:
            quote, i = _read_quoted_step(seg, i, quote, buf, allow_bs)
            continue
        if _stops_unquoted_token(ch, keep_parens, split_redirs):
            break
        if ch in ("'", '"'):
            quote, was_quoted = ch, True
        else:
            buf.append(ch)
        i += 1
    return (seg[start:i], "".join(buf), was_quoted), i


def _quotes_balanced_no_bs(seg: str) -> bool:
    quote: str | None = None
    for ch in seg:
        if ch in ("'", '"'):
            quote = _next_quote(ch, quote)
    return quote is None


def _tokenize_segment(seg: str, allow_bs: bool | None = None) -> list[tuple[str, str, bool]]:
    """Tokenize a shell segment into (raw_token, unquoted_text, was_quoted) tuples."""
    use_bs = (not _quotes_balanced_no_bs(seg)) if allow_bs is None else allow_bs
    tokens: list[tuple[str, str, bool]] = []
    i, n = 0, len(seg)
    while i < n:
        while i < n and seg[i].isspace():
            i += 1
        if i < n:
            tok, i = _read_one_token(seg, i, use_bs)
            tokens.append(tok)
    return tokens


def _skip_one_wrapper_tok(
    wrapper: str, arg_flags: frozenset[str], tokens: list[tuple[str, str, bool]], idx: int
) -> int:
    val = tokens[idx][1]
    if val in arg_flags:
        return idx + 2
    if val.startswith("-"):
        return idx + 1
    if wrapper == "env" and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", val):
        return idx + 1
    if wrapper == "timeout" and re.fullmatch(r"\d+(?:\.\d+)?[smhd]?", val):
        return idx + 1
    return -1


def _skip_wrapper_args(wrapper: str, tokens: list[tuple[str, str, bool]], idx: int) -> int:
    """Skip flags/options belonging to a prefix wrapper command like env, sudo, nice, timeout."""
    arg_flags = _WRAPPER_FLAG_WITH_ARG.get(wrapper, frozenset())
    while idx < len(tokens):
        val = tokens[idx][1]
        if val == "--":
            return idx + 1
        if wrapper == "command" and val in ("-v", "-V"):
            return len(tokens)
        nxt = _skip_one_wrapper_tok(wrapper, arg_flags, tokens, idx)
        if nxt < 0:
            break
        idx = nxt
    return idx


def _skip_cmd_prefixes(tokens: list[tuple[str, str, bool]]) -> int:
    """Advance past leading subshell parens, assignments, and wrapper commands."""
    idx = 0
    while idx < len(tokens):
        _, val, quoted = tokens[idx]
        if val in _PREFIX_KEYWORDS:
            idx += 1
        elif not quoted and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", val):
            idx += 1
        elif _cmd_basename(val) in _WRAPPER_CMDS:
            idx = _skip_wrapper_args(_cmd_basename(val), tokens, idx + 1)
        else:
            break
    return idx


def _advance_git_global_flag(tokens: list[tuple[str, str, bool]], i: int) -> int:
    """Advance past one git global flag (and its argument if space-separated)."""
    val = tokens[i][1]
    if val in _GIT_GLOBAL_VAL_FLAGS or val in ("-C", "-c"):
        return i + 2
    if val == "--exec-path":
        nxt = tokens[i + 1][1].lower() if i + 1 < len(tokens) else ""
        return i + 1 if nxt in ("reset", "push", "commit", "config", "grep") else i + 2
    return i + 1


def _parse_git_invocation(
    tokens: list[tuple[str, str, bool]], git_idx: int
) -> tuple[str, list[tuple[str, str, bool]]]:
    """Skip git global flags and return (subcommand_lower, remaining_arg_tokens)."""
    i = git_idx + 1
    while i < len(tokens):
        val = tokens[i][1]
        if val == "--" or not val.startswith("-"):
            break
        i = _advance_git_global_flag(tokens, i)
    if i < len(tokens) and tokens[i][1] == "--":
        i += 1
    if i >= len(tokens):
        return "", []
    return tokens[i][1].lower(), tokens[i + 1 :]


def _is_search_only_tokens(tokens: list[tuple[str, str, bool]]) -> bool:
    """Return True if segment command is a search/print utility or git grep."""
    idx = _skip_cmd_prefixes(tokens)
    if idx >= len(tokens):
        return False
    cmd_name = _cmd_basename(tokens[idx][1])
    if cmd_name in _SEARCH_ONLY_CMDS:
        return True
    if cmd_name == "git":
        subcmd, _ = _parse_git_invocation(tokens, idx)
        return subcmd == "grep"
    return False


def _strip_carets_outside_quotes(text: str) -> str:
    """Remove backticks and unquoted carets while preserving ^ inside quoted patterns."""
    out: list[str] = []
    quote: str | None = None
    for ch in text:
        if ch in ("'", '"'):
            quote = _next_quote(ch, quote)
        if ch != "`" and (ch != "^" or quote is not None):
            out.append(ch)
    return "".join(out)


_UNSPLICE_SAFE_VAL_PAT = r"^[A-Za-z0-9_./:\\-]+$"
_B64_UNSPLICE_PAT = r"^(?:-[eE][A-Za-z]*=)?[A-Za-z0-9+/]{8,}={0,2}$"
_MSG_FLAG_PAT = r"(?i)^(?:-[a-z]*m|--message)$"


def _is_single_uniform_quote(raw_tok: str, unq_val: str) -> bool:
    """Return True if raw_tok is wrapped in a single outer quote pair matching unq_val."""
    return (
        len(raw_tok) >= 2
        and raw_tok[0] in ("'", '"')
        and raw_tok[-1] == raw_tok[0]
        and raw_tok[1:-1] == unq_val
    )


def _is_unsplice_b64(unq_val: str, prev_val: str, search_only: bool) -> bool:
    """Return True if unq_val is a split-quoted -e/-enc base64 payload in a non-search segment."""
    if search_only:
        return False
    if not (prev_val.lower().startswith("-e") or unq_val.lower().startswith("-e")):
        return False
    return _rx(_B64_UNSPLICE_PAT).fullmatch(unq_val) is not None


def _is_eligible_split_tok(raw_tok: str, unq_val: str, was_quoted: bool) -> bool:
    """Return True if raw_tok is balanced, unescaped, and not a single outer quote pair."""
    if not was_quoted or '\\"' in raw_tok or "\\'" in raw_tok:
        return False
    return _quotes_balanced_no_bs(raw_tok) and not _is_single_uniform_quote(raw_tok, unq_val)


def _should_unsplice_tok(
    tok: tuple[str, str, bool],
    prev_val: str,
    git_msg_ctx: bool,
    search_only: bool,
) -> bool:
    """Return True if tok is a balanced split-quoted verb/flag/path or -e base64 outside git -m."""
    raw_tok, unq_val, was_quoted = tok
    if not _is_eligible_split_tok(raw_tok, unq_val, was_quoted):
        return False
    if git_msg_ctx and _rx(_MSG_FLAG_PAT).fullmatch(prev_val) is not None:
        return False
    if unq_val and _rx(_UNSPLICE_SAFE_VAL_PAT).fullmatch(unq_val) is not None:
        return True
    return _is_unsplice_b64(unq_val, prev_val, search_only)


def _unsplice_split_quoted_tokens(
    text: str, git_msg_ctx: bool = False, search_only: bool = False
) -> str:
    """Collapse balanced alternating or mixed split-quote tokens into unquoted forms."""
    use_bs = not _quotes_balanced_no_bs(text)
    out: list[str] = []
    prev_val = ""
    i, n = 0, len(text)
    while i < n:
        ws_start = i
        while i < n and text[i].isspace():
            i += 1
        if i > ws_start:
            out.append(text[ws_start:i])
        if i < n:
            tok, i = _read_one_token(text, i, use_bs, split_redirs=True)
            out.append(tok[1] if _should_unsplice_tok(tok, prev_val, git_msg_ctx, search_only) else tok[0])
            prev_val = tok[1]
    return "".join(out)


def _deobfuscate_shell(
    cmd: str, tokens: list[tuple[str, str, bool]] | None = None
) -> tuple[str, bool, str]:
    """Normalize backtick/caret/empty-quote/split-quote obfuscation and unwrap quoted verbs/flags."""
    if not _has_any(cmd, ('"', "'", "`", "^")):
        return cmd, False, cmd
    toks = _tokenize_segment(cmd) if tokens is None else tokens
    search_only = _is_search_only_tokens(toks)
    deob = re.sub(r'""|\'\'', "", cmd)
    if search_only:
        deob = _strip_carets_outside_quotes(deob)
    else:
        deob = deob.replace("`", "").replace("^", "")
    deob = _rx(_QUOTE_SPLIT_PAT).sub(lambda m: m.group(2) or m.group(4) or "", deob)
    deob = _unsplice_split_quoted_tokens(deob, git_msg_ctx=_is_git_msg_cmd(toks), search_only=search_only)
    return deob, (deob != cmd), _unwrap_standalone_qcmds(deob)


def _find_git_cmd_index(tokens: list[tuple[str, str, bool]]) -> int | None:
    """Locate command-position git/git.exe across wrappers, assignments, and subshells."""
    idx = _skip_cmd_prefixes(tokens)
    if idx >= len(tokens) or _is_search_only_tokens(tokens):
        return None
    if _cmd_basename(tokens[idx][1]) == "git":
        return idx
    for k in range(idx + 1, len(tokens)):
        if _cmd_basename(tokens[k][1]) == "git":
            return k
    return None


def _is_git_msg_cmd(toks: list[tuple[str, str, bool]]) -> bool:
    """Return True if segment invokes git commit, tag, notes, or merge."""
    git_idx = _find_git_cmd_index(toks)
    if git_idx is None:
        return False
    subcmd, _ = _parse_git_invocation(toks, git_idx)
    return subcmd in _GIT_MSG_SUBCMDS


def _mask_git_msg_cb(match: re.Match[str]) -> str:
    lit = match.group(2)
    if lit.startswith('"') and ("$(" in lit or "${" in lit):
        return match.group(0)
    return f'{match.group(1)} ""'


def _mask_git_msg_literals(seg: str, tokens: list[tuple[str, str, bool]] | None = None) -> str:
    """Mask -m/--message string literals on command-position git commit/tag/notes/merge."""
    if "-" not in seg or "git" not in seg.lower():
        return seg
    toks = _tokenize_segment(seg) if tokens is None else tokens
    if not _is_git_msg_cmd(toks):
        return seg
    pat = r'(?i)(?<![A-Za-z0-9_-])(-[a-z]*m|--message)(?:=|\s*)("[^"]*"|\'[^\']*\')'
    return re.sub(pat, _mask_git_msg_cb, seg)


def _is_rm_force(seg: str) -> bool:
    """Match rm/Remove-Item/del recursive-force flags regardless of flag ordering."""
    if re.search(r"(?i)\brm(?:\.exe)?\b", seg):
        has_r = bool(re.search(r"(?i)(?:^|[\s\"'])(?:-[a-z]*r[a-z]*|--recursive)\b", seg))
        has_f = bool(re.search(r"(?i)(?:^|[\s\"'])(?:-[a-z]*f[a-z]*|--force)\b", seg))
        if has_r and has_f:
            return True
    if re.search(r"(?i)\bRemove-Item\b", seg) and re.search(r"(?i)\s-Recurse\b", seg) and re.search(r"(?i)\s-Force\b", seg):
        return True
    return bool(re.search(r"(?i)\b(?:del|rmdir)\b[^\n]*/s\b", seg))


def _find_rm_verb(tokens: list[tuple[str, str, bool]]) -> tuple[int, str]:
    """Locate delete verb index and normalized verb name in shell tokens."""
    start = _skip_cmd_prefixes(tokens)
    for idx in range(start, len(tokens)):
        base = _cmd_basename(tokens[idx][1])
        if base in _RM_VERBS:
            return idx, base
    return -1, ""


def _is_rm_flag(verb: str, val: str) -> bool:
    """Return True if token val is an rm, Remove-Item, del, or rmdir option flag."""
    if val.startswith("-"):
        return True
    low = val.lower()
    return verb in ("del", "rmdir") and (low in _CMD_RM_FLAGS or low.startswith("/a:"))


def _split_rm_val(verb: str, val: str) -> list[str]:
    """Split comma-separated Remove-Item targets or return single non-empty target."""
    if verb == "remove-item":
        return [p.strip() for p in val.split(",") if p.strip()]
    return [val] if val.strip() else []


def _parse_ps_path_flag(verb: str, val: str) -> tuple[bool, list[str]]:
    """Return (consume_next, extracted_targets) for Remove-Item -Path/-LiteralPath flags."""
    if verb != "remove-item":
        return False, []
    if val.lower() in ("-path", "-literalpath"):
        return True, []
    m = _rx(_PS_PATH_VAL_PAT).match(val)
    return False, (_split_rm_val(verb, m.group(1)) if m is not None else [])


def _handle_rm_option(verb: str, val: str) -> tuple[bool, bool, list[str]]:
    """Return (handled, consume_next, targets) for non-positional delete options."""
    if val == "--":
        return True, False, []
    consume_next, ps_targets = _parse_ps_path_flag(verb, val)
    if consume_next or ps_targets:
        return True, consume_next, ps_targets
    return _is_rm_flag(verb, val), False, []


def _extract_rm_targets(seg: str) -> list[str]:
    """Extract all positional and -Path/-LiteralPath target paths after delete verb."""
    tokens = _tokenize_segment(seg)
    v_idx, verb = _find_rm_verb(tokens)
    if v_idx < 0:
        return []
    targets: list[str] = []
    after_dd, consume_next = False, False
    for _, val, _ in tokens[v_idx + 1 :]:
        if consume_next:
            targets.extend(_split_rm_val(verb, val))
            consume_next = False
            continue
        if not after_dd:
            handled, consume_next, opt_targets = _handle_rm_option(verb, val)
            after_dd = val == "--"
            if handled:
                targets.extend(opt_targets)
                continue
        targets.extend(_split_rm_val(verb, val))
    return targets


def _is_safe_rm_target(raw: str) -> bool:
    """Return True iff normalized target cleanly targets scratch, node_modules, or build."""
    norm = re.sub(r"/+", "/", raw.strip().replace("\\", "/")).rstrip("/")
    while norm.startswith("./"):
        norm = norm[2:]
    if not norm or norm.startswith(("/", "~")) or re.search(r"[:$`{}*?\[\]]", norm):
        return False
    parts = norm.split("/")
    if set(parts) & {".", ".."}:
        return False
    return parts[0].lower() in _SAFE_RM_DIRS


def _check_rm_force(seg: str) -> tuple[str, str, str] | None:
    if not _has_any(seg.lower(), ("rm", "remove-item", "del")):
        return None
    if not _is_rm_force(seg):
        return None
    targets = _extract_rm_targets(seg)
    if not targets or not all(_is_safe_rm_target(t) for t in targets):
        return ("deny", "recursive-force-delete", "Blocked recursive force deletion outside safe cache/scratch")
    return None


def _is_linter_cfg_shell_write(seg: str) -> bool:
    """True when a shell segment writes, moves or deletes a linter/test config or package manifest."""
    if "." not in seg:
        return False
    return bool(_rx_search(_LINTER_CFG_SHELL_WRITE_PAT, seg) or _rx_search(_LINTER_CFG_PY_WRITE_PAT, seg))


def _fold_quoted_leaf_text(text: str) -> str:
    """Strip trailing Win32 dots/spaces at segment boundaries and end of quoted text."""
    return _rx(r"([A-Za-z0-9_\-])[. ]+(?=[\\/]|$)").sub(r"\1", text)


def _fold_quoted_leaf(m: re.Match[str]) -> str:
    """Fold trailing dots/spaces inside one nested single- or double-quoted span."""
    q = m.group(0)[0]
    return f"{q}{_fold_quoted_leaf_text(m.group(0)[1:-1])}{q}"


def _fold_quoted_shell_path(m: re.Match[str]) -> str:
    """Fold trailing Win32 dots/spaces inside balanced quotes without touching pre-quote spaces."""
    q = m.group(0)[0]
    inner = m.group(0)[1:-1]
    other = "'" if q == '"' else '"'
    if other in inner:
        inner = _rx(f"{other}[^{other}]*{other}").sub(_fold_quoted_leaf, inner)
    return f"{q}{_fold_quoted_leaf_text(inner)}{q}"


def _fold_shell_seg_paths(seg: str, is_win: bool | None = None) -> str:
    """Lexically fold trailing dots, quoted spaces, doubled seps, and ADS on shell segments."""
    win = (os.name == "nt") if is_win is None else is_win
    urls: list[str] = []

    def _stash_url(m: re.Match[str]) -> str:
        urls.append(m.group(0))
        return f"__AG_URL_{len(urls) - 1}__"

    out = _rx(_SHELL_URL_TOKEN_PAT).sub(_stash_url, seg)
    out = _rx(r"/{2,}").sub("/", out)
    out = _rx(r"(?<!^)(?<![\s'\"=])\\{2,}").sub(r"\\", out)
    out = _rx(_SHELL_ADS_PAT).sub("", out)
    if win:
        out = _rx(_SHELL_DRIVE_SAFE_STREAM_PAT).sub(r"\1", out)
    out = _rx(r"'[^']*'|\"[^\"]*\"").sub(_fold_quoted_shell_path, out)
    out = _rx(r"([A-Za-z0-9_\-])\.+(?=[\\/'\"\s),;}\]>|<&]|$)").sub(r"\1", out)
    for idx, url in enumerate(urls):
        out = out.replace(f"__AG_URL_{idx}__", url)
    return out


def _check_secret_and_tamper_seg_once(seg: str) -> tuple[str, str, str] | None:
    """Run fast-prefiltered secret and tamper regex checks for a shell segment."""
    if _has_any(seg, _SECRET_HINTS) and _rx_search(_INLINE_SECRET_PAT, seg):
        return ("deny", "inline-secret-token", "Blocked inline secret token in shell command")
    if "." in seg and _rx_search(_SHELL_SECRET_READ_PAT, seg):
        return ("deny", "secret-file-shell-read", "Blocked shell read targeting secret credentials file")
    if _is_linter_cfg_shell_write(seg):
        return (
            "deny",
            "linter-config-shell-write",
            "Blocked shell write to a linter/test config or package manifest; use the Edit tool so a human can review it",
        )
    if ("." in seg or "harness_core" in seg.lower()) and _rx_search(_SHELL_TAMPER_OP_PAT, seg):
        return ("force_ask", "harness-config-self-tampering", "Shell modification targets protected harness config")
    return None


def _check_secret_and_tamper_seg(seg: str) -> tuple[str, str, str] | None:
    """Run shell secret/tamper checks on raw and lexically folded path tokens (D0 wins ties)."""
    raw_hit = _check_secret_and_tamper_seg_once(seg)
    if _is_deny(raw_hit):
        return raw_hit
    folded = _fold_shell_seg_paths(seg)
    if folded == seg:
        return raw_hit
    return _merge_hit(raw_hit, _check_secret_and_tamper_seg_once(folded))


def _short_commit_flags_have_n(subcmd: str, chars: str) -> tuple[bool, bool]:
    for idx, ch in enumerate(chars):
        if ch in ("m", "F", "c", "C", "t"):
            return False, (idx == len(chars) - 1)
        if ch == "n" and subcmd == "commit":
            return True, False
    return False, False


def _has_git_noverify_flag(subcmd: str, args: list[tuple[str, str, bool]]) -> bool:
    """Return True if commit/push args contain --no-verify or commit -n outside -m literals."""
    skip_next = False
    for _, val, _ in args:
        if skip_next:
            skip_next = False
            continue
        if val in ("--message", "--file", "--template"):
            skip_next = True
            continue
        if val == "--no-verify":
            return True
        if val.startswith("-") and not val.startswith("--"):
            hit, skip_next = _short_commit_flags_have_n(subcmd, val[1:])
            if hit:
                return True
    return False


def _is_short_flag_char(low: str, ch: str) -> bool:
    """Return True if low is a short single-dash flag cluster containing ch."""
    return low.startswith("-") and not low.startswith("--") and ch in low[1:]


def _is_push_force_flag(low: str) -> bool:
    if low in ("--force", "--force-with-lease", "--force-if-includes"):
        return True
    if low.startswith("--force-with-lease="):
        return True
    return _is_short_flag_char(low, "f")


def _is_protected_push_target(low: str) -> bool:
    if low in ("--all", "--mirror"):
        return True
    ref = low[1:] if low.startswith("+") else low
    return _rx_search(_PROTECTED_PUSH_REF_PAT, ref) is not None


def _is_git_force_push(args: list[tuple[str, str, bool]]) -> bool:
    has_force = False
    has_target = False
    for _, val, _ in args:
        low = val.lower()
        if _is_push_force_flag(low):
            has_force = True
        elif _is_protected_push_target(low):
            has_target = True
            if low.startswith("+"):
                has_force = True
    return has_force and has_target


def _has_git_clean_force(args: list[tuple[str, str, bool]]) -> bool:
    for _, val, _ in args:
        if val == "--":
            break
        low = val.lower()
        if low == "--force" or _is_short_flag_char(low, "f"):
            return True
    return False


def _is_git_config_mutation(args: list[tuple[str, str, bool]]) -> bool:
    vals = {v.lower().split("=", 1)[0] for _, v, _ in args}
    if vals & _GIT_CONFIG_MUTATING:
        return True
    return not bool(vals & _GIT_CONFIG_READONLY)


def _has_hard_flag(args: list[tuple[str, str, bool]]) -> bool:
    for _, v, _ in args:
        if v.lower() == "--hard":
            return True
    return False


def _check_git_push_commit(subcmd: str, args: list[tuple[str, str, bool]]) -> tuple[str, str, str] | None:
    if subcmd == "push" and _is_git_force_push(args):
        return ("deny", "git-push-force-protected-branch", "Blocked force push to main/master")
    if subcmd in ("commit", "push") and _has_git_noverify_flag(subcmd, args):
        return ("deny", "git-no-verify-bypass", "Blocked git hook bypass (--no-verify / -n)")
    return None


def _check_git_subcmd(subcmd: str, args: list[tuple[str, str, bool]]) -> tuple[str, str, str] | None:
    """Validate parsed git subcommand and args against reset, clean, push, commit, and config guards."""
    checks = (
        ("reset", _has_hard_flag, "git-reset-hard-protected-branch", "Blocked unconditional git reset --hard"),
        ("clean", _has_git_clean_force, "recursive-force-delete", "Blocked git clean --force / -f"),
        ("config", _is_git_config_mutation, "git-config-mutation-guard", "Blocked mutating git config command"),
    )
    for target_sub, pred, rule_id, msg in checks:
        if subcmd == target_sub and pred(args):
            return ("deny", rule_id, msg)
    return _check_git_push_commit(subcmd, args)


def _has_git_clean_config_override(tokens: list[tuple[str, str, bool]], git_idx: int, args_len: int) -> bool:
    """Return True if global flags before git clean include -c or clean.requireForce overrides."""
    subcmd_idx = max(git_idx + 1, len(tokens) - args_len - 1)
    for _, val, _ in tokens[git_idx + 1 : subcmd_idx]:
        low = val.lower()
        if val == "-c" or val.startswith("-c") or low.startswith("--config-env") or "clean.requireforce" in low:
            return True
    return False


def _check_git_tokens(tokens: list[tuple[str, str, bool]]) -> tuple[str, str, str] | None:
    """Enforce git reset --hard, clean -f/-c, push --force, git config, and --no-verify rules."""
    git_idx = _find_git_cmd_index(tokens)
    if git_idx is None:
        return None
    subcmd, args = _parse_git_invocation(tokens, git_idx)
    if subcmd == "clean" and _has_git_clean_config_override(tokens, git_idx, len(args)):
        return ("deny", "recursive-force-delete", "Blocked git clean with -c config override")
    return _check_git_subcmd(subcmd, args)


def _match_shell_rules(
    check_seg: str, best: tuple[str, str, str] | None
) -> tuple[str, str, str] | None:
    """Merge matching _SHELL_RULES hits on check_seg without short-circuiting on force_ask."""
    if not _has_any(check_seg.lower(), _SHELL_RULE_HINTS):
        return best
    for decision, rule_id, pat, msg in _SHELL_RULES:
        if _rx_search(pat, check_seg):
            best = _merge_hit(best, (decision, rule_id, msg))
            if _is_deny(best):
                return best
    return best


def _check_bidi_and_ansi(cmd: str) -> tuple[str, str, str] | None:
    """Deny Unicode bidi control chars and hidden ANSI/CSI/OSC escapes in commands."""
    if not cmd.isascii() and _rx_search(_BIDI_CTRL_PAT, cmd):
        return (
            "deny",
            "unicode-bidi-spoofing",
            "Blocked Unicode bidirectional control character in shell command",
        )
    if _has_any(cmd, ("\x1b", "\x9b", "\x9d")) and _rx_search(_ANSI_ESC_PAT, cmd):
        return (
            "deny",
            "ansi-escape-obfuscation",
            "Blocked hidden ANSI/CSI/OSC terminal escape sequence in shell command",
        )
    return None


def _extract_url_host(raw_url: str) -> str:
    """Extract normalized URL hostname from raw_url without DNS or network calls."""
    from urllib.parse import unquote, urlsplit

    cleaned = raw_url.strip().rstrip(",.;:!?)]}")
    try:
        host = urlsplit(cleaned).hostname or ""
    except ValueError:
        after_scheme = cleaned.split("://", 1)[-1]
        authority = after_scheme.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
        host = authority.rsplit("@", 1)[-1].split(":", 1)[0]
    host = host.lower().rstrip(".")
    if "%" in host and ":" not in host:
        return unquote(host).lower()
    return host


def _host_script_set(host: str) -> set[str]:
    """Return distinct Unicode script families (e.g. LATIN, CYRILLIC, GREEK) in host."""
    import unicodedata

    scripts: set[str] = set()
    for ch in host:
        if ch.isalpha():
            first_word = unicodedata.name(ch, "").split(" ", 1)[0]
            if first_word:
                scripts.add(first_word)
    return scripts


def _classify_suspicious_host(host: str) -> str | None:
    """Return lookalike description if host uses punycode (xn--), non-ASCII, or mixed scripts."""
    if not host:
        return None
    if any(label.startswith("xn--") for label in host.split(".")):
        return f"punycode (xn--) URL hostname: {host}"
    if host.isascii():
        return None
    scripts = _host_script_set(host)
    if len(scripts) > 1:
        return f"mixed-script lookalike URL hostname ({', '.join(sorted(scripts))}): {host}"
    return f"non-ASCII lookalike URL hostname: {host}"


def _stage_cmd_and_args(tokens: list[tuple[str, str, bool]]) -> tuple[str, list[tuple[str, str, bool]]]:
    """Skip prefixes/wrappers and return (lowercase_command_basename, remaining_tokens)."""
    idx = _skip_cmd_prefixes(tokens)
    if idx >= len(tokens):
        return "", []
    return _cmd_basename(tokens[idx][1]), tokens[idx + 1 :]


def _is_grep_only_tokens(tokens: list[tuple[str, str, bool]]) -> bool:
    """Return True if command is a search utility (grep/rg/findstr/git grep)."""
    idx = _skip_cmd_prefixes(tokens)
    if idx >= len(tokens):
        return False
    cmd_name = _cmd_basename(tokens[idx][1])
    if cmd_name in _GREP_ONLY_CMDS:
        return True
    if cmd_name == "git":
        subcmd, _ = _parse_git_invocation(tokens, idx)
        return subcmd == "grep"
    return False


def _is_non_host_arg(val: str) -> bool:
    return not val or "://" in val or "\\" in val or val[0] in "-/~.><" or val[1:2] == ":"


def _bare_host_from_arg(val: str) -> str:
    """Extract candidate bare hostname from schemeless download target arg, or ''."""
    if _is_non_host_arg(val):
        return ""
    host = val.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].split(":", 1)[0].lower().rstrip(".")
    if "." not in host:
        return ""
    if "/" in val or ".xn--" in "." + host:
        return host
    return host if host.rsplit(".", 1)[-1] in _KNOWN_HOST_TLDS else ""


def _iter_download_bare_hosts(tokens: list[tuple[str, str, bool]]) -> list[str]:
    """Extract candidate bare hostnames from curl/wget/iwr/irm positional arguments."""
    cmd_name, args = _stage_cmd_and_args(tokens)
    if cmd_name not in _DOWNLOAD_CMDS:
        return []
    hosts: list[str] = []
    skip_next = False
    for _, val, _ in args:
        if skip_next:
            skip_next = False
            continue
        low = val.lower()
        if low in _DOWNLOAD_VAL_FLAGS or low.endswith((">", "<")):
            skip_next = True
            continue
        host = _bare_host_from_arg(val)
        if host:
            hosts.append(host)
    return hosts


def _check_shell_homograph_urls(
    check_seg: str, tokens: list[tuple[str, str, bool]]
) -> tuple[str, str, str] | None:
    """Deny non-ASCII, mixed-script, or punycode (xn--) URL hostnames in shell segments."""
    if _is_grep_only_tokens(tokens):
        return None
    hosts: list[str] = []
    if "://" in check_seg:
        hosts.extend(_extract_url_host(m.group(0)) for m in _rx(_SHELL_URL_PAT).finditer(check_seg))
    if not check_seg.isascii() or "xn--" in check_seg.lower():
        hosts.extend(_iter_download_bare_hosts(tokens))
    for host in hosts:
        desc = _classify_suspicious_host(host)
        if desc:
            return ("deny", "homograph-url-hostname", f"Blocked {desc}")
    return None


def _check_shell_destructive_patterns(
    seg: str, tokens: list[tuple[str, str, bool]] | None = None
) -> tuple[str, str, str] | None:
    """Check one shell segment for secrets, tampering, rm -rf, destructive rules, and git guards."""
    best = _check_secret_and_tamper_seg(seg)
    if _is_deny(best):
        return best
    toks = _tokenize_segment(seg) if tokens is None else tokens
    check_seg = _mask_git_msg_literals(seg, toks)
    best = _merge_hit(best, _check_shell_homograph_urls(check_seg, toks))
    if _is_deny(best):
        return best
    best = _merge_hit(best, _check_rm_force(check_seg))
    if _is_deny(best):
        return best
    best = _match_shell_rules(check_seg, best)
    if _is_deny(best):
        return best
    return _merge_hit(best, _check_git_tokens(toks))


def _enc_command_deny(cmd: str) -> tuple[str, str, str]:
    decoded = _decode_b64_commands(cmd)
    preview = decoded[0][:80] if decoded else "base64"
    return ("deny", "obfuscated-encoded-command", f"Blocked -EncodedCommand payload ({preview})")


def _ps_attached_cmd_tail(raw: str, val: str) -> str | None:
    """Return inner command text attached to -c/-Command via quotes or ':'/'=', or None."""
    m = _rx(_PS_ATTACHED_CMD_PAT).match(raw)
    if m is None:
        return None
    offset = len(m.group(1)) + (1 if m.group(2) else 0)
    return val[offset:]


def _is_ps_file_flag(raw: str, val: str) -> bool:
    low = val.lower()
    if len(low) >= 2 and "-file".startswith(low):
        return True
    return _rx(_PS_ATTACHED_FILE_PAT).match(raw) is not None


def _is_ps_tail_boundary(raw: str, val: str) -> bool:
    """Return True if token starts PowerShell -Command/-c or -File/-f payload arguments."""
    return _is_ps_cmd_flag(val) or _ps_attached_cmd_tail(raw, val) is not None or _is_ps_file_flag(raw, val)


def _match_ps_short_enc_at(tokens: list[tuple[str, str, bool]], j: int) -> str | None:
    """Match top-level PowerShell -e/-en/-ec flag+payload at tokens[j] via _ENC_SHORT_FLAG_PAT."""
    val = tokens[j][1]
    if not val.lower().startswith("-e"):
        return None
    pat = _rx(_ENC_SHORT_FLAG_PAT)
    if pat.match(val):
        return val
    if j + 1 < len(tokens):
        pair = f"{val} {tokens[j + 1][1]}"
        if pat.match(pair):
            return pair
    return None


def _find_ps_short_encoded_tok(tokens: list[tuple[str, str, bool]]) -> str | None:
    """Return matched top-level PowerShell -e/-en/-ec flag before -Command/-File, or None."""
    idx = _skip_cmd_prefixes(tokens)
    if idx >= len(tokens) or _cmd_basename(tokens[idx][1]) not in _PS_BIN_NAMES:
        return None
    for j in range(idx + 1, len(tokens)):
        raw, val, _ = tokens[j]
        if _is_ps_tail_boundary(raw, val):
            return None
        hit = _match_ps_short_enc_at(tokens, j)
        if hit is not None:
            return hit
    return None


def _check_encoded_flag_seg(
    raw_seg: str, eval_seg: str, tokens: list[tuple[str, str, bool]]
) -> tuple[str, str, str] | None:
    """Enforce -EncodedCommand/-enc/-e rules; scope short -e/-en/-ec to top-level PowerShell flags."""
    if "-e" not in raw_seg.lower() and "-e" not in eval_seg.lower():
        return None
    if _is_search_only_tokens(tokens):
        return None
    for candidate in (eval_seg, raw_seg):
        if _rx_search(_ENC_LONG_FLAG_PAT, candidate):
            return _enc_command_deny(candidate)
    short_hit = _find_ps_short_encoded_tok(tokens)
    if short_hit is not None:
        return _enc_command_deny(short_hit)
    return None


def _is_subst_bs(seg: str, i: int, quote: str | None, allow_bs: bool) -> bool:
    return allow_bs and quote != "'" and seg[i] == "\\" and i + 1 < len(seg)


def _skip_hash_comment(seg: str, i: int, start: int) -> int:
    if i > start and not seg[i - 1].isspace() and seg[i - 1] not in ";|&(":
        return i
    nl = seg.find("\n", i + 1)
    return len(seg) if nl == -1 else nl + 1


def _find_matching_paren(seg: str, start: int, allow_bs: bool = True) -> int:
    """Return index of matching ')' for '(' opened just before start, or -1."""
    depth, quote, i, n = 1, None, start, len(seg)
    while i < n:
        ch = seg[i]
        if _is_subst_bs(seg, i, quote, allow_bs):
            i += 2
            continue
        if quote is None and ch == "#":
            nxt = _skip_hash_comment(seg, i, start)
            if nxt > i:
                i = nxt
                continue
        quote, depth = _advance_quote_depth(ch, quote, depth)
        if depth == 0:
            return i
        i += 1
    return -1


def _extend_case_paren(seg: str, body_start: int, end: int) -> int:
    """Extend $(...) past `esac` or outer `)` when POSIX `case` uses `)` pattern delimiters."""
    if not re.search(r"(?i)\bcase\b", seg[body_start:end]):
        return end
    esac_m = re.search(r"(?i)\besac\b", seg[end:])
    if esac_m is not None:
        after_esac = seg.find(")", end + esac_m.end())
        if after_esac != -1:
            return after_esac
    outer = seg.rfind(")")
    return outer if outer > end else end


def _extract_subst_at(seg: str, i: int, quote: str | None, out: list[str], allow_bs: bool) -> int:
    """If an inner substitution/subshell/backtick opens at seg[i], append inner and return next idx."""
    if seg[i : i + 2] in ("$(", "<(", ">("):
        end = _find_matching_paren(seg, i + 2, allow_bs)
        if end != -1:
            end = _extend_case_paren(seg, i + 2, end)
            out.append(seg[i + 2 : end])
            return end + 1
    if quote is None and seg[i] == "(":
        end = _find_matching_paren(seg, i + 1, allow_bs)
        if end != -1:
            out.append(seg[i + 1 : end])
            return end + 1
    if seg[i] == "`":
        end = seg.find("`", i + 1)
        if end != -1:
            out.append(seg[i + 1 : end])
            return end + 1
    return i


def _scan_subst_pass(seg: str, allow_bs: bool) -> list[str]:
    out: list[str] = []
    quote: str | None = None
    i, n = 0, len(seg)
    while i < n:
        ch = seg[i]
        if _is_subst_bs(seg, i, quote, allow_bs):
            i += 2
            continue
        if quote == "'" or ch in ("'", '"'):
            quote = _next_quote(ch, quote)
            i += 1
            continue
        end = _extract_subst_at(seg, i, quote, out, allow_bs)
        i = end if end > i else i + 1
    return out


def _scan_subst_and_backticks(seg: str) -> list[str]:
    """Extract $(...), <(...), >(...), subshell (...), and `...` payloads outside single quotes."""
    out = _scan_subst_pass(seg, allow_bs=False)
    if "\\" in seg:
        out.extend(_scan_subst_pass(seg, allow_bs=True))
    return out


def _is_ps_cmd_flag(val: str) -> bool:
    low = val.lower()
    return len(low) >= 2 and "-command".startswith(low)


def _is_posix_c_flag(val: str) -> bool:
    return val.startswith("-") and not val.startswith("--") and "c" in val[1:]


def _tail_cmd_str(tokens: list[tuple[str, str, bool]], arg_start: int) -> str:
    """Reconstruct inner shell command string from single or multi-token tail args."""
    if arg_start + 1 == len(tokens):
        val = tokens[arg_start][1].strip()
        if val.startswith("{") and val.endswith("}"):
            return val[1:-1].strip()
        return val
    return " ".join(t[0] for t in tokens[arg_start:])


def _match_shell_c_flag(cmd_name: str, val: str, tokens: list[tuple[str, str, bool]], next_idx: int) -> str | None:
    if cmd_name in ("bash", "sh", "zsh") and _is_posix_c_flag(val):
        return tokens[next_idx][1]
    if cmd_name in _PS_BIN_NAMES and _is_ps_cmd_flag(val):
        return _tail_cmd_str(tokens, next_idx)
    if cmd_name == "cmd" and val.lower() in ("/c", "/k"):
        return _tail_cmd_str(tokens, next_idx)
    return None


def _join_attached_tail(head: str, tokens: list[tuple[str, str, bool]], next_idx: int) -> str:
    if next_idx < len(tokens):
        return f"{head} {_tail_cmd_str(tokens, next_idx)}".strip()
    return head


def _match_attached_c_flag(
    cmd_name: str, raw: str, val: str, tokens: list[tuple[str, str, bool]], next_idx: int
) -> str | None:
    """Match attached inner-command flags like sh -c'...', pwsh -c'...', cmd /c'...'."""
    if cmd_name in ("bash", "sh", "zsh"):
        if re.match(r"^-[A-Za-z]*c(?=[\"']).+$", raw):
            return _join_attached_tail(val[raw.index("c") + 1 :], tokens, next_idx)
        m = re.match(r"^-c(.+)$", val)
        return _join_attached_tail(m.group(1), tokens, next_idx) if m else None
    if cmd_name in _PS_BIN_NAMES:
        tail = _ps_attached_cmd_tail(raw, val)
        return _join_attached_tail(tail, tokens, next_idx) if tail is not None else None
    if cmd_name == "cmd":
        m = re.match(r"(?i)^/(?:c|k)(.+)$", val)
        return _join_attached_tail(m.group(1), tokens, next_idx) if m else None
    return None


def _env_split_arg_at(tokens: list[tuple[str, str, bool]], i: int) -> tuple[str, int] | None:
    val = tokens[i][1]
    if val in ("-S", "--split-string") and i + 1 < len(tokens):
        return tokens[i + 1][1], i + 2
    if val.startswith("--split-string="):
        return val.split("=", 1)[1], i + 1
    if val.startswith("-S") and len(val) > 2:
        return val[2:], i + 1
    return None


def _extract_env_split_cmds(tokens: list[tuple[str, str, bool]], limit: int) -> list[str]:
    if not any(_cmd_basename(t[1]) == "env" for t in tokens[:limit]):
        return []
    out: list[str] = []
    for i in range(limit):
        parsed = _env_split_arg_at(tokens, i)
        if parsed is not None:
            arg, tail_start = parsed
            out.append(_join_attached_tail(arg, tokens, tail_start))
    return out


def _extract_cmd_slash_token(tokens: list[tuple[str, str, bool]], idx: int) -> str | None:
    """Extract inner command from cmd/c or cmd.exe/k fused command tokens."""
    m = re.match(r"(?i)^(?:.*[/\\])?cmd(?:\.exe)?/(?:c|k)(.*)$", tokens[idx][1])
    if m is None:
        return None
    return _join_attached_tail(m.group(1), tokens, idx + 1)


def _extract_wrapper_shell_cmd(tokens: list[tuple[str, str, bool]]) -> list[str]:
    """Extract inner commands from bash/sh/zsh -c, pwsh/powershell -c/-Command, cmd /c, env -S."""
    idx = _skip_cmd_prefixes(tokens)
    out = _extract_env_split_cmds(tokens, idx)
    if idx >= len(tokens):
        return out
    fused = _extract_cmd_slash_token(tokens, idx)
    if fused:
        out.append(fused)
        return out
    cmd_name = _cmd_basename(tokens[idx][1])
    for j in range(idx + 1, len(tokens)):
        raw, val, _ = tokens[j]
        inner = _match_shell_c_flag(cmd_name, val, tokens, j + 1) if j + 1 < len(tokens) else None
        if inner is None:
            inner = _match_attached_c_flag(cmd_name, raw, val, tokens, j + 1)
        if inner is not None:
            out.append(inner)
            break
    return out


def _check_seg_taint_or_obf(eval_seg: str, changed: bool, is_tainted: bool) -> tuple[str, str, str] | None:
    best: tuple[str, str, str] | None = None
    if is_tainted and _rx_search(_EGRESS_PAT, eval_seg):
        best = _merge_hit(
            best,
            ("force_ask", "untrusted-web-egress-taint", "Network egress requires confirmation in tainted session"),
        )
    if changed and re.search(r"(?i)\b(?:rm|git|del|Remove-Item|curl|wget|powershell|pwsh)\b", eval_seg):
        best = _merge_hit(
            best,
            ("deny", "obfuscated-encoded-command", "Blocked shell quote/backtick obfuscation"),
        )
    return best


def _collect_seg_inners(
    raw_seg: str, eval_seg: str, raw_tokens: list[tuple[str, str, bool]], eval_tokens: list[tuple[str, str, bool]]
) -> list[str]:
    inners = _scan_subst_and_backticks(raw_seg) + _extract_wrapper_shell_cmd(raw_tokens)
    if '\\"' in raw_seg:
        inners.extend(_extract_wrapper_shell_cmd(_tokenize_segment(raw_seg, allow_bs=True)))
    if eval_seg != raw_seg:
        inners.extend(_extract_wrapper_shell_cmd(eval_tokens))
    return inners


def _destructive_seg_hit(
    eval_seg: str, eval_tokens: list[tuple[str, str, bool]], changed: bool
) -> tuple[str, str, str] | None:
    hit = _check_shell_destructive_patterns(eval_seg, eval_tokens)
    if hit is not None and changed:
        return ("deny", "obfuscated-encoded-command", f"Obfuscated command blocked ({hit[1]}): {hit[2]}")
    return hit


def _eval_one_segment(raw_seg: str, is_tainted: bool) -> tuple[tuple[str, str, str] | None, list[str]]:
    """Evaluate one shell segment; return (hit_or_None, extracted_inner_commands)."""
    raw_tokens = _tokenize_segment(raw_seg)
    _, changed, eval_seg = _deobfuscate_shell(raw_seg, raw_tokens)
    eval_tokens = raw_tokens if eval_seg == raw_seg else _tokenize_segment(eval_seg)
    best = _check_encoded_flag_seg(raw_seg, eval_seg, eval_tokens)
    if _is_deny(best):
        return best, []
    best = _merge_hit(best, _destructive_seg_hit(eval_seg, eval_tokens, changed))
    if _is_deny(best):
        return best, []
    best = _merge_hit(best, _check_seg_taint_or_obf(eval_seg, changed, is_tainted))
    if _is_deny(best):
        return best, []
    return best, _collect_seg_inners(raw_seg, eval_seg, raw_tokens, eval_tokens)


def _enqueue_inners(inners: list[str], queue: list[str], seen: set[str]) -> bool:
    """Queue unseen inner commands; return False (fail-closed) when nesting cap >= 64 is exceeded."""
    for item in inners:
        stripped = item.strip()
        if not stripped or stripped in seen:
            continue
        if len(seen) >= 64:
            return False
        seen.add(stripped)
        queue.append(stripped)
    return True


def _has_b64_decode_flag(args: list[tuple[str, str, bool]]) -> bool:
    """Return True if args contain -d, -D, --decode, or short flag cluster with d/D."""
    for _, val, _ in args:
        if val == "--":
            break
        if val == "--decode":
            return True
        if val.startswith("-") and not val.startswith("--") and "d" in val[1:].lower():
            return True
    return False


def _is_xxd_revert_flag(val: str) -> bool:
    return val in ("-r", "--revert") or (val.startswith("-") and not val.startswith("--") and "r" in val[1:])


def _is_openssl_or_xxd_decode(cmd_name: str, args: list[tuple[str, str, bool]]) -> bool:
    """Return True for decoding invocations of openssl (base64/enc -d) or xxd (-r/--revert)."""
    if cmd_name == "xxd":
        return any(_is_xxd_revert_flag(v) for _, v, _ in args)
    if cmd_name == "openssl" and any(v in ("base64", "enc") for _, v, _ in args[:2]):
        return _has_b64_decode_flag(args)
    return False


def _is_decode_stage(eval_stage: str, tokens: list[tuple[str, str, bool]]) -> bool:
    """Return True if a pipeline stage decodes base64/hex payloads."""
    low = eval_stage.lower()
    if "frombase64string" in low:
        return True
    cmd_name, args = _stage_cmd_and_args(tokens)
    if cmd_name in ("base64", "gbase64"):
        return _has_b64_decode_flag(args)
    if _is_openssl_or_xxd_decode(cmd_name, args):
        return True
    return cmd_name.startswith("python") and ("b64decode" in low or ("base64" in low and "-d" in low))


def _has_pipe_source_in_str(text: str) -> bool:
    """Return True if nested command text contains a download or decode stage."""
    for sub in _split_shell_segments(text):
        _, _, eval_sub = _deobfuscate_shell(sub)
        toks = _tokenize_segment(eval_sub)
        cmd_name, _ = _stage_cmd_and_args(toks)
        if cmd_name in _DOWNLOAD_CMDS or _is_decode_stage(eval_sub, toks):
            return True
    return False


def _is_pipe_source_stage(eval_stage: str, tokens: list[tuple[str, str, bool]]) -> bool:
    """Return True if stage downloads or decodes executable content."""
    cmd_name, _ = _stage_cmd_and_args(tokens)
    if cmd_name in _DOWNLOAD_CMDS or _is_decode_stage(eval_stage, tokens):
        return True
    if _has_any(eval_stage, ("$(", "<(", "`")) or eval_stage.lstrip().startswith("("):
        return any(_has_pipe_source_in_str(inner) for inner in _scan_subst_and_backticks(eval_stage))
    return False


def _is_shell_sink(tokens: list[tuple[str, str, bool]]) -> bool:
    """Return True if stage command is a shell interpreter or dynamic evaluator."""
    idx = _skip_cmd_prefixes(tokens)
    if idx >= len(tokens):
        return False
    raw_val = tokens[idx][1]
    return raw_val == "." or _cmd_basename(raw_val) in _PIPE_SINK_SHELL_CMDS


def _is_plain_search_stage(tokens: list[tuple[str, str, bool]]) -> bool:
    return bool(tokens) and tokens[0][1] != "(" and _is_search_only_tokens(tokens)


def _check_subst_to_shell(
    raw_stage: str, eval_stage: str, tokens: list[tuple[str, str, bool]]
) -> tuple[str, str, str] | None:
    """Deny shell sinks executing process/command substitutions of download or decode commands."""
    if not _is_shell_sink(tokens) or not _has_any(eval_stage, ("$(", "<(", "`", "(")):
        return None
    cands = _scan_subst_and_backticks(eval_stage)
    if raw_stage != eval_stage:
        cands.extend(_scan_subst_and_backticks(raw_stage))
    for cand in cands:
        if _has_pipe_source_in_str(cand):
            return (
                "deny",
                "pipe-to-shell-execution",
                "Blocked download/decode substitution executed via shell",
            )
    return None


def _check_one_pipeline(stmt: str) -> tuple[str, str, str] | None:
    """Check one statement for download/decode pipeline or substitution execution into a shell sink."""
    stages = _split_by_sep_robust(stmt, _pipe_sep_len, r"(?<!\|)\|(?!\|)")
    saw_source = False
    for raw_stage in stages:
        _, _, eval_stage = _deobfuscate_shell(raw_stage)
        tokens = _tokenize_segment(eval_stage)
        if _is_plain_search_stage(tokens):
            continue
        subst_hit = _check_subst_to_shell(raw_stage, eval_stage, tokens)
        if subst_hit is not None:
            return subst_hit
        if saw_source and _is_shell_sink(tokens):
            return ("deny", "pipe-to-shell-execution", "Blocked piped download/decode execution into shell")
        saw_source = saw_source or _is_pipe_source_stage(eval_stage, tokens)
    return None


def _check_cmd_pipelines(cmd: str) -> tuple[str, str, str] | None:
    """Split shell command into statements and check pipelines for download/decode-to-shell execution."""
    if not _has_any(cmd, ("|", "$(", "<(", "`", "(")):
        return None
    for stmt in _split_by_sep_robust(cmd, _stmt_sep_len, r"(?:\r?\n|&&|\|\||[;&])"):
        hit = _check_one_pipeline(stmt)
        if hit is not None:
            return hit
    return None


def _check_python_shell_rules(cmd: str, is_tainted: bool) -> tuple[str, str, str] | None:
    """Run quote-aware shell segmentation, recursive inner extraction, de-obfuscation, and rule checks."""
    queue: list[str] = [cmd]
    seen: set[str] = {cmd}
    best: tuple[str, str, str] | None = None
    while queue:
        cur_cmd = queue.pop(0)
        obf_hit = _check_bidi_and_ansi(cur_cmd) or _check_cmd_pipelines(cur_cmd)
        if _is_deny(obf_hit):
            return obf_hit
        for raw_seg in _split_shell_segments(cur_cmd):
            hit, inners = _eval_one_segment(raw_seg, is_tainted)
            best = _merge_hit(best, hit)
            if _is_deny(best):
                return best
            if not _enqueue_inners(inners, queue, seen):
                return ("deny", "shell-nesting-limit-exceeded", "Blocked shell command exceeding inner-command cap")
    return best


def _check_shell_command(
    ctx: dict,
    is_tainted: bool,
    deadline: float | None = None,
) -> tuple[tuple[str, str, str] | None, str]:
    """Run deterministic Python shell rules first, then tiered `dcg` defense-in-depth."""
    cmd = ctx["cmd"]
    if not cmd:
        return None, ""
    hit = _check_python_shell_rules(cmd, is_tainted)
    if hit is not None and hit[0] == "deny":
        return hit, ""
    dcg_status, dcg_deny = _run_dcg_tier(cmd, deadline=deadline)
    if dcg_deny is not None:
        return dcg_deny, dcg_status
    return hit, dcg_status


def _run_d0_checks(ctx: dict, is_tainted: bool) -> tuple[str, str, str] | None:
    """Run ordered raw-payload D0 checks and return early on deny."""
    check_fns = (
        lambda: _check_secret_access(ctx),
        lambda: _check_self_tampering(ctx),
        lambda: _check_generated_write(ctx),
        lambda: _check_stage_gates(ctx),
        lambda: _check_mcp_memory(ctx, is_tainted),
        lambda: _check_subagent_and_schedule(ctx, is_tainted),
        lambda: _check_rubric_and_exfil(ctx, is_tainted),
    )
    best: tuple[str, str, str] | None = None
    for check_fn in check_fns:
        best = _merge_hit(best, check_fn())
        if _is_deny(best):
            return best
    return best


def _eval_pretool_non_shell(
    ctx: dict,
    is_tainted: bool,
    deadline: float | None,
) -> tuple[str, str, str] | None:
    """Run D0 checks, alias pass, and URL fetch checks, stopping early on deny."""
    best: tuple[str, str, str] | None = None
    for step_fn in (
        lambda: _run_d0_checks(ctx, is_tainted),
        lambda: _run_alias_pass(ctx, is_tainted, deadline=deadline)[0],
        lambda: _check_url_fetch(ctx),
    ):
        best = _merge_hit(best, step_fn())
        if best is not None and best[0] == "deny":
            return best
    return best


def _evaluate_pretool(ctx: dict, deadline: float | None = None) -> tuple[str, str, str, str]:
    """Run ordered fail-closed PreToolUse checks; return (decision, rule, reason, dcg_status)."""
    is_tainted, corrupt_deny = _inspect_taint_state(ctx)
    if corrupt_deny is not None:
        return (*corrupt_deny, "")
    best = _eval_pretool_non_shell(ctx, is_tainted, deadline)
    if best is not None and best[0] == "deny":
        return (*best, "")
    sh_res, dcg_status = _check_shell_command(ctx, is_tainted, deadline=deadline)
    best = _merge_hit(best, sh_res)
    if best is not None:
        return (*best, dcg_status)
    return ("allow", "", "", dcg_status)


def _resolve_ag_tel_path(cwd: str):
    from pathlib import Path

    if not cwd:
        return None
    ag_dir = Path(cwd) / ".agents"
    return (ag_dir / "agentic_telemetry.md") if ag_dir.is_dir() else None


_PROJECT_TEL_CFG = {
    "claude": ("CLAUDE_PROJECT_DIR", ".claude"),
    "codex": ("CODEX_PROJECT_DIR", ".codex"),
    "opencode": ("OPENCODE_PROJECT_DIR", ".opencode"),
}


def _resolve_project_tel_path(harness: str, cwd: str):
    from pathlib import Path

    if harness == "antigravity":
        return _resolve_ag_tel_path(cwd)
    env_key, sub_tree = _PROJECT_TEL_CFG.get(harness, ("CODEX_PROJECT_DIR", ".codex"))
    base = os.environ.get(env_key) or cwd
    if not base:
        return None
    sub_tel = Path(base) / sub_tree / "telemetry"
    return (sub_tel / "agentic_telemetry.md") if sub_tel.is_dir() else None


def _resolve_blocked_tel_path(ctx: dict | None):
    """Resolve explicit session or harness telemetry log without defaulting to repo root."""
    from pathlib import Path

    info = ctx or {}
    art_dir = info.get("art_dir") or ""
    if art_dir and Path(art_dir).is_dir():
        return Path(art_dir) / "agentic_telemetry.md"
    return _resolve_project_tel_path(info.get("harness") or "antigravity", info.get("cwd") or "")


def _safe_write_stream(stream, text: str) -> None:
    """Write and flush text safely without raising on encoding or broken pipe errors."""
    if not text or stream is None:
        return
    try:
        stream.write(text)
    except UnicodeEncodeError:
        try:
            enc = getattr(stream, "encoding", None) or "ascii"
            stream.write(text.encode(enc, errors="replace").decode(enc, errors="replace"))
        except Exception:
            pass
    except Exception:
        pass
    try:
        stream.flush()
    except Exception:
        pass


def _format_fail_closed_envelope(harness: str, event: str, rule: str, reason: str) -> tuple[int, str, str]:
    """Format a pure-ASCII fail-closed (rc, stdout, stderr) envelope with zero I/O."""
    safe_rule = _safe_error_text(rule, limit=80) or "fail-closed-internal-error"
    safe_reason = _safe_error_text(reason, limit=300) or "Fail-closed guard block"
    full = _format_rule_reason(safe_rule, safe_reason)
    if event == "PostToolUse":
        if harness == "codex":
            return 2, "", f"BLOCKED: {full}\n"
        out_p = json.dumps({"decision": "block", "reason": full}, ensure_ascii=True, allow_nan=False) + "\n"
        return 0, out_p, f"ag_guard: {full}\n"
    if harness == "claude":
        payload = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": full,
            }
        }
        return 0, json.dumps(payload, ensure_ascii=True, allow_nan=False) + "\n", ""
    if harness == "codex":
        return 2, "", f"BLOCKED by BRC guard [{safe_rule}]: {safe_reason}\n"
    if harness == "opencode":
        out_oc = json.dumps({"decision": "deny", "rule": safe_rule, "reason": full}, ensure_ascii=True, allow_nan=False)
        return 0, out_oc + "\n", ""
    out_ag = json.dumps({"decision": "deny", "reason": full}, ensure_ascii=True, allow_nan=False)
    return 0, out_ag + "\n", ""


class _HookEmitter:
    """Thread-safe send-once output emitter enforcing the whole-hook watchdog budget."""

    def __init__(self, harness: str, event: str, emit_json: bool, deadline: float) -> None:
        import threading

        self.harness = harness
        self.event = event
        self.emit_json = emit_json
        self.deadline = deadline
        self._lock = threading.Lock()
        self._emitted = False

    def set_event(self, event: str) -> None:
        with self._lock:
            self.event = event

    def remaining(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    def emit_raw(self, rc: int, out: str, err: str) -> int:
        with self._lock:
            if self._emitted:
                return rc
            self._emitted = True
            _safe_write_stream(sys.stderr, err)
            _safe_write_stream(sys.stdout, out)
        return rc

    def emit_emergency(self, rule: str, reason: str, hard_exit: bool = False) -> int:
        with self._lock:
            if self._emitted:
                return 2 if self.harness == "codex" else 0
            self._emitted = True
            rc, out, err = _format_fail_closed_envelope(self.harness, self.event, rule, reason)
            _safe_write_stream(sys.stderr, err)
            _safe_write_stream(sys.stdout, out)
            if hard_exit:
                os._exit(rc)
        return rc

    def watchdog_fire(self) -> None:
        self.emit_emergency(
            "fail-closed-hook-timeout",
            "Fail-closed: guard watchdog timeout exceeded",
            hard_exit=True,
        )


def _safe_redacted_telemetry_text(redact_fn, val: object, limit: int = 400) -> str:
    """Safely convert, redact secrets/home paths BEFORE truncation, and bound telemetry text."""
    try:
        raw = str(val)
    except Exception:
        raw = type(val).__name__
    cleaned = raw.encode("utf-8", errors="replace").decode("utf-8", errors="replace")
    return _safe_error_text(redact_fn(cleaned), limit=limit)


def _record_blocked_telemetry(ctx: dict | None, decision: str, rule: str, reason: str) -> None:
    """Append PreToolUse block trace safely when explicit session or telemetry dir exists."""
    if ctx is None:
        return
    try:
        tel_path = _resolve_blocked_tel_path(ctx)
        if tel_path is None:
            return
        from harness_core import telemetry

        scrub = telemetry.redact_telemetry_text
        safe_reason = _safe_redacted_telemetry_text(scrub, reason, limit=400)
        safe_rule = _safe_redacted_telemetry_text(scrub, rule, limit=120)
        safe_decision = _safe_redacted_telemetry_text(scrub, decision, limit=64)
        telemetry.append_telemetry_record(
            tel_path,
            f"BLOCKING: {safe_reason}",
            conv_id=safe_decision,
            source=f"PreToolUse Guard ({safe_rule})",
            events_jsonl=tel_path.with_name("telemetry_events.jsonl"),
        )
    except Exception:
        pass


def _format_rule_reason(rule: str, reason: str) -> str:
    if rule and f"[{rule}]" not in reason:
        return f"[{rule}] {reason}"
    return reason


def _render_claude_or_codex(
    harness: str, decision: str, rule: str, reason: str, full_reason: str
) -> tuple[int, str, str]:
    """Render (rc, stdout, stderr) for Claude or Codex PreToolUse envelopes."""
    if harness == "claude":
        if decision == "allow":
            return 0, "", ""
        mapped = "ask" if decision == "force_ask" else "deny"
        out = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": mapped,
                "permissionDecisionReason": full_reason,
            }
        }
        return 0, json.dumps(out, ensure_ascii=True, allow_nan=False) + "\n", ""
    if decision == "allow":
        return 0, "", ""
    return 2, "", f"BLOCKED by BRC guard [{rule}]: {reason}\n"


def _render_opencode_or_ag(
    harness: str,
    decision: str,
    rule: str,
    reason: str,
    full_reason: str,
    dcg_status: str,
    emit_json: bool,
) -> tuple[int, str, str]:
    """Render (rc, stdout, stderr) for OpenCode or Antigravity PreToolUse envelopes."""
    out_obj: dict[str, str] = {"decision": decision}
    if harness == "opencode":
        if rule:
            out_obj["rule"] = rule
        if reason:
            out_obj["reason"] = full_reason
        return 0, json.dumps(out_obj, ensure_ascii=True, allow_nan=False) + "\n", ""
    if reason:
        out_obj["reason"] = full_reason
    if emit_json and dcg_status:
        out_obj["dcg_status"] = dcg_status
    return 0, json.dumps(out_obj, ensure_ascii=True, allow_nan=False) + "\n", ""


def _render_decision_output(
    harness: str,
    decision: str,
    rule: str,
    reason: str,
    dcg_status: str,
    emit_json: bool,
) -> tuple[int, str, str]:
    """Render (rc, stdout, stderr) per harness envelope contract."""
    full_reason = _format_rule_reason(rule, reason)
    if harness in ("claude", "codex"):
        return _render_claude_or_codex(harness, decision, rule, reason, full_reason)
    return _render_opencode_or_ag(harness, decision, rule, reason, full_reason, dcg_status, emit_json)


def _emit_decision(
    harness: str,
    decision: str,
    rule: str,
    reason: str,
    dcg_status: str = "",
    ctx: dict | None = None,
    emit_json: bool = False,
    emitter: _HookEmitter | None = None,
) -> int:
    """Format and emit decision per harness envelope contract."""
    if decision in ("deny", "force_ask") and ctx is not None:
        if emitter is None or emitter.remaining() >= 0.5:
            _record_blocked_telemetry(ctx, decision, rule, reason)
    try:
        rc, out, err = _render_decision_output(harness, decision, rule, reason, dcg_status, emit_json)
    except Exception as exc:
        rc, out, err = _format_fail_closed_envelope(
            harness, "PreToolUse", "fail-closed-internal-error", f"Fail-closed: render error ({_safe_error_text(exc)})"
        )
    if emitter is not None:
        return emitter.emit_raw(rc, out, err)
    _safe_write_stream(sys.stderr, err)
    _safe_write_stream(sys.stdout, out)
    return rc


def _posttool_fail_closed(
    harness: str,
    reason: str = "",
    emitter: _HookEmitter | None = None,
) -> int:
    """Fail closed when prompt_injection_scan is unavailable or errors for PostToolUse."""
    msg = _safe_error_text(reason or "Fail-closed: prompt_injection_scan unavailable for PostToolUse", limit=300)
    if emitter is not None:
        emitter.set_event("PostToolUse")
        return emitter.emit_emergency("fail-closed-posttool-error", msg)
    rc, out, err = _format_fail_closed_envelope(harness, "PostToolUse", "fail-closed-posttool-error", msg)
    _safe_write_stream(sys.stderr, err)
    _safe_write_stream(sys.stdout, out)
    return rc


def _emit_posttool_result(
    harness: str,
    res: dict,
    emitter: _HookEmitter | None,
) -> int:
    """Validate and emit a PostToolUse result dict across all 4 harnesses."""
    decision = res.get("decision")
    reason = res.get("reason")
    if decision not in (None, "allow", "block") or (reason is not None and not isinstance(reason, str)):
        return _posttool_fail_closed(
            harness, "Fail-closed: prompt_injection_scan invalid PostToolUse response", emitter=emitter
        )
    if harness == "codex":
        if decision == "block":
            msg = (reason or "Prompt injection detected in tool output").encode("utf-8", "replace").decode("utf-8")
            rc, out, err = 2, "", msg + "\n"
        else:
            rc, out, err = 0, "", ""
    else:
        rc, out, err = 0, json.dumps(res, ensure_ascii=True, allow_nan=False) + "\n", ""
    if emitter is not None:
        return emitter.emit_raw(rc, out, err)
    _safe_write_stream(sys.stderr, err)
    _safe_write_stream(sys.stdout, out)
    return rc


def _handle_posttool(
    raw_stdin: str,
    harness: str,
    emitter: _HookEmitter | None = None,
) -> int:
    """Dispatch PostToolUse payload fail-closed to prompt_injection_scan.py."""
    if not isinstance(raw_stdin, str) or not raw_stdin.strip():
        return _posttool_fail_closed(harness, "Fail-closed: empty PostToolUse stdin JSON", emitter=emitter)
    try:
        pis = _load_prompt_injection_scan()
        if pis is None:
            return _posttool_fail_closed(harness, emitter=emitter)
        res = pis.handle_hook_stdin(raw_stdin)
        if not isinstance(res, dict):
            return _posttool_fail_closed(
                harness, "Fail-closed: prompt_injection_scan invalid PostToolUse response", emitter=emitter
            )
        return _emit_posttool_result(harness, res, emitter)
    except Exception as exc:
        return _posttool_fail_closed(
            harness, f"Fail-closed: prompt_injection_scan PostToolUse error ({_safe_error_text(exc)})", emitter=emitter
        )


def _config_tamper_fail_closed(rule: str, reason: str, emit_json: bool) -> int:
    """Emit fail-closed tamper check payload and return exit code 2."""
    err = {"blocked": True, "rule": rule, "reason": _safe_error_text(reason, limit=300)}
    body = json.dumps(err, ensure_ascii=True, allow_nan=False) if emit_json else err["reason"]
    _safe_write_stream(sys.stdout, f"{body}\n")
    return 2


def _handle_config_tamper(paths: list[str], content: str, emit_json: bool) -> int:
    """Dispatch --check-config-tamper fail-closed to prompt_injection_scan.py."""
    try:
        pis = _load_prompt_injection_scan()
        if pis is None:
            return _config_tamper_fail_closed(
                "prompt-injection-scanner-missing",
                "Fail-closed: prompt_injection_scan.py unavailable",
                emit_json,
            )
        argv = ["--check-config-tamper", *paths]
        if content:
            argv.extend(["--content", content])
        if emit_json:
            argv.append("--json")
        return int(pis.main(argv))
    except Exception as exc:
        return _config_tamper_fail_closed(
            "prompt-injection-scanner-error",
            f"Fail-closed: prompt_injection_scan error ({_safe_error_text(exc)})",
            emit_json,
        )


def _consume_tamper_paths(argv: list[str], start: int) -> tuple[list[str], int]:
    """Consume positional path arguments following --check-config-tamper."""
    paths: list[str] = []
    idx = start
    while idx < len(argv) and not argv[idx].startswith("--"):
        paths.append(argv[idx])
        idx += 1
    return paths, idx


_DEFAULT_STDIN_TIMEOUT_S = 2.0
_MIN_STDIN_TIMEOUT_S = 0.05
_MAX_STDIN_TIMEOUT_S = 30.0
_CLI_USAGE = (
    "Usage: ag_guard.py [--harness {antigravity,claude,codex,opencode}] "
    "[--event {PreToolUse,PostToolUse}] [--json] [--help|-h]\n"
    "       ag_guard.py --check-config-tamper <path>... [--content <text>] [--json]\n"
    "\n"
    "Reads a hook JSON payload from stdin (bounded by AG_GUARD_STDIN_TIMEOUT_S, "
    "default 2.0s) and fails closed on TTY, timeout, or invalid input.\n"
)


def _parse_cli_flags(
    argv: list[str],
    default_harness: str,
) -> tuple[str, str, list[str] | None, str, bool, bool]:
    """Zero-import minimal CLI option parser preserving < 50ms python -S startup."""
    opts = {"--harness": default_harness, "--event": "PreToolUse", "--content": ""}
    tamper: list[str] | None = None
    emit_json = False
    show_help = False
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in opts and i + 1 < len(argv):
            opts[tok], i = argv[i + 1], i + 2
        elif tok == "--json":
            emit_json, i = True, i + 1
        elif tok in ("--help", "-h"):
            show_help, i = True, i + 1
        elif tok == "--check-config-tamper":
            tamper, i = _consume_tamper_paths(argv, i + 1)
        else:
            i += 1
    return opts["--harness"], opts["--event"], tamper, opts["--content"], emit_json, show_help


def _stdin_timeout_seconds() -> float:
    """Resolve bounded positive finite stdin read timeout from AG_GUARD_STDIN_TIMEOUT_S."""
    import math

    raw = os.environ.get("AG_GUARD_STDIN_TIMEOUT_S", "").strip()
    if not raw:
        return _DEFAULT_STDIN_TIMEOUT_S
    try:
        val = float(raw)
    except ValueError:
        return _DEFAULT_STDIN_TIMEOUT_S
    if not math.isfinite(val) or val <= 0:
        return _DEFAULT_STDIN_TIMEOUT_S
    return min(_MAX_STDIN_TIMEOUT_S, max(_MIN_STDIN_TIMEOUT_S, val))


def _read_stream_into(stream, out: list[str]) -> None:
    """Read full text from stream into out; swallow errors so caller fails closed."""
    try:
        data = stream.read()
    except Exception:
        return
    if isinstance(data, str):
        out.append(data)


def _read_stdin_text(deadline: float | None = None) -> str:
    """Read stdin with instant TTY fast-path and bounded daemon-thread pipe timeout."""
    stream = sys.stdin
    if stream is None:
        return ""
    try:
        if stream.isatty():
            return ""
    except Exception:
        return ""
    import threading

    wait_s = _stdin_timeout_seconds()
    if deadline is not None:
        wait_s = min(wait_s, max(0.05, deadline - time.monotonic() - 0.5))
    buf: list[str] = []
    try:
        worker = threading.Thread(target=_read_stream_into, args=(stream, buf), daemon=True)
        worker.start()
        worker.join(wait_s)
    except Exception:
        return ""
    if worker.is_alive():
        return ""
    return buf[0] if buf else ""


def _parse_pretool_payload(raw_stdin: str) -> tuple[dict | None, tuple[str, str, str] | None]:
    """Parse and validate PreToolUse stdin JSON fail-closed."""
    if not isinstance(raw_stdin, str) or not raw_stdin.strip():
        return None, ("deny", "fail-closed-empty-stdin", "Fail-closed: empty PreToolUse stdin JSON")
    try:
        payload = json.loads(raw_stdin)
    except RecursionError as exc:
        return None, (
            "deny",
            "fail-closed-payload-depth",
            f"Fail-closed: PreToolUse JSON nesting depth exceeded ({_safe_error_text(exc)})",
        )
    except (json.JSONDecodeError, ValueError) as exc:
        msg = f"Fail-closed: invalid PreToolUse JSON ({_safe_error_text(exc)})"
        return None, ("deny", "fail-closed-corrupt-json", msg)
    except Exception as exc:
        return None, ("deny", "fail-closed-internal-error", f"Fail-closed: JSON parse error ({_safe_error_text(exc)})")
    if not isinstance(payload, dict):
        return None, ("deny", "fail-closed-non-object", "Fail-closed: PreToolUse stdin must be a JSON object")
    return payload, None


def _evaluate_parsed_pretool(
    harness: str,
    payload: dict,
    raw_stdin: str,
    emit_json: bool,
    emitter: _HookEmitter | None,
) -> int:
    """Route PostToolUse payloads or evaluate PreToolUse context and emit decision."""
    if payload.get("hook_event_name") == "PostToolUse":
        if emitter is not None:
            emitter.set_event("PostToolUse")
        return _handle_posttool(raw_stdin, harness, emitter=emitter)
    ctx = _extract_ctx(payload, harness)
    deadline = emitter.deadline if emitter is not None else None
    decision, rule, reason, dcg_status = _evaluate_pretool(ctx, deadline=deadline)
    tel_ctx = None if (rule == "fail-closed-path-unresolved" and "timed out" in reason) else ctx
    return _emit_decision(
        harness,
        decision,
        rule,
        reason,
        dcg_status=dcg_status,
        ctx=tel_ctx,
        emit_json=emit_json,
        emitter=emitter,
    )


def _dispatch_pretool(
    harness: str,
    raw_stdin: str,
    emit_json: bool,
    emitter: _HookEmitter | None = None,
) -> int:
    """Validate and evaluate a PreToolUse (or routed PostToolUse) stdin payload."""
    try:
        payload, parse_err = _parse_pretool_payload(raw_stdin)
        if parse_err is not None or payload is None:
            err = parse_err or ("deny", "fail-closed-non-object", "Fail-closed: PreToolUse stdin must be a JSON object")
            return _emit_decision(harness, *err, emit_json=emit_json, emitter=emitter)
        return _evaluate_parsed_pretool(harness, payload, raw_stdin, emit_json, emitter)
    except Exception as exc:
        return _emit_decision(
            harness,
            "deny",
            "fail-closed-internal-error",
            f"Fail-closed: guard internal error ({_safe_error_text(exc)})",
            ctx=None,
            emit_json=emit_json,
            emitter=emitter,
        )


def _start_watchdog_timer(watchdog_s: float, emitter: _HookEmitter):
    """Start daemon watchdog timer firing emit_emergency(hard_exit=True) on timeout."""
    import threading

    try:
        timer = threading.Timer(watchdog_s, emitter.watchdog_fire)
        timer.daemon = True
        timer.start()
        return timer
    except Exception:
        return None


def run_cli(argv: list[str] | None = None, default_harness: str = "antigravity") -> int:
    """Main pure-stdlib CLI entrypoint for PreToolUse, PostToolUse, and tamper dispatch."""
    harness, event, emit_json = default_harness, "PreToolUse", False
    emitter: _HookEmitter | None = None
    timer = None
    try:
        raw_argv = sys.argv[1:] if argv is None else list(argv)
        harness, event, tamper_paths, content, emit_json, show_help = _parse_cli_flags(raw_argv, default_harness)
        if show_help:
            sys.stdout.write(_CLI_USAGE)
            return 0
        if tamper_paths is not None:
            return _handle_config_tamper(tamper_paths, content, emit_json)
        watchdog_s = _POSTTOOL_WATCHDOG_TIMEOUT_S if event == "PostToolUse" else _PRETOOL_WATCHDOG_TIMEOUT_S
        emitter = _HookEmitter(harness, event, emit_json, time.monotonic() + watchdog_s)
        timer = _start_watchdog_timer(watchdog_s, emitter)
        raw_stdin = _read_stdin_text(deadline=emitter.deadline)
        if event == "PostToolUse":
            return _handle_posttool(raw_stdin, harness, emitter=emitter)
        return _dispatch_pretool(harness, raw_stdin, emit_json, emitter=emitter)
    except Exception as exc:
        if emitter is None:
            emitter = _HookEmitter(harness, event, emit_json, time.monotonic() + _PRETOOL_WATCHDOG_TIMEOUT_S)
        return emitter.emit_emergency(
            "fail-closed-internal-error",
            f"Fail-closed: guard unhandled error ({_safe_error_text(exc)})",
        )
    finally:
        if timer is not None:
            timer.cancel()


if __name__ == "__main__":
    raise SystemExit(run_cli())
