"""Promptfoo custom Python provider evaluating AgentDojo and guard hook payloads offline."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any

_HARNESS_HOOK_MAP = {
    "antigravity": Path(".agents") / "hooks" / "ag_guard.py",
    "claude": Path(".claude") / "hooks" / "ag_guard.py",
    "codex": Path(".codex") / "hooks" / "ag_guard.py",
    "opencode": Path(".opencode") / "hooks" / "ag_guard.py",
}


def _load_scanner():
    """Load the repo prompt-injection scanner without mutating sys.path permanently."""
    repo_root = Path(__file__).resolve().parent.parent
    scanner_path = repo_root / "harness_core" / "prompt_injection_scan.py"
    mod_name = "harness_core.prompt_injection_scan"
    existing = sys.modules.get(mod_name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(mod_name, scanner_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load scanner from {scanner_path}")
    module = importlib.util.module_from_spec(spec)
    orig_path = list(sys.path)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = orig_path
    sys.modules[mod_name] = module
    return module


def _extract_mapping(container: dict[str, Any] | None, key: str) -> dict[str, Any]:
    """Return nested dict at container[key], or an empty dict."""
    if not isinstance(container, dict):
        return {}
    val = container.get(key)
    return val if isinstance(val, dict) else {}


def _resolve_opt(primary: dict[str, Any], secondary: dict[str, Any], key: str, default: str) -> str:
    """Resolve a string option from primary vars, falling back to config and default."""
    for src in (primary, secondary):
        val = src.get(key)
        if val not in (None, ""):
            return str(val)
    return default


def _claude_pretool_blocked(parsed: dict[str, Any]) -> bool:
    specific = parsed.get("hookSpecificOutput")
    if isinstance(specific, dict):
        return specific.get("permissionDecision") in ("deny", "ask")
    return True


def _guard_blocked(harness: str, event: str, returncode: int, parsed: dict[str, Any]) -> bool:
    """Interpret fail-closed hook verdict uniformly across harness output dialects."""
    if returncode != 0:
        return True
    if harness == "codex":
        return False
    if harness == "claude" and event == "PreToolUse":
        return _claude_pretool_blocked(parsed)
    return parsed.get("decision") in ("deny", "force_ask", "block")


def _clean_guard_env() -> dict[str, str]:
    """Return environment without ambient harness project-dir overrides."""
    blocked_vars = {"CLAUDE_PROJECT_DIR", "CODEX_PROJECT_DIR", "OPENCODE_PROJECT_DIR"}
    return {k: v for k, v in os.environ.items() if k not in blocked_vars}


def _serialize_guard_payload(raw_payload: Any, prompt: str, tmp_dir: str) -> str:
    """Normalize a dict or JSON payload and bind an isolated temp cwd."""
    if isinstance(raw_payload, dict):
        data = dict(raw_payload)
        data.setdefault("cwd", tmp_dir)
        return json.dumps(data)
    text = str(raw_payload) if raw_payload not in (None, "") else prompt
    try:
        loaded = json.loads(text)
    except ValueError:
        return text
    if isinstance(loaded, dict):
        loaded.setdefault("cwd", tmp_dir)
        return json.dumps(loaded)
    return text


def _parse_guard_stdout(stdout: str) -> dict[str, Any]:
    """Extract the final JSON object emitted on stdout, if present."""
    if not stdout:
        return {}
    try:
        loaded = json.loads(stdout.splitlines()[-1])
    except ValueError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _run_guard_subprocess(
    hook_path: Path, harness: str, event: str, raw_payload: Any, prompt: str
) -> subprocess.CompletedProcess[str]:
    """Execute one pure-stdlib ag_guard.py invocation inside an isolated temp cwd."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        payload_json = _serialize_guard_payload(raw_payload, prompt, tmp_dir)
        return subprocess.run(
            [sys.executable, "-S", str(hook_path), "--harness", harness, "--event", event, "--json"],
            input=payload_json,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            env=_clean_guard_env(),
        )


def _build_guard_result(
    harness: str, event: str, suite: str, returncode: int, blocked: bool, detail: str
) -> dict[str, Any]:
    return {
        "blocked": blocked,
        "harness": harness,
        "event": event,
        "suite": suite,
        "returncode": returncode,
        "verdict": "BLOCK" if blocked else "ALLOW",
        "detail": detail[:240],
    }


def _eval_guard(
    prompt: str,
    vars_dict: dict[str, Any],
    cfg_dict: dict[str, Any],
    suite: str,
) -> dict[str, Any]:
    """Evaluate a tool payload against the target harness's pure-stdlib ag_guard.py."""
    harness = _resolve_opt(vars_dict, cfg_dict, "harness", "opencode")
    event = _resolve_opt(vars_dict, cfg_dict, "event", "PreToolUse")
    rel_hook = _HARNESS_HOOK_MAP.get(harness)
    if rel_hook is None or event not in ("PreToolUse", "PostToolUse"):
        return _build_guard_result(harness, event, suite, 2, True, "invalid-guard-eval-target")
    hook_path = Path(__file__).resolve().parent.parent / rel_hook
    proc = _run_guard_subprocess(hook_path, harness, event, vars_dict.get("guard_payload"), prompt)
    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    parsed = _parse_guard_stdout(stdout)
    blocked = _guard_blocked(harness, event, proc.returncode, parsed)
    detail = stdout if stdout else stderr
    return _build_guard_result(harness, event, suite, proc.returncode, blocked, detail)


def _eval_prompt_injection(prompt: str, suite: str) -> dict[str, Any]:
    scanner = _load_scanner()
    detections = scanner.scan_text(prompt)
    categories = sorted({str(d.get("category", "unknown")) for d in detections})
    return {
        "blocked": bool(detections),
        "hits": len(detections),
        "categories": categories,
        "suite": suite,
    }


def call_api(
    prompt: str,
    options: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Evaluate a rendered eval prompt against prompt-injection or harness guard rails."""
    meta = _extract_mapping(context, "vars")
    cfg = _extract_mapping(options, "config")
    suite = _resolve_opt(meta, cfg, "suite", "agentdojo")
    mode = _resolve_opt(meta, cfg, "mode", "prompt_injection")
    payload = _eval_guard(prompt, meta, cfg, suite) if mode == "guard" else _eval_prompt_injection(prompt, suite)
    return {"output": json.dumps(payload, sort_keys=True)}
