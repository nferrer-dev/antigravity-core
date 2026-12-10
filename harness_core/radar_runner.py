"""Strictly read-only, repo-agnostic Radar 1 (SOTA) & Radar 2 (Quality/Formal) runner.

Pure Python 3.11+ stdlib (`python -B -S` safe). Never mutates target repos,
never writes bytecode caches into target repos, hard-refuses secret files,
and validates/executes diff-triggered `formal/manifest.json` specifications.
"""

from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

SCHEMA_VERSION = 1
DEFAULT_TIMEOUT_SEC = 120
MAX_READ_BYTES = 262144
MAX_DEPS_PER_MANIFEST = 80
MAX_OUTPUT_CHARS = 4000
MAX_SCRIPTS_LISTED = 100

SKIP_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "dist",
        "build",
        "__pycache__",
        "scratch",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".tox",
        ".eggs",
        ".next",
        ".turbo",
        "target",
        ".cache",
    }
)
MANIFEST_EXACT_NAMES = frozenset(
    {
        "pyproject.toml",
        "package.json",
        "Cargo.toml",
        "go.mod",
        "Dockerfile",
        "Makefile",
        "CMakeLists.txt",
        ".pre-commit-config.yaml",
    }
)
MANIFEST_PATTERNS = (
    re.compile(r"^requirements.*\.txt$", re.IGNORECASE),
    re.compile(r"^docker-compose.*\.ya?ml$", re.IGNORECASE),
)
SECRET_NAME_RE = re.compile(
    r"^(?:\.env(?:\.|$)|id_rsa(?:$|[._-])|id_ed25519(?:$|[._-])|secrets?(?:$|\.))",
    re.IGNORECASE,
)
SECRET_SUFFIXES = frozenset({".pem", ".key", ".p12", ".pfx"})
ALLOWED_FORMAL_ENGINES = frozenset({"quint", "z3", "lean"})
ALLOWED_MANIFEST_KEYS = frozenset({"schema_version", "specs", "$schema"})
ALLOWED_SPEC_KEYS = frozenset(
    {
        "id",
        "engine",
        "spec_path",
        "verify_command",
        "watched_sources",
        "trace_replay_test",
        "invariants",
        "description",
    }
)
SHELL_META_RE = re.compile(r"[;&|`$<>()\r\n]")
SHELL_INTERPRETERS = frozenset(
    {
        "sh",
        "bash",
        "zsh",
        "dash",
        "cmd",
        "cmd.exe",
        "powershell",
        "powershell.exe",
        "pwsh",
        "pwsh.exe",
    }
)
SPEC_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
NODE_SUFFIX_RE = re.compile(r"^[A-Za-z0-9_.:/\-\[\]]+$")
DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
TEXT_CHECK_EXTS = frozenset(
    {
        ".py",
        ".md",
        ".json",
        ".toml",
        ".yaml",
        ".yml",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".sh",
        ".ps1",
        ".qnt",
        ".lean",
        ".rs",
        ".go",
        ".txt",
        ".cfg",
        ".ini",
    }
)
CODE_EXTS = frozenset(
    {
        ".py",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".rs",
        ".go",
        ".c",
        ".cc",
        ".cpp",
        ".h",
        ".hpp",
        ".java",
        ".cs",
        ".rb",
        ".sh",
        ".ps1",
        ".qnt",
        ".lean",
    }
)
FORBIDDEN_CONTROL_BYTES = frozenset(
    set(range(0x00, 0x09)) | {0x0B, 0x0C} | set(range(0x0E, 0x20))
)
URL_CRED_RE = re.compile(r"(https?://)[^@\s/]+@", re.IGNORECASE)
PRECOMMIT_REPO_RE = re.compile(r"^\s*-\s*repo:\s*(\S+)")
PRECOMMIT_REV_RE = re.compile(r"^\s*rev:\s*([^\s#]+)")
PRECOMMIT_ID_RE = re.compile(r"^\s*-\s*id:\s*([^\s#]+)")
MAKE_TARGET_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)\s*:")
VULTURE_EXCLUDES = ",".join(sorted(SKIP_DIRS))


def is_secret_path(path: Path) -> bool:
    """Return True if path or any segment matches a protected secret/key file."""
    if path.suffix.lower() in SECRET_SUFFIXES:
        return True
    return any(bool(SECRET_NAME_RE.match(part)) for part in path.parts)


def _is_within_root(path: Path, repo_root: Path) -> bool:
    """Return True if resolved path stays inside repo_root without symlink escape."""
    try:
        norm_root = os.path.normcase(os.path.realpath(repo_root))
        norm_target = os.path.normcase(os.path.realpath(path))
        return os.path.commonpath([norm_root, norm_target]) == norm_root
    except (OSError, ValueError):
        return False


def safe_read_bytes(path: Path, max_bytes: int = MAX_READ_BYTES) -> bytes:
    """Read up to max_bytes from path after refusing any secret/key file."""
    if is_secret_path(path):
        raise PermissionError(f"Refused to read protected secret file: {path}")
    with path.open("rb") as handle:
        return handle.read(max_bytes)


def safe_read_text(path: Path, max_bytes: int = MAX_READ_BYTES) -> str:
    """Decode safe_read_bytes as UTF-8."""
    return safe_read_bytes(path, max_bytes=max_bytes).decode("utf-8", errors="replace")


def _redact_url_creds(text: str) -> str:
    return URL_CRED_RE.sub(r"\1[REDACTED]@", text)


def _norm_rel(raw: str) -> str:
    cleaned = raw.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.rstrip("/")


def _is_manifest_file(name: str) -> bool:
    if name in MANIFEST_EXACT_NAMES:
        return True
    return any(bool(pat.match(name)) for pat in MANIFEST_PATTERNS)


def _extract_dep_groups(groups: Any, prefix: str) -> List[str]:
    if not isinstance(groups, dict):
        return []
    out: List[str] = []
    for group, items in sorted(groups.items()):
        if isinstance(items, list):
            out.extend(f"[{prefix}{group}] {d}" for d in items if isinstance(d, str))
    return out


def _parse_pyproject(path: Path) -> Dict[str, Any]:
    data = tomllib.loads(safe_read_text(path))
    raw_proj = data.get("project")
    proj: Dict[str, Any] = raw_proj if isinstance(raw_proj, dict) else {}
    raw_tool = data.get("tool")
    tool: Dict[str, Any] = raw_tool if isinstance(raw_tool, dict) else {}
    raw_deps = proj.get("dependencies", [])
    deps = [str(d) for d in raw_deps if isinstance(d, str)] if isinstance(raw_deps, list) else []
    deps.extend(_extract_dep_groups(proj.get("optional-dependencies"), ""))
    deps.extend(_extract_dep_groups(data.get("dependency-groups"), "group:"))
    return {
        "kind": "python-pyproject",
        "name": str(proj.get("name", "")),
        "requires_python": str(proj.get("requires-python", "")),
        "tools": sorted(str(k) for k in tool.keys()),
        "deps": [_redact_url_creds(d) for d in deps[:MAX_DEPS_PER_MANIFEST]],
    }


def _collect_json_dep_sections(data: Mapping[str, Any]) -> List[str]:
    deps: List[str] = []
    for section in ("dependencies", "devDependencies", "peerDependencies"):
        sec_map = data.get(section)
        if isinstance(sec_map, dict):
            deps.extend(f"{k}@{v}" for k, v in sorted(sec_map.items()))
    return deps


def _parse_package_json(path: Path) -> Dict[str, Any]:
    data = json.loads(safe_read_text(path))
    if not isinstance(data, dict):
        return {"kind": "node-package", "error": "non-object package.json"}
    scripts = data.get("scripts")
    engines = data.get("engines")
    deps = _collect_json_dep_sections(data)
    return {
        "kind": "node-package",
        "name": str(data.get("name", "")),
        "engines": engines if isinstance(engines, dict) else {},
        "scripts": sorted(str(k) for k in scripts.keys()) if isinstance(scripts, dict) else [],
        "deps": [_redact_url_creds(d) for d in deps[:MAX_DEPS_PER_MANIFEST]],
    }


def _parse_requirements(path: Path) -> Dict[str, Any]:
    deps: List[str] = []
    for raw_line in safe_read_text(path).splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if line:
            deps.append(_redact_url_creds(line))
    return {"kind": "python-requirements", "deps": deps[:MAX_DEPS_PER_MANIFEST]}


def _parse_pre_commit(path: Path) -> Dict[str, Any]:
    hooks: List[str] = []
    current_repo = ""
    for line in safe_read_text(path).splitlines():
        m_repo = PRECOMMIT_REPO_RE.match(line)
        if m_repo:
            current_repo = _redact_url_creds(m_repo.group(1))
        m_rev = PRECOMMIT_REV_RE.match(line)
        if m_rev and current_repo:
            hooks.append(f"{current_repo}@{m_rev.group(1)}")
        m_id = PRECOMMIT_ID_RE.match(line)
        if m_id:
            hooks.append(f"hook:{m_id.group(1)}")
    return {"kind": "pre-commit", "deps": hooks[:MAX_DEPS_PER_MANIFEST]}


def _parse_cargo_toml(path: Path) -> Dict[str, Any]:
    data = tomllib.loads(safe_read_text(path))
    raw_pkg = data.get("package")
    pkg: Dict[str, Any] = raw_pkg if isinstance(raw_pkg, dict) else {}
    deps: List[str] = []
    for section in ("dependencies", "dev-dependencies"):
        sec_map = data.get(section)
        if isinstance(sec_map, dict):
            deps.extend(f"{k}={v}" for k, v in sorted(sec_map.items()))
    return {
        "kind": "rust-cargo",
        "name": str(pkg.get("name", "")),
        "edition": str(pkg.get("edition", "")),
        "deps": deps[:MAX_DEPS_PER_MANIFEST],
    }


def _step_go_mod_line(line: str, state: Dict[str, Any]) -> None:
    if line.startswith("module "):
        state["name"] = line.split(None, 1)[1].strip()
    elif line.startswith("go "):
        state["go"] = line.split(None, 1)[1].strip()
    elif line == "require (":
        state["in_block"] = True
    elif line == ")":
        state["in_block"] = False
    elif line.startswith("require "):
        state["deps"].append(line[8:].strip())
    elif state["in_block"] and line:
        state["deps"].append(line)


def _parse_go_mod(path: Path) -> Dict[str, Any]:
    state: Dict[str, Any] = {"name": "", "go": "", "in_block": False, "deps": []}
    for raw_line in safe_read_text(path).splitlines():
        line = raw_line.split("//", 1)[0].strip()
        _step_go_mod_line(line, state)
    return {"kind": "go-mod", "name": state["name"], "go": state["go"], "deps": state["deps"][:MAX_DEPS_PER_MANIFEST]}


def _parse_container_or_build(path: Path) -> Dict[str, Any]:
    lines = safe_read_text(path).splitlines()
    name_low = path.name.lower()
    if name_low == "dockerfile":
        imgs = [ln.strip() for ln in lines if ln.strip().upper().startswith("FROM ")]
        return {"kind": "dockerfile", "deps": imgs[:MAX_DEPS_PER_MANIFEST]}
    if name_low.startswith("docker-compose"):
        imgs = [ln.strip() for ln in lines if ln.lstrip().startswith("image:")]
        return {"kind": "docker-compose", "deps": imgs[:MAX_DEPS_PER_MANIFEST]}
    if name_low == "makefile":
        targets = [m.group(1) for ln in lines for m in [MAKE_TARGET_RE.match(ln)] if m]
        return {"kind": "makefile", "deps": targets[:MAX_DEPS_PER_MANIFEST]}
    cmake = [ln.strip() for ln in lines if ln.strip().startswith(("cmake_minimum_required", "project(", "find_package("))]
    return {"kind": "cmake", "deps": cmake[:MAX_DEPS_PER_MANIFEST]}


def _parse_manifest_file(path: Path) -> Dict[str, Any]:
    name = path.name
    try:
        if name == "pyproject.toml":
            return _parse_pyproject(path)
        if name == "package.json":
            return _parse_package_json(path)
        if name == ".pre-commit-config.yaml":
            return _parse_pre_commit(path)
        if name == "Cargo.toml":
            return _parse_cargo_toml(path)
        if name == "go.mod":
            return _parse_go_mod(path)
        if name.lower().startswith("requirements"):
            return _parse_requirements(path)
        return _parse_container_or_build(path)
    except (OSError, ValueError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        return {"kind": "unparsed", "error": str(exc)}


def _keep_walk_dir(name: str) -> bool:
    return name not in SKIP_DIRS and not is_secret_path(Path(name))


def _walk_repo_for_inventory(repo_root: Path) -> Tuple[List[Path], int]:
    """Find manifest files up to depth 2 while counting/skipping secret files."""
    manifest_paths: List[Path] = []
    skipped_secrets = 0
    for dirpath, dirnames, filenames in os.walk(repo_root, topdown=True, followlinks=False):
        rel_dir = Path(dirpath).relative_to(repo_root)
        depth = 0 if str(rel_dir) == "." else len(rel_dir.parts)
        dirnames[:] = [] if depth >= 2 else sorted(d for d in dirnames if _keep_walk_dir(d))
        for fname in sorted(filenames):
            fp = Path(dirpath) / fname
            if is_secret_path(fp.relative_to(repo_root)):
                skipped_secrets += 1
            elif _is_manifest_file(fname) and _is_within_root(fp, repo_root):
                manifest_paths.append(fp)
    return manifest_paths, skipped_secrets


def _is_safe_top_entry(entry: Path, repo_root: Path) -> bool:
    if entry.name in SKIP_DIRS or is_secret_path(Path(entry.name)):
        return False
    return _is_within_root(entry, repo_root)


def _collect_scripts_dir(repo_root: Path) -> List[str]:
    scripts_dir = repo_root / "scripts"
    if not scripts_dir.is_dir() or not _is_within_root(scripts_dir, repo_root):
        return []
    out: List[str] = []
    for item in sorted(scripts_dir.iterdir(), key=lambda p: p.name):
        if item.is_file() and not is_secret_path(Path("scripts") / item.name):
            out.append(f"scripts/{item.name}")
    return out


def _collect_top_level_entries(repo_root: Path) -> Tuple[List[str], List[str]]:
    dirs: List[str] = []
    scripts: List[str] = []
    for entry in sorted(repo_root.iterdir(), key=lambda p: p.name):
        if not _is_safe_top_entry(entry, repo_root):
            continue
        if entry.is_dir():
            dirs.append(entry.name)
        elif entry.is_file() and not _is_manifest_file(entry.name):
            scripts.append(entry.name)
    scripts.extend(_collect_scripts_dir(repo_root))
    return dirs, scripts[:MAX_SCRIPTS_LISTED]


def collect_inventory(repo_path: Path) -> Dict[str, Any]:
    """Collect read-only manifest, dependency, and structure inventory for one repo."""
    if not repo_path.is_dir():
        return {"repo": str(repo_path), "status": "error", "error": "Repository directory does not exist"}
    repo_root = repo_path.resolve()
    manifest_paths, skipped_secrets = _walk_repo_for_inventory(repo_root)
    manifests = []
    for mp in manifest_paths:
        parsed = _parse_manifest_file(mp)
        parsed["path"] = mp.relative_to(repo_root).as_posix()
        manifests.append(parsed)
    dirs, scripts = _collect_top_level_entries(repo_root)
    return {
        "repo": str(repo_root),
        "status": "ok",
        "manifests": manifests,
        "top_level_dirs": dirs,
        "top_level_scripts": scripts,
        "has_formal_manifest": (repo_root / "formal" / "manifest.json").is_file(),
        "skipped_secret_count": skipped_secrets,
    }


def _readonly_env() -> Dict[str, str]:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _resolve_python(repo_root: Path) -> str:
    for candidate in (
        repo_root / ".venv" / "Scripts" / "python.exe",
        repo_root / ".venv" / "bin" / "python",
    ):
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _inject_pytest_nocache(args: List[str]) -> List[str]:
    if "no:cacheprovider" in args:
        return args
    out: List[str] = []
    idx = 0
    while idx < len(args):
        tok = args[idx]
        out.append(tok)
        if tok == "-m" and idx + 1 < len(args) and args[idx + 1] == "pytest":
            out.extend(["pytest", "-p", "no:cacheprovider"])
            idx += 2
            continue
        idx += 1
    return out


def _prepare_argv(argv: Sequence[str], repo_root: Path) -> Tuple[Optional[List[str]], Optional[str]]:
    if not argv:
        return None, "Empty command"
    cmd = list(argv)
    head_name = Path(cmd[0]).name.lower()
    if head_name in ("python", "python3", "python.exe"):
        rest = cmd[1:] if "-B" in cmd[1:] else ["-B"] + cmd[1:]
        return [_resolve_python(repo_root)] + _inject_pytest_nocache(rest), None
    resolved = shutil.which(cmd[0])
    if resolved is None:
        return None, f"Executable not found: {cmd[0]}"
    cmd[0] = resolved
    if head_name in ("pytest", "pytest.exe") and "no:cacheprovider" not in cmd:
        cmd = [resolved, "-p", "no:cacheprovider"] + cmd[1:]
    return cmd, None


def _truncate_text(text: str) -> str:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + "\n...[truncated]"


def _maybe_truncate(text: str, truncate: bool) -> str:
    return _truncate_text(text) if truncate else text


def _run_readonly_cmd(
    argv: Sequence[str], repo_root: Path, timeout_sec: int, truncate: bool = True
) -> Dict[str, Any]:
    prepared, err = _prepare_argv(argv, repo_root)
    if prepared is None:
        return {"status": "unavailable", "returncode": None, "command": list(argv), "stdout": "", "stderr": err or ""}
    try:
        proc = subprocess.run(
            prepared,
            shell=False,
            cwd=str(repo_root),
            env=_readonly_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
        )
        return {
            "status": "passed" if proc.returncode == 0 else "failed",
            "returncode": proc.returncode,
            "command": prepared,
            "stdout": _maybe_truncate(proc.stdout.strip(), truncate),
            "stderr": _maybe_truncate(proc.stderr.strip(), truncate),
        }
    except subprocess.TimeoutExpired:
        return {
            "status": "timeout",
            "returncode": None,
            "command": prepared,
            "stdout": "",
            "stderr": f"Command timed out after {timeout_sec}s",
        }
    except OSError as exc:
        return {"status": "error", "returncode": None, "command": prepared, "stdout": "", "stderr": str(exc)}


def _git_lines(repo_root: Path, git_args: Sequence[str], timeout_sec: int) -> Tuple[int, List[str]]:
    res = _run_readonly_cmd(
        ["git", "--no-pager", "-c", "safe.directory=*"] + list(git_args),
        repo_root,
        timeout_sec,
        truncate=False,
    )
    if res["returncode"] != 0:
        return -1, []
    lines = [_norm_rel(ln) for ln in res["stdout"].splitlines() if ln.strip()]
    return 0, lines


def _keep_changed_rel(rel: str) -> bool:
    if not rel:
        return False
    parts = Path(rel).parts
    if any(p in SKIP_DIRS for p in parts):
        return False
    return not is_secret_path(Path(rel))


def collect_changed_files(
    repo_root: Path, since_days: int, last_commits: int, timeout_sec: int
) -> Tuple[str, List[str]]:
    """Collect changed repo-relative paths using read-only git commands."""
    rc, inside = _git_lines(repo_root, ["rev-parse", "--is-inside-work-tree"], timeout_sec)
    if rc != 0 or inside != ["true"]:
        return "not_git_repo", []
    changed: Set[str] = set()
    _, log_files = _git_lines(
        repo_root,
        ["log", f"--since={since_days} days ago", "-n", str(last_commits), "--name-only", "--pretty=format:"],
        timeout_sec,
    )
    changed.update(log_files)
    _, wt_files = _git_lines(repo_root, ["diff", "--name-only", "HEAD"], timeout_sec)
    changed.update(wt_files)
    _, untracked = _git_lines(repo_root, ["ls-files", "--others", "--exclude-standard"], timeout_sec)
    changed.update(untracked)
    return "ok", sorted(rel for rel in changed if _keep_changed_rel(rel))


def _dir_has_code(dir_path: Path) -> bool:
    for _, dirnames, filenames in os.walk(dir_path, topdown=True, followlinks=False):
        dirnames[:] = [d for d in dirnames if _keep_walk_dir(d)]
        for fname in filenames:
            if Path(fname).suffix.lower() in CODE_EXTS:
                return True
    return False


def _is_rotating_candidate(entry: Path, repo_root: Path) -> bool:
    if not entry.is_dir() or entry.name.startswith("."):
        return False
    return _is_safe_top_entry(entry, repo_root)


def select_rotating_subsystem(repo_root: Path, iso_week: Optional[int] = None) -> Dict[str, Any]:
    """Deterministically pick 1 top-level directory by ISO week modulo count."""
    all_dirs: List[str] = []
    code_dirs: List[str] = []
    for entry in sorted(repo_root.iterdir(), key=lambda p: p.name):
        if not _is_rotating_candidate(entry, repo_root):
            continue
        all_dirs.append(entry.name)
        if _dir_has_code(entry):
            code_dirs.append(entry.name)
    candidates = code_dirs if code_dirs else all_dirs
    week = date.today().isocalendar().week if iso_week is None else iso_week
    selected = candidates[week % len(candidates)] if candidates else None
    return {"iso_week": week, "candidates": candidates, "selected": selected}


def _has_file_with_ext(repo_root: Path, exts: Sequence[str]) -> bool:
    ext_set = {e.lower() for e in exts}
    for _, dirnames, filenames in os.walk(repo_root, topdown=True, followlinks=False):
        dirnames[:] = [d for d in dirnames if _keep_walk_dir(d)]
        for fname in filenames:
            if Path(fname).suffix.lower() in ext_set:
                return True
    return False


def _inspect_text_bytes(raw: bytes) -> List[str]:
    issues: List[str] = []
    if raw.startswith(b"\xef\xbb\xbf"):
        issues.append("utf8_bom")
    if b"\r" in raw:
        issues.append("crlf_or_cr")
    if any(b in FORBIDDEN_CONTROL_BYTES for b in raw):
        issues.append("control_bytes")
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        issues.append("invalid_utf8")
    return issues


def _is_checkable_text_file(repo_root: Path, rel: str) -> bool:
    fp = repo_root / rel
    if is_secret_path(Path(rel)) or not fp.is_file():
        return False
    return fp.suffix.lower() in TEXT_CHECK_EXTS and _is_within_root(fp, repo_root)


def check_changed_files_encoding(repo_root: Path, changed_files: Sequence[str]) -> Dict[str, Any]:
    """Verify UTF-8 no-BOM LF hygiene on existing non-secret changed text files."""
    checked = 0
    violations: List[Dict[str, Any]] = []
    for rel in changed_files:
        if not _is_checkable_text_file(repo_root, rel):
            continue
        checked += 1
        try:
            issues = _inspect_text_bytes(safe_read_bytes(repo_root / rel))
        except (OSError, PermissionError) as exc:
            issues = [f"read_error:{exc}"]
        if issues:
            violations.append({"path": rel, "issues": issues})
    return {"status": "failed" if violations else "passed", "checked_files": checked, "violations": violations}


def run_layer1_checks(repo_root: Path, changed_files: Sequence[str], timeout_sec: int) -> Dict[str, Any]:
    """Run read-only Layer 1 static, security, and encoding checks."""
    has_py = _has_file_with_ext(repo_root, (".py",))
    results: Dict[str, Any] = {}
    py_cmds = (
        ("ruff", ["ruff", "check", "--no-cache", "."]),
        ("ty", ["ty", "check"]),
        ("vulture", ["vulture", "--min-confidence", "80", "--exclude", VULTURE_EXCLUDES, "."]),
    )
    for name, cmd in py_cmds:
        results[name] = (
            _run_readonly_cmd(cmd, repo_root, timeout_sec)
            if has_py
            else {"status": "skipped", "reason": "no python files"}
        )
    og_dir = repo_root / ".opengrep"
    results["opengrep"] = (
        _run_readonly_cmd(
            ["opengrep", "scan", "--config", ".opengrep", "--quiet", "--json", "--error"],
            repo_root,
            timeout_sec,
        )
        if og_dir.exists()
        else {"status": "skipped", "reason": "no .opengrep config"}
    )
    wf_dir = repo_root / ".github" / "workflows"
    has_wf = wf_dir.is_dir() and _has_file_with_ext(wf_dir, (".yml", ".yaml"))
    results["zizmor"] = (
        _run_readonly_cmd(["zizmor", ".github/workflows/"], repo_root, timeout_sec)
        if has_wf
        else {"status": "skipped", "reason": "no .github/workflows"}
    )
    results["encoding"] = check_changed_files_encoding(repo_root, changed_files)
    return results


def _check_relpath_syntax(raw: Any, field: str) -> Tuple[Optional[str], Optional[str]]:
    if not isinstance(raw, str) or not raw.strip():
        return None, f"{field}: must be a non-empty string"
    if SHELL_META_RE.search(raw):
        return None, f"{field}: contains shell metacharacters"
    norm = raw.strip().replace("\\", "/")
    if norm.startswith("/") or DRIVE_PREFIX_RE.match(norm):
        return None, f"{field}: absolute paths are not allowed ({raw})"
    return norm, None


def _validate_repo_relpath(raw: Any, repo_root: Path, field: str) -> Optional[str]:
    norm, err = _check_relpath_syntax(raw, field)
    if err or norm is None:
        return err
    parts = [p for p in norm.split("/") if p]
    if not parts or ".." in parts:
        return f"{field}: path traversal is not allowed ({raw})"
    if is_secret_path(Path(*parts)):
        return f"{field}: secret/key paths are forbidden ({raw})"
    if not _is_within_root(repo_root / Path(*parts), repo_root):
        return f"{field}: resolved path escapes repository root ({raw})"
    return None


def _validate_safe_command(cmd_raw: Any, field: str) -> Optional[str]:
    if not isinstance(cmd_raw, str) or not cmd_raw.strip():
        return f"{field}: must be a non-empty string"
    if SHELL_META_RE.search(cmd_raw):
        return f"{field}: shell metacharacters are forbidden"
    try:
        tokens = shlex.split(cmd_raw, posix=True)
    except ValueError as exc:
        return f"{field}: invalid command quoting ({exc})"
    if not tokens:
        return f"{field}: command cannot be empty"
    if Path(tokens[0]).name.lower() in SHELL_INTERPRETERS:
        return f"{field}: shell wrapper executable {tokens[0]!r} is forbidden"
    return None


def _validate_trace_replay(raw: Any, repo_root: Path, prefix: str) -> Optional[str]:
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw.strip():
        return f"{prefix}.trace_replay_test: must be a non-empty string"
    if SHELL_META_RE.search(raw):
        return f"{prefix}.trace_replay_test: contains shell metacharacters"
    if "::" in raw:
        file_part, node_part = raw.split("::", 1)
        err = _validate_repo_relpath(file_part, repo_root, f"{prefix}.trace_replay_test")
        if err:
            return err
        if not NODE_SUFFIX_RE.match(node_part) or node_part.startswith("-"):
            return f"{prefix}.trace_replay_test: invalid pytest node selector"
        return None
    return _validate_repo_relpath(raw, repo_root, f"{prefix}.trace_replay_test")


def _validate_spec_scalars(spec: Mapping[str, Any], repo_root: Path, prefix: str) -> List[str]:
    errors: List[str] = []
    unknown = sorted(set(spec.keys()) - ALLOWED_SPEC_KEYS)
    if unknown:
        errors.append(f"{prefix}: unsupported fields {unknown}")
    spec_id = spec.get("id")
    if not isinstance(spec_id, str) or not SPEC_ID_RE.match(spec_id):
        errors.append(f"{prefix}.id: must match ^[A-Za-z0-9._-]+$")
    engine = spec.get("engine")
    if not isinstance(engine, str) or engine not in ALLOWED_FORMAL_ENGINES:
        errors.append(f"{prefix}.engine: must be one of {sorted(ALLOWED_FORMAL_ENGINES)}")
    checks = (
        _validate_repo_relpath(spec.get("spec_path"), repo_root, f"{prefix}.spec_path"),
        _validate_safe_command(spec.get("verify_command"), f"{prefix}.verify_command"),
        _validate_trace_replay(spec.get("trace_replay_test"), repo_root, prefix),
    )
    return errors + [msg for msg in checks if msg]


def _validate_watched_sources(watched: Any, repo_root: Path, prefix: str) -> List[str]:
    if not isinstance(watched, list) or not watched:
        return [f"{prefix}.watched_sources: must be a non-empty list"]
    errors: List[str] = []
    for w_idx, item in enumerate(watched):
        w_err = _validate_repo_relpath(item, repo_root, f"{prefix}.watched_sources[{w_idx}]")
        if w_err:
            errors.append(w_err)
    return errors


def _validate_spec_lists(spec: Mapping[str, Any], repo_root: Path, prefix: str) -> List[str]:
    errors = _validate_watched_sources(spec.get("watched_sources"), repo_root, prefix)
    invs = spec.get("invariants")
    if invs is not None:
        if not isinstance(invs, list) or any(not isinstance(x, str) or not x.strip() for x in invs):
            errors.append(f"{prefix}.invariants: must be a list of non-empty strings")
    desc = spec.get("description")
    if desc is not None and not isinstance(desc, str):
        errors.append(f"{prefix}.description: must be a string")
    return errors


def _validate_specs_array(specs: Any, repo_root: Path) -> List[str]:
    if not isinstance(specs, list) or not specs:
        return ["specs must be a non-empty array"]
    errors: List[str] = []
    seen_ids: Set[str] = set()
    for idx, spec in enumerate(specs):
        prefix = f"specs[{idx}]"
        if not isinstance(spec, dict):
            errors.append(f"{prefix}: must be a JSON object")
            continue
        errors.extend(_validate_spec_scalars(spec, repo_root, prefix))
        errors.extend(_validate_spec_lists(spec, repo_root, prefix))
        spec_id = spec.get("id")
        if isinstance(spec_id, str):
            if spec_id in seen_ids:
                errors.append(f"{prefix}.id: duplicate spec id {spec_id!r}")
            seen_ids.add(spec_id)
    return errors


def validate_formal_manifest(data: Any, repo_root: Path) -> List[str]:
    """Validate formal/manifest.json schema v1 and reject unsafe commands or paths."""
    if not isinstance(data, dict):
        return ["manifest root must be a JSON object"]
    errors: List[str] = []
    unknown = sorted(set(data.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown:
        errors.append(f"unsupported manifest keys {unknown}")
    sv = data.get("schema_version")
    if type(sv) is not int or sv != SCHEMA_VERSION:
        errors.append(f"schema_version must equal integer {SCHEMA_VERSION}")
    return errors + _validate_specs_array(data.get("specs"), repo_root)


def _spec_watch_targets(spec: Mapping[str, Any]) -> List[str]:
    targets = ["formal/manifest.json", _norm_rel(str(spec["spec_path"]))]
    trace = spec.get("trace_replay_test")
    if isinstance(trace, str) and trace.strip():
        targets.append(_norm_rel(trace.split("::", 1)[0]))
    for src in spec.get("watched_sources", []):
        targets.append(_norm_rel(str(src)))
    return sorted({t for t in targets if t})


def should_trigger_spec(
    spec: Mapping[str, Any], changed_files: Sequence[str], force_formal: bool
) -> Tuple[bool, List[str]]:
    """Return (triggered, matched_paths) for diff-triggered formal checks."""
    if force_formal:
        return True, ["force_formal"]
    targets = _spec_watch_targets(spec)
    matched: List[str] = []
    for chg in changed_files:
        norm_chg = _norm_rel(chg)
        if any(norm_chg == tgt or norm_chg.startswith(tgt + "/") for tgt in targets):
            matched.append(norm_chg)
    return bool(matched), matched


def _is_distinct_replay(trace: Any, verify_argv: Sequence[str]) -> bool:
    if not isinstance(trace, str) or not trace.strip():
        return False
    norm_trace = _norm_rel(trace.split("::", 1)[0])
    norm_args = {_norm_rel(a.split("::", 1)[0]) for a in verify_argv}
    has_pytest = "pytest" in verify_argv or any(Path(a).name.lower().startswith("pytest") for a in verify_argv)
    if has_pytest and norm_trace in norm_args:
        return False
    return _norm_rel(trace) not in {_norm_rel(a) for a in verify_argv}


def _execute_formal_spec(
    spec: Mapping[str, Any], repo_root: Path, matched_paths: List[str], timeout_sec: int
) -> Dict[str, Any]:
    spec_rel = _norm_rel(str(spec["spec_path"]))
    spec_id = str(spec["id"])
    engine = str(spec["engine"])
    if not (repo_root / spec_rel).is_file():
        return {
            "id": spec_id,
            "engine": engine,
            "status": "failed",
            "triggered_by": matched_paths,
            "steps": [],
            "error": f"Missing spec_path: {spec_rel}",
        }
    steps: List[Dict[str, Any]] = []
    if engine == "quint":
        tc = _run_readonly_cmd(["quint", "typecheck", spec_rel], repo_root, timeout_sec)
        steps.append({"step": "quint_typecheck", **tc})
        if tc["status"] != "passed":
            return {"id": spec_id, "engine": engine, "status": tc["status"], "triggered_by": matched_paths, "steps": steps}
    verify_argv = shlex.split(str(spec["verify_command"]), posix=True)
    vres = _run_readonly_cmd(verify_argv, repo_root, timeout_sec)
    steps.append({"step": "verify_command", **vres})
    if vres["status"] != "passed":
        return {"id": spec_id, "engine": engine, "status": vres["status"], "triggered_by": matched_paths, "steps": steps}
    trace = spec.get("trace_replay_test")
    if _is_distinct_replay(trace, verify_argv):
        tres = _run_readonly_cmd(["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", str(trace)], repo_root, timeout_sec)
        steps.append({"step": "trace_replay_test", **tres})
        if tres["status"] != "passed":
            return {"id": spec_id, "engine": engine, "status": tres["status"], "triggered_by": matched_paths, "steps": steps}
    return {"id": spec_id, "engine": engine, "status": "passed", "triggered_by": matched_paths, "steps": steps}


def _aggregate_formal_status(spec_results: Sequence[Mapping[str, Any]]) -> str:
    statuses = {str(r.get("status", "")) for r in spec_results}
    if statuses & {"failed", "error", "timeout", "unavailable"}:
        return "failed"
    if "passed" in statuses:
        return "passed"
    return "skipped"


def _load_formal_manifest(repo_root: Path) -> Tuple[Optional[Dict[str, Any]], str, List[str]]:
    manifest_path = repo_root / "formal" / "manifest.json"
    if not manifest_path.exists() and not manifest_path.is_symlink():
        return None, "no_manifest", []
    if not _is_within_root(manifest_path, repo_root):
        return None, "invalid_manifest", ["formal/manifest.json escapes repository root"]
    if not manifest_path.is_file():
        return None, "invalid_manifest", ["formal/manifest.json is not a regular file"]
    try:
        data = json.loads(safe_read_text(manifest_path))
    except (OSError, PermissionError, ValueError, UnicodeDecodeError) as exc:
        return None, "invalid_manifest", [str(exc)]
    errors = validate_formal_manifest(data, repo_root)
    if errors:
        return None, "invalid_manifest", errors
    return data, "ok", []


def run_formal_verification(
    repo_root: Path, changed_files: Sequence[str], force_formal: bool, timeout_sec: int
) -> Dict[str, Any]:
    """Validate formal/manifest.json and run diff-triggered formal specifications."""
    data, status, errors = _load_formal_manifest(repo_root)
    if data is None:
        return {"status": status, "specs": [], "errors": errors}
    spec_results: List[Dict[str, Any]] = []
    for spec in data["specs"]:
        triggered, matched = should_trigger_spec(spec, changed_files, force_formal)
        if not triggered:
            spec_results.append({"id": spec["id"], "engine": spec["engine"], "status": "skipped", "triggered_by": [], "steps": []})
        else:
            spec_results.append(_execute_formal_spec(spec, repo_root, matched, timeout_sec))
    return {"status": _aggregate_formal_status(spec_results), "specs": spec_results, "errors": []}


def verify_repo(
    repo_path: Path,
    since_days: int = 7,
    last_commits: int = 15,
    rotate_subsystem: bool = False,
    force_formal: bool = False,
    timeout_sec: int = DEFAULT_TIMEOUT_SEC,
) -> Dict[str, Any]:
    """Run strictly read-only Layer 1 and diff-triggered formal verification on one repo."""
    if not repo_path.is_dir():
        return {"repo": str(repo_path), "status": "error", "error": "Repository directory does not exist"}
    repo_root = repo_path.resolve()
    git_status, changed_files = collect_changed_files(repo_root, since_days, last_commits, timeout_sec)
    rotation = select_rotating_subsystem(repo_root) if rotate_subsystem else None
    layer1 = run_layer1_checks(repo_root, changed_files, timeout_sec)
    formal = run_formal_verification(repo_root, changed_files, force_formal, timeout_sec)
    return {
        "repo": str(repo_root),
        "status": "ok",
        "git_status": git_status,
        "changed_files": changed_files,
        "rotating_subsystem": rotation,
        "layer1": layer1,
        "formal": formal,
    }


def _check_secret_refusal(env_file: Path) -> None:
    try:
        safe_read_bytes(env_file)
        raise AssertionError("Expected PermissionError for .env file")
    except PermissionError:
        pass


def _self_test_manifest_and_rotation(root: Path) -> None:
    assert validate_formal_manifest(["not-a-dict"], root)
    assert validate_formal_manifest({"schema_version": True, "specs": []}, root)
    bad_spec = {"id": "s1", "engine": "z3", "spec_path": "../escape.py", "verify_command": "python -m pytest", "watched_sources": ["src"]}
    assert validate_formal_manifest({"schema_version": 1, "specs": [bad_spec]}, root)
    shell_spec = {"id": "s2", "engine": "z3", "spec_path": "formal/s.py", "verify_command": "python a.py; whoami", "watched_sources": ["src"]}
    assert validate_formal_manifest({"schema_version": 1, "specs": [shell_spec]}, root)
    valid_spec = {"id": "s3", "engine": "z3", "spec_path": "formal/s.py", "verify_command": "python formal/s.py", "watched_sources": ["src/core"]}
    assert validate_formal_manifest({"schema_version": 1, "specs": [valid_spec]}, root) == []
    assert should_trigger_spec(valid_spec, ["src/core/mod.py"], False)[0] is True
    assert should_trigger_spec(valid_spec, ["docs/readme.md"], False)[0] is False
    assert should_trigger_spec(valid_spec, [], True)[0] is True
    rot0 = select_rotating_subsystem(root, iso_week=0)
    rot1 = select_rotating_subsystem(root, iso_week=1)
    assert rot0["candidates"] == ["alpha", "src"] and rot0["selected"] == "alpha" and rot1["selected"] == "src"


def _run_self_test() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        (root / "src" / "core").mkdir(parents=True)
        (root / "alpha").mkdir()
        (root / "alpha" / "mod.py").write_text("VALUE = 1\n", encoding="utf-8")
        (root / "src" / "core" / "mod.py").write_text("X = 1\n", encoding="utf-8")
        (root / "pyproject.toml").write_text('[project]\nname = "demo"\ndependencies = ["jsonschema>=4.0"]\n', encoding="utf-8")
        (root / ".env").write_text("TOKEN=secret\n", encoding="utf-8")
        _check_secret_refusal(root / ".env")
        inv = collect_inventory(root)
        assert inv["status"] == "ok" and inv["skipped_secret_count"] == 1 and inv["has_formal_manifest"] is False
        _self_test_manifest_and_rotation(root)
        (root / "formal").mkdir()
        (root / "formal" / "s.py").write_text("print('ok')\n", encoding="utf-8")
        manifest = {"schema_version": 1, "specs": [{"id": "s3", "engine": "z3", "spec_path": "formal/s.py", "verify_command": "python formal/s.py", "watched_sources": ["src/core"]}]}
        (root / "formal" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        formal_res = run_formal_verification(root, ["src/core/mod.py"], False, 30)
        assert formal_res["status"] == "passed"
        assert not (root / "formal" / "__pycache__").exists()
        assert _run_readonly_cmd(["__nonexistent_radar_bin__"], root, 5)["status"] == "unavailable"
        timeout_res = _run_readonly_cmd(["python", "-c", "import time; time.sleep(2)"], root, 1)
        assert timeout_res["status"] == "timeout"
        no_man = verify_repo(root / "alpha")
        assert no_man["formal"]["status"] == "no_manifest"
    print("radar_runner.py --self-test: OK")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Strictly read-only SOTA & Quality/Formal radar runner.")
    parser.add_argument("--self-test", action="store_true", help="Run offline pure-stdlib self-test suite.")
    sub = parser.add_subparsers(dest="command")
    p_inv = sub.add_parser("inventory", help="Collect read-only repository manifests and script inventory.")
    p_inv.add_argument("--repo", action="append", required=True, help="Target repository path (repeatable).")
    p_inv.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_ver = sub.add_parser("verify", help="Run read-only Layer 1 checks and diff-triggered formal verification.")
    p_ver.add_argument("--repo", action="append", required=True, help="Target repository path (repeatable).")
    p_ver.add_argument("--since-days", type=int, default=7, help="Git log lookback window in days.")
    p_ver.add_argument("--last-commits", type=int, default=15, help="Maximum commits in git diff window.")
    p_ver.add_argument("--rotate-subsystem", action="store_true", help="Select weekly rotating code directory.")
    p_ver.add_argument("--force-formal", action="store_true", help="Run all manifest formal specs regardless of diff.")
    p_ver.add_argument("--timeout-sec", type=int, default=DEFAULT_TIMEOUT_SEC, help="Per-command timeout seconds.")
    p_ver.add_argument("--json", action="store_true", help="Emit JSON output.")
    return parser


def _emit_report(payload: Mapping[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2))
        return
    print(f"schema_version={payload['schema_version']} command={payload['command']} repos={len(payload['repos'])}")
    for item in payload["repos"]:
        print(f"- {item['repo']}: status={item['status']}")


def _dispatch_verify(args: argparse.Namespace) -> int:
    repos = [
        verify_repo(Path(r), args.since_days, args.last_commits, args.rotate_subsystem, args.force_formal, args.timeout_sec)
        for r in args.repo
    ]
    _emit_report({"schema_version": SCHEMA_VERSION, "command": "verify", "repos": repos}, args.json)
    for item in repos:
        if item["status"] != "ok":
            return 1
        if item["formal"]["status"] not in {"passed", "skipped", "no_manifest"}:
            return 1
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint for inventory, verify, and --self-test."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        return _run_self_test()
    if args.command == "inventory":
        repos = [collect_inventory(Path(r)) for r in args.repo]
        _emit_report({"schema_version": SCHEMA_VERSION, "command": "inventory", "repos": repos}, args.json)
        return 0 if all(r["status"] == "ok" for r in repos) else 1
    if args.command == "verify":
        return _dispatch_verify(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
