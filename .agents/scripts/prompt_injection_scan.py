"""Shim forwarding to canonical harness_core.prompt_injection_scan module."""

import gc
import importlib
import sys
import types
from pathlib import Path
from typing import Any

for _parent in Path(__file__).resolve().parents[1:4]:
    if (_parent / "harness_core").is_dir():
        _p_str = str(_parent)
        if _p_str not in sys.path:
            sys.path.insert(0, _p_str)
        break

_impl = importlib.import_module("harness_core.prompt_injection_scan")
globals().update(
    {k: v for k, v in vars(_impl).items() if not (k.startswith("__") and k.endswith("__"))}
)
main = _impl.main


def _is_dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


class _ForwardingModule(types.ModuleType):
    """Module proxy syncing attribute patches back to harness_core.prompt_injection_scan."""

    def __getattr__(self, name: str) -> Any:
        return getattr(_impl, name)

    def __setattr__(self, name: str, value: Any) -> None:
        super().__setattr__(name, value)
        if not _is_dunder(name):
            setattr(_impl, name, value)

    def __delattr__(self, name: str) -> None:
        super().__delattr__(name)
        if not _is_dunder(name) and hasattr(_impl, name):
            delattr(_impl, name)


def _find_current_module() -> types.ModuleType | None:
    mod = sys.modules.get(__name__)
    if mod is not None and mod.__dict__ is globals():
        return mod
    for obj in gc.get_referrers(globals()):
        if isinstance(obj, types.ModuleType) and obj.__dict__ is globals():
            return obj
    return None


_self_mod = _find_current_module()
if _self_mod is not None:
    _self_mod.__class__ = _ForwardingModule

if __name__ == "__main__":
    raise SystemExit(main())
