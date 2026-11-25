"""Cross-OS workspace sandbox command builder and runner for Tier 2 branch tasks.

Pure Python 3.11+ stdlib (`python -S` compatible, zero third-party dependencies).
Routes Windows execution through Docker Sandboxes (`sbx` / `docker sandbox`)
and Linux/macOS/WSL2 execution through `@anthropic-ai/sandbox-runtime@0.0.83` (`srt`).

Usage:
    python harness_core/sandbox_runner.py --self-test
    python harness_core/sandbox_runner.py --dry-run --workspace . -- python -m unittest
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

SRT_PINNED_PKG = "@anthropic-ai/sandbox-runtime@0.0.83"


def _normalize_platform(platform_override: str | None = None) -> str:
    """Resolve effective sandbox platform: windows, wsl2, linux, or darwin."""
    if platform_override:
        norm = platform_override.strip().lower()
        if norm in {"windows", "wsl2", "linux", "darwin"}:
            return norm
        raise ValueError(f"unsupported platform override: {platform_override}")
    if sys.platform == "win32":
        return "windows"
    rel = platform.release().lower()
    if "microsoft" in rel or bool(os.environ.get("WSL_DISTRO_NAME")):
        return "wsl2"
    return "darwin" if sys.platform == "darwin" else "linux"


def _select_windows_backend() -> dict[str, Any]:
    """Probe `sbx` first, then `docker sandbox`, returning tri-state backend metadata."""
    sbx_bin = shutil.which("sbx")
    if sbx_bin:
        return {"backend": "sbx", "binary": sbx_bin, "tool_status": "PASS"}
    docker_bin = shutil.which("docker")
    if docker_bin:
        return {"backend": "docker-sandbox", "binary": docker_bin, "tool_status": "PASS"}
    return {"backend": "sbx", "binary": "", "tool_status": "TOOL_UNAVAILABLE"}


def _select_posix_backend() -> dict[str, Any]:
    """Probe `srt` (@anthropic-ai/sandbox-runtime) for POSIX and WSL2."""
    srt_bin = shutil.which("srt")
    if srt_bin:
        return {"backend": "srt", "binary": srt_bin, "tool_status": "PASS"}
    return {"backend": "srt", "binary": "", "tool_status": "TOOL_UNAVAILABLE"}


def detect_sandbox_backend(platform_override: str | None = None) -> dict[str, Any]:
    """Detect the OS sandbox backend (`sbx`/`docker-sandbox` on Windows, `srt` on POSIX/WSL2)."""
    eff_plat = _normalize_platform(platform_override)
    info = _select_windows_backend() if eff_plat == "windows" else _select_posix_backend()
    return {**info, "platform": eff_plat, "pinned_npm_package": SRT_PINNED_PKG}


def _validate_workspace(workspace: str | Path) -> Path:
    """Resolve workspace directory and reject missing or non-directory targets."""
    ws = Path(workspace).resolve()
    if not ws.is_dir():
        raise ValueError(f"workspace directory does not exist: {workspace}")
    return ws


def _validate_settings_path(settings_path: str | None, ws: Path) -> str | None:
    """Validate optional srt settings path against traversal and symlink escape."""
    if not settings_path:
        return None
    cand = Path(settings_path)
    if ".." in cand.parts:
        raise ValueError(f"unsafe traversal in settings_path: {settings_path}")
    raw_target = cand if cand.is_absolute() else (ws / cand)
    if raw_target.is_symlink():
        raise ValueError(f"symlink not allowed in settings_path: {settings_path}")
    resolved = raw_target.resolve()
    if not cand.is_absolute() and not resolved.is_relative_to(ws):
        raise ValueError(f"settings_path escapes workspace: {settings_path}")
    if not resolved.is_file():
        raise ValueError(f"missing sandbox settings file: {settings_path}")
    return str(resolved)


def _assemble_backend_argv(
    backend: str,
    ws: Path,
    command: list[str],
    settings_resolved: str | None,
) -> list[str]:
    """Assemble argv list for sbx, docker-sandbox, or srt without shell interpolation."""
    if backend == "sbx":
        return ["sbx", "run", "--rm", "shell", str(ws), "--", *command]
    if backend == "docker-sandbox":
        return ["docker", "sandbox", "run", "shell", str(ws), "--", *command]
    srt_flags = ["--settings", settings_resolved] if settings_resolved else []
    return ["srt", *srt_flags, "--", *command]


def build_sandbox_command(
    command: list[str],
    workspace: str | Path,
    *,
    platform_override: str | None = None,
    settings_path: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Build deterministic OS sandbox execution plan without mutating host state."""
    if not command or any(not isinstance(tok, str) or not tok for tok in command):
        raise ValueError("sandbox command must be a non-empty list of strings")
    if command[0].startswith("-"):
        raise ValueError("sandbox command executable must not start with '-'")
    ws = _validate_workspace(workspace)
    settings_resolved = _validate_settings_path(settings_path, ws)
    backend_info = detect_sandbox_backend(platform_override=platform_override)
    argv = _assemble_backend_argv(
        str(backend_info["backend"]),
        ws,
        list(command),
        settings_resolved,
    )
    return {
        "backend": backend_info["backend"],
        "platform": backend_info["platform"],
        "tool_status": backend_info["tool_status"],
        "binary": backend_info["binary"],
        "workspace": str(ws),
        "cmd": argv,
        "dry_run": bool(dry_run),
        "pinned_npm_package": SRT_PINNED_PKG,
    }


def run_sandbox_command(
    command: list[str],
    workspace: str | Path,
    *,
    platform_override: str | None = None,
    settings_path: str | None = None,
    dry_run: bool = False,
    strict_tools: bool = False,
) -> dict[str, Any]:
    """Execute or dry-run a command inside the detected OS sandbox."""
    plan = build_sandbox_command(
        command,
        workspace,
        platform_override=platform_override,
        settings_path=settings_path,
        dry_run=dry_run,
    )
    if dry_run:
        fail_strict = strict_tools and plan["tool_status"] == "TOOL_UNAVAILABLE"
        return {**plan, "exit_code": 1 if fail_strict else 0, "executed": False}
    if plan["tool_status"] == "TOOL_UNAVAILABLE":
        return {**plan, "exit_code": 1, "executed": False}
    proc = subprocess.run(plan["cmd"], cwd=plan["workspace"], capture_output=True, text=True, check=False)
    return {
        **plan,
        "exit_code": proc.returncode,
        "executed": True,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }


def _check_win_dry_run_self_test(ws: Path) -> str | None:
    """Verify Windows sbx/docker-sandbox argv prefixes and missing-tool dry-run branch."""
    ws_str = str(ws.resolve())
    expected_prefixes = {
        "sbx": ["sbx", "run", "--rm", "shell", ws_str, "--"],
        "docker-sandbox": ["docker", "sandbox", "run", "shell", ws_str, "--"],
    }
    plan = build_sandbox_command(["python", "--version"], ws, platform_override="windows", dry_run=True)
    backend = str(plan["backend"])
    if backend not in expected_prefixes or not plan["dry_run"]:
        return f"Unexpected Windows sandbox plan: {plan}"
    if plan["cmd"][:6] != expected_prefixes[backend]:
        return f"Unexpected {backend} argv prefix: {plan['cmd'][:6]}"
    for b_name, prefix in expected_prefixes.items():
        if _assemble_backend_argv(b_name, ws.resolve(), ["python", "--version"], None)[:6] != prefix:
            return f"Unexpected assembled prefix for {b_name}"
    return None


def _check_posix_dry_run_self_test(ws: Path) -> str | None:
    """Verify POSIX/WSL2 srt command construction, '--' guard, and settings validation."""
    cfg = ws / "srt-settings.json"
    cfg.write_text('{"network": {"allowedDomains": []}}\n', encoding="utf-8", newline="\n")
    for plat in ("linux", "darwin", "wsl2"):
        plan = build_sandbox_command(
            ["python3", "--version"],
            ws,
            platform_override=plat,
            settings_path=str(cfg),
            dry_run=True,
        )
        if plan["backend"] != "srt" or plan["cmd"][:4] != ["srt", "--settings", str(cfg.resolve()), "--"]:
            return f"Unexpected POSIX/WSL2 sandbox plan for {plat}: {plan}"
    return None


def _check_reject_self_test(ws: Path) -> str | None:
    """Verify empty commands and leading-hyphen CWE-88 arguments are rejected."""
    for bad_cmd in ([], ["--settings", "override.json"]):
        try:
            build_sandbox_command(bad_cmd, ws, platform_override="linux", dry_run=True)
            return f"Invalid sandbox command unexpectedly accepted: {bad_cmd!r}"
        except ValueError:
            pass
    return None


def run_self_test() -> int:
    """Run isolated hermetic self-test without invoking Docker or mutating OS state."""
    with tempfile.TemporaryDirectory() as tmp:
        ws = Path(tmp)
        err = (
            _check_win_dry_run_self_test(ws)
            or _check_posix_dry_run_self_test(ws)
            or _check_reject_self_test(ws)
        )
        if err:
            print(f"sandbox_runner self-test FAILED: {err}", file=sys.stderr)
            return 1
    print("sandbox_runner self-test: PASS (sbx/docker-sandbox + srt dry-run verified)")
    return 0


def _build_arg_parser() -> argparse.ArgumentParser:
    """Create CLI parser for sandbox_runner."""
    parser = argparse.ArgumentParser(description="Cross-OS sandbox command builder and runner.")
    parser.add_argument("--self-test", action="store_true", help="Run hermetic dry-run self-test.")
    parser.add_argument("--dry-run", action="store_true", help="Emit command plan without running it.")
    parser.add_argument("--workspace", default=".", help="Workspace directory to mount in sandbox.")
    parser.add_argument(
        "--platform",
        choices=("windows", "wsl2", "linux", "darwin"),
        default=None,
        help="Optional target platform override for dry-run inspection.",
    )
    parser.add_argument("--settings", default=None, help="Optional srt JSON settings file path.")
    parser.add_argument("--strict-tools", action="store_true", help="Fail if sandbox binary is absent.")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON plan/receipt.")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="Command tokens (after '--').")
    return parser


def _strip_leading_dashdash(tokens: list[str]) -> list[str]:
    """Strip leading '--' separator from argparse.REMAINDER tokens."""
    return tokens[1:] if tokens and tokens[0] == "--" else tokens


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for harness_core/sandbox_runner.py."""
    args = _build_arg_parser().parse_args(argv)
    if args.self_test:
        return run_self_test()
    cmd_tokens = _strip_leading_dashdash(list(args.command))
    try:
        res = run_sandbox_command(
            cmd_tokens,
            args.workspace,
            platform_override=args.platform,
            settings_path=args.settings,
            dry_run=bool(args.dry_run),
            strict_tools=bool(args.strict_tools),
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(res, indent=2, sort_keys=True))
    else:
        print(" ".join(res["cmd"]))
    return int(res["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
