"""Thin OpenCode hook entrypoint delegating to harness_core.guard."""
import json
import sys
from pathlib import Path

_DEFAULT_HARNESS = "opencode"


def _cli_opt(flag: str, fallback: str) -> str:
    for idx, tok in enumerate(sys.argv[1:]):
        if tok == flag and idx + 2 < len(sys.argv):
            return sys.argv[idx + 2]
        if tok.startswith(flag + "="):
            return tok.split("=", 1)[1]
    return fallback


def _fail_closed_tamper(msg: str) -> int:
    err = {"blocked": True, "rule": "prompt-injection-scanner-missing", "reason": msg}
    print(json.dumps(err) if "--json" in sys.argv[1:] else msg)
    return 2


def _fail_closed_pretool(harness: str, msg: str) -> int:
    if harness == "claude":
        sys.stdout.write(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": msg,
                    }
                }
            )
            + "\n"
        )
        return 0
    if harness == "codex":
        sys.stderr.write(f"BLOCKED: {msg}\n")
        return 2
    if harness == "opencode":
        sys.stdout.write(
            json.dumps({"decision": "deny", "rule": "fail-closed-import", "reason": msg})
            + "\n"
        )
        return 0
    sys.stdout.write(json.dumps({"decision": "deny", "reason": msg}) + "\n")
    return 0


def _fail_closed_import(exc: BaseException) -> int:
    harness = _cli_opt("--harness", _DEFAULT_HARNESS)
    event = _cli_opt("--event", "PreToolUse")
    msg = f"Fail-closed: harness_core unavailable ({exc})"
    if "--check-config-tamper" in sys.argv[1:]:
        return _fail_closed_tamper(msg)
    if event == "PostToolUse":
        if harness == "codex":
            sys.stderr.write(f"BLOCKED: {msg}\n")
            return 2
        sys.stderr.write(msg + "\n")
        sys.stdout.write(json.dumps({"decision": "block", "reason": msg}) + "\n")
        return 0
    return _fail_closed_pretool(harness, msg)


def main() -> int:
    for parent in Path(__file__).resolve().parents[1:3]:
        if (parent / "harness_core").is_dir():
            p_str = str(parent)
            if p_str not in sys.path:
                sys.path.insert(0, p_str)
            break
    try:
        from harness_core import guard
    except ImportError as exc:
        return _fail_closed_import(exc)
    return guard.run_cli(default_harness=_DEFAULT_HARNESS)


if __name__ == "__main__":
    raise SystemExit(main())
