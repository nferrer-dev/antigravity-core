"""Cross-OS workspace sandbox command builder and runner for Tier 2 branch tasks.

Pure Python 3.11+ stdlib (`python -S` compatible, zero third-party dependencies).
Routes Windows execution through Microsoft eXecution Containers (`wxc-exec` /
`@microsoft/mxc-sdk@1.2.0` -> `@anthropic-ai/sandbox-runtime@0.0.83` `srt` with
`windows.backend: "mxc"`) with clean fallback to Docker Sandboxes (`sbx` /
`docker sandbox`), and Linux/macOS/WSL2 execution through `srt`.

Usage:
    python harness_core/sandbox_runner.py --self-test
    python harness_core/sandbox_runner.py --dry-run --workspace . -- python -m unittest
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

SRT_PINNED_PKG = "@anthropic-ai/sandbox-runtime@0.0.83"
MXC_SDK_PINNED_PKG = "@microsoft/mxc-sdk@1.2.0"
MXC_CONTRACT_VERSION = "1.0.0"

WINDOWS_BACKENDS = ("mxc", "srt-mxc", "sbx", "docker-sandbox")
POSIX_BACKENDS = ("srt",)
SUPPORTED_BACKENDS = (*WINDOWS_BACKENDS, *POSIX_BACKENDS)

WINDOWS_BASE_ENV_VARS = (
    "ALLUSERSPROFILE",
    "APPDATA",
    "CommonProgramFiles",
    "CommonProgramFiles(Arm)",
    "CommonProgramFiles(x86)",
    "CommonProgramW6432",
    "COMPUTERNAME",
    "ComSpec",
    "HOMEDRIVE",
    "HOMEPATH",
    "LOCALAPPDATA",
    "NUMBER_OF_PROCESSORS",
    "OS",
    "PATH",
    "PATHEXT",
    "PROCESSOR_ARCHITECTURE",
    "PROCESSOR_ID",
    "PROCESSOR_IDENTIFIER",
    "PROCESSOR_LEVEL",
    "PROCESSOR_REVISION",
    "ProgramData",
    "ProgramFiles",
    "ProgramFiles(Arm)",
    "ProgramFiles(x86)",
    "ProgramW6432",
    "PUBLIC",
    "SystemDrive",
    "SystemRoot",
    "TEMP",
    "TMP",
    "USERDOMAIN",
    "USERNAME",
    "USERPROFILE",
    "windir",
)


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


def _normalize_backend(backend_override: str | None = None) -> str | None:
    """Validate optional explicit backend selector (`auto` clears override)."""
    if not backend_override:
        return None
    norm = backend_override.strip().lower()
    if norm == "auto":
        return None
    if norm in SUPPORTED_BACKENDS:
        return norm
    raise ValueError(f"unsupported backend override: {backend_override}")


def _validate_workspace(workspace: str | Path) -> Path:
    """Resolve workspace directory and reject missing or non-directory targets."""
    ws = Path(workspace).resolve()
    if not ws.is_dir():
        raise ValueError(f"workspace directory does not exist: {workspace}")
    return ws


def _validate_settings_path(settings_path: str | None, ws: Path) -> str | None:
    """Validate optional settings path against traversal and symlink escape."""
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


def _build_wxc_env() -> list[str]:
    """Copy only safe standard Windows base env vars (sealed child environment)."""
    return [f"{name}={os.environ[name]}" for name in WINDOWS_BASE_ENV_VARS if name in os.environ]


def _default_wxc_denied_paths() -> list[str]:
    """Build default credential-directory deny list when USERPROFILE is qualified."""
    user_profile = os.environ.get("USERPROFILE", "")
    if len(user_profile) < 3 or user_profile[1] != ":":
        return []
    base = Path(user_profile)
    return [str(base / rel) for rel in (".ssh", ".aws", ".gnupg")]


def _normalize_windows_drive(raw_drive: str) -> str:
    """Normalize a Windows drive token (e.g. `C:`, `c:\\`) to uppercase `<DRIVE>\\`."""
    cleaned = raw_drive.strip().rstrip("\\/")
    if not cleaned:
        return ""
    if len(cleaned) == 2 and cleaned[1] == ":" and cleaned[0].isalpha():
        return f"{cleaned[0].upper()}:\\"
    return f"{cleaned}\\"


def _wxc_readonly_drives(ws: Path) -> list[str]:
    """Build deterministic deduplicated readonlyPaths covering SystemDrive and workspace drive."""
    sys_drive = _normalize_windows_drive(os.environ.get("SystemDrive", "C:")) or "C:\\"
    drives = [sys_drive]
    ws_drive = _normalize_windows_drive(ws.drive)
    if ws_drive and ws_drive.casefold() != sys_drive.casefold():
        drives.append(ws_drive)
    return drives


def build_wxc_policy(
    workspace: str | Path,
    command: list[str],
    *,
    deny_read: list[str] | None = None,
    timeout_ms: int = 0,
) -> dict[str, Any]:
    """Build fail-closed MXC 1.0.0 native ProcessContainer policy for `wxc-exec`."""
    if not command or any(not isinstance(tok, str) or not tok for tok in command):
        raise ValueError("sandbox command must be a non-empty list of strings")
    ws = _validate_workspace(workspace)
    readonly_paths = _wxc_readonly_drives(ws)
    denied = list(deny_read) if deny_read is not None else _default_wxc_denied_paths()
    return {
        "version": MXC_CONTRACT_VERSION,
        "containerId": secrets.token_hex(16),
        "containment": "processcontainer",
        "lifecycle": {"destroyOnExit": True, "preservePolicy": False},
        "process": {
            "commandLine": subprocess.list2cmdline(command),
            "timeout": max(0, int(timeout_ms)),
            "cwd": str(ws),
            "env": _build_wxc_env(),
        },
        "filesystem": {
            "readwritePaths": [str(ws)],
            "readonlyPaths": readonly_paths,
            "deniedPaths": denied,
        },
        "network": {
            "egress": {"default": "deny"},
            "ingress": {"default": "deny", "hostLoopback": "deny"},
        },
        "ui": {"disable": False, "clipboard": "none", "injection": False},
        "processContainer": {"leastPrivilege": False, "capabilities": []},
    }


def build_windows_mxc_settings(
    workspace: str | Path,
    *,
    allowed_domains: list[str] | None = None,
    deny_read: list[str] | None = None,
) -> dict[str, Any]:
    """Build `@anthropic-ai/sandbox-runtime` settings forcing `windows.backend: 'mxc'`."""
    ws = _validate_workspace(workspace)
    default_deny = ["~/.ssh", "~/.aws", "~/.gnupg"]
    return {
        "windows": {"backend": "mxc"},
        "filesystem": {
            "denyRead": list(deny_read) if deny_read is not None else default_deny,
            "allowWrite": [str(ws)],
            "denyWrite": [],
        },
        "network": {
            "allowedDomains": list(allowed_domains or []),
            "deniedDomains": [],
        },
    }


def _probe_windows_binary(backend: str) -> str:
    """Resolve executable path for a named Windows sandbox backend."""
    lookup_map: dict[str, tuple[str, ...]] = {
        "mxc": ("wxc-exec", "mxc"),
        "srt-mxc": ("srt",),
        "sbx": ("sbx",),
        "docker-sandbox": ("docker",),
    }
    for exe in lookup_map[backend]:
        found = shutil.which(exe)
        if found:
            return found
    return ""


def _select_windows_backend(backend_override: str | None = None) -> dict[str, Any]:
    """Probe Windows backends (`mxc` -> `srt-mxc` -> `sbx` -> `docker-sandbox`)."""
    if backend_override:
        if backend_override not in WINDOWS_BACKENDS:
            raise ValueError(f"backend '{backend_override}' is not valid on windows")
        binary = _probe_windows_binary(backend_override)
        return {
            "backend": backend_override,
            "binary": binary,
            "tool_status": "PASS" if binary else "TOOL_UNAVAILABLE",
        }
    for candidate in WINDOWS_BACKENDS:
        binary = _probe_windows_binary(candidate)
        if binary:
            return {"backend": candidate, "binary": binary, "tool_status": "PASS"}
    return {"backend": "mxc", "binary": "", "tool_status": "TOOL_UNAVAILABLE"}


def _select_posix_backend(backend_override: str | None = None) -> dict[str, Any]:
    """Probe `srt` (@anthropic-ai/sandbox-runtime) for POSIX and WSL2."""
    if backend_override and backend_override not in POSIX_BACKENDS:
        raise ValueError(f"backend '{backend_override}' is not valid on posix")
    srt_bin = shutil.which("srt")
    if srt_bin:
        return {"backend": "srt", "binary": srt_bin, "tool_status": "PASS"}
    return {"backend": "srt", "binary": "", "tool_status": "TOOL_UNAVAILABLE"}


def detect_sandbox_backend(
    platform_override: str | None = None,
    *,
    backend_override: str | None = None,
) -> dict[str, Any]:
    """Detect OS sandbox backend (`mxc`/`srt-mxc`/`sbx`/`docker-sandbox` or `srt`)."""
    eff_plat = _normalize_platform(platform_override)
    norm_backend = _normalize_backend(backend_override)
    info = (
        _select_windows_backend(norm_backend)
        if eff_plat == "windows"
        else _select_posix_backend(norm_backend)
    )
    return {
        **info,
        "platform": eff_plat,
        "pinned_npm_package": SRT_PINNED_PKG,
        "mxc_sdk_package": MXC_SDK_PINNED_PKG,
    }


def _assemble_backend_argv(
    backend: str,
    ws: Path,
    command: list[str],
    settings_resolved: str | None,
) -> list[str]:
    """Assemble argv list for mxc, srt-mxc, sbx, docker-sandbox, or srt."""
    if backend == "mxc":
        policy_arg = settings_resolved or "<mxc-policy.json>"
        return ["wxc-exec", policy_arg, "--", *command]
    if backend == "sbx":
        return ["sbx", "run", "--rm", "shell", str(ws), "--", *command]
    if backend == "docker-sandbox":
        return ["docker", "sandbox", "run", "shell", str(ws), "--", *command]
    srt_flags = ["--settings", settings_resolved] if settings_resolved else []
    return ["srt", *srt_flags, "--", *command]


def _validate_command(command: list[str]) -> list[str]:
    """Validate non-empty argv tokens and block leading-hyphen CWE-88 injection."""
    if not command or any(not isinstance(tok, str) or not tok for tok in command):
        raise ValueError("sandbox command must be a non-empty list of strings")
    if command[0].startswith("-"):
        raise ValueError("sandbox command executable must not start with '-'")
    return list(command)


def _attach_default_mxc_payload(
    plan: dict[str, Any],
    backend: str,
    ws: Path,
    command: list[str],
    settings_resolved: str | None,
) -> None:
    """Attach default MXC policy/settings payload when caller omitted `--settings`."""
    if settings_resolved is not None:
        return
    if backend == "mxc":
        plan["mxc_policy"] = build_wxc_policy(ws, command)
    elif backend == "srt-mxc":
        plan["mxc_settings"] = build_windows_mxc_settings(ws)


def build_sandbox_command(
    command: list[str],
    workspace: str | Path,
    *,
    platform_override: str | None = None,
    settings_path: str | None = None,
    dry_run: bool = False,
    backend_override: str | None = None,
) -> dict[str, Any]:
    """Build deterministic OS sandbox execution plan without mutating host state."""
    cmd_tokens = _validate_command(command)
    ws = _validate_workspace(workspace)
    settings_resolved = _validate_settings_path(settings_path, ws)
    backend_info = detect_sandbox_backend(
        platform_override=platform_override,
        backend_override=backend_override,
    )
    backend = str(backend_info["backend"])
    argv = _assemble_backend_argv(backend, ws, cmd_tokens, settings_resolved)
    plan: dict[str, Any] = {
        "backend": backend,
        "platform": backend_info["platform"],
        "tool_status": backend_info["tool_status"],
        "binary": backend_info["binary"],
        "workspace": str(ws),
        "cmd": argv,
        "dry_run": bool(dry_run),
        "pinned_npm_package": SRT_PINNED_PKG,
        "mxc_sdk_package": MXC_SDK_PINNED_PKG,
    }
    _attach_default_mxc_payload(plan, backend, ws, cmd_tokens, settings_resolved)
    return plan


def _check_wxc_probe(binary: str, policy_file: str, cwd: str) -> str | None:
    """Fail closed unless `wxc-exec --probe` confirms `base-container` capability."""
    try:
        probe = subprocess.run(
            [binary, "--probe", policy_file],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"MXC probe execution failed: {exc}"
    if probe.returncode != 0:
        detail = (probe.stderr or probe.stdout).strip() or f"exit {probe.returncode}"
        return f"MXC probe refused policy: {detail}"
    try:
        parsed = json.loads(probe.stdout)
    except json.JSONDecodeError as exc:
        return f"MXC probe emitted invalid JSON: {exc}"
    if not isinstance(parsed, dict):
        return f"MXC probe emitted non-object JSON: {type(parsed).__name__}"
    tier = parsed.get("tier")
    if tier != "base-container" or parsed.get("error"):
        return f"MXC BaseContainer unavailable (tier={tier!r}, error={parsed.get('error')!r})"
    return None


def _run_subprocess(cmd: list[str], plan: dict[str, Any]) -> dict[str, Any]:
    """Execute finalized sandbox argv inside workspace with captured stdio."""
    proc = subprocess.run(cmd, cwd=plan["workspace"], capture_output=True, text=True, check=False)
    return {
        **plan,
        "exit_code": proc.returncode,
        "executed": True,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }


def _execute_mxc_plan(plan: dict[str, Any], settings_path: str | None) -> dict[str, Any]:
    """Materialize temporary MXC policy if needed, run `--probe`, then execute."""
    binary = str(plan["binary"]) or plan["cmd"][0]
    if settings_path is not None:
        policy_file = str(plan["cmd"][1])
        err = _check_wxc_probe(binary, policy_file, plan["workspace"])
        if err:
            return {**plan, "exit_code": 1, "executed": False, "stdout": "", "stderr": err}
        return _run_subprocess([binary, policy_file, *plan["cmd"][2:]], plan)
    with tempfile.TemporaryDirectory() as tmp:
        cfg_file = Path(tmp) / "mxc-policy.json"
        cfg_file.write_text(json.dumps(plan["mxc_policy"], indent=2) + "\n", encoding="utf-8", newline="\n")
        err = _check_wxc_probe(binary, str(cfg_file), plan["workspace"])
        if err:
            return {**plan, "exit_code": 1, "executed": False, "stdout": "", "stderr": err}
        return _run_subprocess([binary, str(cfg_file), *plan["cmd"][2:]], plan)


def _execute_srt_mxc_plan(plan: dict[str, Any], settings_path: str | None) -> dict[str, Any]:
    """Materialize temporary srt MXC settings if needed and run `srt`."""
    binary = str(plan["binary"]) or plan["cmd"][0]
    if settings_path is not None:
        return _run_subprocess([binary, *plan["cmd"][1:]], plan)
    with tempfile.TemporaryDirectory() as tmp:
        cfg_file = Path(tmp) / "srt-mxc-settings.json"
        cfg_file.write_text(json.dumps(plan["mxc_settings"], indent=2) + "\n", encoding="utf-8", newline="\n")
        return _run_subprocess([binary, "--settings", str(cfg_file), *plan["cmd"][1:]], plan)


def _execute_plan(plan: dict[str, Any], settings_path: str | None) -> dict[str, Any]:
    """Dispatch live execution for the resolved sandbox backend."""
    backend = str(plan["backend"])
    if backend == "mxc":
        return _execute_mxc_plan(plan, settings_path)
    if backend == "srt-mxc":
        return _execute_srt_mxc_plan(plan, settings_path)
    binary = str(plan.get("binary") or "")
    cmd = [binary, *plan["cmd"][1:]] if binary else list(plan["cmd"])
    return _run_subprocess(cmd, plan)


def run_sandbox_command(
    command: list[str],
    workspace: str | Path,
    *,
    platform_override: str | None = None,
    settings_path: str | None = None,
    dry_run: bool = False,
    strict_tools: bool = False,
    backend_override: str | None = None,
) -> dict[str, Any]:
    """Execute or dry-run a command inside the detected OS sandbox."""
    plan = build_sandbox_command(
        command,
        workspace,
        platform_override=platform_override,
        settings_path=settings_path,
        dry_run=dry_run,
        backend_override=backend_override,
    )
    if dry_run:
        fail_strict = strict_tools and plan["tool_status"] == "TOOL_UNAVAILABLE"
        return {**plan, "exit_code": 1 if fail_strict else 0, "executed": False}
    if plan["tool_status"] == "TOOL_UNAVAILABLE":
        return {**plan, "exit_code": 1, "executed": False}
    return _execute_plan(plan, settings_path)


def _check_win_dry_run_self_test(ws: Path) -> str | None:
    """Verify Windows mxc/srt-mxc/sbx/docker-sandbox argv prefixes."""
    ws_str = str(ws.resolve())
    expected_prefixes: dict[str, list[str]] = {
        "mxc": ["wxc-exec", "<mxc-policy.json>", "--"],
        "srt-mxc": ["srt", "--"],
        "sbx": ["sbx", "run", "--rm", "shell", ws_str, "--"],
        "docker-sandbox": ["docker", "sandbox", "run", "shell", ws_str, "--"],
    }
    plan = build_sandbox_command(["python", "--version"], ws, platform_override="windows", dry_run=True)
    backend = str(plan["backend"])
    if backend not in expected_prefixes or not plan["dry_run"]:
        return f"Unexpected Windows sandbox plan: {plan}"
    prefix = expected_prefixes[backend]
    if plan["cmd"][: len(prefix)] != prefix:
        return f"Unexpected {backend} argv prefix: {plan['cmd'][:len(prefix)]}"
    for b_name, b_prefix in expected_prefixes.items():
        assembled = _assemble_backend_argv(b_name, ws.resolve(), ["python", "--version"], None)
        if assembled[: len(b_prefix)] != b_prefix:
            return f"Unexpected assembled prefix for {b_name}: {assembled}"
    return None


def _check_mxc_helpers_self_test(ws: Path) -> str | None:
    """Verify native MXC 1.0.0 policy and srt MXC settings builder invariants."""
    policy = build_wxc_policy(ws, ["python", "--version"])
    fs_cfg = policy["filesystem"]
    if policy["version"] != MXC_CONTRACT_VERSION or policy["containment"] != "processcontainer":
        return f"Unexpected MXC policy header: {policy}"
    if str(ws.resolve()) not in fs_cfg["readwritePaths"] or str(ws.resolve()) in fs_cfg["readonlyPaths"]:
        return f"Invalid MXC readwrite/readonly partition: {fs_cfg}"
    if policy["network"]["egress"]["default"] != "deny" or policy["ui"]["injection"] is not False:
        return f"MXC policy is not fail-closed: {policy}"
    settings = build_windows_mxc_settings(ws)
    if settings["windows"]["backend"] != "mxc" or settings["network"]["allowedDomains"] != []:
        return f"Invalid srt-mxc settings: {settings}"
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
    """Run isolated hermetic self-test without invoking Docker/MXC or mutating OS state."""
    with tempfile.TemporaryDirectory() as tmp:
        ws = Path(tmp)
        err = (
            _check_win_dry_run_self_test(ws)
            or _check_mxc_helpers_self_test(ws)
            or _check_posix_dry_run_self_test(ws)
            or _check_reject_self_test(ws)
        )
        if err:
            print(f"sandbox_runner self-test FAILED: {err}", file=sys.stderr)
            return 1
    print("sandbox_runner self-test: PASS (mxc/srt-mxc/sbx/docker-sandbox + srt dry-run verified)")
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
    parser.add_argument(
        "--backend",
        choices=("auto", *SUPPORTED_BACKENDS),
        default=None,
        help="Optional sandbox backend override (default: auto).",
    )
    parser.add_argument("--settings", default=None, help="Optional sandbox settings/policy JSON file path.")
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
            backend_override=args.backend,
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
