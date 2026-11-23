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
    scanner_path = repo_root / ".agents" / "scripts" / "prompt_injection_scan.py"
    spec = importlib.util.spec_from_file_location("prompt_injection_scan", scanner_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load scanner from {scanner_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("prompt_injection_scan", module)
    spec.loader.exec_module(module)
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
