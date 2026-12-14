"""Deterministic Diminishing-Returns & Full-System Coherence Bake Gate.

Evaluates cross-layer AST producer-consumer audits, formal Z3/SMT state
proofs, whole-repository file coverage ledgers, generative surface audits,
and candidate findings across four first-class dimensions:
1. COHERENCE_CONTRACT (cross-layer producer-consumer seams & schema fidelity)
2. SYSTEM_DESIGN (modularity, concurrency, bulkhead & complexity hotspots)
3. OPTIMIZATION (asymptotic complexity, query plans, vectorization & I/O)
4. SOTA_BENCHMARK (peer-reviewed literature & production OSS benchmarks)

Emits a tri-state verdict:
- `INCOMPLETE_AUDIT_RETRY` (exit code 2): audit manifest, file coverage ledger,
  or unreported surface gaps are incomplete.
- `PROCEED_FIX` (exit code 0): 100% file coverage ledger verified and >= 1
  verified finding requires remediation.
- `AIRTIGHT_HALT` (exit code 0): 0 verified findings, 0 AST/surface gaps, Z3
  SAT, 100% CLEAN file coverage ledger, fixed-point wave_history, and valid
  on-disk Phase 5 red-team receipt and transcript.

Usage:
    python coherence_bake_gate.py <ast> <z3> <findings> <out> --repo-root <d>
    python coherence_bake_gate.py --build-ledger <repo_root> <out_json>
    python coherence_bake_gate.py --audit-repo <repo_root>
    python coherence_bake_gate.py --self-test
"""
import argparse
import ast
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple, TypeGuard

VALID_CATEGORIES: Tuple[str, ...] = (
    "COHERENCE_CONTRACT",
    "SYSTEM_DESIGN",
    "OPTIMIZATION",
    "SOTA_BENCHMARK",
)
REQUIRED_AUDIT_SURFACES: Tuple[str, ...] = (
    "config_to_runtime_hooks",
    "prompt_to_gate_schemas",
    "single_to_multi_composition",
    "cross_tree_and_doc_parity",
)
EXCLUDED_WALK_DIRS: Set[str] = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "scratch",
    ".next",
    "dist",
    "build",
    "coverage",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".claude",
    "vendor",
    ".tmp",
}
BINARY_EXTENSIONS: Set[str] = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".pdf",
    ".zip",
    ".tar",
    ".gz",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".pyc",
    ".db",
    ".sqlite",
    ".sqlite3",
}

_FILE_LINE_RE = re.compile(r"^(?P<path>.+?):(?P<start>\d+)(?:-(?P<end>\d+))?$")
_RUFF_LINE_RE = re.compile(r"^(?P<path>.+?):\d+(?::\d+)?:\s")
_MD_IMAGE_EXFIL_RE = re.compile(r"!\[[^\]]*\]\(\s*https?://", re.IGNORECASE)
_INVISIBLE_CHAR_RE = re.compile(
    r"[\u200b-\u200d\u202a-\u202e\u2060-\u2069\ufeff\U000e0000-\U000e007f]"
)
_REL_MD_LINK_RE = re.compile(
    r"\[[^\]]+\]\((?!https?:|mailto:|file:|sidecar:|customization:|conversation:|#)([^)#\s]+)"
)
_JS_EXEC_INTERP_RE = re.compile(
    r"\bexec(?:Sync)?\s*\(\s*(?:`[^`]*\$\{|['\"][^'\"]*['\"]\s*\+)"
)


def contains_smuggled_content(text: str) -> bool:
    """Return True if text has invisible Unicode or image exfiltration."""
    return bool(
        _MD_IMAGE_EXFIL_RE.search(text) or _INVISIBLE_CHAR_RE.search(text)
    )


def _inspect_strings_recursive(value: Any) -> bool:
    """Return True if any nested string inside value has smuggled content."""
    if isinstance(value, str):
        return contains_smuggled_content(value)
    if isinstance(value, Mapping):
        return any(
            _inspect_strings_recursive(k) or _inspect_strings_recursive(v)
            for k, v in value.items()
        )
    if isinstance(value, (list, tuple)):
        return any(_inspect_strings_recursive(item) for item in value)
    return False


def _load_file_lines(
    target_path: Path,
    line_cache: Optional[Dict[Path, List[str]]] = None,
) -> Optional[List[str]]:
    """Read UTF-8 file lines with optional caching."""
    if line_cache is not None and target_path in line_cache:
        return line_cache[target_path]
    try:
        lines = target_path.read_text(
            encoding="utf-8", errors="replace"
        ).splitlines()
    except OSError:
        return None
    if line_cache is not None:
        line_cache[target_path] = lines
    return lines


def compute_slice_sha256(
    file_path: Path,
    start_line: int,
    end_line: int,
    line_cache: Optional[Dict[Path, List[str]]] = None,
) -> str:
    """Compute SHA-256 hex digest of 1-indexed lines [start_line..end_line]."""
    lines = _load_file_lines(file_path, line_cache=line_cache) or []
    selected = "\n".join(lines[start_line - 1 : end_line])
    return hashlib.sha256(selected.encode("utf-8")).hexdigest()


def _parse_line_spec(
    file_and_line: Any,
) -> Tuple[Optional[Tuple[str, int, int]], str]:
    """Parse `<path>:<start>[-<end>]` into `(raw_path, start, end)`."""
    if not isinstance(file_and_line, str) or not file_and_line.strip():
        return None, "missing_file_and_line"
    match = _FILE_LINE_RE.match(file_and_line.strip())
    if not match:
        return None, "invalid_file_and_line_format"
    raw_path = match.group("path").strip()
    start_line = int(match.group("start"))
    end_grp = match.group("end")
    end_line = int(end_grp) if end_grp else start_line
    if start_line < 1 or end_line < start_line:
        return None, "invalid_line_range"
    return (raw_path, start_line, end_line), "ok"


def _resolve_repo_file(
    raw_path: str,
    repo_root: Path,
) -> Tuple[Optional[Path], str]:
    """Resolve raw_path strictly inside repo_root and verify it is a file."""
    resolved_root = repo_root.resolve()
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = resolved_root / candidate
    try:
        resolved_target = candidate.resolve(strict=True)
        resolved_target.relative_to(resolved_root)
    except (OSError, ValueError):
        return None, "path_outside_repo_or_missing"
    if not resolved_target.is_file():
        return None, "target_not_a_file"
    return resolved_target, "ok"


def validate_file_and_line(
    file_and_line: str,
    repo_root: Path,
    sha256_anchor: Optional[str] = None,
    line_cache: Optional[Dict[Path, List[str]]] = None,
) -> Tuple[bool, str]:
    """Validate `<path>:<start>[-<end>]` containment inside repo_root."""
    parsed, reason = _parse_line_spec(file_and_line)
    if parsed is None:
        return False, reason
    raw_path, start_line, end_line = parsed

    resolved_target, path_reason = _resolve_repo_file(raw_path, repo_root)
    if resolved_target is None:
        return False, path_reason

    lines = _load_file_lines(resolved_target, line_cache=line_cache)
    if lines is None:
        return False, "target_unreadable"
    if end_line > len(lines):
        return False, "line_range_out_of_bounds"

    if sha256_anchor is not None and sha256_anchor != "":
        expected = compute_slice_sha256(
            resolved_target, start_line, end_line, line_cache=line_cache
        )
        if sha256_anchor.strip().lower() != expected.lower():
            return False, "sha256_anchor_mismatch"
    return True, "ok"


def _is_nonempty_str(value: Any) -> bool:
    """Return True if value is a non-empty, non-whitespace string."""
    return isinstance(value, str) and bool(value.strip())


def _check_finding_flags(normalized: Dict[str, Any]) -> Optional[str]:
    """Validate scalar flags and required string fields on a finding dict."""
    if not _is_nonempty_str(normalized.get("id")):
        return "missing_finding_id"
    is_spec = normalized.get("is_speculative")
    if not isinstance(is_spec, bool) or is_spec is not False:
        return "speculative_or_missing_flag"
    gain_eps = normalized.get("measurable_gain_above_epsilon")
    if not isinstance(gain_eps, bool) or gain_eps is not True:
        return "below_diminishing_returns_epsilon"
    category = str(normalized.get("category", "COHERENCE_CONTRACT")).strip()
    if category not in VALID_CATEGORIES:
        return "invalid_category"
    normalized["category"] = category
    if not _is_nonempty_str(normalized.get("reproducible_check")):
        return "missing_reproducible_check"
    if not _is_nonempty_str(normalized.get("falsifiable_fix")):
        return "missing_falsifiable_fix"
    return None


def _check_sota_fields(normalized: Mapping[str, Any]) -> Optional[str]:
    """Validate mandatory citation and https:// URL on SOTA_BENCHMARK items."""
    if normalized.get("category") != "SOTA_BENCHMARK":
        return None
    citation = normalized.get("citation_author_year") or normalized.get(
        "sota_citation"
    )
    if not _is_nonempty_str(citation):
        return "missing_sota_citation"
    url = normalized.get("verified_url")
    if not _is_nonempty_str(url) or not str(url).strip().startswith(
        "https://"
    ):
        return "invalid_sota_verified_url"
    return None


def _is_valid_bars_int(val: Any) -> TypeGuard[int]:
    """Return True if val is an integer in 0..3 and not a boolean."""
    return not isinstance(val, bool) and isinstance(val, int) and 0 <= val <= 3


def _passes_cobb_douglas(scores: Sequence[int]) -> bool:
    """Return True if rounded geometric-mean Cobb-Douglas score meets >= 0.75."""
    count = len(scores)
    if count <= 0:
        return False
    product = 1.0
    for val in scores:
        product *= (float(val) / 3.0) ** (1.0 / float(count))
    return round(product, 4) >= 0.75


def _passes_rubric_math(scores: Sequence[int]) -> bool:
    """Return True if min >= 2, sum >= ceil(0.75*3*n), and Cobb-Douglas >= 0.75."""
    min_req = int(math.ceil(0.75 * 3.0 * len(scores)))
    return min(scores) >= 2 and sum(scores) >= min_req and _passes_cobb_douglas(scores)


def _extract_valid_bars_scores(rubric: Any) -> Optional[List[int]]:
    """Return integer BARS scores if rubric has >= 3 valid entries, else None."""
    if not isinstance(rubric, Mapping) or len(rubric) < 3:
        return None
    values = list(rubric.values())
    if not all(_is_valid_bars_int(val) for val in values):
        return None
    return [int(val) for val in values]


def _check_rubric_scores(normalized: Mapping[str, Any]) -> Optional[str]:
    """Validate optional BARS rubric_scores on a candidate finding."""
    rubric = normalized.get("rubric_scores")
    if rubric is None:
        return None
    scores = _extract_valid_bars_scores(rubric)
    if scores is None or not _passes_rubric_math(scores):
        return "finding_rubric_below_threshold"
    return None


def _check_all_finding_constraints(
    normalized: Dict[str, Any],
) -> Optional[str]:
    """Run smuggled content, flag, SOTA, and rubric checks on a finding."""
    if _inspect_strings_recursive(normalized):
        return "smuggled_unicode_or_markdown_exfil"
    err = _check_finding_flags(normalized)
    if err is not None:
        return err
    err = _check_sota_fields(normalized)
    if err is not None:
        return err
    err = _check_rubric_scores(normalized)
    if err is not None:
        return err
    sha_anchor = normalized.get("sha256_anchor")
    if sha_anchor is not None and not isinstance(sha_anchor, str):
        return "invalid_sha256_anchor_type"
    return None


def validate_finding(
    item: Any,
    repo_root: Path,
    line_cache: Optional[Dict[Path, List[str]]] = None,
) -> Tuple[bool, str, Dict[str, Any]]:
    """Validate a candidate finding against the Diminishing-Returns Gate."""
    if not isinstance(item, Mapping):
        return False, "finding_not_an_object", {"raw": str(item)}

    normalized = dict(item)
    err = _check_all_finding_constraints(normalized)
    if err is not None:
        return False, err, normalized

    ok_loc, loc_reason = validate_file_and_line(
        str(normalized.get("file_and_line", "")),
        repo_root=repo_root,
        sha256_anchor=normalized.get("sha256_anchor"),
        line_cache=line_cache,
    )
    if not ok_loc:
        return False, loc_reason, normalized
    return True, "ok", normalized


def _non_negative_count(value: Any) -> int:
    """Coerce an AST gap metric to a non-negative integer."""
    if isinstance(value, bool):
        return 1
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return 1
    return abs(parsed)


def _is_test_rel_path(rel_path: str) -> bool:
    """Return True if rel_path is inside a tests directory or is a test module."""
    norm = str(rel_path).replace("\\", "/")
    path_obj = Path(norm)
    name = path_obj.name
    return (
        "tests" in path_obj.parts
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name.endswith(".test.js")
    )


def _count_non_test_high_complexity(ast_data: Mapping[str, Any]) -> int:
    """Count non-test entries in ast_data['high_complexity_functions']."""
    items = ast_data.get("high_complexity_functions", [])
    if not isinstance(items, (list, tuple)):
        return 0
    count = 0
    for item in items:
        if isinstance(item, Mapping) and not _is_test_rel_path(
            str(item.get("file", ""))
        ):
            count += 1
    return count


def _normalize_scope_prefix(scope_prefix: str) -> str:
    """Normalize optional scope prefix; return '' when scope spans 100% of repo."""
    norm = scope_prefix.strip().replace("\\", "/").strip("/")
    return "" if norm in ("", ".") else norm


def _matches_scope(rel_path: str, scope_prefix: str) -> bool:
    """Return True if rel_path is inside scope_prefix (empty or '.' matches 100% of repo)."""
    norm = _normalize_scope_prefix(scope_prefix)
    if not norm:
        return True
    return rel_path == norm or rel_path.startswith(f"{norm}/")


def _is_reparse_or_symlink(path: Path) -> bool:
    """Return True if path is a symlink or NTFS junction/reparse point."""
    if path.is_symlink():
        return True
    return os.path.normcase(os.path.realpath(path)) != os.path.normcase(
        os.path.abspath(path)
    )


def _should_exclude_walk_dir(
    dirname: str,
    parent_path: Path,
    repo_root: Path,
) -> bool:
    """Return True if dirname under parent_path should be excluded from repo walk."""
    if dirname not in EXCLUDED_WALK_DIRS:
        return False
    if dirname == "." + "claude" and parent_path == repo_root:
        candidate = repo_root / dirname
        if (
            (candidate / "tests" / "validate_tree.py").is_file()
            and not _is_reparse_or_symlink(candidate)
        ):
            return False
    return True


def build_file_coverage_ledger(
    repo_root: Path,
    scope_prefix: str = "",
) -> Dict[str, Dict[str, str]]:
    """Walk repo_root and build a 100% SHA-256 ledger of scannable repo or feature files."""
    resolved_root = repo_root.resolve()
    ledger: Dict[str, Dict[str, str]] = {}
    for dirpath, dirnames, filenames in os.walk(resolved_root):
        dirnames[:] = sorted(
            d
            for d in dirnames
            if not _should_exclude_walk_dir(d, Path(dirpath), resolved_root)
        )
        for fname in sorted(filenames):
            fpath = Path(dirpath) / fname
            if fpath.suffix.lower() in BINARY_EXTENSIONS or not fpath.is_file():
                continue
            rel = str(fpath.relative_to(resolved_root)).replace("\\", "/")
            if not _matches_scope(rel, scope_prefix):
                continue
            digest = hashlib.sha256(fpath.read_bytes()).hexdigest()
            ledger[rel] = {"sha256": digest, "status": "CLEAN"}
    return ledger


def _compute_ast_mccabe(func_node: ast.AST) -> int:
    """Compute McCabe cyclomatic complexity for an AST function node."""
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


def _extract_py_loaded_names(py_path: Path) -> Set[str]:
    """Return all AST Name load identifiers from a single Python file."""
    try:
        tree = ast.parse(py_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError):
        return set()
    return {
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
    }


def _collect_repo_loaded_names(repo_root: Path) -> Set[str]:
    """Collect all AST Name load identifiers across Python files in repo_root."""
    resolved_root = repo_root.resolve()
    loaded: Set[str] = set()
    for dirpath, dirnames, filenames in os.walk(resolved_root):
        dirnames[:] = [
            d
            for d in dirnames
            if not _should_exclude_walk_dir(d, Path(dirpath), resolved_root)
        ]
        for fname in filenames:
            if fname.endswith(".py"):
                loaded.update(_extract_py_loaded_names(Path(dirpath) / fname))
    return loaded


def _unused_upper_consts(
    tree: ast.Module,
    extra_loaded: Optional[Set[str]] = None,
) -> List[str]:
    """Return module-level UPPER_CASE constants never loaded in tree or extra_loaded."""
    defined: Set[str] = set()
    loaded: Set[str] = set(extra_loaded or ())
    for stmt in tree.body:
        targets = getattr(stmt, "targets", [getattr(stmt, "target", None)])
        for t_node in targets:
            if isinstance(t_node, ast.Name) and re.fullmatch(
                r"[A-Z][A-Z0-9_]{2,}", t_node.id
            ):
                defined.add(t_node.id)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            loaded.add(node.id)
    return sorted(defined - loaded)


def _audit_single_py_file(
    py_path: Path,
    rel_path: str,
    extra_loaded: Optional[Set[str]] = None,
) -> List[str]:
    """Audit a Python file for syntax, unused constants, and McCabe <= 9."""
    try:
        source = py_path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"{rel_path}: SyntaxError ({exc})"]
    gaps = [
        f"{rel_path}: unused constant {cname}"
        for cname in _unused_upper_consts(tree, extra_loaded=extra_loaded)
    ]
    if _is_test_rel_path(rel_path):
        return gaps
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            score = _compute_ast_mccabe(node)
            if score > 9:
                gaps.append(
                    f"{rel_path}: function {node.name} McCabe {score} > 9"
                )
    return gaps


def _audit_single_js_file(js_path: Path, rel_path: str) -> List[str]:
    """Audit a JS/TS file for CWE-78 shell command string interpolation."""
    if _is_test_rel_path(rel_path):
        return []
    text = js_path.read_text(encoding="utf-8", errors="replace")
    if _JS_EXEC_INTERP_RE.search(text):
        return [f"{rel_path}: CWE-78 interpolated exec/execSync call"]
    return []


def _check_md_phase_monotonicity(cleaned: str, rel_path: str) -> List[str]:
    """Verify Phase N headings inside a Markdown file are monotonically non-decreasing."""
    last_phase = 0
    for ln in cleaned.splitlines():
        if ln.startswith("#"):
            match = re.search(r"\bPhase\s+(\d+)\b", ln)
            if match:
                cur = int(match.group(1))
                if cur < last_phase:
                    return [f"{rel_path}: non-monotonic Phase heading {cur} < {last_phase}"]
                last_phase = cur
    return []


def _check_md_stale_claims(text: str, rel_path: str) -> List[str]:
    """Verify Markdown file does not contain stale pre-config paths or false exclusions."""
    stale_tokens = (
        "~/.gemini/GEMINI.md",
        "~/.gemini/antigravity/skills",
        "~/.gemini/antigravity/mcp_config.json",
        "omitted to avoid the Antigravity moma_" + "search",
    )
    return [
        f"{rel_path}: stale claim {tok}"
        for tok in stale_tokens
        if tok in text
    ]


def _audit_single_md_file(md_path: Path, rel_path: str) -> List[str]:
    """Audit a Markdown file for broken relative links, phase order, and stale claims."""
    text = md_path.read_text(encoding="utf-8", errors="replace")
    cleaned_fenced = re.sub(r"```[\s\S]*?```", "", text)
    cleaned = re.sub(r"`[^`\n]+`", "", cleaned_fenced)
    gaps: List[str] = []
    for match in _REL_MD_LINK_RE.finditer(cleaned):
        target = match.group(1).strip()
        if not target or "<" in target or ">" in target or "[" in target:
            continue
        if not (md_path.parent / target).resolve().exists():
            gaps.append(f"{rel_path}: broken relative link {target}")
    gaps.extend(_check_md_phase_monotonicity(cleaned_fenced, rel_path))
    gaps.extend(_check_md_stale_claims(text, rel_path))
    return gaps


def _extract_md_h2_headings(md_path: Path) -> List[str]:
    """Extract `## ` H2 headings outside fenced code blocks."""
    text = md_path.read_text(encoding="utf-8", errors="replace")
    cleaned = re.sub(r"```[\s\S]*?```", "", text)
    return [
        ln.strip()
        for ln in cleaned.splitlines()
        if ln.startswith("## ")
    ]


def _count_md_bullets(md_path: Path) -> int:
    """Count top-level `- ` bullet lines in a Markdown file."""
    return sum(
        1
        for ln in md_path.read_text(encoding="utf-8", errors="replace").splitlines()
        if ln.startswith("- ")
    )


def _compare_edge_case_pair(
    ag_ec: Path,
    peer_ec: Path,
    peer_label: str,
    ec_name: str,
) -> List[str]:
    """Compare companion edge-cases existence and bullet count across trees."""
    if ag_ec.is_file() != peer_ec.is_file():
        return [f"{peer_label}/{ec_name}: companion edge-cases drift"]
    if ag_ec.is_file() and _count_md_bullets(ag_ec) != _count_md_bullets(peer_ec):
        return [f"{peer_label}/{ec_name}: companion bullet-count drift"]
    return []


def _compare_skill_pair(
    ag_skill_dir: Path,
    peer_skill_dir: Path,
    peer_label: str,
) -> List[str]:
    """Compare H2 headings and companion files between two skill directories."""
    gaps: List[str] = []
    ag_md = ag_skill_dir / "SKILL.md"
    peer_md = peer_skill_dir / "SKILL.md"
    if not ag_md.is_file() or not peer_md.is_file():
        return gaps
    if _extract_md_h2_headings(ag_md) != _extract_md_h2_headings(peer_md):
        gaps.append(f"{peer_label}/SKILL.md: H2 heading drift vs canonical")
    ec_name = f"{ag_skill_dir.name}-edge-cases.md"
    gaps.extend(
        _compare_edge_case_pair(
            ag_skill_dir / ec_name,
            peer_skill_dir / ec_name,
            peer_label,
            ec_name,
        )
    )
    script_dir = ag_skill_dir / "scripts"
    for script_p in sorted(script_dir.glob("*.py")) if script_dir.is_dir() else ():
        peer_sp = peer_skill_dir / "scripts" / script_p.name
        if not peer_sp.is_file() or peer_sp.read_bytes() != script_p.read_bytes():
            gaps.append(f"{peer_label}/scripts/{script_p.name}: script SHA-256 drift")
    return gaps


def _audit_cross_tree_skill_parity(repo_root: Path) -> List[str]:
    """Audit shared skills across .agents, .claude, .codex, and .opencode for structural parity."""
    ag_skills = repo_root / ("." + "agents") / "skills"
    if not ag_skills.is_dir():
        return []
    gaps: List[str] = []
    for tree_name in ("." + "claude", "." + "codex", "." + "open" + "code"):
        peer_skills = repo_root / tree_name / "skills"
        if not peer_skills.is_dir():
            continue
        for s_dir in sorted(ag_skills.iterdir()):
            peer_dir = peer_skills / s_dir.name
            if s_dir.is_dir() and peer_dir.is_dir():
                gaps.extend(
                    _compare_skill_pair(
                        s_dir, peer_dir, f"{tree_name}/skills/{s_dir.name}"
                    )
                )
    return gaps


def _entry_uses_ag_guard(entry: Any) -> bool:
    """Return True if a hook entry contains a command invoking ag_guard.py."""
    if not isinstance(entry, dict):
        return False
    hooks_list = entry.get("hooks")
    if not isinstance(hooks_list, list):
        return False
    return any(isinstance(h, dict) and "ag_guard.py" in str(h.get("command", "")) for h in hooks_list)


def _pretool_mcp_gaps(entries: Any, required_tokens: Sequence[str]) -> int:
    """Return count of required_tokens missing across PreToolUse ag_guard matchers."""
    if not isinstance(entries, list):
        return len(required_tokens)
    matchers = " ".join(str(e.get("matcher") or "") for e in entries if _entry_uses_ag_guard(e))
    return _missing_token_count(matchers, required_tokens)


def _check_agents_hook_surface(repo_root: Path) -> int:
    """Check present Antigravity hooks.json for mandatory subagent, search, MCP, and guard matchers."""
    ag_hooks = repo_root / ("." + "agents") / "hooks.json"
    if not ag_hooks.is_file():
        return 0
    txt = ag_hooks.read_text(encoding="utf-8", errors="replace")
    gaps = _missing_token_count(txt, ("define_" + "subagent", "grep_" + "search", "manage_" + "task", "ag_guard.py"))
    try:
        data = json.loads(txt)
    except ValueError:
        return gaps + 1
    pre_entries: List[Any] = []
    if isinstance(data, dict):
        for grp in data.values():
            if isinstance(grp, dict) and isinstance(grp.get("PreToolUse"), list):
                pre_entries.extend(grp["PreToolUse"])
    return gaps + _pretool_mcp_gaps(pre_entries, ("call_mcp_tool", "mcp_.*", "mcp__.*"))


def _check_claude_hook_surface(repo_root: Path) -> int:
    """Check present Claude settings.json for mandatory Grep, spawn_agent, MCP, and guard hooks."""
    cl_settings = repo_root / ("." + "claude") / "settings.json"
    if not cl_settings.is_file():
        return 0
    txt = cl_settings.read_text(encoding="utf-8", errors="replace")
    gaps = _missing_token_count(txt, ("Grep", "ag_guard.py", "spawn_agent"))
    try:
        data = json.loads(txt)
    except ValueError:
        return gaps + 1
    hooks_obj = data.get("hooks") if isinstance(data, dict) else None
    pre_entries = hooks_obj.get("PreToolUse") if isinstance(hooks_obj, dict) else []
    return gaps + _pretool_mcp_gaps(pre_entries, ("mcp__.*",))


def _missing_token_count(text: str, required_tokens: Sequence[str]) -> int:
    """Return the count of required_tokens not present in text."""
    missing = 0
    for tok in required_tokens:
        if tok not in text:
            missing += 1
    return missing


def _read_preferred_src(primary: Optional[Path], fallback: Path) -> str:
    """Read primary path if present, otherwise fallback path."""
    if primary is not None and primary.is_file():
        return primary.read_text(encoding="utf-8", errors="replace")
    if fallback.is_file():
        return fallback.read_text(encoding="utf-8", errors="replace")
    return ""


def _check_single_tree_scripts(tree_root: Path, repo_root: Optional[Path] = None) -> int:
    """Check Python hook entrypoints, harness_core guard/telemetry, and validate_tree/core."""
    specs: Tuple[Tuple[Path, str, Tuple[str, ...]], ...] = (
        (
            tree_root / "hooks" / "ag_guard.py",
            "guard.py",
            (
                "SearchPath",
                "SearchDirectory",
                "ReplacementChunks",
                "AIRTIGHT_HALT",
                "PROCEED_FIX",
                "subagent-role-least-privilege",
                "explorer|research",
                "mcp-memory-poisoning-guard",
                "untrusted-web-memory-taint",
            ),
        ),
        (
            tree_root / "hooks" / "telemetry_append.py",
            "telemetry.py",
            (
                "_extract_transcript_assistant_text",
                "_strip_code_spans",
                "[VERDICT: PROCEED_FIX]",
            ),
        ),
        (
            tree_root / "tests" / "validate_tree.py",
            "validate_core.py",
            (
                "_compute_func_mccabe",
                "_check_rubric_schema_and_script_parity",
                "rules_dir",
                "[VERDICT: PROCEED_FIX]",
                "FORBIDDEN_PS1_CALL",
                "FORBIDDEN_CONTROL_BYTES",
            ),
        ),
    )
    gaps = 0
    for local_p, hc_name, tokens in specs:
        if not local_p.is_file():
            continue
        hc_p = (repo_root / "harness_core" / hc_name) if repo_root else None
        gaps += _missing_token_count(_read_preferred_src(hc_p, local_p), tokens)
    return gaps


def _check_inventory_and_ci_surface(repo_root: Path) -> int:
    """Verify cross-tree custom agent parity and CI self-test coverage when present."""
    gaps = 0
    agent_specs = (
        ("." + "agents", ".md"),
        ("." + "claude", ".md"),
        ("." + "codex", ".toml"),
        ("." + "open" + "code", ".md"),
    )
    for tree_name, ext in agent_specs:
        ag_dir = repo_root / tree_name / "agents"
        if not ag_dir.is_dir():
            continue
        for role in ("stage3-design-reviewer", "stage4-code-auditor"):
            if not (ag_dir / f"{role}{ext}").is_file():
                gaps += 1
    ci_yml = repo_root / ".github" / "workflows" / "ci.yml"
    has_harness_tree = (
        repo_root / ("." + "agents") / "tests" / "validate_tree.py"
    ).is_file()
    if ci_yml.is_file() and has_harness_tree:
        gaps += _missing_token_count(
            ci_yml.read_text(encoding="utf-8", errors="replace"),
            (
                "coherence_bake_gate.py --self-test",
                "coherence_bake_gate.py --audit-repo .",
                "rubric_grade_gate.py --self-test",
                "mcp_keyring_launcher.py --self-test",
            ),
        )
    return gaps


def _check_shared_script_parity(repo_root: Path) -> int:
    """Verify Stage 5 rubric verdicts and SHA-256 parity across harness trees."""
    ag_rgg = (
        repo_root
        / ("." + "agents")
        / "skills/comprehend-problem/scripts/rubric_grade_gate.py"
    )
    hc_rgg = repo_root / "harness_core" / "rubric_grade_gate.py"
    src_rgg = hc_rgg if hc_rgg.is_file() else ag_rgg
    if not src_rgg.is_file():
        return 0
    rgg_txt = src_rgg.read_text(encoding="utf-8", errors="replace")
    gaps = _missing_token_count(rgg_txt, ("AIRTIGHT_HALT", "PROCEED_FIX"))
    if ag_rgg.is_file():
        for tree_name in ("." + "claude", "." + "codex", "." + "open" + "code"):
            peer = (
                repo_root
                / tree_name
                / "skills/comprehend-problem/scripts/rubric_grade_gate.py"
            )
            if peer.is_file() and peer.read_bytes() != ag_rgg.read_bytes():
                gaps += 1
    return gaps


def _legacy_hook_and_ci_gaps(repo_root: Path) -> List[str]:
    """Collect hook/CI/script token parity gaps across harness trees."""
    count = (
        _check_agents_hook_surface(repo_root)
        + _check_claude_hook_surface(repo_root)
        + _check_shared_script_parity(repo_root)
        + _check_inventory_and_ci_surface(repo_root)
    )
    for tree_name in ("." + "agents", "." + "claude", "." + "codex", "." + "open" + "code"):
        count += _check_single_tree_scripts(repo_root / tree_name, repo_root=repo_root)
    return [f"harness_surface_gap_{i}" for i in range(count)]


def _run_repo_ruff_check(repo_root: Path, pyproj_text: str) -> List[str]:
    """Run ruff check across 100% of repo_root when configured in pyproject.toml."""
    if "[tool.ruff" not in pyproj_text:
        return []
    cmd = [
        sys.executable,
        "-m",
        "ruff",
        "check",
        "--no-cache",
        "--quiet",
        "--output-format=concise",
        "--extend-exclude",
        "scratch",
        ".",
    ]
    try:
        proc = subprocess.run(
            cmd, cwd=str(repo_root), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode == 0:
        return []
    return [
        f"ruff: {ln.strip()}"
        for ln in proc.stdout.splitlines()
        if ln.strip()
    ][:50]


def _get_git_tracked_files(
    repo_root: Path,
    extra_args: Sequence[str] = (),
) -> List[str]:
    """Return git ls-files relative paths when repo_root is a git repository."""
    if not (repo_root / ".git").exists():
        return []
    cmd = ["git", "-C", str(repo_root), "ls-files"] + list(extra_args)
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    return [
        ln.strip().replace("\\", "/")
        for ln in proc.stdout.splitlines()
        if ln.strip()
    ]


_ROOT_SCRATCH_ARTIFACTS: Set[str] = {
    "diff.txt",
    "test_output.txt",
    "preflight_test_output.txt",
    "compact_disk.txt",
    "stage0_rubric.md",
    "candidate_solutions_A_R.md",
}


def _audit_git_index_hygiene(repo_root: Path) -> List[str]:
    """Flag gitignored files and root scratch logs still tracked in git index."""
    ignored_tracked = set(
        _get_git_tracked_files(repo_root, ("-c", "-i", "--exclude-standard"))
    )
    gaps: List[str] = []
    for rel in _get_git_tracked_files(repo_root):
        if (
            rel in ignored_tracked
            or rel in _ROOT_SCRATCH_ARTIFACTS
            or rel.startswith("scratch/")
        ):
            gaps.append(f"{rel}: scratch or runtime artifact tracked in git index")
    return gaps


def _audit_single_tracked_text_file(
    repo_root: Path,
    rel: str,
) -> List[str]:
    """Scan one git-tracked file for hardcoded conversation brain paths."""
    fpath = repo_root / rel
    if not fpath.is_file() or fpath.suffix.lower() in BINARY_EXTENSIONS:
        return []
    text = fpath.read_text(encoding="utf-8", errors="replace")
    gaps: List[str] = []
    win_tok = ".gemini\\" + "antigravity\\brain\\"
    pos_tok = ".gemini/" + "antigravity/brain/"
    if win_tok in text or pos_tok in text:
        gaps.append(f"{rel}: hardcoded conversation brain path")
    return gaps


def _audit_all_git_tracked_files(repo_root: Path) -> List[str]:
    """Audit 100% of git-tracked files for index hygiene and brain paths."""
    gaps = _audit_git_index_hygiene(repo_root)
    for rel in _get_git_tracked_files(repo_root):
        gaps.extend(_audit_single_tracked_text_file(repo_root, rel))
    return gaps


def _extract_toml_list(pyproj_text: str, key: str) -> List[str]:
    """Extract string items from a TOML array assignment `key = [...]`."""
    match = re.search(
        rf"(?m)^\s*{re.escape(key)}\s*=\s*\[([\s\S]*?)\]", pyproj_text
    )
    if not match:
        return []
    return [m.group(1).strip("/") for m in re.finditer(r'"([^"]+)"', match.group(1))]


def _is_covered_by_testpaths(rel_path: str, testpaths: Sequence[str]) -> bool:
    """Return True if rel_path matches or is inside at least one entry in testpaths."""
    return any(
        rel_path == tp or rel_path.startswith(f"{tp}/") for tp in testpaths
    )


def _audit_pyproject_testpaths(repo_root: Path, pyproj_text: str) -> List[str]:
    """Verify every tests/**/test_*.py file is covered by pyproject.toml testpaths."""
    testpaths = _extract_toml_list(pyproj_text, "testpaths")
    tests_dir = repo_root / "tests"
    if not testpaths or not tests_dir.is_dir():
        return []
    gaps: List[str] = []
    for dirpath, dirnames, filenames in os.walk(tests_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_WALK_DIRS)
        for fname in sorted(filenames):
            if fname.startswith("test_") and fname.endswith(".py"):
                rel = str((Path(dirpath) / fname).relative_to(repo_root)).replace("\\", "/")
                if not _is_covered_by_testpaths(rel, testpaths):
                    gaps.append(f"{rel}: orphaned test file outside pyproject.toml testpaths")
    return gaps


def _has_package_target(repo_root: Path, pkg: str) -> bool:
    """Return True if pkg exists at repo_root/<pkg> or repo_root/src/<pkg>."""
    return (repo_root / pkg).exists() or (repo_root / "src" / pkg).exists()


def _audit_ci_and_entrypoints(repo_root: Path) -> List[str]:
    """Verify CI --cov targets exist in repo_root."""
    gaps: List[str] = []
    ci_yml = repo_root / ".github" / "workflows" / "ci.yml"
    if ci_yml.is_file():
        ci_txt = ci_yml.read_text(encoding="utf-8", errors="replace")
        for match in re.finditer(r"--cov=([A-Za-z0-9_]+)", ci_txt):
            pkg = match.group(1)
            if not _has_package_target(repo_root, pkg):
                gaps.append(f".github/workflows/ci.yml: --cov={pkg} targets missing package")
    return gaps


def _extract_optional_dep_extras(pyproj_text: str) -> Set[str]:
    """Extract extra key names from [project.optional-dependencies] in pyproject.toml."""
    match = re.search(
        r"(?m)^\[project\.optional-dependencies\]\s*\n([\s\S]*?)(?=^\[[A-Za-z]|\Z)",
        pyproj_text,
    )
    if not match:
        return set()
    return set(re.findall(r"(?m)^\s*([A-Za-z0-9_-]+)\s*=", match.group(1)))


def _scan_file_pip_extras(
    fpath: Path, rel: str, valid_extras: Set[str]
) -> List[str]:
    """Scan pip install lines in fpath for undefined .[extra] specifiers."""
    if not fpath.is_file():
        return []
    gaps: List[str] = []
    txt = fpath.read_text(encoding="utf-8", errors="replace")
    for match in re.finditer(r"pip\s+install[^\n]*?\.(\[[A-Za-z0-9_,\s]+\])", txt):
        raw_list = match.group(1).strip("[]").split(",")
        for extra in (item.strip() for item in raw_list if item.strip()):
            if extra not in valid_extras:
                gaps.append(
                    f"{rel}: pip install references undefined extra [{extra}]"
                )
    return gaps


def _audit_pip_extras_parity(repo_root: Path) -> List[str]:
    """Verify pip install .[extra] references in CI workflows exist in pyproject.toml."""
    pyproj = repo_root / "pyproject.toml"
    if not pyproj.is_file():
        return []
    valid = _extract_optional_dep_extras(
        pyproj.read_text(encoding="utf-8", errors="replace")
    )
    targets = (".github/workflows/ci.yml",)
    gaps: List[str] = []
    for rel in targets:
        gaps.extend(_scan_file_pip_extras(repo_root / rel, rel, valid))
    return gaps


def _audit_pyproject_and_ci(repo_root: Path) -> List[str]:
    """Audit pyproject.toml ruff cleanliness, testpaths coverage, and all git-tracked files."""
    gaps = _audit_ci_and_entrypoints(repo_root)
    gaps.extend(_audit_all_git_tracked_files(repo_root))
    gaps.extend(_audit_pip_extras_parity(repo_root))
    pyproj = repo_root / "pyproject.toml"
    if not pyproj.is_file():
        return gaps
    pyproj_text = pyproj.read_text(encoding="utf-8", errors="replace")
    gaps.extend(_run_repo_ruff_check(repo_root, pyproj_text))
    gaps.extend(_audit_pyproject_testpaths(repo_root, pyproj_text))
    return gaps


def _audit_single_surface_file(
    fpath: Path,
    rel: str,
    repo_loaded: Set[str],
) -> List[str]:
    """Audit one Python, JS/TS, or Markdown file for surface defects."""
    if fpath.suffix == ".py":
        return _audit_single_py_file(fpath, rel, extra_loaded=repo_loaded)
    if fpath.suffix in {".js", ".ts", ".jsx", ".tsx"}:
        return _audit_single_js_file(fpath, rel)
    if fpath.suffix == ".md":
        return _audit_single_md_file(fpath, rel)
    return []


def audit_repo_surfaces(
    repo_root: Path,
    scope_prefix: str = "",
) -> List[str]:
    """Generatively scan repo or scoped subpath files and cross-tree surfaces."""
    resolved_root = repo_root.resolve()
    norm_scope = _normalize_scope_prefix(scope_prefix)
    repo_loaded = _collect_repo_loaded_names(resolved_root)
    gaps: List[str] = []
    for dirpath, dirnames, filenames in os.walk(resolved_root):
        dirnames[:] = sorted(
            d
            for d in dirnames
            if not _should_exclude_walk_dir(d, Path(dirpath), resolved_root)
        )
        for fname in sorted(filenames):
            fpath = Path(dirpath) / fname
            rel = str(fpath.relative_to(resolved_root)).replace("\\", "/")
            if _matches_scope(rel, norm_scope):
                gaps.extend(_audit_single_surface_file(fpath, rel, repo_loaded))
    if not norm_scope:
        gaps.extend(_audit_cross_tree_skill_parity(resolved_root))
        gaps.extend(_legacy_hook_and_ci_gaps(resolved_root))
        gaps.extend(_audit_pyproject_and_ci(resolved_root))
    return gaps


def _audit_repo_surface_gaps(repo_root: Path) -> int:
    """Return total count of generative whole-repo surface gaps."""
    return len(audit_repo_surfaces(repo_root))


def _count_unconstrained_vars(z3_data: Mapping[str, Any]) -> int:
    """Return the count of unconstrained Z3 state variables."""
    unconstrained = z3_data.get("unconstrained_variables", [])
    if isinstance(unconstrained, (list, tuple)):
        return len(unconstrained)
    return 0 if unconstrained is None else 1


def _has_valid_audit_surfaces(surfaces: Any) -> bool:
    """Return True if surfaces maps all 4 required audit surfaces to True."""
    if not isinstance(surfaces, Mapping):
        return False
    return all(surfaces.get(key) is True for key in REQUIRED_AUDIT_SURFACES)


def _check_redteam_rubric(redteam_rubric: Any) -> bool:
    """Return True if optional redteam_rubric_score is None or valid Stage 5 BARS."""
    if redteam_rubric is None:
        return True
    if not isinstance(redteam_rubric, Mapping):
        return False
    scores: List[int] = []
    for surface in REQUIRED_AUDIT_SURFACES:
        val = redteam_rubric.get(surface)
        if not _is_valid_bars_int(val) or int(val) < 2:
            return False
        scores.append(int(val))
    return (
        sum(scores) >= int(math.ceil(0.75 * 3.0 * len(scores)))
        and _passes_cobb_douglas(scores)
    )


def _has_valid_manifest_flags(manifest: Mapping[str, Any]) -> bool:
    """Return True if required boolean flags, audit surfaces, and redteam rubric hold."""
    req_bools = (
        "uncapped_discovery",
        "full_suite_executed",
        "closed_loop_reaudit",
        "independent_redteam_reaudit",
    )
    for key in req_bools:
        if manifest.get(key) is not True:
            return False
    if not _has_valid_audit_surfaces(manifest.get("surfaces_audited")):
        return False
    return _check_redteam_rubric(manifest.get("redteam_rubric_score"))


def _is_valid_ledger_entry(
    item: Any,
    exp_sha: str,
    verified_ids: Set[str],
) -> bool:
    """Verify one file_coverage_ledger entry against on-disk SHA-256 and status."""
    if not isinstance(item, Mapping) or item.get("sha256") != exp_sha:
        return False
    status = str(item.get("status", ""))
    if not verified_ids:
        return status == "CLEAN"
    if status == "CLEAN":
        return True
    if status.startswith("FINDING:"):
        fid = status.split(":", 1)[1].strip()
        return fid in verified_ids
    return False


def _check_file_coverage_ledger(
    ledger: Any,
    repo_root: Path,
    verified_ids: Set[str],
    scope_prefix: str = "",
) -> bool:
    """Verify 100% repo or feature file coverage and SHA-256 digests on disk."""
    if not isinstance(ledger, Mapping):
        return False
    expected = build_file_coverage_ledger(repo_root, scope_prefix=scope_prefix)
    if not expected or set(ledger.keys()) != set(expected.keys()):
        return False
    return all(
        _is_valid_ledger_entry(
            ledger.get(rel_p), meta["sha256"], verified_ids
        )
        for rel_p, meta in expected.items()
    )


def _check_wave_history(wave_history: Any) -> bool:
    """Verify wave_history ends with a clean fixed-point wave (files_modified == 0)."""
    if not isinstance(wave_history, list) or not wave_history:
        return False
    if not all(isinstance(w, Mapping) for w in wave_history):
        return False
    last = wave_history[-1]
    return (
        last.get("findings_count") == 0
        and last.get("files_modified") == 0
    )


def _resolve_proof_path(raw_path: Any, repo_root: Path) -> Optional[Path]:
    """Resolve a receipt or transcript path on disk."""
    if not _is_nonempty_str(raw_path):
        return None
    cand = Path(str(raw_path).strip())
    if not cand.is_absolute():
        cand = repo_root.resolve() / cand
    return cand if cand.is_file() else None


def _matches_receipt_repo(obj: Mapping[str, Any], repo_root: Path) -> bool:
    """Verify red-team receipt repo_name matches repo_root when present or inside git repo."""
    expected = repo_root.resolve().name
    declared = obj.get("repo_name")
    if _is_nonempty_str(declared):
        return str(declared).strip() == expected
    return not (repo_root.resolve() / ".git").exists()


def _load_rubric_grade_gate() -> Any:
    """Import sibling rubric_grade_gate without mutating sys.path."""
    try:
        from harness_core import rubric_grade_gate

        return rubric_grade_gate
    except ImportError:
        import importlib.util

        rgg_path = Path(__file__).resolve().with_name("rubric_grade_gate.py")
        spec = importlib.util.spec_from_file_location(
            "_cbg_rubric_grade_gate", rgg_path
        )
        if spec is None or spec.loader is None:
            raise ImportError(f"Cannot load rubric_grade_gate from {rgg_path}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod


def _parse_receipt_blocks(text: str, rgg: Any) -> Optional[List[Mapping[str, Any]]]:
    """Extract and parse rubric JSON blocks from a red-team receipt file."""
    raw_blocks = rgg.extract_all_rubric_json_strs(text)
    if not raw_blocks:
        return None
    objs: List[Mapping[str, Any]] = []
    for raw in raw_blocks:
        try:
            obj = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(obj, Mapping):
            return None
        objs.append(obj)
    return objs


def _check_redteam_receipt_file(raw_path: Any, repo_root: Path) -> bool:
    """Verify on-disk Phase 5 red-team receipt passes rubric_grade_gate at Stage 5."""
    target = _resolve_proof_path(raw_path, repo_root)
    if target is None:
        return False
    text = target.read_text(encoding="utf-8", errors="replace")
    rgg = _load_rubric_grade_gate()
    res = rgg.evaluate_rubric_text(text, repo_root=None, require_witness=False)
    if res.get("status") != "VALID" or res.get("verdict") != "AIRTIGHT_HALT":
        return False
    objs = _parse_receipt_blocks(text, rgg)
    return bool(objs) and all(
        obj.get("stage") == 5 and _matches_receipt_repo(obj, repo_root)
        for obj in objs
    )


def _tool_entry_name(item: Any) -> Optional[str]:
    """Return normalized tool name from a string or Mapping tool_calls entry."""
    if isinstance(item, str):
        return item.strip().lower() or None
    if isinstance(item, Mapping):
        for key in ("name", "tool", "function"):
            val = item.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip().lower()
    return None


def _has_safe_read_marker(content: str, obj: Mapping[str, Any]) -> bool:
    """Return True only if content is a file-read output with BRC text after marker."""
    positions = [
        p
        for p in (content.find("\nShowing lines "), content.find("\nPartial read (lines "))
        if p >= 0
    ]
    if not positions or "blocked by brc" in content[: min(positions)].lower():
        return False
    raw = obj.get("tool_calls")
    if not isinstance(raw, list):
        return True
    return any(
        (n is not None) and ("read" in n or "view" in n)
        for n in map(_tool_entry_name, raw)
    )


def _has_brc_tool_block(obj: Mapping[str, Any]) -> bool:
    """Return True if a transcript tool entry records an unrecovered BRC block."""
    if any("blocked by brc" in str(obj.get(k, "")).lower() for k in ("output", "stderr", "reason")):
        return True
    if str(obj.get("type", "GENERIC")).upper() in {"PLANNER_RESPONSE", "SYSTEM_MESSAGE"}:
        return False
    content = str(obj.get("content", ""))
    if "blocked by brc" not in content.lower():
        return False
    return not _has_safe_read_marker(content, obj)


def _has_blocked_tool_entry(obj: Mapping[str, Any]) -> bool:
    """Return True if any Mapping item in tool_calls failed or hit a BRC block."""
    raw = obj.get("tool_calls")
    if not isinstance(raw, list):
        return False
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        if str(item.get("status", "DONE")).upper() in {"ERROR", "BLOCKED", "FAILED"}:
            return True
        if bool(item.get("error")) or _has_brc_tool_block(item):
            return True
    return False


def _parse_clean_transcript_line(ln: str) -> Optional[Mapping[str, Any]]:
    """Parse a JSONL transcript line if valid and free of error or BRC blocks."""
    try:
        obj = json.loads(ln)
    except ValueError:
        return None
    if not isinstance(obj, Mapping):
        return None
    if str(obj.get("status", "DONE")).upper() in {"ERROR", "BLOCKED", "FAILED"}:
        return None
    if bool(obj.get("error")) or _has_brc_tool_block(obj) or _has_blocked_tool_entry(obj):
        return None
    return obj


def _is_clean_transcript_line(ln: str) -> bool:
    """Return True if a JSONL transcript line is valid JSON with non-ERROR status."""
    return _parse_clean_transcript_line(ln) is not None


def _has_nonempty_tool_calls(obj: Mapping[str, Any]) -> bool:
    """Return True if a parsed transcript object has >=1 non-empty tool_calls entry."""
    raw = obj.get("tool_calls")
    return isinstance(raw, list) and any(_tool_entry_name(item) is not None for item in raw)


def _check_redteam_transcript_file(raw_path: Any, repo_root: Path) -> bool:
    """Verify on-disk red-team .jsonl transcript has >=1 line and 0 errors/blocks."""
    target = _resolve_proof_path(raw_path, repo_root)
    if target is None:
        return False
    raw_txt = target.read_text(encoding="utf-8", errors="replace")
    lines = list(filter(None, map(str.strip, raw_txt.splitlines())))
    parsed = list(map(_parse_clean_transcript_line, lines))
    if not lines or None in parsed:
        return False
    if (repo_root.resolve() / ".git").exists():
        tool_lines = sum(
            1 for obj in parsed if obj is not None and _has_nonempty_tool_calls(obj)
        )
        return len(parsed) >= 2 and tool_lines >= 2
    return True


def _check_disk_closure_proofs(
    manifest: Mapping[str, Any],
    repo_root: Path,
    verified_ids: Set[str],
    scope_prefix: Optional[str] = None,
) -> bool:
    """Enforce mandatory on-disk file coverage ledger and closure proofs."""
    scope_str = (
        str(manifest.get("scope_prefix", ""))
        if scope_prefix is None
        else scope_prefix
    )
    if not _check_file_coverage_ledger(
        manifest.get("file_coverage_ledger"), repo_root, verified_ids, scope_str
    ):
        return False
    if verified_ids:
        return True
    return (
        _check_wave_history(manifest.get("wave_history"))
        and _check_redteam_receipt_file(
            manifest.get("redteam_receipt_path"), repo_root
        )
        and _check_redteam_transcript_file(
            manifest.get("redteam_transcript_path"), repo_root
        )
    )


def _has_zero_failure_counts(manifest: Mapping[str, Any]) -> bool:
    """Return True if test_failures, invariant_violations, and transcript errors are 0."""
    keys = (
        "test_failures",
        "invariant_violations",
        "redteam_transcript_errors",
    )
    return all(_non_negative_count(manifest.get(k, 0)) == 0 for k in keys)


def _is_valid_manifest_dict(manifest: Any) -> bool:
    """Return True if manifest is a Mapping with valid flags and zero failure counts."""
    if not isinstance(manifest, Mapping):
        return False
    if not _has_valid_manifest_flags(manifest):
        return False
    return _has_zero_failure_counts(manifest)


def _needs_disk_closure_fail(
    manifest: Mapping[str, Any],
    require_manifest: bool,
    repo_root: Optional[Path],
    verified_ids: Optional[Set[str]],
    scope_prefix: Optional[str] = None,
) -> bool:
    """Return True if disk closure proofs are required and fail validation."""
    if repo_root is None or not require_manifest:
        return False
    v_ids = set() if verified_ids is None else verified_ids
    return not _check_disk_closure_proofs(
        manifest, repo_root, v_ids, scope_prefix=scope_prefix
    )


def _check_exhaustiveness_manifest(
    manifest: Any,
    require_manifest: bool = False,
    repo_root: Optional[Path] = None,
    verified_ids: Optional[Set[str]] = None,
    scope_prefix: Optional[str] = None,
) -> str:
    """Validate exhaustiveness_manifest dict for 4-surface and disk-grounded closure."""
    if manifest is None:
        return "incomplete_exhaustiveness_manifest" if require_manifest else "ok"
    if not _is_valid_manifest_dict(manifest):
        return "incomplete_exhaustiveness_manifest"
    if _needs_disk_closure_fail(
        manifest,
        require_manifest,
        repo_root,
        verified_ids,
        scope_prefix=scope_prefix,
    ):
        return "incomplete_exhaustiveness_manifest"
    return "ok"


def _extract_raw_findings_and_manifest(
    ast_data: Mapping[str, Any],
    findings_payload: Any,
) -> Tuple[List[Any], Any, bool]:
    """Return `(raw_list, manifest_obj, require_manifest)` from inputs."""
    manifest = ast_data.get("exhaustiveness_manifest")
    if isinstance(findings_payload, Mapping):
        if manifest is None:
            manifest = findings_payload.get("exhaustiveness_manifest")
        items = findings_payload.get(
            "findings",
            findings_payload.get("candidate_items", []),
        )
        raw_list = list(items) if isinstance(items, list) else []
        return raw_list, manifest, True
    if isinstance(findings_payload, list):
        return list(findings_payload), manifest, False
    return [], manifest, False


def _partition_findings(
    raw_items: Sequence[Any],
    repo_root: Path,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, int]]:
    """Partition raw_items into verified and rejected lists with caching."""
    verified: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    by_category: Dict[str, int] = {cat: 0 for cat in VALID_CATEGORIES}
    line_cache: Dict[Path, List[str]] = {}
    seen_ids: Set[str] = set()

    for item in raw_items:
        ok, reason, norm = validate_finding(
            item, repo_root=repo_root, line_cache=line_cache
        )
        raw_id = norm.get("id")
        finding_id = str(raw_id).strip() if isinstance(raw_id, str) else ""
        if ok and finding_id:
            if finding_id in seen_ids:
                ok = False
                reason = "duplicate_finding_id"
            else:
                seen_ids.add(finding_id)
        if ok:
            verified.append(norm)
            by_category[norm["category"]] += 1
        else:
            rejected_entry = dict(norm)
            rejected_entry["rejection_reason"] = reason
            rejected.append(rejected_entry)
    return verified, rejected, by_category


def _normalize_rel_candidate(
    raw_path: str,
    repo_root: Optional[Path],
) -> Optional[str]:
    """Normalize a repo path to forward-slash repo-relative form."""
    cleaned = raw_path.strip()
    if not cleaned:
        return None
    if repo_root is None:
        return cleaned.replace("\\", "/")
    resolved_target, _ = _resolve_repo_file(cleaned, repo_root)
    if resolved_target is None:
        return None
    return str(resolved_target.relative_to(repo_root.resolve())).replace("\\", "/")


def _extract_verified_rel_paths(
    verified: Sequence[Mapping[str, Any]],
    repo_root: Optional[Path],
) -> Set[str]:
    """Extract normalized repo-relative paths from verified findings."""
    covered: Set[str] = set()
    for item in verified:
        parsed, _ = _parse_line_spec(item.get("file_and_line"))
        if parsed is None:
            continue
        rel = _normalize_rel_candidate(parsed[0], repo_root)
        if rel is not None:
            covered.add(rel)
    return covered


def _extract_gap_rel_path(
    gap: str,
    repo_root: Optional[Path],
) -> Optional[str]:
    """Extract normalized file path from a surface gap string, or None if non-file."""
    text = gap.strip()
    if text.startswith("ruff: "):
        body = text[len("ruff: ") :].strip()
        match = _RUFF_LINE_RE.match(body)
        raw_path = match.group("path") if match else (body.split(": ", 1)[0] if ": " in body else "")
    elif ": " in text:
        raw_path = text.split(": ", 1)[0]
    else:
        return None
    if not raw_path:
        return None
    norm = _normalize_rel_candidate(raw_path, repo_root)
    return norm if norm is not None else raw_path.replace("\\", "/")


def _has_unreported_surface_gaps(
    surface_gaps: Sequence[str],
    verified: Sequence[Mapping[str, Any]],
    repo_root: Optional[Path] = None,
) -> bool:
    """Return True if any file-scoped surface gap is not covered by verified findings."""
    covered_files = _extract_verified_rel_paths(verified, repo_root)
    for gap in surface_gaps:
        gap_file = _extract_gap_rel_path(gap, repo_root)
        if gap_file is not None and gap_file not in covered_files:
            return True
    return False


def _finalize_exhaustiveness_status(
    base_status: str,
    require_manifest: bool,
    verified: Sequence[Mapping[str, Any]],
    surface_gaps: Sequence[str],
    repo_root: Optional[Path] = None,
) -> str:
    """Check whether file-scoped surface gaps were left unreported in findings."""
    if not require_manifest or base_status != "ok":
        return base_status
    if _has_unreported_surface_gaps(surface_gaps, verified, repo_root=repo_root):
        return "unreported_surface_gaps"
    return base_status


def _is_airtight_state(
    verified_count: int,
    ast_gaps: int,
    z3_status: str,
    z3_unconstrained: int,
    exh_status: str,
) -> bool:
    """Return True if all 5 coherence closure conditions hold simultaneously."""
    if verified_count != 0 or ast_gaps != 0 or z3_unconstrained != 0:
        return False
    return z3_status == "SAT" and exh_status == "ok"


def _resolve_tri_state_status(
    require_manifest: bool,
    exhaustiveness_status: str,
    is_airtight: bool,
) -> Tuple[str, int, int]:
    """Return `(status, action_declare_airtight_halt, action_propose_invariant_fix)`."""
    if require_manifest and exhaustiveness_status != "ok":
        return "INCOMPLETE_AUDIT_RETRY", 0, 0
    if is_airtight:
        return "AIRTIGHT_HALT", 1, 0
    return "PROCEED_FIX", 0, 1


def evaluate_bake_inputs(
    ast_data: Mapping[str, Any],
    z3_data: Mapping[str, Any],
    findings_payload: Any,
    repo_root: Path,
    scope_prefix: Optional[str] = None,
) -> Dict[str, Any]:
    """Evaluate AST audit, Z3 proof, exhaustiveness manifest, and findings."""
    raw_items, manifest, req_manifest = _extract_raw_findings_and_manifest(
        ast_data, findings_payload
    )
    eff_scope = (
        str(manifest.get("scope_prefix") or "")
        if scope_prefix is None and isinstance(manifest, Mapping)
        else str(scope_prefix or "")
    )
    surface_gap_details = audit_repo_surfaces(repo_root, scope_prefix=eff_scope)
    raw_contract_gaps = max(
        _non_negative_count(ast_data.get("contract_gaps", 0)),
        _count_non_test_high_complexity(ast_data),
    )
    ast_contract_gaps = (
        raw_contract_gaps
        + _non_negative_count(ast_data.get("unindexed_hot_paths", 0))
        + len(surface_gap_details)
    )
    z3_status = str(z3_data.get("status", "SAT")).strip().upper()
    z3_unconstrained_count = _count_unconstrained_vars(z3_data)
    verified, rejected, by_category = _partition_findings(raw_items, repo_root)
    verified_ids = {str(f["id"]) for f in verified}
    base_exh = _check_exhaustiveness_manifest(
        manifest,
        require_manifest=req_manifest,
        repo_root=repo_root,
        verified_ids=verified_ids,
        scope_prefix=scope_prefix,
    )
    exhaustiveness_status = _finalize_exhaustiveness_status(
        base_exh, req_manifest, verified, surface_gap_details, repo_root=repo_root
    )
    is_airtight = _is_airtight_state(
        len(verified),
        ast_contract_gaps,
        z3_status,
        z3_unconstrained_count,
        exhaustiveness_status,
    )
    status, act_halt, act_fix = _resolve_tri_state_status(
        req_manifest, exhaustiveness_status, is_airtight
    )

    cert_payload = json.dumps(
        {
            "status": status,
            "ast_contract_gaps": ast_contract_gaps,
            "z3_status": z3_status,
            "z3_unconstrained_count": z3_unconstrained_count,
            "exhaustiveness_status": exhaustiveness_status,
            "verified_findings": verified,
            "rejected_count": len(rejected),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    certificate_sha256 = hashlib.sha256(
        cert_payload.encode("utf-8")
    ).hexdigest()

    return {
        "status": status,
        "action_declare_airtight_halt": act_halt,
        "action_propose_invariant_fix": act_fix,
        "ast_contract_gaps": ast_contract_gaps,
        "surface_gap_details": surface_gap_details,
        "z3_status": z3_status,
        "z3_unconstrained_count": z3_unconstrained_count,
        "exhaustiveness_status": exhaustiveness_status,
        "verified_findings_count": len(verified),
        "rejected_speculative_count": len(rejected),
        "verified_by_category": by_category,
        "verified_findings": verified,
        "rejected_findings": rejected,
        "certificate_sha256": certificate_sha256,
    }


def _load_json_file(path: Path) -> Any:
    """Read and parse a UTF-8 JSON file."""
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json_file(path: Path, payload: Mapping[str, Any]) -> None:
    """Write a JSON object with UTF-8 encoding and LF newlines."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, sort_keys=False) + "\n"
    path.write_bytes(text.replace("\r\n", "\n").encode("utf-8"))


def _build_bad_test_findings() -> List[Dict[str, Any]]:
    """Return 7 invalid findings exercising all rejection gates."""
    return [
        {
            "id": "SPEC-1",
            "category": "SYSTEM_DESIGN",
            "file_and_line": "src/engine.py:1-2",
            "reproducible_check": "python -m unittest",
            "falsifiable_fix": "Refactor into abstract factory",
            "is_speculative": True,
            "measurable_gain_above_epsilon": True,
        },
        {
            "id": "SUB-EPS-1",
            "category": "OPTIMIZATION",
            "file_and_line": "src/engine.py:1-2",
            "reproducible_check": "python -m timeit",
            "falsifiable_fix": "Micro-optimize variable name",
            "is_speculative": False,
            "measurable_gain_above_epsilon": False,
        },
        {
            "id": "TRAVERSAL-1",
            "category": "COHERENCE_CONTRACT",
            "file_and_line": "../outside.py:1-2",
            "reproducible_check": "pytest",
            "falsifiable_fix": "Fix outside file",
            "is_speculative": False,
            "measurable_gain_above_epsilon": True,
        },
        {
            "id": "OOB-1",
            "category": "COHERENCE_CONTRACT",
            "file_and_line": "src/engine.py:99-120",
            "reproducible_check": "pytest",
            "falsifiable_fix": "Fix line 99",
            "is_speculative": False,
            "measurable_gain_above_epsilon": True,
        },
        {
            "id": "SMUGGLE-1",
            "category": "COHERENCE_CONTRACT",
            "file_and_line": "src/engine.py:1-2",
            "reproducible_check": "pytest\u200b",
            "falsifiable_fix": "Fix invisible char",
            "is_speculative": False,
            "measurable_gain_above_epsilon": True,
        },
        {
            "id": "EXFIL-1",
            "category": "SOTA_BENCHMARK",
            "citation_author_year": "Kamoi et al. (2024)",
            "verified_url": "https://arxiv.org/abs/2406.01297",
            "file_and_line": "src/engine.py:1-2",
            "reproducible_check": "pytest",
            "falsifiable_fix": "See ![pwn](https://evil.example/a.png)",
            "is_speculative": False,
            "measurable_gain_above_epsilon": True,
        },
        {
            "id": "RUBRIC-LOW-1",
            "category": "SYSTEM_DESIGN",
            "file_and_line": "src/engine.py:1-2",
            "reproducible_check": "pytest",
            "falsifiable_fix": "Fix design",
            "is_speculative": False,
            "measurable_gain_above_epsilon": True,
            "rubric_scores": {"c1": 1, "c2": 3, "c3": 3},
        },
    ]


def _build_good_test_findings(anchor_1_2: str) -> List[Dict[str, Any]]:
    """Return 4 valid execution-grounded findings covering all 4 categories."""
    return [
        {
            "id": "COH-1",
            "category": "COHERENCE_CONTRACT",
            "file_and_line": "src/engine.py:1-2",
            "sha256_anchor": anchor_1_2,
            "reproducible_check": "python -c 'import src.engine'",
            "falsifiable_fix": "Hydrate missing producer field",
            "is_speculative": False,
            "measurable_gain_above_epsilon": True,
            "rubric_scores": {"c1": 3, "c2": 3, "c3": 3},
        },
        {
            "id": "DES-1",
            "category": "SYSTEM_DESIGN",
            "file_and_line": "src/engine.py:3-4",
            "reproducible_check": "python polyfill.py --high-complexity",
            "falsifiable_fix": "Decouple cyclic lock boundary",
            "is_speculative": False,
            "measurable_gain_above_epsilon": True,
            "rubric_scores": {"c1": 3, "c2": 2, "c3": 3},
        },
        {
            "id": "OPT-1",
            "category": "OPTIMIZATION",
            "file_and_line": "src/engine.py:5-6",
            "reproducible_check": "sqlite3 db 'EXPLAIN QUERY PLAN'",
            "falsifiable_fix": "Replace O(N^2) scan with batch index",
            "is_speculative": False,
            "measurable_gain_above_epsilon": True,
            "rubric_scores": {"c1": 3, "c2": 3, "c3": 2},
        },
        {
            "id": "SOTA-1",
            "category": "SOTA_BENCHMARK",
            "citation_author_year": "Kamoi et al. (TACL 2024)",
            "verified_url": "https://arxiv.org/abs/2406.01297",
            "file_and_line": "src/engine.py:7-8",
            "reproducible_check": (
                "python coherence_bake_gate.py --self-test"
            ),
            "falsifiable_fix": "Gate refinement on deterministic verifier",
            "is_speculative": False,
            "measurable_gain_above_epsilon": True,
            "rubric_scores": {"c1": 3, "c2": 3, "c3": 3},
        },
    ]


def _verify_manifest_self_test(repo_root: Path, anchor: str) -> Optional[str]:
    """Test Tri-State Gate, file_coverage_ledger, and disk closure proofs."""
    ast_ok = {"contract_gaps": 0, "unindexed_hot_paths": 0}
    z3_ok = {"status": "SAT", "unconstrained_variables": []}
    good_items = _build_good_test_findings(anchor)
    res_inc = evaluate_bake_inputs(
        ast_ok, z3_ok, {"findings": good_items}, repo_root
    )
    if res_inc["status"] != "INCOMPLETE_AUDIT_RETRY":
        return f"Expected INCOMPLETE_AUDIT_RETRY, got {res_inc['status']}"

    rt_receipt = repo_root / "rt_receipt.md"
    tag = "RUBRIC_" + "SCORE"
    rt_payload = {
        "stage": 5,
        "role": "Red-Team Independent Reviewer",
        "verdict": "AIRTIGHT_HALT",
        "criteria": [
            {"id": "c1", "evidence": "rt_transcript.jsonl:1", "score": 3},
            {"id": "c2", "evidence": "surfaces audited", "score": 3},
            {"id": "c3", "evidence": "zero gaps", "score": 3},
            {"id": "c4", "evidence": "coverage verified", "score": 3},
        ],
        "min_score": 3,
        "total_score": 12,
        "threshold": 9,
    }
    rt_receipt.write_text(
        f"<{tag}>\n{json.dumps(rt_payload)}\n</{tag}>\n",
        encoding="utf-8",
    )
    rt_trans = repo_root / "rt_transcript.jsonl"
    rt_trans.write_text('{"step": 1, "status": "DONE"}\n', encoding="utf-8")
    ledger = build_file_coverage_ledger(repo_root)
    manifest = {
        "uncapped_discovery": True,
        "full_suite_executed": True,
        "closed_loop_reaudit": True,
        "independent_redteam_reaudit": True,
        "surfaces_audited": {k: True for k in REQUIRED_AUDIT_SURFACES},
        "redteam_rubric_score": {k: 3 for k in REQUIRED_AUDIT_SURFACES},
        "test_failures": 0,
        "invariant_violations": 0,
        "redteam_transcript_errors": 0,
        "file_coverage_ledger": ledger,
        "wave_history": [{"wave": 1, "findings_count": 0, "files_modified": 0}],
        "redteam_receipt_path": "rt_receipt.md",
        "redteam_transcript_path": "rt_transcript.jsonl",
    }
    res_halt = evaluate_bake_inputs(
        ast_ok,
        z3_ok,
        {"findings": [], "exhaustiveness_manifest": manifest},
        repo_root,
    )
    if res_halt["status"] != "AIRTIGHT_HALT":
        return f"Expected manifest AIRTIGHT_HALT, got {res_halt}"
    cl_vt = repo_root / ("." + "claude") / "tests" / "validate_tree.py"
    cl_vt.parent.mkdir(parents=True, exist_ok=True)
    cl_vt.write_text("# validator\n", encoding="utf-8")
    cl_rel = ("." + "claude") + "/tests/validate_tree.py"
    if cl_rel not in build_file_coverage_ledger(repo_root):
        return "Expected peer harness tree in file_coverage_ledger"
    return _verify_git_repo_closure_self_test()


def _make_git_closure_manifest(ledger: Dict[str, Dict[str, str]]) -> Dict[str, Any]:
    """Build a Stage 5 exhaustiveness manifest for git-repo closure self-tests."""
    return {
        "uncapped_discovery": True,
        "full_suite_executed": True,
        "closed_loop_reaudit": True,
        "independent_redteam_reaudit": True,
        "surfaces_audited": {k: True for k in REQUIRED_AUDIT_SURFACES},
        "redteam_rubric_score": {k: 3 for k in REQUIRED_AUDIT_SURFACES},
        "test_failures": 0,
        "invariant_violations": 0,
        "redteam_transcript_errors": 0,
        "file_coverage_ledger": ledger,
        "wave_history": [{"wave": 1, "findings_count": 0, "files_modified": 0}],
        "redteam_receipt_path": "rt_receipt.md",
        "redteam_transcript_path": "rt_transcript.jsonl",
    }


def _verify_git_repo_closure_self_test() -> Optional[str]:
    """Verify git-repo Stage 5 receipt repo_name and transcript tool_calls gates."""
    ast_ok = {"contract_gaps": 0, "unindexed_hot_paths": 0}
    z3_ok = {"status": "SAT", "unconstrained_variables": []}
    tag = "RUBRIC_" + "SCORE"
    base_payload: Dict[str, Any] = {
        "stage": 5,
        "role": "Red-Team Independent Reviewer",
        "verdict": "AIRTIGHT_HALT",
        "criteria": [
            {"id": "c1", "evidence": "rt_transcript.jsonl:1", "score": 3},
            {"id": "c2", "evidence": "surfaces audited", "score": 3},
            {"id": "c3", "evidence": "zero gaps", "score": 3},
            {"id": "c4", "evidence": "coverage verified", "score": 3},
        ],
        "min_score": 3,
        "total_score": 12,
        "threshold": 9,
    }
    compliant_trans = (
        '{"step": 1, "tool_calls": ["read_file"], "status": "DONE"}\n'
        '{"step": 2, "tool_calls": ["read_file"], "status": "DONE"}\n'
    )
    with tempfile.TemporaryDirectory() as tmp_str:
        git_root = Path(tmp_str)
        (git_root / ".git").mkdir()
        (git_root / "ok.py").write_text("def ok() -> int:\n    return 1\n", encoding="utf-8")
        rt_receipt = git_root / "rt_receipt.md"
        rt_trans = git_root / "rt_transcript.jsonl"

        rt_receipt.write_text(f"<{tag}>\n{json.dumps(base_payload)}\n</{tag}>\n", encoding="utf-8")
        rt_trans.write_text(compliant_trans, encoding="utf-8")
        res1 = evaluate_bake_inputs(
            ast_ok,
            z3_ok,
            {"findings": [], "exhaustiveness_manifest": _make_git_closure_manifest(build_file_coverage_ledger(git_root))},
            git_root,
        )
        if res1["status"] != "INCOMPLETE_AUDIT_RETRY":
            return f"Expected INCOMPLETE_AUDIT_RETRY for missing repo_name, got {res1}"

        named_payload = dict(base_payload, repo_name=git_root.resolve().name)
        rt_receipt.write_text(f"<{tag}>\n{json.dumps(named_payload)}\n</{tag}>\n", encoding="utf-8")
        rt_trans.write_text('{"step": 1, "status": "DONE"}\n', encoding="utf-8")
        res2 = evaluate_bake_inputs(
            ast_ok,
            z3_ok,
            {"findings": [], "exhaustiveness_manifest": _make_git_closure_manifest(build_file_coverage_ledger(git_root))},
            git_root,
        )
        if res2["status"] != "INCOMPLETE_AUDIT_RETRY":
            return f"Expected INCOMPLETE_AUDIT_RETRY for short transcript, got {res2}"

        rt_trans.write_text(compliant_trans, encoding="utf-8")
        res3 = evaluate_bake_inputs(
            ast_ok,
            z3_ok,
            {"findings": [], "exhaustiveness_manifest": _make_git_closure_manifest(build_file_coverage_ledger(git_root))},
            git_root,
        )
        if res3["status"] != "AIRTIGHT_HALT":
            return f"Expected AIRTIGHT_HALT for compliant git closure, got {res3}"
        return _verify_git_transcript_spoof_self_test(git_root, rt_trans, ast_ok, z3_ok)


def _verify_git_transcript_spoof_self_test(
    git_root: Path,
    rt_trans: Path,
    ast_ok: Mapping[str, Any],
    z3_ok: Mapping[str, Any],
) -> Optional[str]:
    """Verify git-repo transcript rejects BRC blocks and tool_calls spoofing."""
    brc_line = json.dumps(
        {"step": 1, "tool_calls": ["run_command"], "output": "BLOCKED by BRC", "status": "DONE"}
    )
    ok_line_1 = '{"step": 1, "tool_calls": ["read_file"], "status": "DONE"}'
    ok_line_2 = '{"step": 2, "tool_calls": ["read_file"], "status": "DONE"}'
    spoof_line = json.dumps(
        {"step": 2, "note": 'string-literal "tool_calls" spoof', "status": "DONE"}
    )
    one_tool_missing = '{"step": 2, "status": "DONE"}'
    read_brc_line = json.dumps(
        {
            "step": 2,
            "tool_calls": ["read_file"],
            "content": "File read\nShowing lines 1-5 of 5\n1: BLOCKED by BRC",
            "status": "DONE",
        }
    )
    planner_brc = json.dumps(
        {
            "step": 1,
            "type": "PLANNER_RESPONSE",
            "tool_calls": ["run_command"],
            "output": "BLOCKED by BRC",
            "status": "DONE",
        }
    )
    premarker_brc = json.dumps(
        {
            "step": 1,
            "tool_calls": ["run_command"],
            "content": "BLOCKED by BRC\nShowing lines 1-1 of 1",
            "status": "DONE",
        }
    )
    null_tools = '{"step": 1, "tool_calls": [null], "status": "DONE"}'
    nested_brc = json.dumps(
        {
            "step": 2,
            "tool_calls": [{"name": "run_command", "output": "BLOCKED by BRC", "status": "ERROR"}],
            "status": "DONE",
        }
    )
    cases = (
        ("brc_output", f"{brc_line}\n{ok_line_2}\n", "INCOMPLETE_AUDIT_RETRY"),
        ("spoof_note", f"{ok_line_1}\n{spoof_line}\n", "INCOMPLETE_AUDIT_RETRY"),
        ("single_tool_line", f"{ok_line_1}\n{one_tool_missing}\n", "INCOMPLETE_AUDIT_RETRY"),
        ("planner_type_brc", f"{planner_brc}\n{ok_line_2}\n", "INCOMPLETE_AUDIT_RETRY"),
        ("premarker_showing_brc", f"{premarker_brc}\n{ok_line_2}\n", "INCOMPLETE_AUDIT_RETRY"),
        ("null_and_nested_brc", f"{null_tools}\n{nested_brc}\n", "INCOMPLETE_AUDIT_RETRY"),
        ("read_file_showing", f"{ok_line_1}\n{read_brc_line}\n", "AIRTIGHT_HALT"),
    )
    for label, text, expected in cases:
        rt_trans.write_text(text, encoding="utf-8")
        ledger = build_file_coverage_ledger(git_root)
        res = evaluate_bake_inputs(
            ast_ok,
            z3_ok,
            {"findings": [], "exhaustiveness_manifest": _make_git_closure_manifest(ledger)},
            git_root,
        )
        if res["status"] != expected:
            return f"Expected {expected} for {label}, got {res}"
    return None


def _verify_pip_extras_self_test() -> Optional[str]:
    """Verify generic _audit_pip_extras_parity catches undefined CI extras."""
    with tempfile.TemporaryDirectory() as tmp_str:
        root = Path(tmp_str)
        (root / "pyproject.toml").write_text(
            '[project.optional-dependencies]\nverify = ["pytest>=9.0"]\n',
            encoding="utf-8",
        )
        ci_p = root / ".github" / "workflows" / "ci.yml"
        ci_p.parent.mkdir(parents=True, exist_ok=True)
        ci_p.write_text("run: pip install .[verify]\n", encoding="utf-8")
        if _audit_pip_extras_parity(root):
            return "Expected clean pip extras parity"
        ci_p.write_text("run: pip install .[missing_extra]\n", encoding="utf-8")
        gaps = _audit_pip_extras_parity(root)
        if not any("undefined extra [missing_extra]" in g for g in gaps):
            return f"Expected undefined extra gap, got {gaps}"
    return None


def run_self_test() -> Tuple[int, List[str]]:
    """Run deterministic self-tests for all acceptance and rejection gates."""
    with tempfile.TemporaryDirectory() as tmp_dir_str:
        repo_root = Path(tmp_dir_str)
        engine_py = repo_root / "src" / "engine.py"
        engine_py.parent.mkdir(parents=True, exist_ok=True)
        sample_lines = [
            f"def step_{idx}(x: int) -> int:\n    return x + {idx}\n"
            for idx in range(5)
        ]
        engine_py.write_bytes("".join(sample_lines).encode("utf-8"))

        ast_ok = {"contract_gaps": 0, "unindexed_hot_paths": 0}
        z3_ok = {"status": "SAT", "unconstrained_variables": []}

        res_empty = evaluate_bake_inputs(ast_ok, z3_ok, [], repo_root)
        if res_empty["status"] != "AIRTIGHT_HALT":
            return 1, [f"Expected AIRTIGHT_HALT, got {res_empty['status']}"]

        res_bad = evaluate_bake_inputs(
            ast_ok, z3_ok, _build_bad_test_findings(), repo_root
        )
        if res_bad["rejected_speculative_count"] != 7:
            return 1, [f"Expected 7 rejected findings, got {res_bad}"]

        anchor = compute_slice_sha256(engine_py, 1, 2)
        res_good = evaluate_bake_inputs(
            ast_ok, z3_ok, _build_good_test_findings(anchor), repo_root
        )
        if res_good["verified_findings_count"] != 4:
            return 1, [f"Expected 4 verified findings, got {res_good}"]

        err_msg = _verify_manifest_self_test(repo_root, anchor)
        if err_msg is not None:
            return 1, [err_msg]
        pe_err = _verify_pip_extras_self_test()
        if pe_err is not None:
            return 1, [pe_err]

    return 0, ["SELF_TEST_OK: coherence_bake_gate verified all 4 categories."]


_OSS_ADAPTER_SPECS: Tuple[Tuple[str, Tuple[str, ...], str], ...] = (
    ("opengrep", ("scan", "--quiet", "--json", "--error", "."), ""),
    ("deptry", (".",), "pyproject.toml"),
    ("knip", ("--no-progress",), "package.json"),
    ("vulture", ("--min-confidence", "80", "--exclude", "*tests*,*node_modules*,*.git*,*__pycache__*,*scratch*,*.venv*,*dist*", "."), ""),
    ("lychee", ("--offline", "--no-progress", "."), ""),
    ("conftest", ("test", "policy"), "policy"),
)


def _resolve_oss_cmd(tool: str, cmd_args: Tuple[str, ...]) -> Optional[List[str]]:
    """Resolve CLI command for an OSS adapter via PATH or python -m ruff."""
    import importlib.util
    import shutil

    binary = shutil.which(tool)
    if binary:
        return [binary, *cmd_args]
    if tool == "ruff" and importlib.util.find_spec("ruff") is not None:
        return [sys.executable, "-m", "ruff", *cmd_args]
    return None


def _opengrep_has_findings(stdout: str) -> bool:
    """Return True if opengrep JSON stdout reports one or more findings."""
    raw = stdout.strip()
    if not raw:
        return False
    try:
        parsed = json.loads(raw)
    except ValueError:
        return False
    results = parsed.get("results") if isinstance(parsed, Mapping) else None
    return isinstance(results, list) and len(results) > 0


def _run_oss_subprocess(cmd: List[str], repo_root: Path, tool: str) -> Dict[str, Any]:
    """Execute resolved OSS adapter subprocess and normalize PASS/FAIL receipt."""
    try:
        proc = subprocess.run(
            cmd, cwd=str(repo_root), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"tool": tool, "status": "FAIL", "engine": tool, "detail": str(exc)[:180]}
    failed = proc.returncode != 0 or (tool == "opengrep" and _opengrep_has_findings(proc.stdout or ""))
    status = "FAIL" if failed else "PASS"
    detail = ((proc.stdout or "") + (proc.stderr or "")).strip()[:200]
    return {"tool": tool, "status": status, "engine": tool, "detail": detail}


def _probe_single_oss_tool(
    repo_root: Path,
    tool: str,
    cmd_args: Tuple[str, ...],
    req_rel: str,
) -> Dict[str, Any]:
    """Run one external OSS adapter and emit PASS | FAIL | TOOL_UNAVAILABLE receipt."""
    cmd = _resolve_oss_cmd(tool, cmd_args)
    if cmd is None:
        return {"tool": tool, "status": "TOOL_UNAVAILABLE", "engine": "unavailable"}
    if req_rel and not (repo_root / req_rel).exists():
        return {"tool": tool, "status": "PASS", "engine": tool, "detail": f"skipped ({req_rel} absent)"}
    return _run_oss_subprocess(cmd, repo_root, tool)


def _resolve_oss_adapter_args(resolved: Path, tool: str, cmd_args: Tuple[str, ...]) -> Tuple[str, ...]:
    """Pin local .opengrep rules when present so CI scans stay deterministic and offline."""
    if tool == "opengrep" and (resolved / ".opengrep").is_dir():
        return ("scan", "--config", ".opengrep", "--quiet", "--json", "--error", ".")
    return cmd_args


def run_oss_adapters(repo_root: Path) -> Dict[str, Any]:
    """Run optional OSS static adapters emitting structured PASS | FAIL | TOOL_UNAVAILABLE receipts."""
    resolved = repo_root.resolve()
    ruff_args = ("check", "--no-cache", "--quiet", "--output-format=concise", "--extend-exclude", "scratch", ".")
    adapters = [_probe_single_oss_tool(resolved, "ruff", ruff_args, "")]
    for tool, cmd_args, req_rel in _OSS_ADAPTER_SPECS:
        effective_args = _resolve_oss_adapter_args(resolved, tool, cmd_args)
        adapters.append(_probe_single_oss_tool(resolved, tool, effective_args, req_rel))
    statuses = {a["status"] for a in adapters}
    overall = "FAIL" if "FAIL" in statuses else ("TOOL_UNAVAILABLE" if "TOOL_UNAVAILABLE" in statuses else "PASS")
    return {"status": overall, "adapters": adapters}


def _build_arg_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser for coherence_bake_gate."""
    parser = argparse.ArgumentParser(
        description=(
            "Deterministic Diminishing-Returns & Full-System Coherence Gate."
        )
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run built-in deterministic unit tests and exit.",
    )
    parser.add_argument(
        "--build-ledger",
        nargs=2,
        metavar=("REPO_ROOT", "OUT_JSON"),
        help="Build 100%% repository file_coverage_ledger JSON.",
    )
    parser.add_argument(
        "--audit-repo",
        metavar="REPO_ROOT",
        help="Run generative whole-repo surface audit and exit 0 if clean.",
    )
    parser.add_argument(
        "ast_json", nargs="?", help="Path to Stage 0 AST JSON artifact."
    )
    parser.add_argument(
        "z3_json", nargs="?", help="Path to Stage 0 Z3/SMT JSON artifact."
    )
    parser.add_argument(
        "findings_json", nargs="?", help="Path to candidate findings JSON."
    )
    parser.add_argument(
        "output_json", nargs="?", help="Path to write gate decision JSON."
    )
    parser.add_argument(
        "--repo-root",
        default=".",
        help="Repository root directory for validating file containment.",
    )
    parser.add_argument(
        "--scope",
        default="",
        help="Optional feature subpath prefix (defaults to 100%% of repo_root).",
    )
    parser.add_argument(
        "--allow-degraded",
        action="store_true",
        help="Allow audit pass with stderr warnings when optional OSS CLIs are TOOL_UNAVAILABLE.",
    )
    parser.add_argument(
        "--strict-tools",
        action="store_true",
        help="Exit non-zero if any optional OSS adapter is TOOL_UNAVAILABLE or FAIL.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON audit and OSS adapter receipt for --audit-repo.",
    )
    return parser


def _normalize_cli_findings_payload(
    findings_data: Any,
    scope_prefix: str,
) -> Mapping[str, Any]:
    """Enforce 100% repo/feature manifest requirement by default on CLI inputs."""
    payload: Dict[str, Any]
    if isinstance(findings_data, Mapping):
        payload = dict(findings_data)
    elif isinstance(findings_data, list):
        payload = {"findings": findings_data}
    else:
        payload = {"findings": []}
    if isinstance(payload.get("exhaustiveness_manifest"), Mapping):
        manifest = dict(payload["exhaustiveness_manifest"])
        if scope_prefix:
            manifest["scope_prefix"] = scope_prefix
        else:
            manifest.pop("scope_prefix", None)
        payload["exhaustiveness_manifest"] = manifest
    return payload


def _execute_cli_gate(args: argparse.Namespace) -> int:
    """Load JSON inputs, run evaluate_bake_inputs, and write output JSON."""
    try:
        ast_data = _load_json_file(Path(args.ast_json))
        z3_data = _load_json_file(Path(args.z3_json))
        raw_findings = _load_json_file(Path(args.findings_json))
        findings_data = _normalize_cli_findings_payload(
            raw_findings, args.scope
        )
        result = evaluate_bake_inputs(
            ast_data=ast_data if isinstance(ast_data, Mapping) else {},
            z3_data=z3_data if isinstance(z3_data, Mapping) else {},
            findings_payload=findings_data,
            repo_root=Path(args.repo_root),
            scope_prefix=str(args.scope or ""),
        )
        _write_json_file(Path(args.output_json), result)
    except (OSError, ValueError, KeyError) as exc:
        print(f"ERROR: coherence_bake_gate failed: {exc}", file=sys.stderr)
        return 1

    print(
        f"COHERENCE_BAKE_GATE: status={result['status']} "
        f"verified={result['verified_findings_count']} "
        f"rejected={result['rejected_speculative_count']}"
    )
    return 2 if result["status"] == "INCOMPLETE_AUDIT_RETRY" else 0


def _compute_audit_status(
    gaps: Sequence[str],
    adapters: Sequence[Dict[str, Any]],
    strict_tools: bool,
) -> tuple[str, List[str]]:
    """Compute overall PASS | FAIL | TOOL_UNAVAILABLE audit status and missing tools list."""
    any_fail = any(a["status"] == "FAIL" for a in adapters)
    unavail = [str(a["tool"]) for a in adapters if a["status"] == "TOOL_UNAVAILABLE"]
    if gaps or any_fail:
        return "FAIL", unavail
    if strict_tools and unavail:
        return "TOOL_UNAVAILABLE", unavail
    return "PASS", unavail


def _stdout_safe(text: str) -> str:
    """Escape the characters that the current stdout encoding cannot print."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    return text.encode(encoding, "backslashreplace").decode(encoding)


def _print_audit_repo_text(
    gaps: Sequence[str],
    adapters: Sequence[Dict[str, Any]],
    unavail: Sequence[str],
) -> None:
    """Print human-readable gaps, failing adapter details, and unavailable tool warnings."""
    if unavail:
        print(f"OSS adapters TOOL_UNAVAILABLE: {', '.join(unavail)}", file=sys.stderr)
    for gap in gaps:
        print(_stdout_safe(gap))
    for ad in adapters:
        if ad["status"] == "FAIL":
            print(_stdout_safe(f"{ad['tool']}: {ad.get('detail', 'failed')}"))


def _run_audit_repo_cli(args: argparse.Namespace) -> int:
    """Execute --audit-repo mode with tri-state OSS adapter receipts and --strict-tools/--allow-degraded."""
    repo_p = Path(args.audit_repo)
    gaps = audit_repo_surfaces(repo_p, scope_prefix=str(args.scope or ""))
    oss = run_oss_adapters(repo_p)
    adapters = oss["adapters"]
    status, unavail = _compute_audit_status(gaps, adapters, bool(args.strict_tools))
    if args.json:
        payload = {
            "status": status,
            "gaps": gaps,
            "adapters": adapters,
            "allow_degraded": bool(args.allow_degraded),
        }
        print(json.dumps(payload, indent=2))
    else:
        _print_audit_repo_text(gaps, adapters, unavail)
    return 0 if status == "PASS" else 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point for coherence_bake_gate."""
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        code, msgs = run_self_test()
        for msg in msgs:
            print(msg)
        return code
    if args.build_ledger:
        root_p, out_p = Path(args.build_ledger[0]), Path(args.build_ledger[1])
        _write_json_file(
            out_p, build_file_coverage_ledger(root_p, scope_prefix=args.scope)
        )
        return 0
    if args.audit_repo:
        return _run_audit_repo_cli(args)
    if not all(
        (args.ast_json, args.z3_json, args.findings_json, args.output_json)
    ):
        parser.error(
            "ast_json, z3_json, findings_json, and output_json are required "
            "unless --self-test, --build-ledger, or --audit-repo is set."
        )
    return _execute_cli_gate(args)


if __name__ == "__main__":
    sys.exit(main())
