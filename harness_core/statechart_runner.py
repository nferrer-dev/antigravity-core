"""Cross-platform launcher and smoke-test harness for statechart.ts.

Runs the bundled zero-runtime-dependency TypeScript statechart engine via
Node (>= 22.18 / >= 23.6), Bun (>= 1.1.5), or Deno (>= 2.0) on Windows & POSIX.

MIT License attribution (upstream runtime from cursor/plugins statechart skill):
Copyright (c) 2026 Lauren Tan — https://github.com/cursor/plugins/tree/main/pstack/skills/statechart
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Sequence

STATECHART_ENTRY = Path(__file__).resolve().parent / "statechart" / "statechart.ts"
_VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def parse_semver(text: str) -> tuple[int, int, int] | None:
    """Parse first X.Y.Z semver triple from tool --version output."""
    match = _VERSION_RE.search(text or "")
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def is_supported_node(version: tuple[int, int, int] | None) -> bool:
    """Return True if Node satisfies >=22.18 <23 or >=23.6."""
    if version is None:
        return False
    return (22, 18, 0) <= version < (23, 0, 0) or version >= (23, 6, 0)


def _probe_version(binary: str, version_arg: str = "--version") -> tuple[int, int, int] | None:
    try:
        proc = subprocess.run(
            [binary, version_arg],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return parse_semver((proc.stdout or "") + "\n" + (proc.stderr or ""))


def find_js_runtime() -> tuple[str, list[str], str] | None:
    """Return (executable, prefix_args, runtime_desc) for a supported JS runtime."""
    node = shutil.which("node")
    if node:
        ver = _probe_version(node)
        if is_supported_node(ver):
            return node, ["--disable-warning=ExperimentalWarning"], f"node {ver}"
    bun = shutil.which("bun")
    if bun:
        ver = _probe_version(bun)
        if ver and ver >= (1, 1, 5):
            return bun, [], f"bun {ver}"
    deno = shutil.which("deno")
    if deno:
        ver = _probe_version(deno)
        if ver and ver >= (2, 0, 0):
            return (
                deno,
                ["run", "--quiet", "--no-prompt", "--allow-read", "--allow-write", "--allow-run", "--allow-env"],
                f"deno {ver}",
            )
    return None


def _probe_java(java_bin: str | None) -> dict[str, Any]:
    exe = java_bin or os.environ.get("JAVA") or shutil.which("java")
    if not exe:
        return {"available": False, "path": None, "version": None}
    try:
        proc = subprocess.run(
            [exe, "-version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        ver_line = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[0]
    except (OSError, subprocess.SubprocessError, IndexError):
        ver_line = None
    return {"available": ver_line is not None, "path": exe, "version": ver_line}


def doctor_report() -> dict[str, Any]:
    """Inspect JS, Java, TLA+, Lean, Quint, and Z3 toolchain availability."""
    rt = find_js_runtime()
    tla_env = os.environ.get("TLA2TOOLS", "")
    tools = {
        name: shutil.which(name)
        for name in ("node", "bun", "deno", "mise", "lean", "lake", "quint", "z3")
    }
    return {
        "entry_exists": STATECHART_ENTRY.is_file(),
        "entry_path": str(STATECHART_ENTRY),
        "js_runtime": rt[2] if rt else None,
        "java": _probe_java(None),
        "tla2tools_env": tla_env or None,
        "tla2tools_exists": bool(tla_env and Path(tla_env).is_file()),
        "tools": tools,
        "ready": bool(rt and STATECHART_ENTRY.is_file()),
    }


def _build_lean_replay_fixture() -> dict[str, Any]:
    return {
        "format": 1,
        "lean": "v4.34.1",
        "file": "Demo.lean",
        "module": "Demo",
        "target": "Demo.main",
        "targetSpan": {"line": 3, "column": 0, "endLine": 3, "endColumn": 34},
        "axioms": [],
        "decls": [
            {
                "name": "Demo.main",
                "userName": "Demo.main",
                "kind": "theorem",
                "visible": True,
                "isUserDef": False,
                "module": "Demo",
                "line": 3,
                "doc": "Zero plus zero equals zero.",
                "statement": "0 + 0 = 0",
                "group": ["Demo.main"],
                "uses": [],
                "sorries": [],
            }
        ],
        "outside": [],
        "messages": [],
    }


def _smoke_dot_pipeline(node_exe: str, prefix: Sequence[str], tmp_path: Path) -> None:
    js_code = (
        "import { pathToFileURL } from 'node:url';"
        "import fs from 'node:fs';"
        "const dot = await import(pathToFileURL(process.env.SC_DOT).href);"
        "const pipe = await import(pathToFileURL(process.env.SC_PIPE).href);"
        "const g = dot.parseDot(fs.readFileSync(process.env.SC_DOT_FILE, 'utf8'));"
        "const res = { spec: { module: 'Smoke', variables: ['phase'], invariants: [], properties: [], deadlock: true, written: [] },"
        " exit: 0, stop: undefined, states: { distinct: 2, initial: 1, complete: true, cut: false },"
        " messages: [], rules: [], properties: [], graph: g };"
        "const out = pipe.compile(res, { state: (v) => v.phase, step: (a) => a });"
        "const mmd = [...out.files.get('chart.mmd')].join('');"
        "if (!mmd.includes('stateDiagram-v2') || !mmd.includes('Finish')) throw new Error('Bad chart: ' + mmd);"
    )
    dot_path = tmp_path / "smoke.dot"
    dot_path.write_text(
        'digraph G {\n1 [label="phase = \\"Init\\"",style = filled]\n'
        '2 [label="phase = \\"Done\\""]\n1 -> 2 [label="Finish"]\n}\n',
        encoding="utf-8",
        newline="\n",
    )
    sc_root = STATECHART_ENTRY.parent
    env = dict(os.environ)
    env.update(
        {
            "SC_DOT": str(sc_root / "frontends" / "dot.ts"),
            "SC_PIPE": str(sc_root / "pipeline.ts"),
            "SC_DOT_FILE": str(dot_path),
        }
    )
    proc = subprocess.run(
        [node_exe, *prefix, "--input-type=module", "-e", js_code],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
    )
    assert proc.returncode == 0, f"DOT pipeline smoke failed: {proc.stdout}\n{proc.stderr}"


def run_self_test() -> tuple[int, list[str]]:
    """Run offline Windows+POSIX smoke tests against bundled statechart.ts."""
    assert STATECHART_ENTRY.is_file(), f"Missing {STATECHART_ENTRY}"
    rt = find_js_runtime()
    assert rt is not None, "No supported Node (>=22.18/23.6), Bun (>=1.1.5), or Deno (>=2.0) runtime found"
    exe, prefix, _ = rt
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        facts_path = tmp_path / "facts.json"
        facts_path.write_text(
            json.dumps(_build_lean_replay_fixture(), indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        out_dir = tmp_path / "lean-out"
        env = dict(os.environ)
        env["STATECHART_LEAN_REPLAY"] = str(facts_path)
        proc = subprocess.run(
            [exe, *prefix, str(STATECHART_ENTRY), "Demo.lean", "Demo.main", "--out", str(out_dir)],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        assert proc.returncode == 0, f"Lean replay failed (rc={proc.returncode}): {proc.stdout}\n{proc.stderr}"
        lemmas_mmd = (out_dir / "lemmas.mmd").read_text(encoding="utf-8")
        assert "flowchart TD" in lemmas_mmd, lemmas_mmd
        assert (out_dir / "report.md").is_file()
        assert (out_dir / "facts.json").is_file()
        if Path(exe).stem.lower() == "node":
            _smoke_dot_pipeline(exe, prefix, tmp_path)
    return 0, ["statechart_runner.py self-test: PASS"]


def run_statechart(
    pass_args: Sequence[str],
    tla2tools: str | None = None,
    java_bin: str | None = None,
) -> int:
    """Invoke statechart.ts with detected JS runtime and forward exit code."""
    if not STATECHART_ENTRY.is_file():
        print(f"ERROR: missing statechart entrypoint at {STATECHART_ENTRY}", file=sys.stderr)
        return 2
    rt = find_js_runtime()
    if rt is None:
        print(
            "ERROR: statechart requires Node 22.18-22.x / >=23.6, Bun >=1.1.5, or Deno >=2.0.",
            file=sys.stderr,
        )
        return 2
    exe, prefix, _ = rt
    env = dict(os.environ)
    if tla2tools:
        env["TLA2TOOLS"] = tla2tools
    if java_bin:
        env["JAVA"] = java_bin
    proc = subprocess.run([exe, *prefix, str(STATECHART_ENTRY), *pass_args], env=env, check=False)
    if proc.returncode == 2 and not env.get("TLA2TOOLS") and not shutil.which("mise"):
        print(
            "Hint: For TLA+ without mise, set TLA2TOOLS=<path-to-tla2tools.jar> (or pass --tla2tools) and JAVA=java.",
            file=sys.stderr,
        )
    return proc.returncode


def _format_help() -> str:
    """Return combined help text for statechart_runner and statechart.ts."""
    return (
        "Usage: statechart_runner.py [--doctor] [--self-test] [--tla2tools PATH] [--java PATH]\n"
        "                            SPEC.tla [--config FILE] [--view FILE] [--out DIR]\n"
        "       statechart_runner.py FILE.lean THEOREM [--view FILE] [--tactics] [--out DIR]\n\n"
        "Wrapper options:\n"
        "  -h, --help         Show this help message and exit.\n"
        "  --doctor           Print JS, Java, TLA+, Lean, Quint, and Z3 toolchain JSON.\n"
        "  --self-test        Run offline statechart.ts smoke tests.\n"
        "  --tla2tools PATH   Override TLA2TOOLS jar path for TLA+ checks.\n"
        "  --java PATH        Override java binary path for TLA+ checks.\n\n"
        "Forwarded statechart.ts options:\n"
        "  --config FILE      TLC config (TLA+ only). Default: SPEC.cfg beside SPEC.tla.\n"
        "  --view FILE        View customization module (.ts/.js).\n"
        "  --tactics          Include raw Lean tactic lines (Lean only).\n"
        "  --out DIR          Output folder (must be new or empty)."
    )


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for statechart_runner."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-h", "--help", action="store_true", dest="show_help")
    parser.add_argument("--doctor", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--tla2tools", default=None)
    parser.add_argument("--java", default=None)
    known, remaining = parser.parse_known_args(argv)
    if known.show_help:
        print(_format_help())
        return 0
    if known.self_test:
        code, msgs = run_self_test()
        for msg in msgs:
            print(msg)
        return code
    if known.doctor:
        print(json.dumps(doctor_report(), indent=2))
        return 0
    return run_statechart(remaining, tla2tools=known.tla2tools, java_bin=known.java)


if __name__ == "__main__":
    sys.exit(main())
