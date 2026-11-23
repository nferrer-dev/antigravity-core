"""Thin Antigravity Stop hook entrypoint delegating to harness_core.telemetry."""
import sys
from pathlib import Path

_DEFAULT_HARNESS = "antigravity"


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
        sys.stderr.write(f"telemetry_append: harness_core unavailable ({exc})\n")
        return 0
    return telemetry.run_cli(default_harness=_DEFAULT_HARNESS)


if __name__ == "__main__":
    raise SystemExit(main())
