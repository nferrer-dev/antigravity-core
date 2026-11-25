"""Thin Antigravity PreInvocation hook entrypoint delegating to harness_core.turn_style."""
import os
import sys

_DEFAULT_HARNESS = "antigravity"


def main() -> int:
    p0 = os.path.dirname(os.path.realpath(__file__))
    p1 = os.path.dirname(p0)
    parents = (p0, p1, os.path.dirname(p1))
    for parent in parents[1:3]:
        if os.path.isdir(os.path.join(parent, "harness_core")):
            if parent not in sys.path:
                sys.path.insert(0, parent)
            break
    try:
        from harness_core import turn_style
    except ImportError:
        sys.stdout.write("{}\n")
        return 0
    return turn_style.run_cli(default_harness=_DEFAULT_HARNESS)


if __name__ == "__main__":
    raise SystemExit(main())
