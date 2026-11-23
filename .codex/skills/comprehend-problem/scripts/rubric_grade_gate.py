"""Shim forwarding to canonical harness_core module."""
import importlib
import sys
from pathlib import Path
_roots = [str(p) for p in Path(__file__).resolve().parents[3:5] if (p / "harness_core").is_dir()]
if _roots and _roots[0] not in sys.path:
    sys.path.insert(0, _roots[0])
_impl = importlib.import_module(f"harness_core.{Path(__file__).stem}")
globals().update({k: v for k, v in vars(_impl).items() if not k.startswith("_")})
def __getattr__(name):
    return getattr(_impl, name)
if __name__ == "__main__":
    sys.exit(_impl.main())
