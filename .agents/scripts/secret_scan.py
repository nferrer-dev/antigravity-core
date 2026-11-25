"""Pre-commit and file secret scanner for antigravity-core (Betterleaks + stdlib).

Scans staged git diffs (`--staged`) or explicit files (`--files ...`) for
hardcoded API keys, private keys, and high-entropy credential assignments.
If `betterleaks` or `gitleaks` is installed on PATH, runs it first and
combines results with the built-in deterministic detector suite.

Transcript safety: NEVER prints raw matched secret values; outputs only
`file:line`, rule ID, and an 8-character SHA-256 fingerprint (`sha256:xxxxxxxx`).

Usage:
    python secret_scan.py --staged
    python secret_scan.py --files <path1> [<path2> ...]
    python secret_scan.py --self-test
"""
import argparse
import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path

# Built-in vendor token rules (19 canonical rules shared with factory_state.py)
SECRET_RULES = (
    ("openai-api-key", re.compile(r"\bsk-(?:proj|svcacct|live)-[A-Za-z0-9_-]{20,}\b")),
    ("anthropic-api-key", re.compile(r"\bsk-ant-api03-[A-Za-z0-9_-]{20,}\b")),
    ("github-pat-classic", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("github-pat-fine", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{50,}\b")),
    ("google-api-key", re.compile(r"\bAIzaSy[A-Za-z0-9_-]{33}\b")),
    ("google-oauth-secret", re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{20,}\b")),
    ("aws-access-key-id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[0-9]{10,}-[A-Za-z0-9-]{10,}\b")),
    ("firecrawl-api-key", re.compile(r"\bfc-[a-f0-9]{32}\b")),
    ("tavily-api-key", re.compile(r"\btvly-[A-Za-z0-9_-]{20,}\b")),
    ("stripe-live-key", re.compile(r"\b(?:sk|rk)_live_[0-9a-zA-Z]{24,}\b")),
    ("huggingface-token", re.compile(r"\bhf_[A-Za-z0-9]{34,}\b")),
    ("npm-access-token", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b")),
    ("pypi-upload-token", re.compile(r"\bpypi-AgEIcHlwaS5vcmc[A-Za-z0-9_-]{50,}\b")),
    ("sendgrid-api-key", re.compile(r"\bSG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}\b")),
    ("url-userinfo", re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s/:@'\"]+:[^\s/@'\"]+@")),
    ("bearer", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._-]{16,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("Private-Key-Header", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----")),
)

# Generic secret key assignment pattern for Shannon entropy evaluation
GENERIC_ASSIGN_RE = re.compile(
    r"""(?i)\b(api[_-]?key|secret|token|password|client[_-]?secret|api[_-]?hash|tavilyApiKey)\b"""
    r"""\s*(?:["']?\s*[:=]\s*["']|=[A-Za-z0-9_-]*?)\s*([A-Za-z0-9/+_.-]{20,})"""
)

SAFE_PLACEHOLDERS = {
    "__REDACTED_IN_WINVAULT__",
    "YOUR_API_KEY_HERE",
    "REPLACE_ME",
    "EXAMPLE_TOKEN",
}
_PLACEHOLDER_SUBSTRINGS = ("REDACTED", "PLACEHOLDER", "EXAMPLE")


def shannon_entropy(text):
    """Calculate Shannon entropy in bits per character."""
    if not text:
        return 0.0
    length = len(text)
    counts = {}
    for ch in text:
        counts[ch] = counts.get(ch, 0) + 1
    return -sum((c / length) * math.log2(c / length) for c in counts.values())


def fingerprint(secret_val):
    """Return a transcript-safe 8-char SHA-256 fingerprint."""
    digest = hashlib.sha256(secret_val.encode("utf-8", errors="replace")).hexdigest()
    return "sha256:" + digest[:8]


def is_placeholder(val):
    """Return True if value is a known redacted/placeholder marker."""
    if val in SAFE_PLACEHOLDERS:
        return True
    upper = val.upper()
    return any(tok in upper for tok in _PLACEHOLDER_SUBSTRINGS)


def _has_alnum_mix(val):
    """Return True if val mixes lowercase, uppercase, and digits."""
    return (
        any(c.islower() for c in val)
        and any(c.isupper() for c in val)
        and any(c.isdigit() for c in val)
    )


def _has_hex_mix(val):
    """Return True if val is a >=32-char hexadecimal secret candidate."""
    return (
        len(val) >= 32
        and any(c in "0123456789" for c in val)
        and any(c in "abcdefABCDEF" for c in val)
    )


def _scan_vendor_rules(line, label, line_no):
    """Scan a single line against explicit vendor token regexes."""
    findings = []
    for rule_id, pattern in SECRET_RULES:
        for match in pattern.finditer(line):
            val = match.group(0)
            if not is_placeholder(val):
                findings.append(
                    {
                        "location": "%s:%d" % (label, line_no),
                        "rule": rule_id,
                        "fingerprint": fingerprint(val),
                    }
                )
    return findings


def _scan_generic_entropy(line, label, line_no):
    """Scan a single line for high-entropy generic secret assignments."""
    findings = []
    for match in GENERIC_ASSIGN_RE.finditer(line):
        key_name, val = match.group(1), match.group(2)
        if is_placeholder(val):
            continue
        ent = shannon_entropy(val)
        if ent > 4.2 and (_has_alnum_mix(val) or _has_hex_mix(val)):
            findings.append(
                {
                    "location": "%s:%d" % (label, line_no),
                    "rule": "high-entropy-secret(%s,H=%.2f)" % (key_name, ent),
                    "fingerprint": fingerprint(val),
                }
            )
    return findings


def scan_line(line, label, line_no):
    """Scan a single line of text and return transcript-safe finding dicts."""
    findings = _scan_vendor_rules(line, label, line_no)
    if findings:
        return findings
    return _scan_generic_entropy(line, label, line_no)


def scan_text(text, label):
    """Scan multi-line text and return list of findings."""
    results = []
    for idx, line in enumerate(text.splitlines(), start=1):
        results.extend(scan_line(line, label, idx))
    return results


def _iter_scannable_files(raw_p, skip_dirs):
    """Yield scannable file paths from a file or directory path."""
    p = Path(raw_p)
    if p.is_file():
        yield p
        return
    if not p.is_dir():
        return
    for child in sorted(p.rglob("*")):
        if child.is_file() and not any(part in skip_dirs for part in child.parts):
            yield child


def _find_external_scanner():
    """Return (tool_name, binary_path) for betterleaks or gitleaks, or (None, None)."""
    for name in ("betterleaks", "gitleaks"):
        found = shutil.which(name)
        if found:
            return name, found
    return None, None


def _find_git_root(start_dir):
    """Return nearest ancestor directory containing .git, or None."""
    for cand in (start_dir, *start_dir.parents):
        if (cand / ".git").exists():
            return cand
    return None


def _find_cfg_upward(start_path):
    """Search upward from start_path for .gitleaks.toml bounded by its .git root."""
    start = Path(start_path).resolve()
    cur = start if start.is_dir() else start.parent
    limit = _find_git_root(cur) or cur
    for cand in (cur, *cur.parents):
        cfg = cand / ".gitleaks.toml"
        if cfg.is_file():
            return cfg
        if cand == limit:
            break
    return None


def _resolve_gitleaks_config(target_path=None):
    """Locate canonical .gitleaks.toml at the script's .git root first, or bounded by target's .git root."""
    script_root = _find_git_root(Path(__file__).resolve().parent)
    if script_root is not None:
        repo_cfg = script_root / ".gitleaks.toml"
        if repo_cfg.is_file():
            return repo_cfg
    if target_path is None:
        return None
    return _find_cfg_upward(target_path)


def _run_external_dir_scan(paths):
    """Run betterleaks dir or gitleaks dir on target paths when installed on PATH."""
    engine, binary = _find_external_scanner()
    if not binary:
        return [], "tool_unavailable", "stdlib-only"
    findings = []
    for raw_p in paths:
        cmd = [binary, "dir", str(raw_p), "--redact", "--no-banner"]
        cfg = _resolve_gitleaks_config(raw_p)
        if cfg is not None:
            cmd.extend(["--config", str(cfg)])
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            findings.append(
                {
                    "location": str(raw_p),
                    "rule": "%s-dir" % engine,
                    "fingerprint": "redacted",
                }
            )
    return findings, "ok", engine


def scan_files_with_status(paths):
    """Scan paths via external scanner + stdlib rules and return findings + status receipt."""
    ext_findings, status, engine = _run_external_dir_scan(paths)
    findings = list(ext_findings)
    skip_dirs = {".git", "__pycache__", "node_modules", ".venv"}
    for raw_p in paths:
        for child in _iter_scannable_files(raw_p, skip_dirs):
            findings.extend(_scan_single_file(child))
    return {"findings": findings, "scanner_status": status, "scanner_engine": engine}


def scan_files(paths):
    """Scan a list of file or directory paths."""
    return scan_files_with_status(paths)["findings"]


_BINARY_SCAN_SUFFIXES = frozenset(
    {
        ".bin", ".exe", ".dll", ".so", ".dylib", ".pyc", ".pyo",
        ".png", ".jpg", ".jpeg", ".gif", ".ico", ".bmp", ".webp",
        ".pdf", ".zip", ".gz", ".tar", ".xz", ".7z",
        ".woff", ".woff2", ".sqlite", ".db", ".wasm", ".o", ".obj", ".lib", ".a",
    }
)
_TEXT_SCAN_SUFFIXES = frozenset(
    {
        ".py", ".pyi", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
        ".ps1", ".psm1", ".sh", ".bash", ".zsh", ".bat", ".cmd",
        ".env", ".json", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".conf",
        ".md", ".txt", ".xml", ".html", ".css", ".sql", ".rules", ".tmpl",
        ".go", ".rs", ".java", ".kt", ".dart", ".c", ".h", ".cpp", ".hpp",
    }
)


def _decode_scannable_bytes(path, raw):
    """Decode text or UTF-16 BOM payloads while skipping genuine binary artifacts."""
    suffix = path.suffix.lower()
    if suffix in _BINARY_SCAN_SUFFIXES:
        return None
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace").replace("\x00", "")
    is_text = suffix in _TEXT_SCAN_SUFFIXES or path.name.startswith(".env")
    if b"\x00" in raw and not is_text:
        return None
    return raw.replace(b"\x00", b"").decode("utf-8", errors="replace")


def _scan_single_file(path):
    """Scan a single non-binary file on disk."""
    try:
        raw = path.read_bytes()
    except OSError:
        return []
    text = _decode_scannable_bytes(path, raw)
    if text is None:
        return []
    return scan_text(text, str(path))


def _run_external_staged_scan(repo_root):
    """Run betterleaks or gitleaks on staged git changes if installed on PATH."""
    engine, binary = _find_external_scanner()
    if not binary:
        return [], "tool_unavailable", "stdlib-only"
    cmd = [binary, "git", "--staged", "--redact", "--no-banner"]
    cfg = _resolve_gitleaks_config(repo_root)
    if cfg is not None:
        cmd.extend(["--config", str(cfg)])
    res = subprocess.run(
        cmd,
        cwd=str(repo_root),
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        return [
            {
                "location": "git:staged",
                "rule": "%s-staged" % engine,
                "fingerprint": "redacted",
            }
        ], "ok", engine
    return [], "ok", engine


def _parse_staged_diff_lines(diff_stdout):
    """Scan added lines from git diff --cached unified=0 output."""
    findings = []
    current_file = "staged"
    line_no = 0
    for raw_line in diff_stdout.splitlines():
        if raw_line.startswith("+++ b/"):
            current_file = raw_line[6:].strip()
        elif raw_line.startswith("@@ "):
            m = re.search(r"\+(\d+)", raw_line)
            line_no = int(m.group(1)) if m else 1
        elif raw_line.startswith("+") and not raw_line.startswith("+++"):
            findings.extend(scan_line(raw_line[1:], current_file, line_no))
            line_no += 1
    return findings


def _run_staged_git_diff(repo_root):
    """Run git diff --cached and fail closed when git invocation fails."""
    try:
        diff_res = subprocess.run(
            ["git", "diff", "--cached", "--unified=0", "--no-color"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [
            {
                "location": "git:staged",
                "rule": "git-diff-failed",
                "fingerprint": fingerprint(str(exc)),
            }
        ]
    if diff_res.returncode != 0:
        detail = (diff_res.stderr or f"exit {diff_res.returncode}").strip()
        return [
            {
                "location": "git:staged",
                "rule": "git-diff-failed",
                "fingerprint": fingerprint(detail),
            }
        ]
    return _parse_staged_diff_lines(diff_res.stdout)


def scan_staged_with_status(repo_root):
    """Scan added lines in `git diff --cached` + external scanner with status receipt."""
    ext_findings, status, engine = _run_external_staged_scan(repo_root)
    findings = list(ext_findings)
    findings.extend(_run_staged_git_diff(repo_root))
    return {"findings": findings, "scanner_status": status, "scanner_engine": engine}


def scan_staged(repo_root):
    """Scan added lines in `git diff --cached` plus delegate to betterleaks/gitleaks."""
    return scan_staged_with_status(repo_root)["findings"]


def run_self_test():
    """Verify positive detection of synthetic tokens and zero raw secret leakage."""
    fake_openai = "sk-proj-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"
    fake_ghp = "ghp_" + "1234567890abcdefABCDEF1234567890abcd"
    fake_google = "AIzaSy" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q"
    sample = "\n".join(
        [
            'OPENAI_API_KEY = "%s"' % fake_openai,
            'GITHUB_TOKEN = "%s"' % fake_ghp,
            'GEMINI_KEY = "%s"' % fake_google,
            'SAFE_KEY = "__REDACTED_IN_WINVAULT__"',
        ]
    )
    hits = scan_text(sample, "synthetic.env")
    if len(hits) != 3:
        print("Self-test failed: expected 3 hits, got %d: %r" % (len(hits), hits))
        return 1
    serialized = str(hits)
    for raw_secret in (fake_openai, fake_ghp, fake_google):
        if raw_secret in serialized:
            print("Self-test failed: raw secret leaked in output")
            return 1
    print("secret_scan self-test: PASS (3/3 synthetic secrets caught, 0 leaked)")
    return 0


def _print_human_scan_report(findings, status):
    """Print text findings and optional external-scanner unavailability notice."""
    if status == "tool_unavailable":
        sys.stderr.write("secret_scan: scanner_status=tool_unavailable (stdlib scan active)\n")
    for f in findings:
        print("SECRET-SCAN BLOCK [%s] at %s (%s)" % (f["rule"], f["location"], f["fingerprint"]))


def _build_secret_adapters(engine, status, findings):
    """Build standardized tri-state adapter receipts for betterleaks and gitleaks."""
    out = []
    for name in ("betterleaks", "gitleaks"):
        if name == engine and status == "ok":
            out.append({"tool": name, "status": "FAIL" if findings else "PASS", "engine": name})
        else:
            found = shutil.which(name)
            st = "PASS" if found else "TOOL_UNAVAILABLE"
            out.append({"tool": name, "status": st, "engine": name if found else "unavailable"})
    return out


def _emit_scan_report(res, emit_json, strict_tools):
    """Print scan findings or JSON receipt and return process exit code."""
    findings = res["findings"]
    status = res["scanner_status"]
    strict_unavail = bool(strict_tools and status == "tool_unavailable")
    if emit_json:
        out_status = "BLOCKED" if findings else ("TOOL_UNAVAILABLE" if strict_unavail else "PASS")
        payload = {
            "status": out_status,
            "scanner_status": status,
            "scanner_engine": res["scanner_engine"],
            "adapters": _build_secret_adapters(res["scanner_engine"], status, findings),
            "findings": findings,
        }
        print(json.dumps(payload, indent=2))
    else:
        _print_human_scan_report(findings, status)
    return 1 if (findings or strict_unavail) else 0


def main():
    parser = argparse.ArgumentParser(description="Pre-commit and file secret scanner.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--staged", action="store_true", help="Scan staged git diff.")
    group.add_argument("--files", nargs="+", help="Scan explicit files or directories.")
    group.add_argument("--self-test", action="store_true", help="Run built-in self-test.")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON receipt.")
    parser.add_argument("--strict-tools", action="store_true", help="Fail if external scanner is unavailable.")
    args = parser.parse_args()

    if args.self_test:
        return run_self_test()

    repo_root = (
        _find_git_root(Path.cwd())
        or _find_git_root(Path(__file__).resolve().parent)
        or Path.cwd()
    )
    res = scan_staged_with_status(repo_root) if args.staged else scan_files_with_status(args.files)
    return _emit_scan_report(res, args.json, args.strict_tools)


if __name__ == "__main__":
    sys.exit(main())
