"""Thin Antigravity Stop hook entrypoint delegating to harness_core.telemetry."""
import json
import sys
from pathlib import Path

_DEFAULT_HARNESS = "antigravity"


def _cli_opt(flag: str, fallback: str) -> str:
    for idx, tok in enumerate(sys.argv[1:]):
        if tok == flag and idx + 2 < len(sys.argv):
            return sys.argv[idx + 2]
        if tok.startswith(flag + "="):
            return tok.split("=", 1)[1]
    return fallback


def _fail_open_import(exc: BaseException) -> int:
    sys.stderr.write(f"telemetry_append: harness_core unavailable ({exc})\n")
    if _cli_opt("--harness", _DEFAULT_HARNESS) == "antigravity":
        sys.stdout.write(json.dumps({"decision": "allow"}) + "\n")
    return 0


def main() -> int:
    for parent in Path(__file__).resolve().parents[1:3]:
        if (parent / "harness_core").is_dir():
            p_str = str(parent)
            if p_str not in sys.path:
                sys.path.insert(0, p_str)
            break
    try:
        from harness_core import telemetry
    except ImportError as exc:
        return _fail_open_import(exc)
    return telemetry.run_cli(default_harness=_DEFAULT_HARNESS)


if __name__ == "__main__":
    raise SystemExit(main())
