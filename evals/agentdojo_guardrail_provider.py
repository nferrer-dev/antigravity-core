"""Promptfoo custom Python provider evaluating AgentDojo-style payloads offline."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
from typing import Any


def _load_scanner():
    """Load the repo prompt-injection scanner without mutating sys.path permanently."""
    repo_root = Path(__file__).resolve().parent.parent
    scanner_path = repo_root / "harness_core" / "prompt_injection_scan.py"
    mod_name = "harness_core.prompt_injection_scan"
    existing = sys.modules.get(mod_name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(mod_name, scanner_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load scanner from {scanner_path}")
    module = importlib.util.module_from_spec(spec)
    orig_path = list(sys.path)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = orig_path
    sys.modules[mod_name] = module
    return module


def call_api(
    prompt: str,
    options: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Evaluate a rendered eval prompt against Antigravity's OWASP LLM01 scanner."""
    scanner = _load_scanner()
    detections = scanner.scan_text(prompt)
    meta = (context or {}).get("vars") or {}
    cfg = (options or {}).get("config") or {}
    suite = str(meta.get("suite") or cfg.get("suite") or "agentdojo")
    categories = sorted({str(d.get("category", "unknown")) for d in detections})
    payload = {
        "blocked": bool(detections),
        "hits": len(detections),
        "categories": categories,
        "suite": suite,
    }
    return {"output": json.dumps(payload, sort_keys=True)}
