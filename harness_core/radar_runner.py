"""Repo-agnostic Radar 1 (SOTA), Radar 2 (Quality/Formal) & Radar 3 (Rehab) runner.

Pure Python 3.11+ stdlib (`python -B -S` safe). Requests no bytecode writes,
filters protected paths on direct reads (external tools are not sandboxed),
validates/executes diff-triggered `formal/manifest.json` specifications, and
scans rehabilitation hotspots without changing code or style gates.
"""

from __future__ import annotations

import argparse
import ast
import codecs
import configparser
from datetime import date
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

SCHEMA_VERSION = 1
DEFAULT_TIMEOUT_SEC = 120
DEFAULT_INVENTORY_MAX_DEPTH = 6
MAX_READ_BYTES = 262144
MAX_LOCKFILE_BYTES = 8 * 1024 * 1024
MAX_ENCODING_CHECK_BYTES = 8 * 1024 * 1024
ENCODING_CHUNK_BYTES = 65536
MAX_DEPS_PER_MANIFEST = 80
MAX_OUTPUT_CHARS = 4000
TRUNCATE_HEAD_CHARS = 1800
TRUNCATE_TAIL_CHARS = 1800
MAX_SCRIPTS_LISTED = 100
MAX_CHANGED_FINDINGS = 50
MAX_OPENGREP_RESULTS = 50
MAX_VENDORED_MANIFESTS = 100
REHAB_MAX_MCCABE = 9
REHAB_MAX_FILE_LINES = 500
REHAB_MAX_HOTSPOTS = 50
REHAB_MAX_FINDINGS = 50

VENDOR_DIRS = frozenset({"vendor", "third_party"})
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
        "vendor",
        "third_party",
        ".corpus",
        "data",
        ".hypothesis",
        ".uv_cache",
        "htmlcov",
        "locks",
        "logs",
        "tmp",
    }
)
SKIP_DIR_SUFFIXES = (".egg-info", ".dist-info")
ROTATION_EXCLUDED_DOT_DIRS = frozenset({".git", ".github", ".opengrep", ".vscode", ".idea"})
SCRIPT_EXTS = frozenset({".py", ".sh", ".ps1", ".bat", ".cmd", ".js", ".ts", ".rb"})
LAYER1_EXTRA_EXCLUDES = (
    "vendor",
    "third_party",
    ".corpus",
    "data",
    ".hypothesis",
    "*.egg-info",
    "*.dist-info",
)
VENV_TOOLS = frozenset({"ruff", "ty", "vulture", "pytest"})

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
        "pytest.ini",
        "ruff.toml",
        ".ruff.toml",
        "setup.cfg",
        "setup.py",
        "uv.lock",
        "package-lock.json",
        "poetry.lock",
    }
)
MANIFEST_PATTERNS = (
    re.compile(r"^requirements.*\.txt$", re.IGNORECASE),
    re.compile(r"^docker-compose.*\.ya?ml$", re.IGNORECASE),
)
SECRET_NAME_RE = re.compile(
    r"(?:\.env(?:\.|$)|^id_rsa(?:$|[._-])|^id_ed25519(?:$|[._-])"
    r"|(?:^|[._-])(?:secrets?|credentials?|tokens?|private[_-]?key)(?:$|[._-]))",
    re.IGNORECASE,
)
SECRET_SUFFIXES = frozenset({".pem", ".key", ".p12", ".pfx", ".p8", ".jks", ".kdbx"})
ENV_TEMPLATE_SUFFIXES = (".example", ".sample", ".template")
ENV_TEMPLATE_PREFIX_RE = re.compile(r"\.env(?:\.|$)", re.IGNORECASE)

ALLOWED_FORMAL_ENGINES = frozenset({"quint", "z3", "lean", "tla"})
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
        ".jsonl",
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
        ".tla",
        ".rs",
        ".go",
        ".txt",
        ".cfg",
        ".ini",
    }
)
TEXT_CHECK_EXACT_NAMES = frozenset(
    {
        "Dockerfile",
        "Makefile",
        "LICENSE",
        ".gitattributes",
        ".gitignore",
        ".semgrepignore",
        ".cgcignore",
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
        ".tla",
    }
)
CONTROL_BYTES_RE = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]")
URL_CRED_RE = re.compile(r"(https?://)[^@\s/]+@", re.IGNORECASE)
PRECOMMIT_REPO_RE = re.compile(r"^\s*-\s*repo:\s*(\S+)")
PRECOMMIT_REV_RE = re.compile(r"^\s*rev:\s*([^\s#]+)")
PRECOMMIT_ID_RE = re.compile(r"^\s*-\s*id:\s*([^\s#]+)")
MAKE_TARGET_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)\s*:")
LOCK_KV_RE = re.compile(r'^(name|version)\s*=\s*"([^"]+)"')
CONCISE_DIAG_RE = re.compile(r"^(.+?):\d+(?::\d+)?:\s")
_REHAB_DIAG_PATTERNS: Dict[str, re.Pattern[str]] = {
    "ruff": re.compile(r"^.+?:\d+:\d+:\s+(?:C901|[A-Z]{1,4}\d{3,4}|invalid-syntax:)\s+.+$"),
    "ty": re.compile(r"^.+?:\d+:\d+:\s+(?:error|warning|info)\[[a-z0-9-]+\](?:\s+.+)?$"),
    "vulture": re.compile(
        r"^.+?:\d+:\s+(?:unused\s+\w+\s+'.+?'|unreachable\s+code\b.+?)(?:\s+\(\d+%\s+confidence\))?$"
    ),
}
PYTHON_EXE_RE = re.compile(r"^python(?:\d+(?:\.\d+)*)?(?:\.exe)?$", re.IGNORECASE)
PYTHON_ARG_TAKING_FLAGS = frozenset({"-W", "-X", "--check-hash-based-pycs"})
MODULE_PROBE_CODE = (
    "import importlib.util, sys; "
    "sys.exit(0 if all(importlib.util.find_spec(m) for m in sys.argv[1:]) else 1)"
)
LOCAL_PROBE_CLI_TOOLS = (
    "ruff",
    "ty",
    "vulture",
    "opengrep",
    "zizmor",
    "quint",
    "pytest",
    "uv",
    "agnix",
    "dcg",
    "betterleaks",
    "cgc",
    "ast-grep",
    "noodle",
)
TLA_ALLOWED_JAVA_MAIN_CLASSES = frozenset({"tlc2.TLC", "tla2sany.SANY"})
TLA_JAVA_CP_FLAGS = frozenset({"-cp", "-classpath", "--class-path"})
TLA_ALLOWED_JVM_MEM_RE = re.compile(r"^-Xm[xs]\d+[kKmMgG]?$|^-Xss\d+[kKmMgG]?$")
TLA_ALLOWED_JVM_FLAGS = frozenset(
    {
        "-XX:+UseParallelGC",
        "-XX:+UseG1GC",
        "-XX:+UseSerialGC",
        "-XX:+UseZGC",
        "-ea",
        "-enableassertions",
        "-da",
        "-disableassertions",
    }
)
TLC_ALLOWED_BOOL_FLAGS = frozenset(
    {"-deadlock", "-cleanup", "-nowarning", "-terse", "-continue", "-difftrace", "-tool", "-note", "-h", "-help"}
)
TLC_SCALAR_FLAG_RES = {
    "-workers": re.compile(r"^(?:auto|[1-9]\d{0,2})$"),
    "-depth": re.compile(r"^[1-9]\d{0,9}$"),
    "-maxsetsize": re.compile(r"^[1-9]\d{0,9}$"),
    "-dfid": re.compile(r"^[1-9]\d{0,9}$"),
    "-coverage": re.compile(r"^\d{1,6}$"),
    "-seed": re.compile(r"^-?\d{1,20}$"),
    "-fp": re.compile(r"^-?\d{1,20}$"),
    "-fpmem": re.compile(r"^(?:0?\.\d+|[1-9]\d*(?:\.\d+)?)$"),
    "-lncheck": re.compile(r"^(?:default|final)$"),
}
SANY_ALLOWED_BOOL_FLAGS = frozenset({"-d", "-s", "-error-codes"})
TLA_PYTHON_SAFE_FLAGS = frozenset({"-B", "-S", "-u", "-I", "-E"})
TLA_STATECHART_VIEW_EXTS = (".js", ".mjs", ".ts")
TLA_STATECHART_FLAG_EXTS = {
    "--config": (".cfg",),
    "--view": TLA_STATECHART_VIEW_EXTS,
    "--tla2tools": (".jar",),
}
TLC_VERSION_RE = re.compile(r"Version\s+[^\r\n]+")


def _is_secret_segment(part: str) -> bool:
    return bool(SECRET_NAME_RE.search(part))


def is_secret_path(path: Path) -> bool:
    """Return True if path or any segment matches a protected secret/key file."""
    if path.suffix.lower() in SECRET_SUFFIXES:
        return True
    return any(_is_secret_segment(part) for part in path.parts)


def is_env_template_path(path: Path) -> bool:
    """Return True for checked-in env template files outside secret directories."""
    name_low = path.name.lower()
    for suffix in ENV_TEMPLATE_SUFFIXES:
        if name_low.endswith(suffix):
            prefix = path.name[: len(path.name) - len(suffix)]
            if ENV_TEMPLATE_PREFIX_RE.search(prefix):
                return not any(_is_secret_segment(part) for part in path.parts[:-1])
            return False
    return False


def _is_within_root(path: Path, repo_root: Path) -> bool:
    """Return True if resolved path stays inside repo_root without symlink escape."""
    try:
        norm_root = os.path.normcase(os.path.realpath(repo_root))
        norm_target = os.path.normcase(os.path.realpath(path))
        return os.path.commonpath([norm_root, norm_target]) == norm_root
    except (OSError, ValueError):
        return False


def safe_read_bytes(path: Path, max_bytes: int = MAX_READ_BYTES) -> bytes:
    """Read up to max_bytes from path after refusing secret and env-template files."""
    if is_secret_path(path) or is_env_template_path(path):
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


def _is_skipped_dir(name: str) -> bool:
    return name in SKIP_DIRS or name.endswith(SKIP_DIR_SUFFIXES)


def _is_manifest_file(name: str) -> bool:
    if name in MANIFEST_EXACT_NAMES:
        return True
    return any(bool(pat.match(name)) for pat in MANIFEST_PATTERNS)


def _is_manifest_path(rel_path: Path) -> bool:
    if _is_manifest_file(rel_path.name):
        return True
    return rel_path.suffix.lower() == ".service" and "systemd" in {p.lower() for p in rel_path.parent.parts}


def _bounded_deps(deps: Sequence[str]) -> Dict[str, Any]:
    redacted = [_redact_url_creds(d) for d in deps]
    total = len(redacted)
    return {
        "deps": redacted[:MAX_DEPS_PER_MANIFEST],
        "deps_total": total,
        "deps_truncated": total > MAX_DEPS_PER_MANIFEST,
    }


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
        **_bounded_deps(deps),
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
        return {"kind": "node-package", "error": "non-object package.json", **_bounded_deps([])}
    scripts = data.get("scripts")
    engines = data.get("engines")
    deps = _collect_json_dep_sections(data)
    return {
        "kind": "node-package",
        "name": str(data.get("name", "")),
        "engines": engines if isinstance(engines, dict) else {},
        "scripts": sorted(str(k) for k in scripts.keys()) if isinstance(scripts, dict) else [],
        **_bounded_deps(deps),
    }


def _strip_pip_line(raw_line: str) -> Optional[str]:
    line = raw_line.split("#", 1)[0].strip()
    if not line or line == "\\" or line.startswith("-"):
        return None
    line = line.rstrip("\\").strip()
    line = re.split(r"\s+--", line, maxsplit=1)[0].strip()
    if not line or line.startswith("-"):
        return None
    return line


def _parse_requirements(path: Path) -> Dict[str, Any]:
    deps: List[str] = []
    for raw_line in safe_read_text(path).splitlines():
        cleaned = _strip_pip_line(raw_line)
        if cleaned:
            deps.append(cleaned)
    return {"kind": "python-requirements", **_bounded_deps(deps)}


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
    return {"kind": "pre-commit", **_bounded_deps(hooks)}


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
        **_bounded_deps(deps),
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
    return {"kind": "go-mod", "name": state["name"], "go": state["go"], **_bounded_deps(state["deps"])}


def _parse_container_or_build(path: Path) -> Dict[str, Any]:
    lines = safe_read_text(path).splitlines()
    name_low = path.name.lower()
    if name_low == "dockerfile":
        imgs = [ln.strip() for ln in lines if ln.strip().upper().startswith("FROM ")]
        return {"kind": "dockerfile", **_bounded_deps(imgs)}
    if name_low.startswith("docker-compose"):
        imgs = [ln.strip() for ln in lines if ln.lstrip().startswith("image:")]
        return {"kind": "docker-compose", **_bounded_deps(imgs)}
    if name_low == "makefile":
        targets = [m.group(1) for ln in lines for m in [MAKE_TARGET_RE.match(ln)] if m]
        return {"kind": "makefile", **_bounded_deps(targets)}
    cmake = [
        ln.strip()
        for ln in lines
        if ln.strip().startswith(("cmake_minimum_required", "project(", "find_package("))
    ]
    return {"kind": "cmake", **_bounded_deps(cmake)}


def _parse_pytest_ini(path: Path) -> Dict[str, Any]:
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read_string(safe_read_text(path))
    sec = cfg["pytest"] if "pytest" in cfg else (cfg["tool:pytest"] if "tool:pytest" in cfg else None)
    return {
        "kind": "pytest-ini",
        "minversion": sec.get("minversion", "") if sec else "",
        "testpaths": sec.get("testpaths", "") if sec else "",
        "sections": list(cfg.sections()),
        **_bounded_deps([]),
    }


def _parse_ruff_toml(path: Path) -> Dict[str, Any]:
    data = tomllib.loads(safe_read_text(path))
    return {
        "kind": "ruff-config",
        "target_version": str(data.get("target-version", "")),
        "line_length": data.get("line-length"),
        **_bounded_deps([]),
    }


def _parse_setup_cfg(path: Path) -> Dict[str, Any]:
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read_string(safe_read_text(path))
    name = cfg.get("metadata", "name", fallback="")
    py_req = cfg.get("options", "python_requires", fallback="")
    raw_req = cfg.get("options", "install_requires", fallback="")
    deps = [ln.strip() for ln in raw_req.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    return {"kind": "python-setup-cfg", "name": name, "requires_python": py_req, **_bounded_deps(deps)}


def _extract_setup_call(tree: ast.AST) -> Optional[ast.Call]:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if (isinstance(fn, ast.Name) and fn.id == "setup") or (
            isinstance(fn, ast.Attribute) and fn.attr == "setup"
        ):
            return node
    return None


def _extract_str_list(node: ast.AST) -> List[str]:
    if not isinstance(node, (ast.List, ast.Tuple)):
        return []
    return [elt.value for elt in node.elts if isinstance(elt, ast.Constant) and isinstance(elt.value, str)]


def _parse_setup_py(path: Path) -> Dict[str, Any]:
    tree = ast.parse(safe_read_text(path))
    call = _extract_setup_call(tree)
    name = ""
    deps: List[str] = []
    if call is not None:
        for kw in call.keywords:
            if kw.arg == "name" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                name = kw.value.value
            elif kw.arg == "install_requires":
                deps = _extract_str_list(kw.value)
    return {"kind": "python-setup", "name": name, **_bounded_deps(deps)}


def _flush_lock_pkg(pkg_name: str, pkg_ver: str, deps: List[str]) -> None:
    if pkg_name and pkg_ver:
        deps.append(f"{pkg_name}=={pkg_ver}")
    elif pkg_name:
        deps.append(pkg_name)


def _parse_toml_lockfile(path: Path, kind: str) -> Dict[str, Any]:
    deps: List[str] = []
    in_pkg = False
    pkg_name = ""
    pkg_ver = ""
    for raw_line in safe_read_text(path, max_bytes=MAX_LOCKFILE_BYTES).splitlines():
        stripped = raw_line.strip()
        if stripped == "[[package]]":
            _flush_lock_pkg(pkg_name, pkg_ver, deps)
            in_pkg, pkg_name, pkg_ver = True, "", ""
        elif stripped.startswith("["):
            _flush_lock_pkg(pkg_name, pkg_ver, deps)
            in_pkg, pkg_name, pkg_ver = False, "", ""
        elif in_pkg:
            m = LOCK_KV_RE.match(stripped)
            if m and m.group(1) == "name":
                pkg_name = m.group(2)
            elif m and m.group(1) == "version":
                pkg_ver = m.group(2)
    _flush_lock_pkg(pkg_name, pkg_ver, deps)
    return {"kind": kind, **_bounded_deps(deps)}


def _npm_v3_deps(packages: Mapping[str, Any]) -> List[str]:
    deps: List[str] = []
    for pkg_key, meta in packages.items():
        if not isinstance(pkg_key, str) or not pkg_key or not isinstance(meta, dict):
            continue
        pkg_name = pkg_key.rsplit("node_modules/", 1)[-1]
        if not pkg_name:
            continue
        ver = str(meta.get("version", ""))
        deps.append(f"{pkg_name}@{ver}" if ver else pkg_name)
    return sorted(set(deps))


def _npm_legacy_deps(legacy: Mapping[str, Any]) -> List[str]:
    deps: List[str] = []
    for pkg_name, meta in legacy.items():
        ver = str(meta.get("version", "")) if isinstance(meta, dict) else ""
        deps.append(f"{pkg_name}@{ver}" if ver else str(pkg_name))
    return sorted(set(deps))


def _extract_npm_lock_deps(data: Mapping[str, Any]) -> List[str]:
    packages = data.get("packages")
    if isinstance(packages, dict):
        return _npm_v3_deps(packages)
    legacy = data.get("dependencies")
    if isinstance(legacy, dict):
        return _npm_legacy_deps(legacy)
    return []


def _parse_package_lock_json(path: Path) -> Dict[str, Any]:
    data = json.loads(safe_read_text(path, max_bytes=MAX_LOCKFILE_BYTES))
    if not isinstance(data, dict):
        return {"kind": "npm-lock", "error": "non-object package-lock.json", **_bounded_deps([])}
    return {
        "kind": "npm-lock",
        "name": str(data.get("name", "")),
        "lockfile_version": data.get("lockfileVersion"),
        **_bounded_deps(_extract_npm_lock_deps(data)),
    }


def _parse_systemd_service(path: Path) -> Dict[str, Any]:
    info: Dict[str, str] = {"description": "", "type": "", "restart": "", "exec_bin": ""}
    for raw_line in safe_read_text(path).splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", ";", "[")) or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key_low = key.strip().lower()
        val_clean = val.strip()
        if key_low in ("description", "type", "restart"):
            info[key_low] = val_clean
        elif key_low == "execstart" and val_clean:
            first_tok = val_clean.lstrip("-@:+!").split(None, 1)[0]
            info["exec_bin"] = Path(first_tok).name
    return {"kind": "systemd-service", **info, **_bounded_deps([])}


EXACT_MANIFEST_PARSERS = {
    "pyproject.toml": _parse_pyproject,
    "package.json": _parse_package_json,
    ".pre-commit-config.yaml": _parse_pre_commit,
    "Cargo.toml": _parse_cargo_toml,
    "go.mod": _parse_go_mod,
    "pytest.ini": _parse_pytest_ini,
    "ruff.toml": _parse_ruff_toml,
    ".ruff.toml": _parse_ruff_toml,
    "setup.cfg": _parse_setup_cfg,
    "setup.py": _parse_setup_py,
    "package-lock.json": _parse_package_lock_json,
}


def _parse_manifest_file(path: Path) -> Dict[str, Any]:
    name = path.name
    name_low = name.lower()
    try:
        if name == "uv.lock":
            return _parse_toml_lockfile(path, "uv-lock")
        if name == "poetry.lock":
            return _parse_toml_lockfile(path, "poetry-lock")
        if name_low.endswith(".service"):
            return _parse_systemd_service(path)
        parser = EXACT_MANIFEST_PARSERS.get(name)
        if parser is not None:
            return parser(path)
        if name_low.startswith("requirements"):
            return _parse_requirements(path)
        return _parse_container_or_build(path)
    except (
        OSError,
        ValueError,
        SyntaxError,
        UnicodeDecodeError,
        configparser.Error,
        tomllib.TOMLDecodeError,
    ) as exc:
        return {"kind": "unparsed", "error": str(exc), **_bounded_deps([])}


def _keep_walk_dir(name: str) -> bool:
    return not _is_skipped_dir(name) and not is_secret_path(Path(name))


def _prune_walk_dirnames(
    dirnames: List[str], depth: int, max_depth: int, in_vendor: bool, include_vendor: bool
) -> int:
    if depth >= max_depth or (in_vendor and not include_vendor and depth >= min(max_depth, 3)):
        dirnames[:] = []
        return 0
    kept: List[str] = []
    secret_dirs = 0
    for d in sorted(dirnames):
        if d in VENDOR_DIRS:
            kept.append(d)
        elif _is_skipped_dir(d):
            continue
        elif is_secret_path(Path(d)):
            secret_dirs += 1
        else:
            kept.append(d)
    dirnames[:] = kept
    return secret_dirs


def _classify_walk_file(
    fp: Path, repo_root: Path, in_vendor: bool, include_vendor: bool, state: Dict[str, Any]
) -> None:
    rel = fp.relative_to(repo_root)
    if is_env_template_path(rel):
        state["env_templates"] += 1
        return
    if is_secret_path(rel):
        state["secrets"] += 1
        return
    if not _is_manifest_path(rel) or not _is_within_root(fp, repo_root):
        return
    if in_vendor and not include_vendor:
        state["vendored_manifests"].append(rel.as_posix())
    else:
        state["manifest_paths"].append(fp)


def _walk_repo_for_inventory(
    repo_root: Path, max_depth: int = DEFAULT_INVENTORY_MAX_DEPTH, include_vendor: bool = False
) -> Dict[str, Any]:
    """Find manifests up to max_depth while tracking secrets, env templates, and vendor paths."""
    state: Dict[str, Any] = {
        "manifest_paths": [],
        "vendored_manifests": [],
        "secrets": 0,
        "env_templates": 0,
        "secret_dirs": 0,
    }
    for dirpath, dirnames, filenames in os.walk(repo_root, topdown=True, followlinks=False):
        rel_dir = Path(dirpath).relative_to(repo_root)
        depth = 0 if str(rel_dir) == "." else len(rel_dir.parts)
        in_vendor = any(p in VENDOR_DIRS for p in rel_dir.parts)
        state["secret_dirs"] += _prune_walk_dirnames(dirnames, depth, max_depth, in_vendor, include_vendor)
        for fname in sorted(filenames):
            _classify_walk_file(Path(dirpath) / fname, repo_root, in_vendor, include_vendor, state)
    return {
        "manifest_paths": state["manifest_paths"],
        "vendored_manifests": sorted(state["vendored_manifests"])[:MAX_VENDORED_MANIFESTS],
        "skipped_secret_count": state["secrets"],
        "skipped_env_template_count": state["env_templates"],
        "skipped_secret_dirs": state["secret_dirs"],
    }


def _is_safe_top_entry(entry: Path, repo_root: Path) -> bool:
    if _is_skipped_dir(entry.name) or is_secret_path(Path(entry.name)):
        return False
    return _is_within_root(entry, repo_root)


def _git_ignored_paths(repo_root: Path, rel_paths: Sequence[str], timeout_sec: int = 10) -> Set[str]:
    if not rel_paths or shutil.which("git") is None:
        return set()
    payload = ("\x00".join(rel_paths) + "\x00").encode("utf-8")
    try:
        proc = subprocess.run(
            [
                "git",
                "--no-pager",
                "-c",
                "safe.directory=*",
                "-c",
                "core.quotepath=false",
                "check-ignore",
                "-z",
                "--stdin",
            ],
            shell=False,
            cwd=str(repo_root),
            env=_readonly_env(),
            input=payload,
            capture_output=True,
            text=False,
            timeout=min(timeout_sec, 10),
        )
    except (OSError, subprocess.TimeoutExpired):
        return set()
    if proc.returncode != 0:
        return set()
    return {_norm_rel(tok) for tok in proc.stdout.decode("utf-8", errors="replace").split("\x00") if tok}


def _collect_named_scripts_dir(repo_root: Path, rel_dir: str) -> List[str]:
    target_dir = repo_root / rel_dir
    if not target_dir.is_dir() or not _is_within_root(target_dir, repo_root):
        return []
    out: List[str] = []
    for item in sorted(target_dir.iterdir(), key=lambda p: p.name):
        rel = f"{rel_dir}/{item.name}"
        if (
            item.is_file()
            and item.suffix.lower() in SCRIPT_EXTS
            and not is_secret_path(Path(rel))
            and _is_within_root(item, repo_root)
        ):
            out.append(rel)
    return out


def _collect_top_level_entries(repo_root: Path) -> Tuple[List[str], List[str], List[str]]:
    dirs: List[str] = []
    raw_scripts: List[str] = []
    raw_root_files: List[str] = []
    for entry in sorted(repo_root.iterdir(), key=lambda p: p.name):
        if not _is_safe_top_entry(entry, repo_root):
            continue
        if entry.is_dir():
            dirs.append(entry.name)
        elif entry.is_file() and not _is_manifest_file(entry.name):
            if entry.suffix.lower() in SCRIPT_EXTS:
                raw_scripts.append(entry.name)
            else:
                raw_root_files.append(entry.name)
    raw_scripts.extend(_collect_named_scripts_dir(repo_root, "scripts"))
    raw_scripts.extend(_collect_named_scripts_dir(repo_root, ".agents/scripts"))
    ignored = _git_ignored_paths(repo_root, raw_scripts + raw_root_files)
    scripts = [p for p in raw_scripts if _norm_rel(p) not in ignored]
    root_files = [p for p in raw_root_files if _norm_rel(p) not in ignored]
    return dirs, scripts, root_files


def _probe_z3_tool(repo_root: Path, timeout_sec: int) -> Dict[str, Any]:
    code = "import importlib.metadata, z3; print(importlib.metadata.version('z3-solver'))"
    res = _run_readonly_cmd(
        ["python", "-B", "-c", code],
        repo_root,
        min(timeout_sec, 10),
        required_modules=("z3",),
    )
    if res["status"] != "passed":
        res = _run_readonly_cmd(
            ["python", "-B", "-c", "import z3; print(z3.get_version_string())"],
            repo_root,
            min(timeout_sec, 10),
            required_modules=("z3",),
        )
    py_path = res["command"][0] if res["command"] else None
    if res["status"] == "passed":
        ver = next((ln.strip() for ln in res["stdout"].splitlines() if ln.strip()), "")
        return {"status": "available", "version": ver, "python": py_path}
    return {"status": "unavailable", "version": "", "python": py_path}


def _probe_one_cli_tool(name: str, repo_root: Path, timeout_sec: int) -> Dict[str, Any]:
    res = _run_readonly_cmd([name, "--version"], repo_root, min(timeout_sec, 10))
    if name == "pytest" and res["status"] == "unavailable":
        res = _run_readonly_cmd(
            ["python", "-B", "-m", "pytest", "--version"],
            repo_root,
            min(timeout_sec, 10),
            required_modules=("pytest",),
        )
    passed = res["status"] == "passed"
    raw_out = res["stdout"] or res["stderr"]
    ver = next((ln.strip() for ln in raw_out.splitlines() if ln.strip()), "") if passed else ""
    cmd = res["command"]
    return {
        "status": "available" if passed else res["status"],
        "version": ver,
        "path": cmd[0] if passed and cmd else None,
    }


def _resolve_tla_jar_env() -> Optional[str]:
    raw = os.environ.get("TLA2TOOLS", "").strip()
    if not raw:
        return None
    jar_path = Path(raw)
    if is_secret_path(jar_path) or is_env_template_path(jar_path):
        return None
    return raw if jar_path.is_file() else None


def _resolve_java_bin(head: str) -> str:
    if Path(head).name.lower() in {"java", "java.exe"}:
        java_env = os.environ.get("JAVA", "").strip()
        if java_env and not is_secret_path(Path(java_env)) and not is_env_template_path(Path(java_env)):
            return java_env
    return head


def _inspect_tla_jar_env() -> Tuple[str, bool, bool]:
    raw_jar = os.environ.get("TLA2TOOLS", "").strip()
    if not raw_jar:
        return "", False, False
    jar_path = Path(raw_jar)
    if is_secret_path(jar_path) or is_env_template_path(jar_path):
        return "", True, False
    return raw_jar, False, jar_path.is_file()


def _probe_java_runtime(repo_root: Path, timeout_sec: int) -> Tuple[bool, str, Optional[str], str]:
    java_exe = _resolve_java_bin("java")
    java_res = _run_readonly_cmd([java_exe, "-version"], repo_root, min(timeout_sec, 10))
    if java_res["status"] != "passed":
        return False, "", None, java_exe
    java_out = java_res["stderr"] or java_res["stdout"]
    ver = next((ln.strip() for ln in java_out.splitlines() if ln.strip()), "")
    cmd = java_res["command"]
    return True, ver, (cmd[0] if cmd else None), java_exe


def _probe_tlc_version(java_exe: str, raw_jar: str, repo_root: Path, timeout_sec: int) -> str:
    res = _run_readonly_cmd([java_exe, "-cp", raw_jar, "tlc2.TLC", "-h"], repo_root, min(timeout_sec, 10))
    if res["returncode"] not in (0, 1):
        return ""
    match = TLC_VERSION_RE.search(f"{res['stdout']}\n{res['stderr']}")
    return match.group(0).strip() if match else ""


def _probe_tla2tools_tool(repo_root: Path, timeout_sec: int) -> Dict[str, Any]:
    raw_jar, jar_secret, jar_exists = _inspect_tla_jar_env()
    java_ok, java_ver, java_path, java_exe = _probe_java_runtime(repo_root, timeout_sec)
    tlc_ver = _probe_tlc_version(java_exe, raw_jar, repo_root, timeout_sec) if (java_ok and jar_exists) else ""
    status = "refused_secret" if jar_secret else ("available" if (java_ok and jar_exists) else "unavailable")
    return {
        "status": status,
        "version": tlc_ver or java_ver,
        "path": raw_jar if jar_exists else None,
        "java_available": java_ok,
        "java_version": java_ver,
        "java_path": java_path,
        "tla2tools_exists": jar_exists,
    }


def probe_local_tools(repo_root: Path, timeout_sec: int = 10) -> Dict[str, Any]:
    """Probe installed local tooling versions read-only without mutating the repo."""
    tools = {name: _probe_one_cli_tool(name, repo_root, timeout_sec) for name in LOCAL_PROBE_CLI_TOOLS}
    tools["z3"] = _probe_z3_tool(repo_root, timeout_sec)
    tools["tla2tools"] = _probe_tla2tools_tool(repo_root, timeout_sec)
    return tools


def collect_inventory(
    repo_path: Path,
    max_depth: int = DEFAULT_INVENTORY_MAX_DEPTH,
    include_vendor: bool = False,
    include_local_tools: bool = False,
) -> Dict[str, Any]:
    """Collect read-only manifest, dependency, and structure inventory for one repo."""
    if not repo_path.is_dir():
        return {"repo": str(repo_path), "status": "error", "error": "Repository directory does not exist"}
    repo_root = repo_path.resolve()
    walk = _walk_repo_for_inventory(repo_root, max_depth=max(0, max_depth), include_vendor=include_vendor)
    manifests = []
    for mp in walk["manifest_paths"]:
        parsed = _parse_manifest_file(mp)
        parsed["path"] = mp.relative_to(repo_root).as_posix()
        manifests.append(parsed)
    dirs, scripts, root_files = _collect_top_level_entries(repo_root)
    scripts_total = len(scripts)
    report: Dict[str, Any] = {
        "repo": str(repo_root),
        "status": "ok",
        "manifests": manifests,
        "vendored_manifests": walk["vendored_manifests"],
        "top_level_dirs": dirs,
        "top_level_scripts": scripts[:MAX_SCRIPTS_LISTED],
        "scripts_total": scripts_total,
        "scripts_truncated": scripts_total > MAX_SCRIPTS_LISTED,
        "root_files": root_files[:MAX_SCRIPTS_LISTED],
        "has_formal_manifest": (repo_root / "formal" / "manifest.json").is_file(),
        "skipped_secret_count": walk["skipped_secret_count"],
        "skipped_env_template_count": walk["skipped_env_template_count"],
        "skipped_secret_dirs": walk["skipped_secret_dirs"],
    }
    if include_local_tools:
        report["local_tools"] = probe_local_tools(repo_root)
    return report


def _readonly_env() -> Dict[str, str]:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _dedupe_exe_paths(raw: Sequence[str]) -> List[str]:
    seen: Set[str] = set()
    unique: List[str] = []
    for exe in raw:
        try:
            key = os.path.normcase(os.path.realpath(exe))
        except OSError:
            key = os.path.normcase(exe)
        if key not in seen:
            seen.add(key)
            unique.append(exe)
    return unique


def _python_candidates(repo_root: Path) -> List[str]:
    raw: List[str] = []
    for venv_dir in (".venv", "venv"):
        for candidate in (
            repo_root / venv_dir / "Scripts" / "python.exe",
            repo_root / venv_dir / "bin" / "python",
        ):
            if candidate.is_file():
                raw.append(str(candidate))
    if sys.executable:
        raw.append(sys.executable)
    for cmd_name in ("python", "python3"):
        if found := shutil.which(cmd_name):
            raw.append(found)
    return _dedupe_exe_paths(raw)


def _python_has_modules(python_exe: str, modules: Sequence[str], timeout_sec: int = 10) -> bool:
    top_mods = [m.split(".", 1)[0] for m in modules if m]
    if not top_mods:
        return True
    try:
        # Never pass -S here: site-packages must remain enabled to detect installed modules.
        proc = subprocess.run(
            [python_exe, "-B", "-c", MODULE_PROBE_CODE, *top_mods],
            shell=False,
            env=_readonly_env(),
            capture_output=True,
            text=True,
            timeout=min(timeout_sec, 10),
        )
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _resolve_python(repo_root: Path, required_modules: Sequence[str] = ()) -> str:
    candidates = _python_candidates(repo_root)
    if not candidates:
        return sys.executable
    if not required_modules:
        return candidates[0]
    for cand in candidates:
        if _python_has_modules(cand, required_modules):
            return cand
    return candidates[0]


def _resolve_venv_tool(tool_name: str, repo_root: Path) -> Optional[str]:
    if "/" in tool_name or "\\" in tool_name:
        return None
    base = Path(tool_name).stem.lower()
    if base not in VENV_TOOLS:
        return None
    for venv_dir in (".venv", "venv"):
        for sub_dir, suffix in (("Scripts", ".exe"), ("Scripts", ".cmd"), ("Scripts", ""), ("bin", "")):
            cand = repo_root / venv_dir / sub_dir / f"{base}{suffix}"
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
    return None


def _is_dont_write_bytecode_flag(tok: str) -> bool:
    return tok == "-B" or (not tok.startswith("--") and "B" in tok[1:])


def _inspect_python_args(args: Sequence[str]) -> Tuple[bool, Optional[str]]:
    has_b = False
    idx = 0
    while idx < len(args):
        tok = args[idx]
        if tok == "-m":
            mod = args[idx + 1].split(".", 1)[0] if idx + 1 < len(args) else None
            return has_b, mod
        if tok in ("-c", "-", "--") or not tok.startswith("-"):
            return has_b, None
        if _is_dont_write_bytecode_flag(tok):
            has_b = True
        idx += 2 if tok in PYTHON_ARG_TAKING_FLAGS else 1
    return has_b, None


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


def _prepare_python_argv(
    cmd: List[str], repo_root: Path, required_modules: Sequence[str]
) -> List[str]:
    has_b, invoked_mod = _inspect_python_args(cmd[1:])
    mods = tuple(dict.fromkeys(([invoked_mod] if invoked_mod else []) + list(required_modules)))
    is_explicit_path = "/" in cmd[0] or "\\" in cmd[0]
    py_exe = cmd[0] if is_explicit_path else _resolve_python(repo_root, mods)
    rest = list(cmd[1:]) if has_b else ["-B"] + list(cmd[1:])
    return [py_exe] + _inject_pytest_nocache(rest)


def _prepare_pytest_argv(
    cmd: List[str], repo_root: Path, required_modules: Sequence[str]
) -> Tuple[Optional[List[str]], Optional[str]]:
    if required_modules:
        mods = tuple(dict.fromkeys(["pytest", *required_modules]))
        py_exe = _resolve_python(repo_root, mods)
        tail = cmd[1:] if "no:cacheprovider" in cmd else ["-p", "no:cacheprovider"] + cmd[1:]
        return [py_exe, "-B", "-m", "pytest"] + tail, None
    resolved = _resolve_venv_tool(cmd[0], repo_root) or shutil.which(cmd[0])
    if resolved is None:
        return None, f"Executable not found: {cmd[0]}"
    tail = cmd[1:] if "no:cacheprovider" in cmd else ["-p", "no:cacheprovider"] + cmd[1:]
    return [resolved] + tail, None


def _prepare_argv(
    argv: Sequence[str], repo_root: Path, required_modules: Sequence[str] = ()
) -> Tuple[Optional[List[str]], Optional[str]]:
    if not argv:
        return None, "Empty command"
    cmd = list(argv)
    head_name = Path(cmd[0]).name.lower()
    if PYTHON_EXE_RE.match(head_name):
        return _prepare_python_argv(cmd, repo_root, required_modules), None
    if head_name in ("pytest", "pytest.exe"):
        return _prepare_pytest_argv(cmd, repo_root, required_modules)
    resolved = _resolve_venv_tool(cmd[0], repo_root) or shutil.which(cmd[0])
    if resolved is None:
        return None, f"Executable not found: {cmd[0]}"
    return [resolved] + cmd[1:], None


def _truncate_text(text: str) -> str:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    omitted = len(text) - TRUNCATE_HEAD_CHARS - TRUNCATE_TAIL_CHARS
    return f"{text[:TRUNCATE_HEAD_CHARS]}\n...[truncated {omitted} chars]...\n{text[-TRUNCATE_TAIL_CHARS:]}"


def _maybe_truncate(text: str, truncate: bool) -> str:
    return _truncate_text(text) if truncate else text


def _run_readonly_cmd(
    argv: Sequence[str],
    repo_root: Path,
    timeout_sec: int,
    truncate: bool = True,
    required_modules: Sequence[str] = (),
) -> Dict[str, Any]:
    try:
        prepared, err = _prepare_argv(argv, repo_root, required_modules=required_modules)
    except OSError as exc:
        return {"status": "error", "returncode": None, "command": list(argv), "stdout": "", "stderr": str(exc)}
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


def _git_lines(
    repo_root: Path, git_args: Sequence[str], timeout_sec: int, refresh_index: bool = False
) -> Tuple[int, List[str]]:
    cmd = ["git", "--no-optional-locks", "--no-pager", "-c", "safe.directory=*", "-c", "core.quotepath=false"]
    if not refresh_index:
        cmd.extend(["-c", "diff.autoRefreshIndex=false"])
    res = _run_readonly_cmd(
        cmd + list(git_args),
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
    if any(_is_skipped_dir(p) for p in parts):
        return False
    return not is_secret_path(Path(rel))


def _check_commit_cap_hit(repo_root: Path, since_days: int, last_commits: int, timeout_sec: int) -> bool:
    if last_commits <= 0:
        return False
    rc, count_lines = _git_lines(
        repo_root,
        ["rev-list", "--count", f"--since={since_days} days ago", f"--max-count={last_commits + 1}", "HEAD"],
        timeout_sec,
    )
    if rc != 0 or not count_lines:
        return False
    try:
        return int(count_lines[0]) > last_commits
    except ValueError:
        return False


def collect_git_diff_info(
    repo_root: Path, since_days: int, last_commits: int, timeout_sec: int
) -> Dict[str, Any]:
    """Collect changed files, deleted files, and commit-cap status using read-only git."""
    rc, inside = _git_lines(repo_root, ["rev-parse", "--is-inside-work-tree"], timeout_sec)
    if rc != 0 or inside != ["true"]:
        return {"git_status": "not_git_repo", "changed_files": [], "deleted_files": [], "commit_cap_hit": False}
    since_arg = f"--since={since_days} days ago"
    _, log_files = _git_lines(repo_root, ["log", since_arg, "-n", str(last_commits), "--name-only", "--pretty=format:"], timeout_sec)
    _, wt_files = _git_lines(repo_root, ["diff", "--name-only", "HEAD"], timeout_sec)
    _, untracked = _git_lines(repo_root, ["ls-files", "--others", "--exclude-standard"], timeout_sec)
    _, del_wt = _git_lines(repo_root, ["diff", "--name-only", "--diff-filter=D", "HEAD"], timeout_sec)
    _, del_log = _git_lines(
        repo_root,
        ["log", since_arg, "-n", str(last_commits), "--diff-filter=D", "--name-only", "--pretty=format:"],
        timeout_sec,
    )
    deleted_set = {
        rel for rel in (del_wt + del_log) if _keep_changed_rel(rel) and not (repo_root / rel).exists()
    }
    changed_set = {
        rel for rel in (log_files + wt_files + untracked) if _keep_changed_rel(rel) and rel not in deleted_set
    }
    return {
        "git_status": "ok",
        "changed_files": sorted(changed_set),
        "deleted_files": sorted(deleted_set),
        "commit_cap_hit": _check_commit_cap_hit(repo_root, since_days, last_commits, timeout_sec),
    }


def collect_changed_files(
    repo_root: Path, since_days: int, last_commits: int, timeout_sec: int
) -> Tuple[str, List[str]]:
    """Collect changed repo-relative paths using read-only git commands."""
    info = collect_git_diff_info(repo_root, since_days, last_commits, timeout_sec)
    return str(info["git_status"]), list(info["changed_files"])


def _dir_has_code(dir_path: Path) -> bool:
    for _, dirnames, filenames in os.walk(dir_path, topdown=True, followlinks=False):
        dirnames[:] = [d for d in dirnames if _keep_walk_dir(d)]
        for fname in filenames:
            if Path(fname).suffix.lower() in CODE_EXTS:
                return True
    return False


def _classify_rotation_dir(
    entry: Path, repo_root: Path, all_dirs: List[str], code_dirs: List[str]
) -> None:
    if not entry.is_dir() or not _is_safe_top_entry(entry, repo_root):
        return
    if entry.name.startswith("."):
        if entry.name not in ROTATION_EXCLUDED_DOT_DIRS and _dir_has_code(entry):
            code_dirs.append(entry.name)
        return
    all_dirs.append(entry.name)
    if _dir_has_code(entry):
        code_dirs.append(entry.name)


def select_rotating_subsystem(repo_root: Path, iso_week: Optional[int] = None) -> Dict[str, Any]:
    """Deterministically pick 1 top-level code directory (including harness dot-dirs) by ISO week."""
    all_dirs: List[str] = []
    code_dirs: List[str] = []
    for entry in sorted(repo_root.iterdir(), key=lambda p: p.name):
        _classify_rotation_dir(entry, repo_root, all_dirs, code_dirs)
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


def _scan_text_chunk(
    chunk: bytes, decoder: codecs.IncrementalDecoder, check_cr: bool, flags: Dict[str, bool]
) -> None:
    if check_cr and not flags["cr"] and b"\r" in chunk:
        flags["cr"] = True
    if not flags["ctrl"] and CONTROL_BYTES_RE.search(chunk):
        flags["ctrl"] = True
    if not flags["utf8"]:
        try:
            decoder.decode(chunk, final=False)
        except UnicodeDecodeError:
            flags["utf8"] = True


def _format_encoding_issues(flags: Mapping[str, bool]) -> List[str]:
    ordered = (("bom", "utf8_bom"), ("cr", "crlf_or_cr"), ("ctrl", "control_bytes"), ("utf8", "invalid_utf8"))
    return [label for key, label in ordered if flags[key]]


def _finalize_utf8_stream(
    decoder: codecs.IncrementalDecoder, hit_cap: bool, flags: Dict[str, bool]
) -> None:
    if hit_cap or flags["utf8"]:
        return
    try:
        decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        flags["utf8"] = True


def _stream_inspect_text_file(
    path: Path, check_cr: bool = True, max_bytes: int = MAX_ENCODING_CHECK_BYTES
) -> List[str]:
    if is_secret_path(path) or is_env_template_path(path):
        raise PermissionError(f"Refused to read protected secret file: {path}")
    decoder = codecs.getincrementaldecoder("utf-8")()
    flags = {"bom": False, "cr": False, "ctrl": False, "utf8": False}
    read_total = 0
    hit_cap = False
    with path.open("rb") as handle:
        while read_total < max_bytes:
            chunk = handle.read(min(ENCODING_CHUNK_BYTES, max_bytes - read_total))
            if not chunk:
                break
            flags["bom"] = flags["bom"] or (read_total == 0 and chunk.startswith(b"\xef\xbb\xbf"))
            read_total += len(chunk)
            _scan_text_chunk(chunk, decoder, check_cr, flags)
        else:
            hit_cap = bool(handle.read(1))
    _finalize_utf8_stream(decoder, hit_cap, flags)
    return _format_encoding_issues(flags)


def _is_checkable_text_file(repo_root: Path, rel: str) -> bool:
    fp = repo_root / rel
    if is_secret_path(Path(rel)) or not fp.is_file():
        return False
    is_text_name = fp.suffix.lower() in TEXT_CHECK_EXTS or fp.name in TEXT_CHECK_EXACT_NAMES
    return is_text_name and _is_within_root(fp, repo_root)


def _git_eol_attrs(repo_root: Path, rel_paths: Sequence[str], timeout_sec: int) -> Dict[str, str]:
    if not rel_paths or shutil.which("git") is None:
        return {}
    payload = ("\x00".join(rel_paths) + "\x00").encode("utf-8")
    try:
        proc = subprocess.run(
            [
                "git",
                "--no-pager",
                "-c",
                "safe.directory=*",
                "-c",
                "core.quotepath=false",
                "check-attr",
                "-z",
                "eol",
                "--stdin",
            ],
            shell=False,
            cwd=str(repo_root),
            env=_readonly_env(),
            input=payload,
            capture_output=True,
            text=False,
            timeout=min(timeout_sec, 15),
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if proc.returncode != 0:
        return {}
    tokens = proc.stdout.decode("utf-8", errors="replace").split("\x00")
    return {
        _norm_rel(tokens[idx]): tokens[idx + 2].lower()
        for idx in range(0, len(tokens) - 2, 3)
        if tokens[idx]
    }


def _git_index_blob_has_cr(repo_root: Path, rel: str, timeout_sec: int) -> Optional[bool]:
    if shutil.which("git") is None:
        return None
    try:
        proc = subprocess.run(
            ["git", "--no-pager", "-c", "safe.directory=*", "show", f":{rel}"],
            shell=False,
            cwd=str(repo_root),
            env=_readonly_env(),
            capture_output=True,
            text=False,
            timeout=min(timeout_sec, 10),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return b"\r" in proc.stdout if proc.returncode == 0 else None


def _git_encoding_context(
    repo_root: Path, checkable: Sequence[str], timeout_sec: int
) -> Dict[str, Any]:
    rc, inside = _git_lines(repo_root, ["rev-parse", "--is-inside-work-tree"], timeout_sec)
    if rc != 0 or inside != ["true"]:
        return {"autocrlf_true": False, "eol_attrs": {}, "dirty_or_untracked": set()}
    _, cfg_lines = _git_lines(repo_root, ["config", "--get", "core.autocrlf"], timeout_sec)
    autocrlf_true = bool(cfg_lines and cfg_lines[0].lower() == "true")
    eol_attrs = _git_eol_attrs(repo_root, checkable, timeout_sec)
    dirty_or_untracked: Set[str] = set()
    if autocrlf_true:
        _, wt_dirty = _git_lines(repo_root, ["diff", "--name-only"], timeout_sec, refresh_index=True)
        _, untracked = _git_lines(repo_root, ["ls-files", "--others", "--exclude-standard"], timeout_sec)
        dirty_or_untracked.update(wt_dirty)
        dirty_or_untracked.update(untracked)
    return {
        "autocrlf_true": autocrlf_true,
        "eol_attrs": eol_attrs,
        "dirty_or_untracked": dirty_or_untracked,
    }


def _inspect_repo_file_encoding(
    repo_root: Path, rel: str, ctx: Mapping[str, Any], timeout_sec: int
) -> List[str]:
    fp = repo_root / rel
    if ctx["eol_attrs"].get(rel, "") == "crlf":
        return _stream_inspect_text_file(fp, check_cr=False)
    if ctx["autocrlf_true"] and rel not in ctx["dirty_or_untracked"]:
        blob_cr = _git_index_blob_has_cr(repo_root, rel, timeout_sec)
        if blob_cr is None:
            return _stream_inspect_text_file(fp, check_cr=True)
        issues = _stream_inspect_text_file(fp, check_cr=False)
        if blob_cr and "crlf_or_cr" not in issues:
            issues.append("crlf_or_cr")
        return issues
    return _stream_inspect_text_file(fp, check_cr=True)


def check_changed_files_encoding(
    repo_root: Path, changed_files: Sequence[str], timeout_sec: int = 30
) -> Dict[str, Any]:
    """Verify UTF-8 no-BOM LF hygiene on existing non-secret changed text files."""
    checkable = [rel for rel in changed_files if _is_checkable_text_file(repo_root, rel)]
    ctx = _git_encoding_context(repo_root, checkable, timeout_sec)
    violations: List[Dict[str, Any]] = []
    for rel in checkable:
        try:
            issues = _inspect_repo_file_encoding(repo_root, rel, ctx, timeout_sec)
        except (OSError, PermissionError) as exc:
            issues = [f"read_error:{exc}"]
        if issues:
            violations.append({"path": rel, "issues": issues})
    return {
        "status": "failed" if violations else "passed",
        "checked_files": len(checkable),
        "violations": violations,
    }


def _vulture_excludes_for_repo(repo_root: Path) -> str:
    root_posix = repo_root.as_posix().rstrip("/")
    patterns: List[str] = []
    for entry in sorted(SKIP_DIRS) + list(SKIP_DIR_SUFFIXES):
        pat = f"*{entry}" if entry.endswith("-info") else entry
        patterns.append(f"{root_posix}/{pat}/*")
        patterns.append(f"{root_posix}/*/{pat}/*")
    return ",".join(patterns)


def _relativize_diag_path(raw_path: str, repo_root: Path) -> str:
    cleaned = raw_path.strip()
    p = Path(cleaned)
    if p.is_absolute():
        try:
            return _norm_rel(p.resolve().relative_to(repo_root).as_posix())
        except ValueError:
            pass
    return _norm_rel(cleaned)


def _summarize_concise_diagnostics(
    res: Dict[str, Any], repo_root: Path, changed_files: Sequence[str]
) -> Dict[str, Any]:
    changed_py = {_norm_rel(p) for p in changed_files if p.endswith(".py")}
    if res["status"] not in ("passed", "failed"):
        return {
            **res,
            "stdout": _truncate_text(res["stdout"]),
            "stderr": _truncate_text(res["stderr"]),
            "total_findings": 0,
            "changed_files_findings_count": 0,
            "changed_files_findings": [],
            "changed_files_status": res["status"],
        }
    total_findings = 0
    changed_lines: List[str] = []
    for line in res["stdout"].splitlines():
        m = CONCISE_DIAG_RE.match(line)
        if not m:
            continue
        total_findings += 1
        if _relativize_diag_path(m.group(1), repo_root) in changed_py:
            changed_lines.append(line)
    changed_status = "skipped" if not changed_py else ("failed" if changed_lines else "passed")
    return {
        **res,
        "stdout": _truncate_text(res["stdout"]),
        "stderr": _truncate_text(res["stderr"]),
        "total_findings": total_findings,
        "changed_files_findings_count": len(changed_lines),
        "changed_files_findings": changed_lines[:MAX_CHANGED_FINDINGS],
        "changed_files_status": changed_status,
    }


def _compact_opengrep_item(item: Any) -> Dict[str, Any]:
    if not isinstance(item, dict):
        return {"raw": _truncate_text(str(item))}
    extra = item.get("extra") if isinstance(item.get("extra"), dict) else {}
    start = item.get("start") if isinstance(item.get("start"), dict) else {}
    return {
        "check_id": str(item.get("check_id", "")),
        "path": _norm_rel(str(item.get("path", ""))),
        "line": start.get("line"),
        "severity": str(extra.get("severity", "")),
        "message": str(extra.get("message", ""))[:200],
    }


def _parse_opengrep_json(raw_stdout: str) -> Tuple[Optional[Mapping[str, Any]], Optional[str]]:
    try:
        data = json.loads(raw_stdout)
    except ValueError as exc:
        return None, str(exc)
    if not isinstance(data, dict):
        return None, None
    return data, None


def _as_list(val: Any) -> List[Any]:
    return val if isinstance(val, list) else []


def _summarize_opengrep(res: Dict[str, Any]) -> Dict[str, Any]:
    if res["status"] not in ("passed", "failed") or not res["stdout"]:
        return {**res, "stdout": _truncate_text(res["stdout"]), "stderr": _truncate_text(res["stderr"])}
    data, parse_err = _parse_opengrep_json(res["stdout"])
    if data is None:
        extra = {"parse_error": parse_err} if parse_err else {}
        return {**res, "stdout": _truncate_text(res["stdout"]), "stderr": _truncate_text(res["stderr"]), **extra}
    raw_results = _as_list(data.get("results"))
    raw_errors = _as_list(data.get("errors"))
    paths_obj = data.get("paths")
    scanned = _as_list(paths_obj.get("scanned")) if isinstance(paths_obj, dict) else []
    return {
        "status": res["status"],
        "returncode": res["returncode"],
        "command": res["command"],
        "results_count": len(raw_results),
        "errors_count": len(raw_errors),
        "scanned_count": len(scanned),
        "results": [_compact_opengrep_item(item) for item in raw_results[:MAX_OPENGREP_RESULTS]],
        "results_truncated": len(raw_results) > MAX_OPENGREP_RESULTS,
        "stderr": _truncate_text(res["stderr"]),
    }


def run_layer1_checks(repo_root: Path, changed_files: Sequence[str], timeout_sec: int) -> Dict[str, Any]:
    """Run read-only Layer 1 static, security, and encoding checks."""
    has_py = _has_file_with_ext(repo_root, (".py",))
    results: Dict[str, Any] = {}
    if has_py:
        ruff_cmd = [
            "ruff",
            "check",
            "--no-cache",
            "--output-format",
            "concise",
            "--extend-exclude",
            ",".join(LAYER1_EXTRA_EXCLUDES),
            ".",
        ]
        ty_cmd = ["ty", "check", "--output-format", "concise"] + [
            arg for pat in LAYER1_EXTRA_EXCLUDES for arg in ("--exclude", pat)
        ]
        results["ruff"] = _summarize_concise_diagnostics(
            _run_readonly_cmd(ruff_cmd, repo_root, timeout_sec, truncate=False), repo_root, changed_files
        )
        results["ty"] = _summarize_concise_diagnostics(
            _run_readonly_cmd(ty_cmd, repo_root, timeout_sec, truncate=False), repo_root, changed_files
        )
        vulture_cmd = [
            "vulture",
            "--min-confidence",
            "80",
            "--ignore-names",
            "exc_type,exc_val,exc_tb",
            "--exclude",
            _vulture_excludes_for_repo(repo_root),
            ".",
        ]
        results["vulture"] = _run_readonly_cmd(vulture_cmd, repo_root, timeout_sec)
    else:
        for name in ("ruff", "ty", "vulture"):
            results[name] = {"status": "skipped", "reason": "no python files"}
    og_dir = repo_root / ".opengrep"
    results["opengrep"] = (
        _summarize_opengrep(
            _run_readonly_cmd(
                ["opengrep", "scan", "--config", ".opengrep", "--quiet", "--json", "--error"],
                repo_root,
                timeout_sec,
                truncate=False,
            )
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
    results["encoding"] = check_changed_files_encoding(repo_root, changed_files, timeout_sec=timeout_sec)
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


def _validate_tla_relpath(
    raw: str, repo_root: Path, field: str, exts: Tuple[str, ...] = ()
) -> Optional[str]:
    cleaned = raw.strip()
    if cleaned.startswith("-") or ":" in cleaned:
        return f"{field}: invalid path argument ({raw!r})"
    err = _validate_repo_relpath(cleaned, repo_root, field)
    if err is not None:
        return err
    parts = [p for p in cleaned.replace("\\", "/").split("/") if p]
    if is_env_template_path(Path(*parts)):
        return f"{field}: secret/key paths are forbidden ({raw})"
    if exts and not cleaned.lower().endswith(exts):
        return f"{field}: expected file extension {exts} for ({raw})"
    return None


def _validate_tla_classpath_seg(seg: str, repo_root: Path, field: str) -> Optional[str]:
    seg_clean = seg.strip()
    if not seg_clean:
        return f"{field}: empty classpath segment"
    if seg_clean.lower() not in {"tla2tools.jar", "tla2tools"}:
        return _validate_tla_relpath(seg_clean, repo_root, field, (".jar",))
    cand = repo_root / seg_clean
    present = cand.exists() or cand.is_symlink()
    if present and not _is_within_root(cand, repo_root):
        return f"{field}: classpath placeholder escapes repository root ({seg_clean})"
    return None


def _validate_tla_classpath(val: str, repo_root: Path, field: str) -> Optional[str]:
    cleaned = val.strip()
    if not cleaned or SHELL_META_RE.search(val):
        return f"{field}: invalid TLA+ classpath ({val!r})"
    if cleaned.startswith("-") or DRIVE_PREFIX_RE.match(cleaned):
        return f"{field}: invalid TLA+ classpath ({val!r})"
    for seg in re.split(r"[:;]", val):
        err = _validate_tla_classpath_seg(seg, repo_root, field)
        if err is not None:
            return err
    return None


def _consume_java_jvm_token(
    tok: str, nxt: Optional[str], repo_root: Path, field: str
) -> Tuple[Optional[str], int]:
    if tok in TLA_JAVA_CP_FLAGS:
        if nxt is None:
            return f"{field}: missing classpath value for {tok}", 1
        return _validate_tla_classpath(nxt, repo_root, field), 2
    if tok.startswith("--class-path="):
        return _validate_tla_classpath(tok.split("=", 1)[1], repo_root, field), 1
    if tok in TLA_ALLOWED_JVM_FLAGS or TLA_ALLOWED_JVM_MEM_RE.match(tok):
        return None, 1
    return f"{field}: unallowlisted JVM flag or argument {tok!r}", 1


def _validate_java_jvm_tokens(
    tokens: Sequence[str], repo_root: Path, field: str
) -> Tuple[Optional[str], int, Optional[str]]:
    idx = 1
    while idx < len(tokens):
        tok = tokens[idx]
        if tok in TLA_ALLOWED_JAVA_MAIN_CLASSES:
            return tok, idx + 1, None
        nxt = tokens[idx + 1] if idx + 1 < len(tokens) else None
        err, step = _consume_java_jvm_token(tok, nxt, repo_root, field)
        if err is not None:
            return None, idx, err
        idx += step
    return None, idx, f"{field}: java TLA+ command must invoke tlc2.TLC or tla2sany.SANY"


def _consume_tlc_flag(
    tok: str, nxt: Optional[str], repo_root: Path, field: str
) -> Tuple[Optional[str], int]:
    low = tok.lower()
    if low in TLC_ALLOWED_BOOL_FLAGS:
        return None, 1
    if low == "-config":
        if nxt is None:
            return f"{field}: missing value for {tok}", 1
        return _validate_tla_relpath(nxt, repo_root, field, (".cfg",)), 2
    pat = TLC_SCALAR_FLAG_RES.get(low)
    if pat is None:
        return f"{field}: unallowlisted TLC flag {tok!r}", 1
    if nxt is None or not pat.match(nxt):
        return f"{field}: invalid value {nxt!r} for TLC flag {tok}", 1
    return None, 2


def _validate_tlc_args(args: Sequence[str], repo_root: Path, field: str) -> Optional[str]:
    idx = 0
    spec_count = 0
    while idx < len(args):
        tok = args[idx]
        if tok.startswith("-"):
            nxt = args[idx + 1] if idx + 1 < len(args) else None
            err, step = _consume_tlc_flag(tok, nxt, repo_root, field)
            if err is not None:
                return err
            idx += step
            continue
        err = _validate_tla_relpath(tok, repo_root, field, (".tla",))
        if err is not None:
            return err
        spec_count += 1
        idx += 1
    if spec_count < 1:
        return f"{field}: tlc2.TLC requires at least 1 .tla spec argument"
    return None


def _validate_sany_args(args: Sequence[str], repo_root: Path, field: str) -> Optional[str]:
    spec_count = 0
    for tok in args:
        if tok.startswith("-"):
            if tok.lower() not in SANY_ALLOWED_BOOL_FLAGS:
                return f"{field}: unallowlisted SANY flag {tok!r}"
            continue
        err = _validate_tla_relpath(tok, repo_root, field, (".tla",))
        if err is not None:
            return err
        spec_count += 1
    if spec_count < 1:
        return f"{field}: tla2sany.SANY requires at least 1 .tla spec argument"
    return None


def _validate_statechart_flag(
    tok: str, next_tok: Optional[str], repo_root: Path, field: str
) -> Tuple[Optional[str], int]:
    flag_name, has_eq, eq_val = tok.partition("=")
    exts = TLA_STATECHART_FLAG_EXTS.get(flag_name.lower())
    if exts is None:
        return f"{field}: unallowlisted statechart flag {tok!r}", 1
    if has_eq:
        return _validate_tla_relpath(eq_val, repo_root, field, exts), 1
    if next_tok is None:
        return f"{field}: missing value for {tok}", 1
    return _validate_tla_relpath(next_tok, repo_root, field, exts), 2


def _validate_statechart_args(args: Sequence[str], repo_root: Path, field: str) -> Optional[str]:
    idx = 0
    spec_count = 0
    while idx < len(args):
        tok = args[idx]
        if tok.startswith("-"):
            nxt = args[idx + 1] if idx + 1 < len(args) else None
            err, step = _validate_statechart_flag(tok, nxt, repo_root, field)
            if err is not None:
                return err
            idx += step
            continue
        err = _validate_tla_relpath(tok, repo_root, field, (".tla",))
        if err is not None:
            return err
        spec_count += 1
        idx += 1
    if spec_count != 1:
        return f"{field}: statechart_runner.py requires exactly 1 .tla spec argument"
    return None


def _validate_statechart_argv(tokens: Sequence[str], repo_root: Path, field: str) -> Optional[str]:
    idx = 1
    while idx < len(tokens) and tokens[idx] in TLA_PYTHON_SAFE_FLAGS:
        idx += 1
    if idx >= len(tokens):
        return f"{field}: missing statechart_runner.py entrypoint"
    script_tok = tokens[idx]
    if Path(script_tok).name.lower() != "statechart_runner.py":
        return f"{field}: only statechart_runner.py is allowed for python engine='tla' commands"
    script_err = _validate_tla_relpath(script_tok, repo_root, field, (".py",))
    if script_err is not None:
        return script_err
    return _validate_statechart_args(tokens[idx + 1 :], repo_root, field)


def _validate_java_tla_argv(tokens: Sequence[str], repo_root: Path, field: str) -> Optional[str]:
    main_cls, next_idx, jvm_err = _validate_java_jvm_tokens(tokens, repo_root, field)
    if jvm_err is not None:
        return jvm_err
    if main_cls == "tlc2.TLC":
        return _validate_tlc_args(tokens[next_idx:], repo_root, field)
    return _validate_sany_args(tokens[next_idx:], repo_root, field)


def _validate_tla_argv_readonly(tokens: Sequence[str], repo_root: Path, field: str) -> Optional[str]:
    if not tokens:
        return f"{field}: command cannot be empty"
    if any(tok.startswith("@") for tok in tokens):
        return f"{field}: @argfile arguments are forbidden in read-only TLA+ verification"
    head = tokens[0]
    if "/" in head or "\\" in head:
        return f"{field}: path-qualified executable {head!r} is forbidden"
    head_low = head.lower()
    if head_low in {"java", "java.exe"}:
        return _validate_java_tla_argv(tokens, repo_root, field)
    if PYTHON_EXE_RE.match(head):
        return _validate_statechart_argv(tokens, repo_root, field)
    return f"{field}: unallowlisted TLA+ executable {head!r}"


def _validate_tla_command_readonly(cmd_raw: Any, repo_root: Path, field: str) -> Optional[str]:
    base_err = _validate_safe_command(cmd_raw, field)
    if base_err is not None:
        return base_err
    tokens = shlex.split(str(cmd_raw), posix=True)
    return _validate_tla_argv_readonly(tokens, repo_root, field)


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
    verify_cmd = spec.get("verify_command")
    cmd_err = (
        _validate_tla_command_readonly(verify_cmd, repo_root, f"{prefix}.verify_command")
        if engine == "tla"
        else _validate_safe_command(verify_cmd, f"{prefix}.verify_command")
    )
    checks = (
        _validate_repo_relpath(spec.get("spec_path"), repo_root, f"{prefix}.spec_path"),
        cmd_err,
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


def _extract_resolved_python(steps: Sequence[Mapping[str, Any]]) -> Optional[str]:
    for step in steps:
        cmd = step.get("command")
        if isinstance(cmd, list) and cmd:
            head = str(cmd[0])
            if PYTHON_EXE_RE.match(Path(head).name):
                return head
    return None


def _build_spec_result(
    spec_id: str, engine: str, status: str, matched_paths: List[str], steps: List[Dict[str, Any]]
) -> Dict[str, Any]:
    return {
        "id": spec_id,
        "engine": engine,
        "status": status,
        "triggered_by": matched_paths,
        "resolved_python": _extract_resolved_python(steps),
        "steps": steps,
    }


def _replace_placeholder_cp_value(raw_val: str, repo_root: Path) -> Tuple[Optional[str], Optional[str]]:
    parts: List[str] = []
    for seg in re.split(r"[:;]", raw_val):
        seg_clean = seg.strip()
        if not seg_clean or is_secret_path(Path(seg_clean)) or is_env_template_path(Path(seg_clean)):
            return None, f"Refused secret classpath: {raw_val}"
        if seg_clean.lower() in {"tla2tools.jar", "tla2tools"} and not (repo_root / seg_clean).is_file():
            jar = _resolve_tla_jar_env()
            if jar is None:
                return None, "Missing TLA2TOOLS jar for TLA+ execution"
            parts.append(jar)
        else:
            parts.append(seg_clean)
    return os.pathsep.join(parts), None


def _rewrite_one_cp_token(out: List[str], idx: int, repo_root: Path) -> Tuple[bool, int, Optional[str]]:
    tok = out[idx]
    if tok in TLA_JAVA_CP_FLAGS:
        if idx + 1 >= len(out):
            return True, 1, f"Missing classpath value for {tok}"
        new_val, err = _replace_placeholder_cp_value(out[idx + 1], repo_root)
        if new_val is not None:
            out[idx + 1] = new_val
        return True, 2, err
    if tok.startswith("--class-path="):
        new_val, err = _replace_placeholder_cp_value(tok.split("=", 1)[1], repo_root)
        if new_val is not None:
            out[idx] = f"--class-path={new_val}"
        return True, 1, err
    return False, 1, None


def _rewrite_explicit_cp(out: List[str], repo_root: Path) -> Tuple[bool, Optional[str]]:
    found_cp = False
    idx = 0
    while idx < len(out):
        matched, step, err = _rewrite_one_cp_token(out, idx, repo_root)
        if err is not None:
            return True, err
        found_cp = found_cp or matched
        idx += step
    return found_cp, None


def _inject_java_tla_classpath(cmd: List[str], repo_root: Path) -> Tuple[Optional[List[str]], Optional[str]]:
    out = list(cmd)
    found_cp, cp_err = _rewrite_explicit_cp(out, repo_root)
    if found_cp:
        return (None, cp_err) if cp_err else (out, None)
    if "tlc2.TLC" in out or "tla2sany.SANY" in out:
        jar = _resolve_tla_jar_env()
        if jar is None:
            return None, "Missing TLA2TOOLS jar for TLA+ execution"
        return [out[0], "-cp", jar, *out[1:]], None
    return out, None


def _inject_tlc_metadir(cmd: List[str], tla_tmp: Path) -> List[str]:
    if "tlc2.TLC" not in cmd:
        return cmd
    tlc_idx = cmd.index("tlc2.TLC")
    extra = ["-metadir", str(tla_tmp / "tlc_meta")]
    if not any(a.lower() == "-cleanup" for a in cmd):
        extra.append("-cleanup")
    return [*cmd[: tlc_idx + 1], *extra, *cmd[tlc_idx + 1 :]]


def _inject_java_tla_props(
    cmd: List[str], repo_root: Path, tla_tmp: Path, spec_rel: str
) -> List[str]:
    props: List[str] = []
    if spec_rel:
        props.append(f"-DTLA-Library={(repo_root / spec_rel).resolve().parent}")
    props.append(f"-Djava.io.tmpdir={tla_tmp}")
    return [cmd[0], *props, *cmd[1:]]


def _prepare_tla_verify_argv(
    verify_argv: Sequence[str], repo_root: Path, tla_tmp: Path, spec_rel: str = ""
) -> Tuple[Optional[List[str]], Optional[str]]:
    val_err = _validate_tla_argv_readonly(verify_argv, repo_root, "verify_command")
    if val_err is not None:
        return None, val_err
    cmd = list(verify_argv)
    if Path(cmd[0]).name.lower() in {"java", "java.exe"}:
        cmd[0] = _resolve_java_bin(cmd[0])
        injected, err = _inject_java_tla_classpath(cmd, repo_root)
        if err or injected is None:
            return None, err
        with_meta = _inject_tlc_metadir(injected, tla_tmp)
        return _inject_java_tla_props(with_meta, repo_root, tla_tmp, spec_rel), None
    cmd.extend(["--out", str(tla_tmp / "statechart_out")])
    return cmd, None


def _run_formal_verify_step(
    engine: str,
    verify_argv: List[str],
    repo_root: Path,
    timeout_sec: int,
    req_mods: Tuple[str, ...],
    spec_rel: str = "",
) -> Dict[str, Any]:
    if engine != "tla":
        return _run_readonly_cmd(verify_argv, repo_root, timeout_sec, required_modules=req_mods)
    with tempfile.TemporaryDirectory(prefix="radar_tla_") as tla_tmp:
        prepared_tla, prep_err = _prepare_tla_verify_argv(verify_argv, repo_root, Path(tla_tmp), spec_rel)
        if prepared_tla is None:
            err_msg = prep_err or ""
            status = "unavailable" if "Missing TLA2TOOLS jar" in err_msg else "failed"
            return {
                "status": status,
                "returncode": None,
                "command": verify_argv,
                "stdout": "",
                "stderr": err_msg,
            }
        return _run_readonly_cmd(prepared_tla, repo_root, timeout_sec, required_modules=req_mods)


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
            "resolved_python": None,
            "steps": [],
            "error": f"Missing spec_path: {spec_rel}",
        }
    req_mods: Tuple[str, ...] = ("z3",) if engine == "z3" else ()
    steps: List[Dict[str, Any]] = []
    if engine == "quint":
        tc = _run_readonly_cmd(["quint", "typecheck", spec_rel], repo_root, timeout_sec)
        steps.append({"step": "quint_typecheck", **tc})
        if tc["status"] != "passed":
            return _build_spec_result(spec_id, engine, tc["status"], matched_paths, steps)
    verify_argv = shlex.split(str(spec["verify_command"]), posix=True)
    vres = _run_formal_verify_step(engine, verify_argv, repo_root, timeout_sec, req_mods, spec_rel=spec_rel)
    steps.append({"step": "verify_command", **vres})
    if vres["status"] != "passed":
        return _build_spec_result(spec_id, engine, vres["status"], matched_paths, steps)
    trace = spec.get("trace_replay_test")
    if _is_distinct_replay(trace, verify_argv):
        replay_mods = tuple(dict.fromkeys(("pytest",) + req_mods))
        tres = _run_readonly_cmd(
            ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", str(trace)],
            repo_root,
            timeout_sec,
            required_modules=replay_mods,
        )
        steps.append({"step": "trace_replay_test", **tres})
        if tres["status"] != "passed":
            return _build_spec_result(spec_id, engine, tres["status"], matched_paths, steps)
    return _build_spec_result(spec_id, engine, "passed", matched_paths, steps)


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
            spec_results.append(
                {
                    "id": spec["id"],
                    "engine": spec["engine"],
                    "status": "skipped",
                    "triggered_by": [],
                    "resolved_python": None,
                    "steps": [],
                }
            )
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
    diff_info = collect_git_diff_info(repo_root, since_days, last_commits, timeout_sec)
    changed_files: List[str] = list(diff_info["changed_files"])
    deleted_files: List[str] = list(diff_info["deleted_files"])
    formal_trigger_files = sorted(set(changed_files) | set(deleted_files))
    rotation = select_rotating_subsystem(repo_root) if rotate_subsystem else None
    layer1 = run_layer1_checks(repo_root, changed_files, timeout_sec)
    formal = run_formal_verification(repo_root, formal_trigger_files, force_formal, timeout_sec)
    return {
        "repo": str(repo_root),
        "status": "ok",
        "git_status": diff_info["git_status"],
        "changed_files": changed_files,
        "deleted_files": deleted_files,
        "commit_cap_hit": diff_info["commit_cap_hit"],
        "rotating_subsystem": rotation,
        "layer1": layer1,
        "formal": formal,
    }


def _count_file_lines(path: Path) -> int:
    """Count physical lines in a file without loading it whole into memory."""
    total = 0
    last = b""
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            total += chunk.count(b"\n")
            last = chunk[-1:]
    if last and last != b"\n":
        total += 1
    return total


def _is_test_path(rel: str) -> bool:
    parts = rel.lower().split("/")
    if any(part in {"test", "tests", "__tests__"} for part in parts[:-1]):
        return True
    name = parts[-1]
    return name.startswith("test_") or name.endswith("_test.py") or ".test." in name or ".spec." in name


def _rehab_excluded(path: Path, root: Path, skipped: Dict[str, int], kind: str) -> bool:
    if is_secret_path(path.relative_to(root)):
        skipped["skipped_secret_" + kind] += 1
        return True
    try:
        if stat.S_ISLNK(path.lstat().st_mode) or not path.resolve(strict=True).is_relative_to(root):
            skipped["skipped_links"] += 1
            return True
    except (OSError, RuntimeError):
        skipped["read_errors"] += 1
        return True
    return False


def _rehab_scan_file(
    fp: Path,
    repo_root: Path,
    skipped: Dict[str, int],
    code_dirs: Set[str],
    counts: Dict[str, int],
    files: List[Dict[str, Any]],
) -> bool:
    if _rehab_excluded(fp, repo_root, skipped, "files") or fp.suffix.lower() not in CODE_EXTS:
        return False
    rel = fp.relative_to(repo_root)
    if len(rel.parts) > 1 and rel.parts[0] not in ROTATION_EXCLUDED_DOT_DIRS:
        code_dirs.add(rel.parts[0])
    try:
        lines = _count_file_lines(fp)
    except OSError:
        skipped["read_errors"] += 1
        return fp.suffix.lower() == ".py"
    kind = "test" if _is_test_path(rel.as_posix()) else "prod"
    counts[kind] += 1
    files.append({"path": rel.as_posix(), "lines": lines, "kind": kind})
    return fp.suffix.lower() == ".py"


def _rehab_filter_dirs(
    dirpath: Path, dirnames: List[str], repo_root: Path, skipped: Dict[str, int]
) -> List[str]:
    kept: List[str] = []
    for name in sorted(dirnames):
        if not _is_skipped_dir(name) and not _rehab_excluded(dirpath / name, repo_root, skipped, "dirs"):
            kept.append(name)
    return kept


def _rehab_god_files(files: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    oversized = [item for item in files if item["lines"] > REHAB_MAX_FILE_LINES]
    oversized.sort(key=lambda item: (-item["lines"], item["path"]))
    return {
        "threshold_lines": REHAB_MAX_FILE_LINES,
        "total": len(oversized),
        "truncated": len(oversized) > REHAB_MAX_HOTSPOTS,
        "prod_count": sum(1 for item in oversized if item["kind"] == "prod"),
        "test_count": sum(1 for item in oversized if item["kind"] == "test"),
        "top": oversized[:REHAB_MAX_HOTSPOTS],
    }


def _scan_rehab_files(repo_root: Path) -> Dict[str, Any]:
    """Collect read-only line-count hotspots without reading secrets or escaping the repo."""
    files: List[Dict[str, Any]] = []
    counts = {"prod": 0, "test": 0}
    has_python = False
    skipped = {"skipped_secret_files": 0, "skipped_secret_dirs": 0, "skipped_links": 0, "read_errors": 0}
    top_dirs: List[str] = []
    code_dirs: Set[str] = set()

    def note_error(_exc: OSError) -> None:
        skipped["read_errors"] += 1

    for dirpath, dirnames, filenames in os.walk(repo_root, onerror=note_error, followlinks=False):
        dir_p = Path(dirpath)
        dirnames[:] = _rehab_filter_dirs(dir_p, dirnames, repo_root, skipped)
        if dir_p == repo_root:
            top_dirs = [name for name in dirnames if not name.startswith(".")]
        for fname in sorted(filenames):
            if _rehab_scan_file(dir_p / fname, repo_root, skipped, code_dirs, counts, files):
                has_python = True
    return {
        **skipped,
        "rotation_candidates": sorted(code_dirs) or top_dirs,
        "code_files_total": len(files),
        "prod_files": counts["prod"],
        "test_files": counts["test"],
        "has_python": has_python,
        "god_files": _rehab_god_files(files),
    }


_REHAB_PROTECTED = (
    "*secret*", "*credential*", "*token*", "*private_key*", "*private-key*", "*privatekey*",
    "id_rsa*", "id_ed25519*", "*.env*", *("*" + suffix for suffix in sorted(SECRET_SUFFIXES)),
)
_REHAB_EXCLUDES = (*LAYER1_EXTRA_EXCLUDES, *("**/" + pat for pat in _REHAB_PROTECTED))


def _rehab_output_known(lines: Sequence[str], count: int, diag_re: re.Pattern[str]) -> bool:
    """Do not silently discard warnings, parse failures or inconsistent summary totals."""
    for line in lines:
        line = line.strip()
        if not line or (line == "All checks passed!" and not count):
            continue
        if diag_re.match(line):
            continue
        total = re.fullmatch(r"Found (\d+) (?:errors?|diagnostics?)\.?", line)
        if not total or total[1] != str(count):
            return False
    return True


def _rehab_classify_status(
    status: str,
    code: Optional[int],
    finding_exit: int,
    lines: Sequence[str],
    findings: Sequence[str],
    has_stderr: bool,
    diag_re: re.Pattern[str],
) -> str:
    if status not in ("passed", "failed"):
        return status
    if code not in (0, finding_exit):
        return "tool_error"
    if has_stderr or (code == finding_exit and not findings) or not _rehab_output_known(lines, len(findings), diag_re):
        return "invalid_output"
    return "findings" if findings else "passed"


def _rehab_command_summary(
    res: Dict[str, Any], finding_exit: int, tool: Optional[str] = None
) -> Dict[str, Any]:
    """Decode tool-specific exit codes here, without changing verify or formal semantics."""
    cmd = res.get("command") or []
    tool_name = tool or (Path(cmd[0]).stem.lower() if cmd else "")
    diag_re = _REHAB_DIAG_PATTERNS.get(tool_name, CONCISE_DIAG_RE)
    lines = res["stdout"].splitlines()
    findings = [line.strip() for line in lines if diag_re.match(line.strip())]
    status = _rehab_classify_status(
        res["status"], res["returncode"], finding_exit, lines, findings, bool(res["stderr"].strip()), diag_re
    )
    complete = status in ("passed", "findings")
    return {
        "status": status,
        "returncode": res["returncode"],
        "total_findings": len(findings) if complete else None,
        "truncated": len(findings) > REHAB_MAX_FINDINGS,
        "findings": findings[:REHAB_MAX_FINDINGS] if complete else [],
        "stderr": _truncate_text(res["stderr"]),
        "command": res["command"],
    }


def _rehab_complexity(repo_root: Path, has_python: bool, timeout_sec: int) -> Dict[str, Any]:
    if not has_python:
        return {"status": "skipped", "reason": "no python files", "total_findings": 0, "findings": []}
    cmd = [
        "ruff",
        "check",
        "--no-cache",
        "--no-fix",
        "--no-fix-only",
        "--select",
        "C901",
        "--config",
        f"lint.mccabe.max-complexity = {REHAB_MAX_MCCABE}",
        "--output-format",
        "concise",
        "--extend-exclude",
        ",".join(_REHAB_EXCLUDES),
        ".",
    ]
    return _rehab_command_summary(_run_readonly_cmd(cmd, repo_root, timeout_sec, truncate=False), 1, tool="ruff")


def _rehab_ty(repo_root: Path, has_python: bool, timeout_sec: int) -> Dict[str, Any]:
    if not has_python:
        return {"status": "skipped", "reason": "no python files", "total_findings": 0, "findings": []}
    cmd = ["ty", "check", "--output-format", "concise"] + [
        arg for pat in _REHAB_EXCLUDES for arg in ("--exclude", pat)
    ]
    return _rehab_command_summary(_run_readonly_cmd(cmd, repo_root, timeout_sec, truncate=False), 1, tool="ty")


def _rehab_dead_code(repo_root: Path, has_python: bool, timeout_sec: int) -> Dict[str, Any]:
    if not has_python:
        return {"status": "skipped", "reason": "no python files", "total_findings": 0, "findings": []}
    # Vulture matches absolute paths. Do not let a parent named "tokens" hide the entire worktree.
    root = repo_root.as_posix().rstrip("/")
    excludes = [_vulture_excludes_for_repo(repo_root)]
    for pat in _REHAB_PROTECTED:
        for prefix in (root, root + "/*"):
            excludes.extend((f"{prefix}/{pat}", f"{prefix}/{pat}/*"))
    cmd = [
        "vulture",
        "--min-confidence",
        "80",
        "--ignore-names",
        "exc_type,exc_val,exc_tb",
        "--exclude",
        ",".join(excludes),
        ".",
    ]
    res = _run_readonly_cmd(cmd, repo_root, timeout_sec, truncate=False)
    return _rehab_command_summary(res, 3, tool="vulture")


def _rehab_style_read(path: Path) -> Tuple[str, Optional[str]]:
    """Only absence at the first lookup means absent. A later disappearance is a read failure."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "absent", ""
    except OSError:
        return "unknown", None
    if not stat.S_ISREG(info.st_mode) or not _is_within_root(path, path.parent):
        return "unsafe", None
    if info.st_size > MAX_READ_BYTES:
        return "truncated", None
    try:
        text = safe_read_text(path, MAX_READ_BYTES + 1)
    except (OSError, UnicodeError):
        return "unreadable", None
    if "\ufffd" in text or len(text.encode("utf-8")) != info.st_size:
        return "incomplete", None
    return "ok", text


def _rehab_style_matches(
    reads: Mapping[str, Tuple[str, Optional[str]]],
    statuses: Mapping[str, str],
    config_names: Sequence[str],
) -> Dict[str, Optional[bool]]:
    return {
        name: None if reads[name][1] is None else "C901" in str(reads[name][1])
        for name in config_names
        if statuses[name] != "absent"
    }


def _rehab_style_summary(
    reads: Mapping[str, Tuple[str, Optional[str]]],
    statuses: Mapping[str, str],
    matches: Mapping[str, Optional[bool]],
    hook: str,
) -> Dict[str, Any]:
    pre_status, pre = reads[hook]
    has_unknown = any(text is None for _, text in reads.values())
    c901_hits = None if None in matches.values() else [name for name, hit in matches.items() if hit]
    return {
        "status": "partial" if has_unknown else "ok",
        "read_status": dict(statuses),
        "ruff_config_files": [name for name in matches if statuses[name] not in ("unknown", "unsafe")],
        "inspection": "literal text only; not evidence of enforcement",
        "c901_by_file": dict(matches),
        "c901_mentioned_in": c901_hits,
        "pre_commit_config": None if pre_status in ("unknown", "unsafe") else pre_status != "absent",
        "pre_commit_ruff": None if pre is None else "ruff" in pre.lower(),
        "pre_commit_c901": None if pre is None else "c901" in pre.lower(),
    }


def _rehab_style_gate(repo_root: Path) -> Dict[str, Any]:
    config_names = ("ruff.toml", ".ruff.toml", "pyproject.toml")
    hook = ".pre-commit-config.yaml"
    reads = {name: _rehab_style_read(repo_root / name) for name in (*config_names, hook)}
    statuses = {name: result[0] for name, result in reads.items()}
    matches = _rehab_style_matches(reads, statuses, config_names)
    return _rehab_style_summary(reads, statuses, matches, hook)


def _rehab_rotation(candidates: List[str]) -> Dict[str, Any]:
    # Reuse the error-reporting walk rather than doing a second, best-effort traversal.
    week = date.today().isocalendar().week
    selected = candidates[week % len(candidates)] if candidates else None
    return {"iso_week": week, "candidates": candidates, "selected": selected}


def _rehab_incomplete_checks(
    checks: Mapping[str, Mapping[str, Any]],
    style: Mapping[str, Any],
    git_ok: bool,
    read_errors: int,
) -> List[str]:
    incomplete = [key for key, result in checks.items() if result["total_findings"] is None]
    if style["status"] != "ok":
        incomplete.append("style_gate")
    if not git_ok:
        incomplete.append("git")
    if read_errors:
        incomplete.append("file_inventory")
    return incomplete


def _rehab_build_repo_report(
    repo_root: Path,
    scan: Mapping[str, Any],
    rotation: Optional[Dict[str, Any]],
    checks: Mapping[str, Dict[str, Any]],
    style: Dict[str, Any],
    git_ok: bool,
) -> Dict[str, Any]:
    incomplete = _rehab_incomplete_checks(checks, style, git_ok, scan["read_errors"])
    truncated = bool(scan["god_files"]["truncated"] or any(c.get("truncated", False) for c in checks.values()))
    return {
        "repo": str(repo_root),
        "status": "partial" if incomplete else "ok",
        "incomplete_checks": incomplete,
        "truncated": truncated,
        "git_status": "ok" if git_ok else "unconfirmed",
        "rotating_subsystem": rotation,
        "thresholds": {"max_mccabe": REHAB_MAX_MCCABE, "max_file_lines": REHAB_MAX_FILE_LINES},
        "summary": {
            "code_files": scan["code_files_total"],
            "skipped_secret_files": scan["skipped_secret_files"],
            "skipped_secret_dirs": scan["skipped_secret_dirs"],
            "skipped_links": scan["skipped_links"],
            "read_errors": scan["read_errors"],
            "prod_files": scan["prod_files"],
            "test_files": scan["test_files"],
            "god_files": scan["god_files"]["total"],
            "god_files_prod": scan["god_files"]["prod_count"],
            "god_files_test": scan["god_files"]["test_count"],
            "complexity_findings": checks["complexity"]["total_findings"],
            "ty_findings": checks["ty"]["total_findings"],
            "dead_code_findings": checks["dead_code"]["total_findings"],
        },
        "god_files": scan["god_files"],
        "complexity": checks["complexity"],
        "ty": checks["ty"],
        "dead_code": checks["dead_code"],
        "style_gate": style,
    }


def rehab_repo(
    repo_path: Path,
    rotate_subsystem: bool = False,
    timeout_sec: int = DEFAULT_TIMEOUT_SEC,
) -> Dict[str, Any]:
    """Report completed findings separately from checks that could not finish."""
    if not repo_path.is_dir():
        return {"repo": str(repo_path), "status": "error", "error": "Repository directory does not exist"}
    repo_root = repo_path.resolve()
    git_rc, inside = _git_lines(repo_root, ["rev-parse", "--is-inside-work-tree"], timeout_sec)
    scan = _scan_rehab_files(repo_root)
    rotation = _rehab_rotation(scan["rotation_candidates"]) if rotate_subsystem else None
    style = _rehab_style_gate(repo_root)
    has_python = bool(scan["has_python"])
    checks = {
        "complexity": _rehab_complexity(repo_root, has_python, timeout_sec),
        "ty": _rehab_ty(repo_root, has_python, timeout_sec),
        "dead_code": _rehab_dead_code(repo_root, has_python, timeout_sec),
    }
    if not has_python and scan["read_errors"]:
        for result in checks.values():
            result.update(status="unknown", reason="incomplete file inventory", total_findings=None)
    git_ok = git_rc == 0 and inside == ["true"]
    return _rehab_build_repo_report(repo_root, scan, rotation, checks, style, git_ok)


def _check_secret_refusal(env_file: Path) -> None:
    try:
        safe_read_bytes(env_file)
        raise AssertionError("Expected PermissionError for secret/template file")
    except PermissionError:
        pass


def _self_test_manifest_and_rotation(root: Path) -> None:
    assert validate_formal_manifest(["not-a-dict"], root)
    assert validate_formal_manifest({"schema_version": True, "specs": []}, root)
    bad_spec = {
        "id": "s1",
        "engine": "z3",
        "spec_path": "../escape.py",
        "verify_command": "python -m pytest",
        "watched_sources": ["src"],
    }
    assert validate_formal_manifest({"schema_version": 1, "specs": [bad_spec]}, root)
    shell_spec = {
        "id": "s2",
        "engine": "z3",
        "spec_path": "formal/s.py",
        "verify_command": "python a.py; whoami",
        "watched_sources": ["src"],
    }
    assert validate_formal_manifest({"schema_version": 1, "specs": [shell_spec]}, root)
    valid_spec = {
        "id": "s3",
        "engine": "z3",
        "spec_path": "formal/s.py",
        "verify_command": "python formal/s.py",
        "watched_sources": ["src/core"],
    }
    assert validate_formal_manifest({"schema_version": 1, "specs": [valid_spec]}, root) == []
    tla_spec = {
        "id": "s4",
        "engine": "tla",
        "spec_path": "formal/model.tla",
        "verify_command": "java tlc2.TLC -config formal/model.cfg formal/model.tla",
        "watched_sources": ["src/core"],
    }
    assert validate_formal_manifest({"schema_version": 1, "specs": [tla_spec]}, root) == []
    assert validate_formal_manifest(
        {"schema_version": 1, "specs": [{**tla_spec, "verify_command": "java tlc2.TLC -metadir states formal/model.tla"}]},
        root,
    )
    assert should_trigger_spec(valid_spec, ["src/core/mod.py"], False)[0] is True
    assert should_trigger_spec(valid_spec, ["docs/readme.md"], False)[0] is False
    assert should_trigger_spec(valid_spec, [], True)[0] is True
    rot0 = select_rotating_subsystem(root, iso_week=0)
    rot1 = select_rotating_subsystem(root, iso_week=1)
    assert rot0["candidates"] == ["alpha", "src"] and rot0["selected"] == "alpha" and rot1["selected"] == "src"


def _self_test_rehab(root: Path) -> None:
    (root / "alpha" / "big.py").write_text("".join(f"X{i} = {i}\n" for i in range(502)), encoding="utf-8")
    rehab = rehab_repo(root, rotate_subsystem=True, timeout_sec=10)
    assert rehab["status"] == ("partial" if rehab["incomplete_checks"] else "ok")
    assert rehab["thresholds"]["max_file_lines"] == 500
    for key in ("complexity", "ty", "dead_code"):
        assert (rehab["summary"][key + "_findings"] is None) == (key in rehab["incomplete_checks"])
    assert rehab["god_files"]["total"] == 1 and rehab["god_files"]["prod_count"] == 1


def _run_self_test() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        (root / "src" / "core").mkdir(parents=True)
        (root / "alpha").mkdir()
        (root / "alpha" / "mod.py").write_text("VALUE = 1\n", encoding="utf-8")
        (root / "src" / "core" / "mod.py").write_text("X = 1\n", encoding="utf-8")
        (root / "services" / "a" / "b" / "c" / "d").mkdir(parents=True)
        (root / "services" / "a" / "b" / "c" / "d" / "pyproject.toml").write_text('[project]\nname = "deep"\n', encoding="utf-8")
        (root / "pyproject.toml").write_text('[project]\nname = "demo"\ndependencies = ["jsonschema>=4.0"]\n', encoding="utf-8")
        (root / ".env").write_text("TOKEN=secret\n", encoding="utf-8")
        (root / ".env.example").write_text("TOKEN=example\n", encoding="utf-8")
        _check_secret_refusal(root / ".env")
        _check_secret_refusal(root / ".env.example")
        assert is_env_template_path(Path(".env.example")) is True
        assert _is_skipped_dir("pkg.egg-info") is True
        trunc = _truncate_text("HEAD" + ("x" * 5000) + "TAIL")
        assert trunc.startswith("HEAD") and trunc.endswith("TAIL") and "truncated" in trunc
        inv = collect_inventory(root)
        assert inv["status"] == "ok" and inv["skipped_secret_count"] == 1 and inv["skipped_env_template_count"] == 1
        assert any(m["path"].endswith("services/a/b/c/d/pyproject.toml") for m in inv["manifests"])
        _self_test_manifest_and_rotation(root)
        (root / "formal").mkdir()
        (root / "formal" / "s.py").write_text("print('ok')\n", encoding="utf-8")
        manifest = {
            "schema_version": 1,
            "specs": [
                {
                    "id": "s3",
                    "engine": "z3",
                    "spec_path": "formal/s.py",
                    "verify_command": "python formal/s.py",
                    "watched_sources": ["src/core"],
                }
            ],
        }
        (root / "formal" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        formal_res = run_formal_verification(root, ["src/core/mod.py"], False, 30)
        assert formal_res["status"] == "passed" and formal_res["specs"][0]["resolved_python"] is not None
        assert not (root / "formal" / "__pycache__").exists()
        assert _run_readonly_cmd(["__nonexistent_radar_bin__"], root, 5)["status"] == "unavailable"
        timeout_res = _run_readonly_cmd(["python", "-c", "import time; time.sleep(2)"], root, 1)
        assert timeout_res["status"] == "timeout"
        no_man = verify_repo(root / "alpha")
        assert no_man["formal"]["status"] == "no_manifest"
        _self_test_rehab(root)
    print("radar_runner.py --self-test: OK")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="SOTA, Quality/Formal & Rehabilitation radar runner.")
    parser.add_argument("--self-test", action="store_true", help="Run offline pure-stdlib self-test suite.")
    sub = parser.add_subparsers(dest="command")
    p_inv = sub.add_parser("inventory", help="Collect read-only repository manifests and script inventory.")
    p_inv.add_argument("--repo", action="append", required=True, help="Target repository path (repeatable).")
    p_inv.add_argument("--max-depth", type=int, default=DEFAULT_INVENTORY_MAX_DEPTH, help="Max directory depth.")
    p_inv.add_argument("--include-vendor", action="store_true", help="Include vendor/third_party manifests.")
    p_inv.add_argument("--include-local-tools", action="store_true", help="Probe local tool versions read-only.")
    p_inv.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_ver = sub.add_parser("verify", help="Run read-only Layer 1 checks and diff-triggered formal verification.")
    p_ver.add_argument("--repo", action="append", required=True, help="Target repository path (repeatable).")
    p_ver.add_argument("--since-days", type=int, default=7, help="Git log lookback window in days.")
    p_ver.add_argument("--last-commits", type=int, default=15, help="Maximum commits in git diff window.")
    p_ver.add_argument("--rotate-subsystem", action="store_true", help="Select weekly rotating code directory.")
    p_ver.add_argument("--force-formal", action="store_true", help="Run all manifest formal specs regardless of diff.")
    p_ver.add_argument("--fail-on-layer1", action="store_true", help="Exit 1 when any Layer 1 check fails.")
    p_ver.add_argument("--timeout-sec", type=int, default=DEFAULT_TIMEOUT_SEC, help="Per-command timeout seconds.")
    p_ver.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_reh = sub.add_parser("rehab", help="Run read-only code rehabilitation hotspot and style-gate checks.")
    p_reh.add_argument("--repo", action="append", required=True, help="Target repository path (repeatable).")
    p_reh.add_argument("--rotate-subsystem", action="store_true", help="Select weekly rotating code directory.")
    p_reh.add_argument("--timeout-sec", type=int, default=DEFAULT_TIMEOUT_SEC, help="Per-command timeout seconds.")
    p_reh.add_argument("--json", action="store_true", help="Emit JSON output.")
    return parser


def _emit_report(payload: Mapping[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2))
        return
    print(f"schema_version={payload['schema_version']} command={payload['command']} repos={len(payload['repos'])}")
    for item in payload["repos"]:
        print(f"- {item['repo']}: status={item['status']}")
        if item.get("incomplete_checks"):
            print("  incomplete: " + ", ".join(item["incomplete_checks"]))
        if item.get("truncated"):
            print("  truncated: review the full findings before deduplication")


def _layer1_failed(layer1: Mapping[str, Any]) -> bool:
    for res in layer1.values():
        if isinstance(res, Mapping) and res.get("status") in {"failed", "error", "timeout"}:
            return True
    return False


def _dispatch_verify(args: argparse.Namespace) -> int:
    repos = [
        verify_repo(
            Path(r),
            args.since_days,
            args.last_commits,
            args.rotate_subsystem,
            args.force_formal,
            args.timeout_sec,
        )
        for r in args.repo
    ]
    _emit_report({"schema_version": SCHEMA_VERSION, "command": "verify", "repos": repos}, args.json)
    for item in repos:
        if item["status"] != "ok":
            return 1
        if item["formal"]["status"] not in {"passed", "skipped", "no_manifest"}:
            return 1
        if args.fail_on_layer1 and _layer1_failed(item.get("layer1", {})):
            return 1
    return 0


def _dispatch_rehab(args: argparse.Namespace) -> int:
    repos: List[Dict[str, Any]] = []
    for target in args.repo:
        try:
            repos.append(rehab_repo(Path(target), args.rotate_subsystem, args.timeout_sec))
        except OSError:
            repos.append({"repo": target, "status": "error", "incomplete_checks": ["repository_io"],
                          "error": "Repository could not be read"})
    statuses = {item["status"] for item in repos}
    status = "error" if "error" in statuses else "partial" if "partial" in statuses else "ok"
    silent_allowed = status == "ok" and not any(item.get("truncated") for item in repos)
    _emit_report({"schema_version": SCHEMA_VERSION, "command": "rehab", "status": status,
                  "silent_allowed": silent_allowed, "repos": repos}, args.json)
    return 0 if status == "ok" else 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint for inventory, verify, rehab, and --self-test."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        return _run_self_test()
    if args.command == "inventory":
        repos = [
            collect_inventory(
                Path(r),
                max_depth=args.max_depth,
                include_vendor=args.include_vendor,
                include_local_tools=args.include_local_tools,
            )
            for r in args.repo
        ]
        _emit_report({"schema_version": SCHEMA_VERSION, "command": "inventory", "repos": repos}, args.json)
        return 0 if all(r["status"] == "ok" for r in repos) else 1
    if args.command == "verify":
        return _dispatch_verify(args)
    if args.command == "rehab":
        return _dispatch_rehab(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
