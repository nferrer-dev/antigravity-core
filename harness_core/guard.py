"""Unified pure-stdlib PreToolUse/PostToolUse guard for Antigravity, Claude, and Codex.

Python 3.11+ stdlib only (`python -S` compatible, zero third-party imports).
Enforces fail-closed PreToolUse containment, Fides taint TTL, SSRF, V4A patches,
RUBRIC_SCORE thresholds, MVC caps, secret/tamper checks, and tiered `dcg`.
"""
import json
import os
import re
import sys

_SHELL_TOOLS = frozenset({
    "run_command", "execute_command", "Bash", "PowerShell", "exec_command", "shell_command", "shell", "command",
})
_MUTATE_TOOLS = frozenset({
    "write_to_file", "write_file", "replace_file_content", "multi_replace_file_content",
    "edit_file", "Write", "Edit", "MultiEdit", "NotebookEdit", "apply_patch",
})
_URL_TOOLS = frozenset({"read_url_content", "WebFetch", "fetch_url", "web_fetch"})
_SUBAGENT_TOOLS = frozenset({
    "invoke_subagent", "define_subagent", "Agent", "Task", "spawn_agent", "swarm", "run_workflow",
})
_MSG_TOOLS = frozenset({"send_message", "SendMessage", "send_input"})
_WRITE_SUBAGENT_TYPES = frozenset({"self", "default"})

_PATH_ARG_KEYS = (
    "TargetFile", "AbsolutePath", "Path", "file_path", "path", "notebook_path",
    "SearchPath", "SearchDirectory", "DirectoryPath", "TargetPath",
)
_TEXT_ARG_KEYS = (
    "CodeContent", "Content", "Replacement", "ReplacementContent", "new_string",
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
    r"ag_guard\.py|telemetry_append\.py|validate_tree\.py|validate_core\.py|"
    r"\.pre-commit-config\.yaml|mcp_config\.json|\.mcp\.json|plugin\.json|"
    r"AGENTS\.md|CLAUDE\.md|CODEX\.md|config\.toml|antigravity\.rules|agentic_telemetry\.md)$"
)
_TAMPER_DIR_PAT = (
    r"(?i)(?:(?:^|[\\/])harness_core[\\/]|"
    r"(?:^|[\\/])\.(?:agents|claude|codex)[\\/](?:agents[\\/][^\\/]+\.(?:md|toml)|"
    r"skills[\\/][^\\/]+[\\/]scripts[\\/][^\\/]+\.py)$)"
)
_GENERATED_OUT_PAT = r"(?i)[\\/](?:dist|build|\.next|out|target)[\\/]"
_SCRATCH_PAT = r"(?i)(?:^|[\\/])scratch[\\/]"
_IMPL_PLAN_PAT = r"(?i)(?:^|[\\/])implementation_plan\.md$"
_CANDIDATE_PATH_PAT = r"(?i)(?:^|[\\/])candidate_solutions\.md$"
_STAGE1_LENSES = ("radical innovator", "enterprise minimalist", "security paranoiac")
_READONLY_SUBAGENT_TYPES = frozenset({
    "stage3-design-reviewer", "stage4-code-auditor", "explorer", "research",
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
_ENC_FLAG_PAT = (
    r"(?i)(?:^|\s)-e(?:nc|nco|ncod|ncode|ncoded|ncodedc|ncodedco|ncodedcom|ncodedcomm|ncodedcomma|ncodedcomman|ncodedcommand)?\s+([A-Za-z0-9+/=]{12,})"
)
_SHELL_TAMPER_OP_PAT = (
    r"(?i)(?:>>?|Out-File|Set-Content|Add-Content|Copy-Item|Move-Item|Remove-Item|"
    r"\b(?:cp|mv|rm|del|tee)\b|WriteAllText|WriteAllLines|AppendAllText|sed\s+-i)"
    r"[^\r\n]*?(?:hooks\.json|settings\.json|brc-guard\.ps1|telemetry-append\.ps1|ag_guard\.py|"
    r"telemetry_append\.py|validate_(?:core|tree)\.py|\.pre-commit-config\.yaml|mcp_config\.json|"
    r"\.mcp\.json|plugin\.json|AGENTS\.md|CLAUDE\.md|CODEX\.md|config\.toml|antigravity\.rules|"
    r"agentic_telemetry\.md|harness_core[/\\])"
)
_EGRESS_PAT = (
    r"(?i)(?:\b(?:curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm|nc|ncat|ssh|scp|rsync)\b|"
    r"\bpython(?:\d+(?:\.\d+)?)?\b[^\n]*(?:urllib|requests|httpx|socket))"
)
_SHELL_SECRET_READ_PAT = (
    r"(?i)(?:\b(?:cat|Get-Content|gc|type|head|tail|more|less|open)\b[^\n]*?"
    r"(?:\.env(?!(?:\.(?:example|sample|template)\b))(?:\.[a-z0-9_.-]+)?\b|"
    r"\.aws[/\\](?:credentials|config)|\.kube[/\\]config|\.ssh[/\\]id_|\.git-credentials|\.netrc|\.npmrc|\.pypirc))"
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
_SAFE_RM_CACHE_PAT = r"(?i)(?:scratch[/\\]|node_modules|build[/\\])"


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


def _load_prompt_injection_scan():
    """Lazy-load prompt_injection_scan module from repo, bundle, or global layout."""
    import importlib.util

    path = _find_script_in_parents((".agents/scripts/prompt_injection_scan.py", "scripts/prompt_injection_scan.py"))
    if path is None:
        return None
    spec = importlib.util.spec_from_file_location("_ag_prompt_injection_scan", str(path))
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _parse_v4a_patch(patch_text: str) -> tuple[list[str], str]:
    """Extract all file paths and added lines from multi-header V4A apply_patch payloads."""
    paths = [(m.group(1) or m.group(2) or "").strip() for m in _rx(_V4A_HEADER_PAT).finditer(patch_text or "")]
    added = [ln[1:] for ln in (patch_text or "").splitlines() if ln.startswith("+") and not ln.startswith("+++")]
    return [p for p in paths if p], "\n".join(added)


def _extract_chunk_texts(args: dict) -> list[str]:
    """Collect multi-chunk replacement strings from ReplacementChunks/edits lists."""
    out: list[str] = []
    for ch_key, sub_key in (("ReplacementChunks", "ReplacementContent"), ("edits", "new_string")):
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


def _extract_paths_and_texts(args: dict) -> tuple[list[str], list[str], bool]:
    """Collect target paths, written strings, and mutating patch flags from tool args."""
    paths = _collect_str_args(args, _PATH_ARG_KEYS, strip_vals=True)
    for nested_key in ("Arguments", "arguments"):
        nested = args.get(nested_key)
        if isinstance(nested, dict):
            paths.extend(_collect_str_args(nested, _PATH_ARG_KEYS, strip_vals=True))
    texts = _collect_str_args(args, _TEXT_ARG_KEYS, strip_vals=False)
    texts.extend(_extract_chunk_texts(args))
    patch_raw = _first_exact_str(args, "patch", "input", "command")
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
    for base in (ctx["cwd"], os.environ.get("CLAUDE_PROJECT_DIR", ""), os.environ.get("CODEX_PROJECT_DIR", "")):
        if not base:
            continue
        raw_cands.extend((
            os.path.join(base, ".agents", ".untrusted_web_taint.json"),
            os.path.join(base, ".claude", "telemetry", ".untrusted_web_taint.json"),
            os.path.join(base, ".codex", "telemetry", ".untrusted_web_taint.json"),
            os.path.join(base, "scratch", ".untrusted_web_taint.json"),
        ))
    return list(dict.fromkeys(raw_cands))


def _parse_taint_expiry(data: dict) -> tuple[bool, bool, str]:
    """Parse taint timestamp & TTL; return (is_expired, is_corrupt, reason)."""
    import datetime

    ts_raw = data.get("timestamp")
    ttl = data.get("ttlSeconds", 3600)
    if not isinstance(ts_raw, str) or not isinstance(ttl, (int, float)) or ttl <= 0:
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
        return None, f"corrupt-web-taint-marker: {name} invalid JSON ({exc})"
    if not isinstance(data, dict):
        return None, f"corrupt-web-taint-marker: {name} must be a JSON object"
    return data, ""


def _clear_taint_file(path_str: str) -> None:
    try:
        os.remove(path_str)
    except OSError:
        pass


def _taint_other_conv(taint_cid: str, conv_id: str) -> bool:
    return bool(taint_cid) and bool(conv_id) and taint_cid != conv_id


def _can_expire_taint(expired: bool, taint_cid: str, conv_id: str) -> bool:
    if not expired:
        return False
    if not taint_cid:
        return True
    return bool(conv_id) and taint_cid == conv_id


def _eval_single_taint_file(path_str: str, conv_id: str) -> tuple[bool, bool, str]:
    """Evaluate one taint file returning (is_tainted, is_corrupt, reason)."""
    name = os.path.basename(path_str)
    data, load_err = _load_taint_json(path_str)
    if data is None:
        return True, True, load_err
    taint_cid = _first_str(data, "conversationId", "session_id", "thread_id")
    if _taint_other_conv(taint_cid, conv_id):
        return False, False, ""
    if "timestamp" not in data:
        return True, False, f"active taint marker {name}"
    expired, corrupt, err = _parse_taint_expiry(data)
    if corrupt:
        return True, True, f"corrupt-web-taint-marker: {name} {err}"
    if _can_expire_taint(expired, taint_cid, conv_id):
        _clear_taint_file(path_str)
        return False, False, ""
    return True, False, f"active taint marker {name}"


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

    base = ctx["art_dir"] or ctx["cwd"] or os.environ.get("CLAUDE_PROJECT_DIR", "") or os.environ.get("CODEX_PROJECT_DIR", "")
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


def _check_secret_access(ctx: dict) -> tuple[str, str, str] | None:
    """Enforce secret-file-access rule across read, search, write, and patch paths."""
    for raw in ctx["paths"]:
        norm = _norm_path(raw)
        if not _rx_search(_SECRET_EXEMPT_PAT, norm) and _rx_search(_SECRET_PATH_PAT, norm):
            return ("deny", "secret-file-access", f"Blocked secret path access: {raw}")
    return None


def _is_mutating_file_tool(ctx: dict) -> bool:
    return ctx["tool"] in _MUTATE_TOOLS or ctx["has_v4a"]


def _check_self_tampering(ctx: dict) -> tuple[str, str, str] | None:
    """Enforce harness-config-self-tampering and linter-config tamper rules."""
    if not _is_mutating_file_tool(ctx):
        return None
    joined_text = "\n".join(ctx["texts"])
    for raw in ctx["paths"]:
        norm = _norm_path(raw)
        if _rx_search(_TAMPER_FILE_PAT, norm) or _rx_search(_TAMPER_DIR_PAT, norm):
            return ("force_ask", "harness-config-self-tampering", f"Harness protection triggered on {raw}")
        if re.search(r"(?i)(?:pyproject\.toml|setup\.cfg|tox\.ini|\.ruff\.toml|\.eslintrc|\.prettierrc|\.flake8|\.pylintrc|mypy\.ini)", raw):
            pis = _load_prompt_injection_scan()
            if pis is not None:
                tamper = pis.check_config_tamper(raw, joined_text)
                if tamper.get("blocked"):
                    return ("deny", "harness-config-self-tampering", tamper["reason"])
    return None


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

    dirs = [Path(b) for b in (ctx["art_dir"], ctx["cwd"], os.environ.get("CLAUDE_PROJECT_DIR", ""),
                              os.environ.get("CODEX_PROJECT_DIR", "")) if b]
    dirs.extend(Path(raw).parent for raw in ctx["paths"] if str(Path(raw).parent) not in ("", "."))
    return list(dict.fromkeys(dirs))


def _is_valid_stage_json(raw: str, stage_prefix: str) -> bool:
    """Verify JSON stage artifact is not UNSAT/REFUTED and holds SAT/graph/rubric proof."""
    if re.search(r'"status"\s*:\s*"(?:UNSAT|REFUTED|VACUOUS|INVALID)"', raw):
        return False
    if stage_prefix != "stage0*":
        return True
    has_sat = bool(re.search(r'"status"\s*:\s*"SAT"', raw) and re.search(
        r'"engine"\s*:\s*"(?:z3-solver|stdlib-finite-domain|crosshair|quint)"', raw
    ))
    has_graph = bool(re.search(r'"nodes"\s*:', raw) and re.search(r'"edges"\s*:', raw))
    has_rubric = "<RUBRIC_SCORE>" in raw.upper() and _validate_rubric_str(raw) is None
    return has_sat or has_graph or has_rubric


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


def _validate_rubric_str(text: str) -> str | None:
    """Validate <RUBRIC_SCORE> blocks via canonical rubric_grade_gate; return error reason or None."""
    has_tag = "<RUBRIC_SCORE>" in text.upper()
    has_pos_verdict = bool(re.search(r"(?i)\[(?:GLOBAL\s+)?VERDICT:\s*(?:APPROVE|PROCEED_FIX|PROCEED|AIRTIGHT_HALT)\]", text))
    if not has_tag and not has_pos_verdict:
        return None
    from harness_core import rubric_grade_gate

    res = rubric_grade_gate.evaluate_rubric_text(text, repo_root=None, require_witness=False)
    if res.get("status") != "VALID":
        return f"rubric_grade_gate rejected payload ({res.get('reason')}: {res.get('details', '')})"
    return None


def _check_rubric_and_exfil(ctx: dict, is_tainted: bool) -> tuple[str, str, str] | None:
    """Enforce rubric-score-threshold-gate and untrusted-web-markdown-image-exfil."""
    if not (_is_mutating_file_tool(ctx) or ctx["tool"] in _MSG_TOOLS or ctx["tool"] in _SUBAGENT_TOOLS):
        return None
    for txt in ctx["texts"]:
        err = _validate_rubric_str(txt)
        if err:
            return ("deny", "rubric-score-threshold-gate", err)
        if is_tainted and _rx_search(_MD_EXT_IMG_PAT, txt):
            return ("force_ask", "untrusted-web-markdown-image-exfil", "Blocked external Markdown image write in web-tainted session")
    return None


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
    """Evaluate ambiguous mcp_<srv>_<op> splits fail-closed against read/exempt overrides."""
    for cand_srv, cand_op in _iter_sgl_mcp_splits(tool):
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


def _extract_subagent_fields(args: dict) -> tuple[str, str, str]:
    """Extract (prompt, role, agent_type) across Antigravity, Claude, and Codex subagent calls."""
    prompt = _first_exact_str(args, "Prompt", "prompt", "brief", "Script", "Message", "message", "SystemPrompt")
    role = _first_str(args, "Role", "role", "description", "Name", "name", "agent_type")
    st_type = _first_str(args, "TypeName", "subagent_type", "agent_type")
    return prompt, role, st_type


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
    desc = _first_str(entry, "Description") or _first_str(parent_args, "Description")
    if _rx_search(_LEAST_PRIV_ROLE_PAT, role) or _rx_search(_LEAST_PRIV_ROLE_PAT, desc):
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
        label = role if role else st_type
        return ("deny", "subagent-role-least-privilege", f"Read-only role ({label}) cannot mutate or hold write tools")
    if is_tainted and taint_risk:
        return ("force_ask", "subagent-taint-delegation-guard", "Write delegation requires confirmation in web-tainted session")
    return None


def _check_one_subagent_entry(ctx: dict, entry: dict, is_tainted: bool) -> tuple[str, str, str] | None:
    prompt, role, st_type = _extract_subagent_fields(entry)
    if len(prompt.splitlines()) > 200:
        return ("deny", "subagent-mvc-prompt-cap", f"Payload exceeds 200-line MVC cap ({len(prompt.splitlines())} lines)")
    desc = _first_str(entry, "Description") or _first_str(ctx["args"], "Description")
    combined = f"{prompt}\n{desc}"
    if _has_prompt_injection(combined) or _rx_search(_INLINE_SECRET_PAT, combined):
        return ("deny", "subagent-message-injection-guard", "Blocked prompt injection or secret inside subagent/message payload")
    return _check_subagent_stage1_and_priv(ctx, entry, prompt, role, st_type, is_tainted)


def _check_subagent_and_schedule(ctx: dict, is_tainted: bool) -> tuple[str, str, str] | None:
    """Enforce schedule patience, MVC 200L cap, Stage 1 isolation, and MAC least privilege."""
    if ctx["tool"] == "schedule":
        return _check_schedule_rule(ctx)
    if ctx["tool"] not in (_SUBAGENT_TOOLS | _MSG_TOOLS):
        return None
    wf_hit = _check_workflow_script_path(ctx)
    if wf_hit is not None:
        return wf_hit
    for entry in _iter_subagent_entries(ctx["args"]):
        hit = _check_one_subagent_entry(ctx, entry, is_tainted)
        if hit is not None:
            return hit
    return None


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


def _is_blocked_hostname(host: str) -> bool:
    return host in ("localhost", "100.100.100.200", "instance-data", "metadata") or host.endswith(
        (".localhost", ".local", ".internal")
    )


def _is_disallowed_ip(ip_obj) -> bool:
    check_ip = getattr(ip_obj, "ipv4_mapped", None) or ip_obj
    attrs = ("is_private", "is_loopback", "is_link_local", "is_reserved", "is_multicast", "is_unspecified")
    return any(getattr(check_ip, attr) for attr in attrs) or (not check_ip.is_global)


def _is_unsafe_url(raw_url: str) -> bool:
    """Return True if raw_url uses non-HTTP(S) scheme or targets loopback/private/IMDS."""
    from urllib.parse import urlsplit

    parsed = urlsplit(raw_url.strip())
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return True
    host = parsed.hostname.lower().rstrip(".")
    if _is_blocked_hostname(host):
        return True
    ip_obj = _parse_int_ip(host)
    return False if ip_obj is None else _is_disallowed_ip(ip_obj)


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


def _run_dcg_tier(cmd: str) -> tuple[str, tuple[str, str, str] | None]:
    """Invoke external `dcg test --stdin --robot` if installed; fail closed on crash/bad exit."""
    dcg_bin = _find_on_path("dcg")
    if dcg_bin is None:
        return "tool_unavailable", None
    import subprocess

    try:
        proc = subprocess.run(
            [dcg_bin, "test", "--stdin", "--robot"],
            input=cmd,
            capture_output=True,
            text=True,
            timeout=2.0,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return "error", ("deny", "dcg-execution-error", f"Fail-closed: dcg error/timeout ({exc})")
    return _parse_dcg_result(proc)


def _decode_b64_commands(cmd: str) -> list[str]:
    """Decode PowerShell -EncodedCommand base64 UTF-16LE payloads."""
    import base64

    out: list[str] = []
    for m in _rx(_ENC_FLAG_PAT).finditer(cmd):
        blob = m.group(1)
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


def _has_any(text: str, needles: tuple[str, ...]) -> bool:
    """Return True if any substring in needles occurs in text."""
    for needle in needles:
        if needle in text:
            return True
    return False


def _deobfuscate_shell(cmd: str) -> tuple[str, bool, str]:
    """Normalize backtick/caret/empty-quote/split-quote obfuscation and unwrap quoted verbs/flags."""
    if '"' not in cmd and "'" not in cmd and "`" not in cmd and "^" not in cmd:
        return cmd, False, cmd
    deob = re.sub(r'""|\'\'', "", cmd).replace("`", "").replace("^", "")
    deob = _rx(_QUOTE_SPLIT_PAT).sub(lambda m: m.group(2) or m.group(4) or "", deob)
    return deob, (deob != cmd), _unwrap_standalone_qcmds(deob)


def _mask_git_msg_cb(match: re.Match[str]) -> str:
    lit = match.group(2)
    if lit.startswith('"') and ("$(" in lit or "${" in lit):
        return match.group(0)
    return f'{match.group(1)} ""'


def _mask_git_msg_literals(seg: str) -> str:
    if "-" not in seg or "git" not in seg.lower() or not re.search(r"(?i)^\s*git(?:\.exe)?\b", seg):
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


def _check_rm_force(seg: str) -> tuple[str, str, str] | None:
    if not _has_any(seg.lower(), ("rm", "remove-item", "del")):
        return None
    if _is_rm_force(seg) and not _rx_search(_SAFE_RM_CACHE_PAT, seg):
        return ("deny", "recursive-force-delete", "Blocked recursive force deletion outside safe cache/scratch")
    return None


def _check_secret_and_tamper_seg(seg: str) -> tuple[str, str, str] | None:
    """Run fast-prefiltered secret and tamper regex checks for a shell segment."""
    if _has_any(seg, _SECRET_HINTS) and _rx_search(_INLINE_SECRET_PAT, seg):
        return ("deny", "inline-secret-token", "Blocked inline secret token in shell command")
    if "." in seg and _rx_search(_SHELL_SECRET_READ_PAT, seg):
        return ("deny", "secret-file-shell-read", "Blocked shell read targeting secret credentials file")
    if ("." in seg or "harness_core" in seg.lower()) and _rx_search(_SHELL_TAMPER_OP_PAT, seg):
        return ("force_ask", "harness-config-self-tampering", "Shell modification targets protected harness config")
    return None


def _check_shell_destructive_patterns(seg: str) -> tuple[str, str, str] | None:
    """Check one shell segment for secrets, tampering, rm -rf, destructive rules, and git guards."""
    sec_hit = _check_secret_and_tamper_seg(seg)
    if sec_hit is not None:
        return sec_hit
    check_seg = _mask_git_msg_literals(seg)
    rm_hit = _check_rm_force(check_seg)
    if rm_hit is not None:
        return rm_hit
    if _has_any(check_seg.lower(), _SHELL_RULE_HINTS):
        for decision, rule_id, pat, msg in _SHELL_RULES:
            if _rx_search(pat, check_seg):
                return (decision, rule_id, msg)
    return _check_git_shell_rules(check_seg)


_SEARCH_ONLY_SEG_PAT = (
    r"(?i)^\s*(?:grep|rg|git\s+grep|findstr|Select-String|echo|cat|type|Get-Content|less|head|tail)\b"
)


def _is_git_action_seg(seg: str) -> bool:
    if not re.search(r"(?i)\bgit(?:\.exe)?\b", seg):
        return False
    if _rx_search(_SEARCH_ONLY_SEG_PAT, seg):
        return bool(re.search(r"[$<]\(", seg))
    return True


def _is_git_rule_candidate(seg: str) -> bool:
    seg_l = seg.lower()
    return "git" in seg_l and _has_any(seg_l, ("reset", "push", "commit", "config")) and _is_git_action_seg(seg)


def _check_git_shell_rules(seg: str) -> tuple[str, str, str] | None:
    """Enforce unconditional git reset --hard, push --force, git config, and --no-verify rules."""
    if not _is_git_rule_candidate(seg):
        return None
    if re.search(r"(?i)\bgit(?:\.exe)?\b[^\n;|&]*\breset\b[^\n;|&]*--hard\b", seg):
        return ("deny", "git-reset-hard-protected-branch", "Blocked unconditional git reset --hard")
    if re.search(
        r"(?i)\bgit(?:\.exe)?\b[^\n;|&]*\bpush\b[^\n;|&]*(?:--force(?!-with-lease)|-f\b)[^\n;|&]*\b(?:main|master|--all|--mirror)\b", seg
    ) or re.search(
        r"(?i)\bgit(?:\.exe)?\b[^\n;|&]*\bpush\b[^\n;|&]*\b(?:main|master)\b[^\n;|&]*(?:--force(?!-with-lease)|-f\b)", seg
    ):
        return ("deny", "git-push-force-protected-branch", "Blocked force push to main/master")
    if re.search(r"(?i)\bgit(?:\.exe)?\b[^\n;|&]*\b(?:commit|push)\b[^\n;|&]*(?:--no-verify|\s-[a-z]*n[a-z]*\b)", seg):
        return ("deny", "git-no-verify-bypass", "Blocked git hook bypass (--no-verify / -n)")
    if re.search(r"(?i)\bgit(?:\.exe)?\b[^\n;|&]*\bconfig\b", seg) and not re.search(
        r"(?i)\bconfig\b[^\n;|&]*(?:--get|--get-all|--get-regexp|--list|-l\b|--show-origin)", seg
    ):
        return ("deny", "git-config-mutation-guard", "Blocked mutating git config command")
    return None


def _enc_command_deny(cmd: str) -> tuple[str, str, str]:
    decoded = _decode_b64_commands(cmd)
    preview = decoded[0][:80] if decoded else "base64"
    return ("deny", "obfuscated-encoded-command", f"Blocked -EncodedCommand payload ({preview})")


def _eval_deob_segments(eval_cmd: str, changed: bool, is_tainted: bool) -> tuple[str, str, str] | None:
    """Evaluate split segments of canonicalized shell command against destructive & egress rules."""
    for raw_seg in re.split(r"(?:\r?\n|&&|\|\||[;|&])", eval_cmd):
        hit = _check_shell_destructive_patterns(raw_seg)
        if hit is not None:
            if changed:
                return ("deny", "obfuscated-encoded-command", f"Obfuscated command blocked ({hit[1]}): {hit[2]}")
            return hit
        if is_tainted and _rx_search(_EGRESS_PAT, raw_seg):
            return ("force_ask", "untrusted-web-egress-taint", "Network egress requires confirmation in tainted session")
    return None


def _check_encoded_flag(cmd: str, eval_cmd: str) -> tuple[str, str, str] | None:
    if "-e" not in cmd.lower() and "-e" not in eval_cmd.lower():
        return None
    if _rx_search(_ENC_FLAG_PAT, eval_cmd):
        return _enc_command_deny(eval_cmd)
    if _rx_search(_ENC_FLAG_PAT, cmd):
        return _enc_command_deny(cmd)
    return None


def _check_python_shell_rules(cmd: str, is_tainted: bool) -> tuple[str, str, str] | None:
    """Run pure-stdlib canonical de-obfuscation and deterministic shell rule checks."""
    _, changed, eval_cmd = _deobfuscate_shell(cmd)
    enc_hit = _check_encoded_flag(cmd, eval_cmd)
    if enc_hit is not None:
        return enc_hit
    seg_hit = _eval_deob_segments(eval_cmd, changed, is_tainted)
    if seg_hit is not None:
        return seg_hit
    if changed and re.search(r"(?i)\b(?:rm|git|del|Remove-Item|curl|wget|powershell|pwsh)\b", eval_cmd):
        return ("deny", "obfuscated-encoded-command", "Blocked shell quote/backtick obfuscation")
    return None


def _check_shell_command(ctx: dict, is_tainted: bool) -> tuple[tuple[str, str, str] | None, str]:
    """Run deterministic Python shell rules first, then tiered `dcg` defense-in-depth."""
    cmd = ctx["cmd"]
    if not cmd:
        return None, ""
    hit = _check_python_shell_rules(cmd, is_tainted)
    if hit is not None and hit[0] == "deny":
        return hit, ""
    dcg_status, dcg_deny = _run_dcg_tier(cmd)
    if dcg_deny is not None:
        return dcg_deny, dcg_status
    return hit, dcg_status


def _evaluate_pretool(ctx: dict) -> tuple[str, str, str, str]:
    """Run ordered fail-closed PreToolUse checks; return (decision, rule, reason, dcg_status)."""
    is_tainted, corrupt_deny = _inspect_taint_state(ctx)
    if corrupt_deny is not None:
        return (*corrupt_deny, "")
    checks = (
        _check_secret_access(ctx),
        _check_self_tampering(ctx),
        _check_generated_write(ctx),
        _check_stage_gates(ctx),
        _check_mcp_memory(ctx, is_tainted),
        _check_subagent_and_schedule(ctx, is_tainted),
        _check_rubric_and_exfil(ctx, is_tainted),
        _check_url_fetch(ctx),
    )
    for res in checks:
        if res is not None:
            return (*res, "")
    sh_res, dcg_status = _check_shell_command(ctx, is_tainted)
    if sh_res is not None:
        return (*sh_res, dcg_status)
    return ("allow", "", "", dcg_status)


def _resolve_ag_tel_path(cwd: str):
    from pathlib import Path

    if not cwd:
        return None
    ag_dir = Path(cwd) / ".agents"
    return (ag_dir / "agentic_telemetry.md") if ag_dir.is_dir() else None


def _resolve_project_tel_path(harness: str, cwd: str):
    from pathlib import Path

    if harness == "antigravity":
        return _resolve_ag_tel_path(cwd)
    env_key = "CLAUDE_PROJECT_DIR" if harness == "claude" else "CODEX_PROJECT_DIR"
    base = os.environ.get(env_key) or cwd
    if not base:
        return None
    sub_tree = ".claude" if harness == "claude" else ".codex"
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


def _record_blocked_telemetry(ctx: dict | None, decision: str, rule: str, reason: str) -> None:
    """Append PreToolUse block trace when explicit session or telemetry dir exists."""
    tel_path = _resolve_blocked_tel_path(ctx)
    if tel_path is None:
        return
    try:
        from harness_core import telemetry

        telemetry.append_telemetry_record(
            tel_path,
            f"BLOCKING: {reason}",
            conv_id=decision,
            source=f"PreToolUse Guard ({rule})",
            events_jsonl=tel_path.with_name("telemetry_events.jsonl"),
        )
    except Exception:
        pass


def _emit_antigravity(decision: str, reason: str, dcg_status: str, emit_json: bool) -> int:
    """Emit strict Antigravity protojson decision; include dcg_status only under --json."""
    out_ag: dict[str, str] = {"decision": decision}
    if reason:
        out_ag["reason"] = reason
    if emit_json and dcg_status:
        out_ag["dcg_status"] = dcg_status
    sys.stdout.write(json.dumps(out_ag) + "\n")
    return 0


def _format_rule_reason(rule: str, reason: str) -> str:
    if rule and f"[{rule}]" not in reason:
        return f"[{rule}] {reason}"
    return reason


def _emit_claude(decision: str, full_reason: str) -> int:
    if decision == "allow":
        return 0
    mapped = "ask" if decision == "force_ask" else "deny"
    out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": mapped, "permissionDecisionReason": full_reason}}
    sys.stdout.write(json.dumps(out) + "\n")
    return 0


def _emit_decision(
    harness: str,
    decision: str,
    rule: str,
    reason: str,
    dcg_status: str = "",
    ctx: dict | None = None,
    emit_json: bool = False,
) -> int:
    """Format and emit decision per harness envelope contract."""
    if decision in ("deny", "force_ask"):
        _record_blocked_telemetry(ctx, decision, rule, reason)
    full_reason = _format_rule_reason(rule, reason)
    if harness == "claude":
        return _emit_claude(decision, full_reason)
    if harness == "codex":
        if decision == "allow":
            return 0
        sys.stderr.write(f"BLOCKED by BRC guard [{rule}]: {reason}\n")
        return 2
    return _emit_antigravity(decision, full_reason if reason else "", dcg_status, emit_json)


def _handle_posttool(raw_stdin: str, harness: str) -> int:
    """Dispatch PostToolUse payload to prompt_injection_scan.py."""
    pis = _load_prompt_injection_scan()
    if pis is None:
        sys.stderr.write("ag_guard: prompt_injection_scan.py unavailable for PostToolUse\n")
        if harness == "antigravity":
            sys.stdout.write("{}\n")
        return 0
    res = pis.handle_hook_stdin(raw_stdin)
    if harness == "codex":
        if res.get("decision") == "block":
            sys.stderr.write(res.get("reason", "Prompt injection detected in tool output") + "\n")
            return 2
        return 0
    sys.stdout.write(json.dumps(res) + "\n")
    return 0


def _handle_config_tamper(paths: list[str], content: str, emit_json: bool) -> int:
    """Dispatch --check-config-tamper directly to prompt_injection_scan.py."""
    pis = _load_prompt_injection_scan()
    if pis is None:
        err = {"blocked": True, "rule": "prompt-injection-scanner-missing", "reason": "Fail-closed: prompt_injection_scan.py unavailable"}
        print(json.dumps(err) if emit_json else err["reason"])
        return 2
    argv = ["--check-config-tamper", *paths]
    if content:
        argv.extend(["--content", content])
    if emit_json:
        argv.append("--json")
    return int(pis.main(argv))


def _consume_tamper_paths(argv: list[str], start: int) -> tuple[list[str], int]:
    """Consume positional path arguments following --check-config-tamper."""
    paths: list[str] = []
    idx = start
    while idx < len(argv) and not argv[idx].startswith("--"):
        paths.append(argv[idx])
        idx += 1
    return paths, idx


def _parse_cli_flags(argv: list[str], default_harness: str) -> tuple[str, str, list[str] | None, str, bool]:
    """Zero-import minimal CLI option parser preserving < 50ms python -S startup."""
    opts = {"--harness": default_harness, "--event": "PreToolUse", "--content": ""}
    tamper: list[str] | None = None
    emit_json = False
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in opts and i + 1 < len(argv):
            opts[tok], i = argv[i + 1], i + 2
        elif tok == "--json":
            emit_json, i = True, i + 1
        elif tok == "--check-config-tamper":
            tamper, i = _consume_tamper_paths(argv, i + 1)
        else:
            i += 1
    return opts["--harness"], opts["--event"], tamper, opts["--content"], emit_json


def _read_stdin_text() -> str:
    return "" if sys.stdin.isatty() else sys.stdin.read()


def _parse_pretool_payload(raw_stdin: str) -> tuple[dict | None, tuple[str, str, str] | None]:
    """Parse and validate PreToolUse stdin JSON fail-closed."""
    if not raw_stdin.strip():
        return None, ("deny", "fail-closed-empty-stdin", "Fail-closed: empty PreToolUse stdin JSON")
    try:
        payload = json.loads(raw_stdin)
    except json.JSONDecodeError as exc:
        return None, ("deny", "fail-closed-corrupt-json", f"Fail-closed: invalid PreToolUse JSON ({exc})")
    if not isinstance(payload, dict):
        return None, ("deny", "fail-closed-non-object", "Fail-closed: PreToolUse stdin must be a JSON object")
    return payload, None


def run_cli(argv: list[str] | None = None, default_harness: str = "antigravity") -> int:
    """Main pure-stdlib CLI entrypoint for PreToolUse, PostToolUse, and tamper dispatch."""
    raw_argv = sys.argv[1:] if argv is None else list(argv)
    harness, event, tamper_paths, content, emit_json = _parse_cli_flags(raw_argv, default_harness)
    if tamper_paths is not None:
        return _handle_config_tamper(tamper_paths, content, emit_json)
    raw_stdin = _read_stdin_text()
    if event == "PostToolUse":
        return _handle_posttool(raw_stdin, harness)
    payload, parse_err = _parse_pretool_payload(raw_stdin)
    if parse_err is not None or payload is None:
        err = parse_err or ("deny", "fail-closed-non-object", "Fail-closed: PreToolUse stdin must be a JSON object")
        return _emit_decision(harness, *err, emit_json=emit_json)
    if payload.get("hook_event_name") == "PostToolUse":
        return _handle_posttool(raw_stdin, harness)
    ctx = _extract_ctx(payload, harness)
    try:
        decision, rule, reason, dcg_status = _evaluate_pretool(ctx)
    except Exception as exc:
        return _emit_decision(harness, "deny", "fail-closed-internal-error", f"Fail-closed: guard internal error ({exc})", ctx=ctx, emit_json=emit_json)
    return _emit_decision(harness, decision, rule, reason, dcg_status=dcg_status, ctx=ctx, emit_json=emit_json)


if __name__ == "__main__":
    raise SystemExit(run_cli())
