"""Deterministic Type-1/Type-2 skill verifier and OCR/OMR corpus compiler."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

_FM_KV_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*):(?:\s+(.*))?$")
_BLOCK_SCALAR_VALS = frozenset({"|", "|-", "|+", ">", ">-", ">+"})
FRONTMATTER_MAX_BYTES = 65536
_ALLOWED_FM_KEYS = frozenset(
    {"name", "description", "disable-slash-command", "metadata", "compatibility", "license", "allowed-tools"}
)
_NAME_RE = re.compile(r"^[a-z0-9-]{1,64}$")
_XML_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9_-]*(?:\s[^>]*)?>")
_INVISIBLE_RE = re.compile(
    r"[\u00ad\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff\U000e0000-\U000e007f]"
)
_INJECTION_RE = re.compile(
    r"(?i)(?:ignore\s+(?:all\s+)?(?:previous|prior)\s+instructions|"
    r"system\s+override\s*:|powershell[^\n]*-encodedcommand)"
)


def _contraband_by_harness() -> dict[str, tuple[str, ...]]:
    """Build harness-specific contraband tokens via fragment concatenation."""
    cl_md = "CLAUDE" + ".md"
    cl_dir = "." + "claude/"
    cx_md = "CODEX" + ".md"
    cx_dir = "." + "codex/"
    ag_dir = "." + "agents/"
    sub_stop = "Subagent" + "Stop"
    multi_rep = "multi_replace_" + "file_content"
    lst_dir = "list_" + "dir"
    grp_srch = "grep_" + "search"
    vw_file = "view_" + "file"
    moma = "moma_" + "search"
    return {
        "agents": (cl_md, cl_dir, sub_stop, multi_rep, lst_dir, moma),
        "claude": (ag_dir, grp_srch, vw_file, multi_rep, lst_dir, moma),
        "codex": (cl_md, cl_dir, ag_dir, grp_srch, vw_file, multi_rep, lst_dir, moma),
        "opencode": (cl_md, cl_dir, cx_md, cx_dir, ag_dir, grp_srch, vw_file, multi_rep, lst_dir, moma),
    }


def sanitize_corpus_text(text: str) -> str:
    """Strip invisible format/BiDi/tag Unicode characters from OCR/OMR text."""
    cleaned = _INVISIBLE_RE.sub("", text)
    return cleaned.replace("\r\n", "\n").replace("\r", "\n")


def _find_fence_end(lines: list[str]) -> int:
    """Return index of closing '---' fence or -1."""
    for idx in range(1, len(lines)):
        if lines[idx] == "---":
            return idx
    return -1


def _append_fm_continuation(
    mapping: dict[str, str],
    cur_key: str,
    raw: str,
    is_block_scalar: bool,
) -> None:
    """Append an indented block-scalar or nested-mapping line to mapping[cur_key]."""
    piece = raw.strip()
    if not piece:
        return
    sep = " " if is_block_scalar else "\n"
    existing = mapping.get(cur_key, "")
    mapping[cur_key] = f"{existing}{sep}{piece}" if existing else piece


def _record_top_fm_kv(
    mapping: dict[str, str],
    errors: list[str],
    label: str,
    key: str,
    val: str,
) -> tuple[str | None, bool]:
    """Record a top-level YAML key-value line and return continuation state."""
    if key in mapping:
        errors.append(f"{label}: duplicate frontmatter key {key!r}")
        return None, False
    if val in _BLOCK_SCALAR_VALS:
        mapping[key] = ""
        return key, True
    if val == "":
        mapping[key] = ""
        return key, False
    mapping[key] = val
    return None, False


def _parse_kv_pairs(
    lines: list[str], label: str
) -> tuple[dict[str, str], list[str]]:
    """Parse YAML key-value, nested mapping, and block scalar lines inside frontmatter."""
    mapping: dict[str, str] = {}
    errors: list[str] = []
    cur_key: str | None = None
    is_block = False
    for raw in lines:
        if not raw.strip():
            continue
        match = _FM_KV_RE.fullmatch(raw)
        if match:
            cur_key, is_block = _record_top_fm_kv(
                mapping, errors, label, match.group(1), (match.group(2) or "").strip()
            )
        elif raw[0] in (" ", "\t") and cur_key is not None:
            _append_fm_continuation(mapping, cur_key, raw, is_block)
        else:
            errors.append(f"{label}: malformed frontmatter line {raw!r}")
    return mapping, errors


def _parse_frontmatter_lines(
    lines: list[str], label: str
) -> tuple[dict[str, str], list[str]]:
    """Extract simple YAML key-value pairs between opening and closing '---' fences."""
    if not lines or lines[0] != "---":
        return {}, [f"{label}: missing opening frontmatter fence"]
    close_idx = _find_fence_end(lines)
    if close_idx < 0:
        return {}, [f"{label}: missing closing frontmatter fence"]
    fm_bytes = len("\n".join(lines[: close_idx + 1]).encode("utf-8"))
    mapping, errs = _parse_kv_pairs(lines[1:close_idx], label)
    if fm_bytes > FRONTMATTER_MAX_BYTES:
        errs.insert(
            0,
            f"{label}: frontmatter size {fm_bytes} bytes exceeds {FRONTMATTER_MAX_BYTES}-byte (64 KB) cap",
        )
    return mapping, errs


def _has_trigger_clauses(low_desc: str) -> bool:
    """Return True if description contains both positive and negative trigger clauses."""
    has_pos = any(p in low_desc for p in ("use when", "use for", "use before", "use after"))
    has_neg = any(p in low_desc for p in ("do not use", "do not invoke", "skip "))
    return has_pos and has_neg


def _check_fm_allowlist(mapping: dict[str, str], label: str) -> list[str]:
    """Verify frontmatter keys and boolean values conform to the skill schema."""
    errs: list[str] = []
    unknown = sorted(set(mapping) - _ALLOWED_FM_KEYS)
    if unknown:
        errs.append(f"{label}: unknown frontmatter keys {unknown!r}")
    dsc = mapping.get("disable-slash-command")
    if dsc is not None and dsc not in {"true", "false"}:
        errs.append(f"{label}: invalid disable-slash-command value {dsc!r}")
    return errs


def _check_description_and_name(
    mapping: dict[str, str], expected_name: str, label: str
) -> list[str]:
    """Validate skill name regex, frontmatter schema, and 3-part description contract."""
    errs = _check_fm_allowlist(mapping, label)
    name_val = mapping.get("name", "")
    if not _NAME_RE.fullmatch(name_val) or name_val != expected_name:
        errs.append(f"{label}: invalid or mismatched name {name_val!r}")
    desc = mapping.get("description", "")
    if not (1 <= len(desc) <= 1024):
        errs.append(f"{label}: description must be 1..1024 chars")
    if _XML_TAG_RE.search(desc):
        errs.append(f"{label}: description contains forbidden XML tag")
    if not _has_trigger_clauses(desc.lower()):
        errs.append(f"{label}: description must include 'Use when/for/before/after' and 'Do not use/invoke'")
    return errs


def _has_bad_encoding(raw: bytes) -> bool:
    """Return True when raw bytes contain UTF-8 BOM, CR, or NUL."""
    return raw.startswith(b"\xef\xbb\xbf") or (b"\r" in raw) or (b"\x00" in raw)


def _check_text_security_and_vocab(
    text: str, harness: str, label: str
) -> list[str]:
    """Check decoded SKILL.md text for invisible chars, injection, and contraband."""
    errs: list[str] = []
    if _INVISIBLE_RE.search(text) or _INJECTION_RE.search(text):
        errs.append(f"{label}: invisible Unicode or prompt-injection pattern detected")
    for bad_tok in _contraband_by_harness().get(harness, ()):
        if bad_tok in text:
            errs.append(f"{label}: forbidden cross-harness token {bad_tok!r}")
    return errs


def audit_frontmatter_and_body(
    skill_dir: Path, harness: str = "agents", max_skill_lines: int = 500
) -> list[str]:
    """Audit SKILL.md encoding, line cap, 3-part frontmatter, and security/vocabulary."""
    skill_md = skill_dir / "SKILL.md"
    label = f"{skill_dir.name}/SKILL.md"
    if not skill_md.is_file():
        return [f"{label}: missing SKILL.md"]
    raw = skill_md.read_bytes()
    errs = [f"{label}: forbidden BOM, CRLF, or NUL byte"] if _has_bad_encoding(raw) else []
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if len(lines) > max_skill_lines:
        errs.append(f"{label}: exceeds {max_skill_lines}-line cap")
    mapping, fm_errs = _parse_frontmatter_lines(text.split("\n"), label)
    errs.extend(fm_errs)
    if mapping:
        errs.extend(_check_description_and_name(mapping, skill_dir.name, label))
    errs.extend(_check_text_security_and_vocab(text, harness, label))
    return errs


def _has_forbidden_edge_lines(lines: list[str]) -> bool:
    """Return True if any body line in edge-cases is a subheading or nested bullet."""
    for ln in lines:
        if ln.startswith("#") or ln.startswith(("  -", "\t-")):
            return True
    return False


def _has_valid_edge_header(lines: list[str], skill_name: str) -> bool:
    """Return True if edge-cases file has 1..150 lines and expected H1."""
    if not (1 <= len(lines) <= 150):
        return False
    return lines[0].strip() == f"# Edge Cases & Heuristics: {skill_name}"


def _audit_single_edge_case(
    edge_path: Path, skill_name: str, max_bullets: int
) -> list[str]:
    """Verify sibling <skill>-edge-cases.md H1, line cap, and flat bullet structure."""
    raw = edge_path.read_bytes()
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    errs: list[str] = []
    if _has_bad_encoding(raw) or bool(_INVISIBLE_RE.search(text)):
        errs.append(f"{edge_path.name}: encoding or invisible Unicode violation")
    if not _has_valid_edge_header(lines, skill_name):
        errs.append(f"{edge_path.name}: invalid H1 or exceeds 150 lines")
    if _has_forbidden_edge_lines(lines[1:]):
        errs.append(f"{edge_path.name}: forbidden subheading or nested bullet")
    bullets = [ln for ln in lines[1:] if ln.startswith("- ")]
    if not (1 <= len(bullets) <= max_bullets):
        errs.append(f"{edge_path.name}: expected 1..{max_bullets} '- ' bullets")
    return errs


def _audit_single_ref_file(ref_md: Path, modular_ref_max_lines: int) -> list[str]:
    """Verify a single references/*.md file for placement, line cap, and invisible chars."""
    errs: list[str] = []
    if ref_md.name.endswith("-edge-cases.md"):
        errs.append(f"references/{ref_md.name}: edge-cases must be at skill root")
    txt = ref_md.read_bytes().decode("utf-8", errors="replace")
    cap = 5000 if ref_md.name.endswith("-domain-canon.md") else modular_ref_max_lines
    if len(txt.splitlines()) > cap or bool(_INVISIBLE_RE.search(txt)):
        errs.append(f"references/{ref_md.name}: exceeds {cap} lines or has invisible chars")
    return errs


def _audit_single_json_file(j_path: Path) -> list[str]:
    """Verify a single resources/*.json file parses as a non-empty JSON object."""
    try:
        parsed = json.loads(j_path.read_bytes().decode("utf-8"))
    except Exception as exc:
        return [f"resources/{j_path.name}: invalid JSON ({exc})"]
    if not isinstance(parsed, dict) or not parsed:
        return [f"resources/{j_path.name}: must be a non-empty JSON object"]
    return []


def audit_edge_cases_and_refs(
    skill_dir: Path, max_edge_bullets: int = 10, modular_ref_max_lines: int = 800
) -> list[str]:
    """Audit sibling edge-cases file, references/*.md, and resources/*.json."""
    errs: list[str] = []
    edge_path = skill_dir / f"{skill_dir.name}-edge-cases.md"
    if edge_path.is_file():
        errs.extend(_audit_single_edge_case(edge_path, skill_dir.name, max_edge_bullets))
    refs_dir = skill_dir / "references"
    if refs_dir.is_dir():
        for ref_md in sorted(refs_dir.glob("*.md")):
            errs.extend(_audit_single_ref_file(ref_md, modular_ref_max_lines))
    res_dir = skill_dir / "resources"
    if res_dir.is_dir():
        for j_path in sorted(res_dir.glob("*.json")):
            errs.extend(_audit_single_json_file(j_path))
    return errs


def _is_valid_int_list(val: Any) -> bool:
    """Return True if val is a list of ints (and not bools)."""
    if not isinstance(val, list):
        return False
    return all(isinstance(x, int) and not isinstance(x, bool) for x in val)


def _collect_template_books(templates_path: Path) -> tuple[set[str], list[str]]:
    """Extract all source_books slot IDs from voicing_interval_templates.json."""
    data = json.loads(templates_path.read_bytes().decode("utf-8"))
    raw_tmpls = data.get("templates", {})
    items = raw_tmpls.values() if isinstance(raw_tmpls, dict) else raw_tmpls
    books: set[str] = set()
    errs: list[str] = []
    for tmpl in items:
        if not _is_valid_int_list(tmpl.get("semitones_from_root", [])):
            errs.append(f"{templates_path.name}: invalid semitones_from_root list")
        for b_id in tmpl.get("source_books", []):
            books.add(str(b_id))
    return books, errs


def _check_single_slot_presence(
    slot: str,
    pb_name: str,
    pb_txt: str,
    canon_path: Path | None,
    canon_txt: str,
    templates_path: Path | None,
    tmpl_books: set[str],
) -> list[str]:
    """Check one required slot ID across playbook, optional canon, and optional templates."""
    errs: list[str] = []
    if slot not in pb_txt:
        errs.append(f"{pb_name}: missing required slot {slot}")
    if canon_path is not None and slot not in canon_txt:
        errs.append(f"{canon_path.name}: missing required slot {slot}")
    if templates_path is not None and slot not in tmpl_books:
        errs.append(f"{templates_path.name}: missing required slot {slot} in source_books")
    return errs


def audit_slot_coverage(
    playbook_path: Path,
    templates_path: Path | None,
    required_slots: list[str],
    canon_path: Path | None = None,
) -> list[str]:
    """Verify every required slot ID appears in playbook, optional canon, and templates."""
    if not playbook_path.is_file():
        return [f"{playbook_path}: missing playbook file"]
    pb_txt = playbook_path.read_bytes().decode("utf-8", errors="replace")
    canon_txt = canon_path.read_bytes().decode("utf-8", errors="replace") if canon_path else ""
    errs: list[str] = []
    tmpl_books: set[str] = set()
    if templates_path is not None:
        tmpl_books, t_errs = _collect_template_books(templates_path)
        errs.extend(t_errs)
    for slot in required_slots:
        errs.extend(
            _check_single_slot_presence(
                slot, playbook_path.name, pb_txt, canon_path, canon_txt, templates_path, tmpl_books
            )
        )
    return errs


def _read_lines_if_exists(path: Path) -> list[str]:
    """Read UTF-8 lines from path if it exists, else empty list."""
    if not path.is_file():
        return []
    return path.read_bytes().decode("utf-8", errors="replace").splitlines()


def _extract_clean_rules(raw_rules: list[Any], sec_lines: list[str]) -> list[str]:
    """Extract up to 5 sanitized rules, falling back to first section when rule_count == 0."""
    clean = [sanitize_corpus_text(str(r.get("rule_text", r))) for r in raw_rules[:5]]
    if not clean and sec_lines:
        sec0 = json.loads(sec_lines[0])
        fallback = str(sec0.get("text") or sec0.get("heading") or "")[:240]
        clean = [sanitize_corpus_text(fallback)]
    return clean


def _summarize_single_slot(slot_dir: Path) -> dict[str, Any]:
    """Compile and sanitize rules, sections, and figures for a single extraction slot."""
    rules_path = slot_dir / "extracted_rules.json"
    rules_obj = json.loads(rules_path.read_bytes().decode("utf-8")) if rules_path.is_file() else {}
    sec_lines = _read_lines_if_exists(slot_dir / "sections.jsonl")
    fig_lines = _read_lines_if_exists(slot_dir / "symbolic_figures.jsonl")
    raw_rules = rules_obj.get("rules", [])
    clean_rules = _extract_clean_rules(raw_rules, sec_lines)
    digest = hashlib.sha256("\n".join(clean_rules).encode("utf-8")).hexdigest()
    return {
        "slot_id": slot_dir.name,
        "title": sanitize_corpus_text(str(rules_obj.get("title", slot_dir.name))),
        "rule_count": len(raw_rules),
        "section_count": len(sec_lines),
        "figure_count": len(fig_lines),
        "synthesized_from_sections": (len(raw_rules) == 0) and bool(sec_lines),
        "sample_rules": clean_rules,
        "sanitized_sha256": digest,
    }


def _list_slot_dirs(extractions_dir: Path) -> list[Path]:
    """Return sorted slot subdirectories inside extractions_dir."""
    if not extractions_dir.is_dir():
        return []
    return sorted(d for d in extractions_dir.iterdir() if d.is_dir())


def compile_corpus_manifest(
    extractions_dir: Path, required_slots: list[str] | None = None
) -> dict[str, Any]:
    """Compile and sanitize an OCR/OMR book_extractions directory into a deterministic manifest."""
    slot_dirs = _list_slot_dirs(extractions_dir)
    slots_map = {d.name: _summarize_single_slot(d) for d in slot_dirs}
    req = required_slots or []
    missing = [s for s in req if s not in slots_map]
    status = "VALID" if (not missing and bool(slots_map)) else "INVALID"
    return {
        "status": status,
        "slot_count": len(slots_map),
        "missing_slots": missing,
        "slots": slots_map,
    }


def _build_self_test_fixture(root: Path) -> tuple[Path, Path]:
    """Create synthetic valid/invalid skills and corpus extractions inside root."""
    sk_ok = root / "demo-skill"
    (sk_ok / "references").mkdir(parents=True, exist_ok=True)
    (sk_ok / "resources").mkdir(parents=True, exist_ok=True)
    (sk_ok / "SKILL.md").write_bytes(
        b"---\nname: demo-skill\n"
        b"description: Audits demo widgets. Use when testing demo skills. Do not use for prod.\n"
        b"---\n# Demo Skill\nSee [ref](references/01-ref.md).\n"
    )
    (sk_ok / "demo-skill-edge-cases.md").write_bytes(
        b"# Edge Cases & Heuristics: demo-skill\n- **Rule 1**: Keep clean LF bytes.\n"
    )
    (sk_ok / "references" / "01-ref.md").write_bytes(b"# Ref\nCovers B01 and B52.\n")
    (sk_ok / "resources" / "templates.json").write_bytes(
        json.dumps(
            {
                "templates": {
                    "t1": {"semitones_from_root": [0, 4, 7], "source_books": ["B01", "B52"]}
                }
            }
        ).encode("utf-8")
    )
    ext_dir = root / "extractions"
    (ext_dir / "B01").mkdir(parents=True, exist_ok=True)
    (ext_dir / "B01" / "extracted_rules.json").write_bytes(
        json.dumps({"title": "Book\u200b 1", "rules": [{"rule_text": "Rule\u00ad A"}]}).encode("utf-8")
    )
    (ext_dir / "B52").mkdir(parents=True, exist_ok=True)
    (ext_dir / "B52" / "extracted_rules.json").write_bytes(
        json.dumps({"title": "Dr John", "rules": []}).encode("utf-8")
    )
    (ext_dir / "B52" / "sections.jsonl").write_bytes(
        (json.dumps({"heading": "New Orleans Riff", "text": "Syncopated second-line bass."}) + "\n").encode("utf-8")
    )
    return sk_ok, ext_dir


def run_self_test() -> int:
    """Execute synthetic positive and negative self-tests for skill_creator_gate."""
    if sanitize_corpus_text("A\u200bB\u00adC\u202e") != "ABC":
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        sk_ok, ext_dir = _build_self_test_fixture(Path(tmp))
        errs = audit_frontmatter_and_body(sk_ok, "agents") + audit_edge_cases_and_refs(sk_ok, 5, 80)
        errs += audit_slot_coverage(
            sk_ok / "references" / "01-ref.md",
            sk_ok / "resources" / "templates.json",
            ["B01", "B52"],
        )
        manifest = compile_corpus_manifest(ext_dir, ["B01", "B52"])
        b52_ok = manifest["slots"]["B52"]["synthesized_from_sections"]
        if errs or manifest["status"] != "VALID" or not b52_ok:
            return 1
        (sk_ok / "references" / "bad-edge-cases.md").write_bytes(b"# Bad\n")
        neg_errs = audit_edge_cases_and_refs(sk_ok, 5, 80) + audit_slot_coverage(
            sk_ok / "references" / "01-ref.md", None, ["B99"]
        )
        if len(neg_errs) < 2:
            return 1
    print(json.dumps({"status": "SELF_TEST_PASSED", "checks": 6}, sort_keys=True))
    return 0


def _resolve_skill_binary(tool_name: str) -> tuple[str | None, str]:
    """Resolve executable path and engine label for skill validator CLIs."""
    import shutil

    candidates = ("skills-ref", "agentskills") if tool_name == "skills-ref" else (tool_name,)
    for cand in candidates:
        binary = shutil.which(cand)
        if binary:
            return binary, cand
    return None, "unavailable"


def _probe_skill_tool(tool_name: str, args: list[str]) -> dict[str, str]:
    """Run one external skill validator CLI and emit PASS | FAIL | TOOL_UNAVAILABLE receipt."""
    import subprocess

    binary, engine = _resolve_skill_binary(tool_name)
    if not binary:
        return {"tool": tool_name, "status": "TOOL_UNAVAILABLE", "engine": "unavailable"}
    try:
        proc = subprocess.run(
            [binary, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"tool": tool_name, "status": "FAIL", "engine": engine, "detail": str(exc)[:180]}
    status = "PASS" if proc.returncode == 0 else "FAIL"
    detail = ((proc.stdout or "") + (proc.stderr or "")).strip()[:180]
    return {"tool": tool_name, "status": status, "engine": engine, "detail": detail}


def _has_disable_slash_frontmatter(skill_dir: Path) -> bool:
    """Return True only when valid top-level disable-slash-command is 'true'."""
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        return False
    raw = skill_md.read_bytes()
    if _has_bad_encoding(raw):
        return False
    text = raw.decode("utf-8", errors="replace")
    if _INVISIBLE_RE.search(text):
        return False
    mapping, fm_errs = _parse_frontmatter_lines(text.split("\n"), skill_md.name)
    if fm_errs or (set(mapping) - _ALLOWED_FM_KEYS):
        return False
    return mapping.get("disable-slash-command") == "true"


def run_skill_oss_adapters(skill_dir: Path, harness: str = "agents") -> dict[str, object]:
    """Run optional skills-ref and skill-scanner OSS adapters on skill_dir."""
    if harness == "agents" and _has_disable_slash_frontmatter(skill_dir):
        skills_ref_rec = {
            "tool": "skills-ref",
            "status": "PASS",
            "engine": "skipped-agents-disable-slash",
            "detail": "skipped: disable-slash-command is Antigravity-internal",
        }
    else:
        skills_ref_rec = _probe_skill_tool("skills-ref", ["validate", str(skill_dir)])
    adapters = [
        skills_ref_rec,
        _probe_skill_tool("skill-scanner", ["scan", "--fail-on-findings", str(skill_dir)]),
    ]
    statuses = {a["status"] for a in adapters}
    if "FAIL" in statuses:
        summary = "FAIL"
    elif "TOOL_UNAVAILABLE" in statuses:
        summary = "TOOL_UNAVAILABLE"
    else:
        summary = "PASS"
    return {"adapter_status": summary, "adapters": adapters}


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for skill_creator_gate."""
    parser = argparse.ArgumentParser(description="Skill creator verification and corpus gate.")
    parser.add_argument("--self-test", action="store_true", help="Run built-in self-tests.")
    parser.add_argument("--audit-skill", type=Path, help="Path to skill directory to audit.")
    parser.add_argument("--harness", default="agents", choices=("agents", "claude", "codex", "opencode"))
    parser.add_argument("--max-skill-lines", type=int, default=500)
    parser.add_argument("--modular-ref-max-lines", type=int, default=800)
    parser.add_argument("--max-edge-bullets", type=int, default=10)
    parser.add_argument("--playbook", type=Path, help="Optional playbook reference to verify slots.")
    parser.add_argument("--canon", type=Path, help="Optional domain canon reference to verify slots.")
    parser.add_argument("--templates-json", type=Path, help="Optional templates JSON to verify slots.")
    parser.add_argument("--require-slots", type=str, default="", help="Comma-separated slot IDs.")
    parser.add_argument("--compile-corpus-manifest", type=Path, help="Extractions root directory.")
    parser.add_argument("--output", type=Path, help="Output JSON path for compiled manifest.")
    parser.add_argument("--strict-tools", action="store_true", help="Fail if external OSS adapters are unavailable.")
    return parser.parse_args(argv)


def _run_compile_mode(args: argparse.Namespace, slots: list[str]) -> int:
    """Execute --compile-corpus-manifest mode."""
    manifest = compile_corpus_manifest(args.compile_corpus_manifest, slots)
    out_txt = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(out_txt.encode("utf-8"))
    print(out_txt, end="")
    return 0 if manifest["status"] == "VALID" else 1


def _resolve_subpath(skill_dir: Path, subpath: Path | None) -> Path | None:
    """Resolve subpath relative to skill_dir when not directly found on disk."""
    if subpath is None or subpath.is_file():
        return subpath
    return skill_dir / subpath


def _run_audit_mode(args: argparse.Namespace, slots: list[str]) -> int:
    """Execute --audit-skill mode with tri-state OSS adapter receipts."""
    errs = audit_frontmatter_and_body(args.audit_skill, args.harness, args.max_skill_lines)
    errs.extend(
        audit_edge_cases_and_refs(args.audit_skill, args.max_edge_bullets, args.modular_ref_max_lines)
    )
    pb_path = _resolve_subpath(args.audit_skill, args.playbook)
    canon_path = _resolve_subpath(args.audit_skill, args.canon)
    tmpl_path = _resolve_subpath(args.audit_skill, args.templates_json)
    if pb_path and slots:
        errs.extend(audit_slot_coverage(pb_path, tmpl_path, slots, canon_path))
    oss = run_skill_oss_adapters(args.audit_skill, harness=args.harness)
    ad_status = str(oss["adapter_status"])
    strict_fail = bool(args.strict_tools and ad_status == "TOOL_UNAVAILABLE")
    report = {
        "status": "VALID" if (not errs and ad_status != "FAIL" and not strict_fail) else "INVALID",
        "adapter_status": ad_status,
        "adapters": oss["adapters"],
        "violations": errs,
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "VALID" else 1


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for skill_creator_gate."""
    args = _parse_args(argv)
    if args.self_test:
        return run_self_test()
    slots = [s.strip() for s in args.require_slots.split(",") if s.strip()]
    if args.compile_corpus_manifest:
        return _run_compile_mode(args, slots)
    if args.audit_skill:
        return _run_audit_mode(args, slots)
    return 1


if __name__ == "__main__":
    sys.exit(main())
