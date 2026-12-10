"""Cross-harness per-turn plain-direct clarity injector.

Pure Python 3.11+ stdlib (`python -S` compatible, zero third-party or argparse
imports on the hot path for low-latency startup). Supports Antigravity PreInvocation,
Claude Code UserPromptSubmit, and OpenAI Codex UserPromptSubmit lifecycle hooks.
"""
import hashlib
import json
import os
import sys

PLAIN_DIRECT_CONTRACT = (
    "1. Reply first with the direct answer or outcome in 2 to 3 plain sentences (plain-writing / iso-24495).\n"
    "2. Use simple everyday words, active voice, and explain metrics or option trade-offs plainly.\n"
    "3. Keep internal workflow labels, hashes, and raw paths out of main prose unless asked.\n"
    "4. Skip throat-clearing, filler, and pre-tool narration.\n"
    "5. Scope strictly to user-facing chat replies; leave code, docs, and subagent machine tags untouched."
)

_SUBAGENT_MARKERS_LOWER = (
    "you are acting as",
    "you are the stage ",
    "parent orchestrator",
    "hostile adjudicator",
    "codebase explorer",
    "code health agent",
    "performance profiler",
    "radical innovator",
    "enterprise minimalist",
    "security paranoiac",
    "stage 3 design-validate",
    "stage 4 iterative-implement",
    "file_coverage_ledger",
    "survivors.md",
    "strictly read-only",
    "reply via send_message",
    "report back via send_message",
    "via send_message only",
)

_EXACT_SKIP_MARKERS = (
    "[NO_PLAIN_TURN_STYLE]",
    "<" + "RUBRIC_SCORE>",
    "<" + "REJECTION_EVIDENCE>",
    "[VERDICT" + ":",
)


def _is_int(val: object) -> bool:
    """Return True if val is an int and not a bool."""
    return isinstance(val, int) and not isinstance(val, bool)


def _first_nonempty_str(payload: dict, keys: tuple[str, ...]) -> str:
    """Return first non-empty stripped string value across keys, or ''."""
    for key in keys:
        val = payload.get(key)
        if isinstance(val, str):
            stripped = val.strip()
            if stripped:
                return stripped
    return ""


def _extract_user_input(payload: dict, harness: str) -> str:
    """Extract raw non-whitespace user prompt text for the active harness."""
    keys = ("lastUserInput",) if harness == "antigravity" else ("prompt", "user_prompt", "lastUserInput")
    for key in keys:
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return ""


def _should_skip_text(text: str) -> bool:
    """Return True when text is empty, opted out, or a subagent/protocol dispatch."""
    if not text.strip():
        return True
    if any(tok in text for tok in _EXACT_SKIP_MARKERS):
        return True
    low = text.lower()
    return any(marker in low for marker in _SUBAGENT_MARKERS_LOWER)


def _should_skip_payload(payload: dict, user_text: str) -> bool:
    """Return True for Codex subagent payloads, empty/opted-out text, or subagent prompts."""
    if _first_nonempty_str(payload, ("agent_id", "agent_type")):
        return True
    return _should_skip_text(user_text)


def _state_file_path(payload: dict) -> str:
    """Resolve per-conversation state path inside artifact scratch dir or OS tempdir."""
    conv_id = _first_nonempty_str(payload, ("conversationId", "session_id", "thread_id"))
    if not conv_id:
        conv_id = _first_nonempty_str(payload, ("transcriptPath", "artifactDirectoryPath", "cwd")) or "default"
    conv_hash = hashlib.sha256(conv_id.encode("utf-8")).hexdigest()[:16]
    art_dir = _first_nonempty_str(payload, ("artifactDirectoryPath",))
    if art_dir:
        return os.path.join(art_dir, "scratch", f".turn_style_state_{conv_hash}.json")
    import tempfile

    return os.path.join(tempfile.gettempdir(), f"ag_turn_style_{conv_hash}.json")


def _read_state(path_str: str) -> dict | None:
    """Load per-conversation state JSON; return {} if missing/corrupt, None on I/O error."""
    try:
        with open(path_str, encoding="utf-8") as fh:
            loaded = json.load(fh)
    except (FileNotFoundError, UnicodeDecodeError, ValueError):
        return {}
    except OSError:
        return None
    return loaded if isinstance(loaded, dict) else {}


def _write_state_atomic(path_str: str, state: dict[str, str]) -> bool:
    """Atomically write state JSON via temp file + os.replace; return False on OSError."""
    parent = os.path.dirname(path_str)
    tmp_name = f"{path_str}.{os.getpid()}.{os.urandom(4).hex()}.tmp"
    try:
        if parent:
            os.makedirs(parent, exist_ok=True)
        fd = os.open(tmp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(state, separators=(",", ":")) + "\n")
        os.replace(tmp_name, path_str)
        return True
    except OSError:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        return False


def _fallback_turn_match(init_steps: object, state: dict, input_hash: str) -> tuple[bool, dict[str, str]]:
    """Deduplicate by (initialNumSteps, input_hash) or input_hash when invocationNum is absent."""
    if _is_int(init_steps):
        turn_key = f"s:{init_steps}:h:{input_hash}"
        return state.get("turn_key") != turn_key, {"turn_key": turn_key, "input_hash": input_hash}
    return state.get("input_hash") != input_hash, {"turn_key": "", "input_hash": input_hash}


def _should_inject_antigravity(payload: dict, state: dict, input_hash: str) -> tuple[bool, dict[str, str]]:
    """Apply PreInvocation per-turn dedup checking invocationNum before initialNumSteps."""
    init_steps = payload.get("initialNumSteps")
    inv_num = payload.get("invocationNum")
    if _is_int(inv_num):
        if inv_num == 1:
            turn_key = f"s:{init_steps}:h:{input_hash}" if _is_int(init_steps) else ""
            should = not turn_key or state.get("turn_key") != turn_key
            return should, {"turn_key": turn_key, "input_hash": input_hash}
        return state.get("input_hash") != input_hash, {"turn_key": "", "input_hash": input_hash}
    return _fallback_turn_match(init_steps, state, input_hash)


def _make_output(harness: str) -> dict:
    """Build harness-specific hook JSON response dict."""
    if harness in ("claude", "codex"):
        return {
            "hookSpecificOutput": {
                "hookEventName": "UserPromptSubmit",
                "additionalContext": PLAIN_DIRECT_CONTRACT,
            }
        }
    return {"injectSteps": [{"systemMessage": {"systemMessage": PLAIN_DIRECT_CONTRACT}}]}


def _evaluate_antigravity(payload: dict, user_text: str) -> dict:
    """Evaluate Antigravity PreInvocation payload with per-conversation state dedup."""
    state_path = _state_file_path(payload)
    state = _read_state(state_path)
    if state is None:
        return {}
    input_hash = hashlib.sha256(user_text.encode("utf-8")).hexdigest()[:16]
    should_emit, next_state = _should_inject_antigravity(payload, state, input_hash)
    if not should_emit or not _write_state_atomic(state_path, next_state):
        return {}
    return _make_output("antigravity")


def evaluate_payload(payload: object, harness: str = "antigravity") -> dict:
    """Evaluate a parsed hook payload and return stdout JSON dict."""
    if os.environ.get("AG_PLAIN_TURN_STYLE", "").strip() == "0":
        return {}
    if not isinstance(payload, dict) or harness not in ("antigravity", "claude", "codex"):
        return {}
    user_text = _extract_user_input(payload, harness)
    if _should_skip_payload(payload, user_text):
        return {}
    if harness in ("claude", "codex"):
        return _make_output(harness)
    return _evaluate_antigravity(payload, user_text)


def _parse_cli_args(argv: list[str], default_harness: str) -> tuple[str, bool]:
    """Parse --harness and --self-test directly from argv without importing argparse."""
    harness = default_harness
    self_test = False
    idx = 0
    while idx < len(argv):
        tok = argv[idx]
        if tok == "--self-test":
            self_test = True
        elif tok == "--harness" and idx + 1 < len(argv):
            harness = argv[idx + 1]
            idx += 1
        elif tok.startswith("--harness="):
            harness = tok.split("=", 1)[1]
        idx += 1
    return harness, self_test


def _read_stdin_json() -> object:
    """Read and parse stdin JSON, failing open with {} on empty or invalid input."""
    try:
        raw = "" if sys.stdin.isatty() else sys.stdin.read()
        if not raw.strip():
            return {}
        return json.loads(raw)
    except Exception:
        return {}


def _check_self_steps_mode(art_dir: str) -> str | None:
    """Verify initialNumSteps per-turn dedup and repeated identical prompts."""
    p1 = {"conversationId": "st-steps", "artifactDirectoryPath": art_dir, "initialNumSteps": 5, "lastUserInput": "yes"}
    out1 = evaluate_payload(p1, "antigravity")
    if "injectSteps" not in out1:
        return "initialNumSteps first turn did not inject"
    if evaluate_payload(dict(p1, invocationNum=2), "antigravity") != {}:
        return "mid-turn loop with unchanged initialNumSteps did not deduplicate"
    if evaluate_payload(dict(p1, initialNumSteps=13, invocationNum=2), "antigravity") != {}:
        return "mid-turn loop with advancing initialNumSteps did not deduplicate"
    out2 = evaluate_payload(dict(p1, initialNumSteps=8, invocationNum=1), "antigravity")
    if "injectSteps" not in out2:
        return "repeated identical user prompt on new turn did not inject"
    return None


def _check_self_inv_and_hash_modes(art_dir: str) -> str | None:
    """Verify invocationNum fallback and input_hash-only fallback."""
    p_inv = {
        "conversationId": "st-inv",
        "artifactDirectoryPath": art_dir,
        "initialNumSteps": True,
        "invocationNum": 1,
        "lastUserInput": "go",
    }
    if "injectSteps" not in evaluate_payload(p_inv, "antigravity"):
        return "invocationNum == 1 did not inject"
    if evaluate_payload(dict(p_inv, invocationNum=2), "antigravity") != {}:
        return "invocationNum > 1 unchanged input did not deduplicate"
    if "injectSteps" not in evaluate_payload(dict(p_inv, invocationNum=2, lastUserInput="next"), "antigravity"):
        return "invocationNum > 1 changed input did not inject"
    p_hash = {"conversationId": "st-hash", "artifactDirectoryPath": art_dir, "lastUserInput": "alpha"}
    if "injectSteps" not in evaluate_payload(p_hash, "antigravity") or evaluate_payload(p_hash, "antigravity") != {}:
        return "input_hash-only fallback dedup failed"
    return None


def _check_self_skips_and_claude(art_dir: str) -> str | None:
    """Verify subagent/opt-out/kill-switch skips, human prompt injection, and Claude output."""
    skips = ("", "[NO_PLAIN_TURN_STYLE] x", "You are acting as Critic", "<" + "RUBRIC_SCORE>{}", "[VERDICT" + ": OK]")
    for idx, txt in enumerate(skips):
        pay = {"conversationId": f"s-{idx}", "artifactDirectoryPath": art_dir, "lastUserInput": txt}
        if evaluate_payload(pay) != {}:
            return f"expected skip for {txt!r}"
    human = {
        "conversationId": "h-1",
        "artifactDirectoryPath": art_dir,
        "lastUserInput": "Fix rubric_grade_gate.py and Stage 3",
    }
    if "injectSteps" not in evaluate_payload(human, "antigravity"):
        return "human repo question unexpectedly skipped"
    cl_out = evaluate_payload({"prompt": "Summarize status."}, "claude")
    hso = cl_out.get("hookSpecificOutput") if isinstance(cl_out, dict) else None
    if not isinstance(hso, dict) or hso.get("hookEventName") != "UserPromptSubmit":
        return f"invalid Claude UserPromptSubmit output: {cl_out!r}"
    return None


def _check_self_tempdir_and_io(tmp_dir: str) -> str | None:
    """Verify tempdir state isolation and fail-open on bad I/O."""
    conv_id = "st-tempdir-iso"
    state_p = _state_file_path({"conversationId": conv_id})
    try:
        tmp_pay = {"conversationId": conv_id, "lastUserInput": "ping"}
        if "injectSteps" not in evaluate_payload(tmp_pay, "antigravity"):
            return "tempdir fallback failed to inject"
        if not os.path.isfile(state_p):
            return f"expected tempdir state file missing: {state_p}"
    finally:
        if os.path.isfile(state_p):
            os.unlink(state_p)
    bad_art = os.path.join(tmp_dir, "regular_file")
    with open(bad_art, "w", encoding="utf-8") as fh:
        fh.write("x\n")
    io_pay = {"conversationId": "io-fail", "artifactDirectoryPath": bad_art, "lastUserInput": "hi"}
    if evaluate_payload(io_pay) != {}:
        return "I/O failure did not fail open"
    return None


def _check_self_kill_switch() -> str | None:
    """Verify AG_PLAIN_TURN_STYLE=0 disables output injection."""
    prev = os.environ.get("AG_PLAIN_TURN_STYLE")
    os.environ["AG_PLAIN_TURN_STYLE"] = "0"
    try:
        if evaluate_payload({"prompt": "hi"}, "claude") != {}:
            return "AG_PLAIN_TURN_STYLE=0 kill switch failed"
    finally:
        if prev is None:
            os.environ.pop("AG_PLAIN_TURN_STYLE", None)
        else:
            os.environ["AG_PLAIN_TURN_STYLE"] = prev
    return None


def _check_self_codex() -> str | None:
    """Verify Codex UserPromptSubmit output and subagent/opt-out skips."""
    cx_pay = {
        "hook_event_name": "UserPromptSubmit",
        "prompt": "Summarize status.",
        "cwd": ".",
        "session_id": "s1",
        "turn_id": "t1",
    }
    cx_out = evaluate_payload(cx_pay, "codex")
    hso = cx_out.get("hookSpecificOutput")
    if not isinstance(hso, dict) or hso.get("hookEventName") != "UserPromptSubmit":
        return f"invalid Codex UserPromptSubmit output: {cx_out!r}"
    skips = (
        {"agent_type": "stage4-code-auditor"},
        {"prompt": ""},
        {"prompt": "[NO_PLAIN_TURN_STYLE] x"},
    )
    for overrides in skips:
        if evaluate_payload(dict(cx_pay, **overrides), "codex") != {}:
            return f"Codex skip failed for {overrides!r}"
    return None


def run_self_test() -> int:
    """Run hermetic self-test covering Antigravity, Claude, Codex, skips, kill switch, and state isolation."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        art_dir = os.path.join(tmp, "artifacts")
        os.makedirs(art_dir, exist_ok=True)
        checks = (
            _check_self_steps_mode(art_dir),
            _check_self_inv_and_hash_modes(art_dir),
            _check_self_skips_and_claude(art_dir),
            _check_self_codex(),
            _check_self_tempdir_and_io(tmp),
            _check_self_kill_switch(),
        )
        for err in checks:
            if err:
                sys.stderr.write(f"turn_style.py self-test FAILED: {err}\n")
                return 1
    sys.stdout.write("turn_style.py self-test: PASS\n")
    return 0


def run_cli(argv: list[str] | None = None, default_harness: str = "antigravity") -> int:
    """Run hook CLI entrypoint cleanly, failing open with {} and exit 0."""
    args = sys.argv[1:] if argv is None else argv
    harness, self_test = _parse_cli_args(args, default_harness)
    if self_test:
        return run_self_test()
    payload = _read_stdin_json()
    try:
        out = evaluate_payload(payload, harness=harness)
    except Exception:
        out = {}
    sys.stdout.write(json.dumps(out, separators=(",", ":")) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli())
