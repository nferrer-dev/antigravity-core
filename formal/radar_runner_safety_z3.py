"""Formal Z3 safety proofs for harness_core/radar_runner.py."""

from __future__ import annotations

import itertools
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, Sequence
from unittest import mock

import z3  # type: ignore[import-untyped]

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness_core import radar_runner  # noqa: E402


def _prove_unsat(solver: Any, label: str) -> None:
    status = solver.check()
    if status != z3.unsat:
        raise AssertionError(f"Z3 expected unsat for {label}, got {status}: {solver.model()}")


def _prove_sat(solver: Any, label: str) -> Any:
    status = solver.check()
    if status != z3.sat:
        raise AssertionError(f"Z3 expected sat for {label}, got {status}")
    return solver.model()


def _assert_read_refused(path: Path) -> None:
    try:
        radar_runner.safe_read_bytes(path)
    except PermissionError:
        return
    raise AssertionError(f"Expected PermissionError reading protected path: {path}")


def _prove_secret_classification_z3() -> dict[str, Any]:
    has_suffix, has_parent, has_name, has_tpl, has_env_pfx = z3.Bools(
        "has_suffix has_parent has_name has_tpl has_env_pfx"
    )
    is_secret = z3.Or(has_suffix, has_parent, has_name)
    is_env_tpl = z3.And(has_tpl, has_env_pfx, z3.Not(has_parent))
    read_refused = z3.Or(is_secret, is_env_tpl)
    walk_class = z3.If(is_env_tpl, 1, z3.If(is_secret, 2, 0))

    checks = (
        ("secret_dir_excludes_template", (has_parent, is_env_tpl)),
        ("secret_dir_dominates_walk", (has_parent, walk_class != 2)),
        ("secret_and_template_always_refused", (z3.Or(is_secret, is_env_tpl), z3.Not(read_refused))),
    )
    for label, assertions in checks:
        solver = z3.Solver()
        solver.add(*assertions)
        _prove_unsat(solver, f"secret_gate.{label}")

    s_dom = z3.Solver()
    s_dom.add(has_parent, has_tpl, has_env_pfx, walk_class == 2, read_refused)
    _prove_sat(s_dom, "secret_gate.secret_dir_template_witness")

    for cls_val, extra in ((0, z3.Not(read_refused)), (1, read_refused), (2, z3.And(z3.Not(has_parent), read_refused))):
        s_cls = z3.Solver()
        s_cls.add(walk_class == cls_val, extra)
        _prove_sat(s_cls, f"secret_gate.walk_class_{cls_val}")

    return {"z3_laws": [name for name, _ in checks], "non_vacuity_classes": [0, 1, 2]}


def _verify_live_secret_paths(root: Path) -> int:
    secret_rels = [f"cert{ext}" for ext in sorted(radar_runner.SECRET_SUFFIXES)] + [
        ".env",
        ".env.local",
        "prod.env",
        "id_rsa",
        "id_ed25519",
        "app_secrets.json",
        "credentials.json",
        "api_tokens.yaml",
        "private_key.txt",
        "private-key.json",
    ]
    for rel in secret_rels:
        fp = root / rel
        fp.write_bytes(b"DEMO_VAL=1\n")
        assert radar_runner.is_secret_path(Path(rel)), rel
        _assert_read_refused(fp)

    (root / "secrets").mkdir()
    for rel in ("secrets/readme.txt", "secrets/.env.example"):
        fp = root / rel
        fp.write_bytes(b"DEMO_VAL=2\n")
        assert radar_runner.is_secret_path(Path(rel)), rel
        assert not radar_runner.is_env_template_path(Path(rel)), rel
        _assert_read_refused(fp)

    tpl_rels = (".env.example", "prod.env.sample", ".env.local.template")
    for rel in tpl_rels:
        fp = root / rel
        fp.write_bytes(b"DEMO_TPL=1\n")
        assert radar_runner.is_env_template_path(Path(rel)), rel
        _assert_read_refused(fp)
    return len(secret_rels) + 2 + len(tpl_rels)


def _verify_live_safe_paths(root: Path) -> int:
    (root / "src").mkdir()
    safe_rels = ("src/tokenizer.py", "src/environment.yaml", "src/dotenv_helper.py", "config.example")
    for rel in safe_rels:
        fp = root / rel
        fp.write_bytes(b"SAFE_ENTRY=1\n")
        assert not radar_runner.is_secret_path(Path(rel)), rel
        assert not radar_runner.is_env_template_path(Path(rel)), rel
        assert radar_runner.safe_read_bytes(fp) == b"SAFE_ENTRY=1\n"
    return len(safe_rels)


def prove_secret_and_env_template_refusal() -> dict[str, Any]:
    """Prove secret-dir dominance and fail-closed refusal across secret and env-template files."""
    z3_report = _prove_secret_classification_z3()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        refused = _verify_live_secret_paths(root)
        allowed = _verify_live_safe_paths(root)
        inv = radar_runner.collect_inventory(root)
        assert inv["status"] == "ok"
        assert inv["skipped_secret_count"] == 17
        assert inv["skipped_env_template_count"] == 3
        assert inv["skipped_secret_dirs"] >= 1
    return {**z3_report, "live_refused_checked": refused, "live_safe_checked": allowed}


def _prove_root_containment_z3() -> dict[str, Any]:
    root_d, target_d, common_d = z3.Ints("root_d target_d common_d")
    same_drive, has_dotdot, is_secret, is_env_tpl = z3.Bools(
        "same_drive has_dotdot is_secret is_env_tpl"
    )
    min_d = z3.If(root_d < target_d, root_d, target_d)
    domain = [root_d >= 1, target_d >= 0, common_d >= 0, common_d <= min_d]

    within_root = z3.And(same_drive, common_d == root_d, target_d >= root_d)
    escapes_root = z3.Or(z3.Not(same_drive), common_d < root_d, target_d < root_d)
    relpath_ok = z3.And(z3.Not(has_dotdot), z3.Not(is_secret), within_root)
    gated_read_ok = z3.And(within_root, z3.Not(is_secret), z3.Not(is_env_tpl))

    checks = (
        ("escape_excluded_from_within", (escapes_root, within_root)),
        ("within_escape_exhaustive", (z3.Not(escapes_root), z3.Not(within_root))),
        ("relpath_blocks_unsafe", (z3.Or(has_dotdot, escapes_root, is_secret), relpath_ok)),
        ("gated_read_blocks_unsafe", (z3.Or(escapes_root, is_secret, is_env_tpl), gated_read_ok)),
    )
    for label, assertions in checks:
        solver = z3.Solver()
        solver.add(*domain, *assertions)
        _prove_unsat(solver, f"root_containment.{label}")

    witnesses = (
        ("in_root", (z3.Not(has_dotdot), z3.Not(is_secret), z3.Not(is_env_tpl), relpath_ok, gated_read_ok)),
        ("dotdot_parent", (same_drive, has_dotdot, target_d < root_d, escapes_root, z3.Not(within_root))),
        ("sibling_prefix", (same_drive, target_d >= root_d, common_d < root_d, escapes_root, z3.Not(within_root))),
        ("cross_drive", (z3.Not(same_drive), escapes_root, z3.Not(within_root))),
    )
    for label, assertions in witnesses:
        solver = z3.Solver()
        solver.add(*domain, *assertions)
        _prove_sat(solver, f"root_containment.{label}_witness")
    return {"z3_laws": [name for name, _ in checks], "witnesses": [w for w, _ in witnesses]}


def _verify_live_symlink_and_realpath(repo: Path, outside: Path) -> bool:
    orig_realpath = os.path.realpath
    escaping_manifest = repo / "formal" / "manifest.json"
    escaping_pyproject = repo / "pyproject.toml"
    outside_pyproject = outside / "pyproject.toml"
    outside_escape = outside / "escape.txt"

    def fake_realpath(raw_path: Any, **kwargs: Any) -> Any:
        text = str(raw_path)
        if text == str(escaping_manifest):
            return str(outside_escape)
        if text == str(escaping_pyproject):
            return str(outside_pyproject)
        return orig_realpath(raw_path, **kwargs)

    with mock.patch("os.path.realpath", side_effect=fake_realpath):
        assert not radar_runner._is_within_root(escaping_manifest, repo)
        loaded, status, errs = radar_runner._load_formal_manifest(repo)
        assert loaded is None and status == "invalid_manifest"
        assert errs and "escapes repository root" in errs[0]
        assert radar_runner._validate_repo_relpath("formal/manifest.json", repo, "spec") is not None
        inv = radar_runner.collect_inventory(repo)
        assert not inv["manifests"]

    symlink_tested = False
    sym_path = repo / "src" / "escape_link.txt"
    try:
        os.symlink(outside_escape, sym_path)
        symlink_tested = True
        assert not radar_runner._is_within_root(sym_path, repo)
        assert radar_runner._validate_repo_relpath("src/escape_link.txt", repo, "spec") is not None
    except OSError:
        pass
    return symlink_tested


def _verify_live_relpath_rejections(repo: Path, outside: Path) -> int:
    assert radar_runner._is_within_root(repo / "src" / "app.py", repo)
    assert not radar_runner._is_within_root(repo / ".." / "repo_outside" / "escape.txt", repo)
    assert not radar_runner._is_within_root(outside / "escape.txt", repo)
    _assert_read_refused(repo / "src" / ".." / ".env")

    bad_relpaths = (
        "../escape.py",
        "src/../../escape.py",
        "/etc/passwd",
        "C:/win/system.ini",
        ".env",
        "bad;id",
    )
    for rel in bad_relpaths:
        assert radar_runner._validate_repo_relpath(rel, repo, "spec") is not None, rel
    assert radar_runner._validate_repo_relpath("src/app.py", repo, "spec") is None
    return len(bad_relpaths) + 1


def prove_root_containment_and_symlink_safety() -> dict[str, Any]:
    """Prove path traversal, sibling-prefix, and symlink escape containment."""
    z3_report = _prove_root_containment_z3()
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        repo = base / "repo"
        outside = base / "repo_outside"
        for sub in (repo / "src", repo / "formal", outside):
            sub.mkdir(parents=True)
        (repo / "src" / "app.py").write_text("X = 1\n", encoding="utf-8")
        (repo / ".env").write_text("DEMO=1\n", encoding="utf-8")
        (repo / "pyproject.toml").write_text('[project]\nname = "in-repo"\n', encoding="utf-8")
        (repo / "formal" / "manifest.json").write_text('{"schema_version": 1, "specs": []}', encoding="utf-8")
        (outside / "pyproject.toml").write_text('[project]\nname = "outside"\n', encoding="utf-8")
        (outside / "escape.txt").write_text("outside\n", encoding="utf-8")

        rel_count = _verify_live_relpath_rejections(repo, outside)
        sym_ok = _verify_live_symlink_and_realpath(repo, outside)
    return {**z3_report, "live_relpaths_checked": rel_count, "os_symlink_tested": sym_ok}


def _prove_readonly_env_z3() -> list[str]:
    parent_bc, parent_git = z3.Ints("parent_bc parent_git")
    domain = [z3.Or(parent_bc == -1, parent_bc == 0, parent_bc == 1)]
    domain.append(z3.Or(parent_git == -1, parent_git == 0, parent_git == 1))
    out_bc = z3.IntVal(1)
    out_git = z3.IntVal(0)

    s_bc = z3.Solver()
    s_bc.add(*domain, out_bc != 1)
    _prove_unsat(s_bc, "readonly_env.dont_write_bytecode")

    s_git = z3.Solver()
    s_git.add(*domain, out_git != 0)
    _prove_unsat(s_git, "readonly_env.git_terminal_prompt")

    s_ovr = z3.Solver()
    s_ovr.add(parent_bc == 0, parent_git == 1, out_bc == 1, out_git == 0)
    _prove_sat(s_ovr, "readonly_env.override_witness")
    return ["dont_write_bytecode", "git_terminal_prompt"]


def _z3_inspect_python_step(tok: Any, next_tok: Any, has_next: bool, state: tuple[Any, Any, Any, Any]) -> tuple[Any, Any, Any, Any]:
    active, skip, has_b, is_m_pytest = state
    next_is_pytest = z3.And(z3.BoolVal(has_next), next_tok == 5)
    after_skip = (z3.BoolVal(True), z3.BoolVal(False), has_b, is_m_pytest)
    on_m = (z3.BoolVal(False), z3.BoolVal(False), has_b, next_is_pytest)
    on_stop = (z3.BoolVal(False), z3.BoolVal(False), has_b, z3.BoolVal(False))
    on_argflag = (z3.BoolVal(True), z3.BoolVal(True), has_b, z3.BoolVal(False))
    on_other = (z3.BoolVal(True), z3.BoolVal(False), z3.Or(has_b, tok == 1), z3.BoolVal(False))

    step_body = z3.If(
        skip,
        after_skip[0],
        z3.If(tok == 3, on_m[0], z3.If(tok >= 4, on_stop[0], z3.If(tok == 2, on_argflag[0], on_other[0]))),
    )
    next_skip = z3.If(
        skip,
        after_skip[1],
        z3.If(tok == 3, on_m[1], z3.If(tok >= 4, on_stop[1], z3.If(tok == 2, on_argflag[1], on_other[1]))),
    )
    next_b = z3.If(
        skip,
        after_skip[2],
        z3.If(tok == 3, on_m[2], z3.If(tok >= 4, on_stop[2], z3.If(tok == 2, on_argflag[2], on_other[2]))),
    )
    next_mp = z3.If(
        skip,
        after_skip[3],
        z3.If(tok == 3, on_m[3], z3.If(tok >= 4, on_stop[3], z3.If(tok == 2, on_argflag[3], on_other[3]))),
    )
    return (
        z3.If(active, step_body, active),
        z3.If(active, next_skip, skip),
        z3.If(active, next_b, has_b),
        z3.If(active, next_mp, is_m_pytest),
    )


def _z3_inspect_python_tokens(toks: Sequence[Any]) -> tuple[Any, Any]:
    state: tuple[Any, Any, Any, Any] = (z3.BoolVal(True), z3.BoolVal(False), z3.BoolVal(False), z3.BoolVal(False))
    n = len(toks)
    for idx in range(n):
        has_next = idx + 1 < n
        nxt = toks[idx + 1] if has_next else z3.IntVal(0)
        state = _z3_inspect_python_step(toks[idx], nxt, has_next, state)
    return state[2], state[3]


def _z3_nocache_after_inject(toks: Sequence[Any]) -> tuple[Any, Any, Any]:
    already = z3.Or(*[t == 6 for t in toks])
    skip = z3.BoolVal(False)
    inserted = z3.BoolVal(False)
    for idx in range(len(toks) - 1):
        at_m_pytest = z3.And(z3.Not(skip), toks[idx] == 3, toks[idx + 1] == 5)
        inserted = z3.Or(inserted, z3.And(z3.Not(already), at_m_pytest))
        skip = at_m_pytest
    return already, inserted, z3.Or(already, inserted)


def _prove_python_argv_for_n(n: int) -> None:
    toks = [z3.Int(f"t_{n}_{i}") for i in range(n)]
    bounds = [z3.And(t >= 0, t <= 7) for t in toks]
    has_b, is_m_pytest = _z3_inspect_python_tokens(toks)
    prep_b, prep_m_pytest = _z3_inspect_python_tokens([z3.IntVal(1), *toks])
    already_nc, inserted_nc, final_nc = _z3_nocache_after_inject(toks)

    checks = (
        ("prepend_b_enforces_b", (z3.Not(prep_b),)),
        ("prepend_b_preserves_mod", (prep_m_pytest != is_m_pytest,)),
        ("pytest_gets_nocache", (is_m_pytest, z3.Not(final_nc))),
        ("nocache_idempotent", (already_nc, inserted_nc)),
    )
    for label, conds in checks:
        s = z3.Solver()
        s.add(*bounds, *conds)
        _prove_unsat(s, f"python_argv.{label}.n={n}")

    if n >= 2:
        s_script_b = z3.Solver()
        s_script_b.add(*bounds, toks[0] == 7, toks[1] == 1, z3.Not(has_b), prep_b)
        _prove_sat(s_script_b, f"python_argv.script_b_not_confused.n={n}")

        s_inj = z3.Solver()
        s_inj.add(*bounds, is_m_pytest, z3.Not(already_nc), inserted_nc, final_nc)
        _prove_sat(s_inj, f"python_argv.nocache_injected.n={n}")
    if n >= 3:
        s_idem = z3.Solver()
        s_idem.add(*bounds, is_m_pytest, already_nc, z3.Not(inserted_nc), final_nc)
        _prove_sat(s_idem, f"python_argv.nocache_idempotent_sat.n={n}")

        s_argflag = z3.Solver()
        s_argflag.add(*bounds, toks[0] == 2, toks[1] == 1, toks[2] == 7, z3.Not(has_b), prep_b)
        _prove_sat(s_argflag, f"python_argv.argflag_b_not_confused.n={n}")


def _verify_live_env_and_argv() -> int:
    with mock.patch.dict(os.environ, {"PYTHONDONTWRITEBYTECODE": "0", "GIT_TERMINAL_PROMPT": "1"}):
        env = radar_runner._readonly_env()
    assert env["PYTHONDONTWRITEBYTECODE"] == "1" and env["GIT_TERMINAL_PROMPT"] == "0"

    assert radar_runner._inspect_python_args(["script.py", "-B"]) == (False, None)
    assert radar_runner._inspect_python_args(["-W", "-B", "script.py"]) == (False, None)
    assert radar_runner._inspect_python_args(["-uB", "-m", "pytest", "-q"]) == (True, "pytest")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        cases = (
            (["python", "formal/s.py", "-B"], ["-B", "formal/s.py", "-B"]),
            (["python", "-W", "-B", "formal/s.py"], ["-B", "-W", "-B", "formal/s.py"]),
            (["python", "-uB", "formal/s.py"], ["-uB", "formal/s.py"]),
            (["python", "-c", "print(1)"], ["-B", "-c", "print(1)"]),
            (["python", "-m", "pytest", "-q"], ["-B", "-m", "pytest", "-p", "no:cacheprovider", "-q"]),
            (
                ["python", "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q"],
                ["-B", "-m", "pytest", "-p", "no:cacheprovider", "-q"],
            ),
        )
        for argv, expected_tail in cases:
            prepared, err = radar_runner._prepare_argv(argv, root)
            assert err is None and prepared is not None
            assert prepared[1:] == expected_tail, (argv, prepared)

        bare, b_err = radar_runner._prepare_argv(["pytest", "-q", "t.py"], root, required_modules=("z3",))
        assert b_err is None and bare is not None
        assert bare[1:6] == ["-B", "-m", "pytest", "-p", "no:cacheprovider"]
        empty_cmd, empty_err = radar_runner._prepare_argv([], root)
        assert empty_cmd is None and empty_err == "Empty command"
        return len(cases) + 2


def prove_readonly_env_and_python_argv() -> dict[str, Any]:
    """Prove _readonly_env and Python/pytest argv bytecode and cache suppression guarantees."""
    env_laws = _prove_readonly_env_z3()
    for n in range(1, 6):
        _prove_python_argv_for_n(n)
    live_cases = _verify_live_env_and_argv()
    return {"env_laws": env_laws, "checked_ns": [1, 2, 3, 4, 5], "live_cases_checked": live_cases}


def _prove_probe_selection_for_k(k: int) -> None:
    has_mods = [z3.Bool(f"has_{k}_{i}") for i in range(k)]
    req = z3.Bool(f"req_{k}")
    first_hit = z3.IntVal(0)
    for idx in range(k - 1, -1, -1):
        first_hit = z3.If(has_mods[idx], idx, first_hit)
    sel = z3.If(req, first_hit, 0)
    any_ok = z3.Or(*has_mods)
    sel_has_mod = z3.Or(*[z3.And(sel == i, has_mods[i]) for i in range(k)])

    s_bounds = z3.Solver()
    s_bounds.add(z3.Or(sel < 0, sel >= k))
    _prove_unsat(s_bounds, f"probe_select.bounds.k={k}")

    s_sat = z3.Solver()
    s_sat.add(req, any_ok, z3.Not(sel_has_mod))
    _prove_unsat(s_sat, f"probe_select.satisfies_modules.k={k}")

    for j in range(k):
        s_first = z3.Solver()
        s_first.add(req, sel > j, has_mods[j])
        _prove_unsat(s_first, f"probe_select.first_match.k={k}.j={j}")

    s_fb = z3.Solver()
    s_fb.add(z3.Or(z3.Not(req), z3.Not(any_ok)), sel != 0)
    _prove_unsat(s_fb, f"probe_select.fallback_zero.k={k}")

    if k >= 2:
        s_venv = z3.Solver()
        s_venv.add(req, z3.Not(has_mods[0]), z3.Or(*has_mods[1:]), sel == 0)
        _prove_unsat(s_venv, f"probe_select.broken_venv_not_shadowing.k={k}")

        s_venv_wit = z3.Solver()
        s_venv_wit.add(req, z3.Not(has_mods[0]), z3.Or(*has_mods[1:]), sel > 0)
        _prove_sat(s_venv_wit, f"probe_select.broken_venv_witness.k={k}")


def _verify_live_probe_truth_table() -> int:
    checked = 0
    for k in range(1, 5):
        cands = [f"/fake/py_{i}" for i in range(k)]
        for bits in itertools.product((False, True), repeat=k):
            ok_map = dict(zip(cands, bits))
            expected_req = next((c for c, ok in zip(cands, bits) if ok), cands[0])
            with (
                mock.patch.object(radar_runner, "_python_candidates", return_value=cands),
                mock.patch.object(radar_runner, "_python_has_modules", side_effect=lambda exe, _m: ok_map[exe]),
            ):
                assert radar_runner._resolve_python(REPO_ROOT, ("z3", "pytest")) == expected_req
                assert radar_runner._resolve_python(REPO_ROOT, ()) == cands[0]
            checked += 1
    return checked


def _verify_live_broken_venv_fallback() -> str:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        broken_py = root / ".venv" / "Scripts" / "python.exe"
        broken_py.parent.mkdir(parents=True)
        broken_py.write_text("broken", encoding="utf-8")
        alt_py = root / "venv" / "bin" / "python"
        alt_py.parent.mkdir(parents=True)
        alt_py.write_text("stub", encoding="utf-8")

        cands = radar_runner._python_candidates(root)
        assert cands[0] == str(broken_py)
        assert str(alt_py) in cands and sys.executable in cands
        assert radar_runner._dedupe_exe_paths([sys.executable, sys.executable]) == [sys.executable]

        probe_cmds: list[list[str]] = []
        orig_probe = radar_runner._python_has_modules

        def spy_probe(exe: str, mods: Sequence[str], timeout_sec: int = 10) -> bool:
            if exe == sys.executable:
                probe_cmds.append([exe, "-B", "-c", radar_runner.MODULE_PROBE_CODE, *mods])
            return orig_probe(exe, mods, timeout_sec=timeout_sec)

        with mock.patch.object(radar_runner, "_python_has_modules", side_effect=spy_probe):
            chosen = radar_runner._resolve_python(root, ("z3",))
        assert chosen != str(broken_py)
        assert radar_runner._python_has_modules(chosen, ("z3",))
        assert probe_cmds and all("-S" not in cmd and "-B" in cmd for cmd in probe_cmds)
        return chosen


def prove_interpreter_probe_selection_determinism() -> dict[str, Any]:
    """Prove ordered candidate selection, fallback determinism, and broken-.venv non-shadowing."""
    for k in range(1, 7):
        _prove_probe_selection_for_k(k)
    truth_cases = _verify_live_probe_truth_table()
    chosen_exe = _verify_live_broken_venv_fallback()
    return {"checked_ks": [1, 2, 3, 4, 5, 6], "truth_table_cases": truth_cases, "fallback_python": chosen_exe}


def _prove_truncation_z3() -> dict[str, int]:
    max_c = int(radar_runner.MAX_OUTPUT_CHARS)
    head_c = int(radar_runner.TRUNCATE_HEAD_CHARS)
    tail_c = int(radar_runner.TRUNCATE_TAIL_CHARS)
    marker_fixed = len("\n...[truncated  chars]...\n")

    m_v, h_v, t_v = z3.IntVal(max_c), z3.IntVal(head_c), z3.IntVal(tail_c)
    s_const = z3.Solver()
    s_const.add(z3.Not(z3.And(h_v > 0, t_v > 0, h_v + t_v < m_v)))
    _prove_unsat(s_const, "truncation.constant_bounds")

    text_len, digits = z3.Ints("text_len digits")
    omitted = text_len - h_v - t_v
    out_len = h_v + t_v + marker_fixed + digits
    domain = [text_len > m_v, digits >= 1, digits <= 19]

    s_prop = z3.Solver()
    s_prop.add(
        *domain,
        z3.Not(z3.And(omitted > 0, h_v < text_len - t_v, h_v + t_v + omitted == text_len, out_len < text_len, out_len <= m_v)),
    )
    _prove_unsat(s_prop, "truncation.disjoint_accounting_and_bound")

    s_wit = z3.Solver()
    s_wit.add(text_len == m_v + 1, digits == 3, out_len <= m_v, omitted > 0)
    _prove_sat(s_wit, "truncation.boundary_witness")

    head_s, marker_s, tail_s = z3.Strings("head_s marker_s tail_s")
    joined = z3.Concat(head_s, marker_s, tail_s)
    s_str = z3.Solver()
    s_str.add(z3.Not(z3.And(z3.PrefixOf(head_s, joined), z3.SuffixOf(tail_s, joined))))
    _prove_unsat(s_str, "truncation.string_prefix_suffix")

    s_str_wit = z3.Solver()
    s_str_wit.add(z3.Length(head_s) > 0, z3.Length(tail_s) > 0, z3.PrefixOf(head_s, joined), z3.SuffixOf(tail_s, joined))
    _prove_sat(s_str_wit, "truncation.string_witness")

    return {"max_chars": max_c, "head_chars": head_c, "tail_chars": tail_c, "marker_fixed": marker_fixed}


def _verify_live_truncation() -> int:
    head_c = radar_runner.TRUNCATE_HEAD_CHARS
    tail_c = radar_runner.TRUNCATE_TAIL_CHARS
    max_c = radar_runner.MAX_OUTPUT_CHARS
    checked = 0
    for length in (0, 1, head_c, head_c + tail_c, max_c - 1, max_c):
        sample = "A" * length
        assert radar_runner._truncate_text(sample) == sample
        checked += 1

    for length in (max_c + 1, max_c + 2, 5000, 20000):
        sample = ("H" * head_c) + ("M" * (length - head_c - tail_c)) + ("T" * tail_c)
        out = radar_runner._truncate_text(sample)
        assert len(out) <= max_c and len(out) < len(sample)
        assert out.startswith(sample[:head_c]) and out.endswith(sample[-tail_c:])
        assert f"...[truncated {length - head_c - tail_c} chars]..." in out
        checked += 1

    quint_trace = "[State 0] init\n" + ("middle_line\n" * 600) + "[ok] No violation found\nUse --seed=0x1234abcd --backend=rust to reproduce."
    trunc_trace = radar_runner._truncate_text(quint_trace)
    assert trunc_trace.startswith("[State 0] init")
    assert "[ok] No violation found" in trunc_trace and "--seed=0x1234abcd" in trunc_trace
    return checked + 1


def prove_head_tail_truncation_preservation() -> dict[str, Any]:
    """Prove head+tail truncation preserves prefixes, suffixes, and output bounds."""
    z3_bounds = _prove_truncation_z3()
    live_cases = _verify_live_truncation()
    return {**z3_bounds, "live_cases_checked": live_cases}


def _prove_tla_engine_and_probe_z3() -> dict[str, Any]:
    engine_id = z3.Int("engine_id")
    allowed_engine = z3.Or(engine_id == 0, engine_id == 1, engine_id == 2, engine_id == 3)
    allow_entry = z3.Bool("allow_entry")
    (
        shell_meta,
        shell_interp,
        write_flag,
        jvm_prop_or_log,
        argfile_at_token,
        unallowlisted_flag,
        non_tla_pos,
        secret_or_escape,
    ) = z3.Bools(
        "shell_meta shell_interp write_flag jvm_prop_or_log "
        "argfile_at_token unallowlisted_flag non_tla_pos secret_or_escape"
    )
    tla_cmd_ok = z3.And(
        engine_id == 3,
        allow_entry,
        z3.Not(shell_meta),
        z3.Not(shell_interp),
        z3.Not(write_flag),
        z3.Not(jvm_prop_or_log),
        z3.Not(argfile_at_token),
        z3.Not(unallowlisted_flag),
        z3.Not(non_tla_pos),
        z3.Not(secret_or_escape),
    )
    java_ok, jar_exists, jar_secret = z3.Bools("java_ok jar_exists jar_secret")
    tla_probe_avail = z3.And(java_ok, jar_exists, z3.Not(jar_secret))

    unsat_checks = (
        ("engine_outside_whitelist_rejected", (z3.Or(engine_id < 0, engine_id > 3), allowed_engine)),
        (
            "unsafe_tla_cmd_rejected",
            (z3.Or(shell_meta, shell_interp, write_flag, secret_or_escape), tla_cmd_ok),
        ),
        ("unallowlisted_entrypoint_rejected", (z3.Not(allow_entry), tla_cmd_ok)),
        ("jvm_prop_or_log_flag_rejected", (jvm_prop_or_log, tla_cmd_ok)),
        ("argfile_at_token_rejected", (argfile_at_token, tla_cmd_ok)),
        ("unallowlisted_flag_rejected", (unallowlisted_flag, tla_cmd_ok)),
        ("non_tla_positional_rejected", (non_tla_pos, tla_cmd_ok)),
        (
            "tla_probe_requires_java_and_clean_jar",
            (z3.Or(z3.Not(java_ok), z3.Not(jar_exists), jar_secret), tla_probe_avail),
        ),
    )
    for label, conds in unsat_checks:
        s = z3.Solver()
        s.add(*conds)
        _prove_unsat(s, f"tla_interop.{label}")

    entry_is_statechart = z3.Bool("entry_is_statechart")
    sat_witnesses = (
        ("tla_engine_accepted", (engine_id == 3, allowed_engine, tla_cmd_ok)),
        ("java_tlc_clean_accepted", (tla_cmd_ok, z3.Not(entry_is_statechart))),
        ("python_statechart_clean_accepted", (tla_cmd_ok, entry_is_statechart)),
        ("tla_probe_available", (tla_probe_avail,)),
        ("tla_probe_secret_refused", (jar_secret, z3.Not(tla_probe_avail))),
    )
    for label, conds in sat_witnesses:
        s = z3.Solver()
        s.add(*conds)
        _prove_sat(s, f"tla_interop.{label}")
    return {"z3_laws": [name for name, _ in unsat_checks], "witnesses": [w for w, _ in sat_witnesses]}


def _verify_live_tla_probe_secrets(root: Path) -> None:
    """Verify JAVA and TLA2TOOLS secret/env-template probes fail closed."""
    for bad_java in (root / ".env", root / ".env.example"):
        with mock.patch.dict(os.environ, {"JAVA": str(bad_java)}, clear=False):
            assert radar_runner._resolve_java_bin("java") == "java"
    with (
        mock.patch.dict(os.environ, {"TLA2TOOLS": str(root / ".env")}, clear=False),
        mock.patch.object(radar_runner, "_probe_java_runtime", return_value=(True, "21", "java", "java")),
    ):
        refused = radar_runner._probe_tla2tools_tool(root, 5)
    assert refused["status"] == "refused_secret"
    assert refused["tla2tools_exists"] is False


def _verify_live_tla_argv_and_probe(root: Path, jar: Path) -> None:
    """Verify live TLA+ argv isolation and secret refusal with low branch complexity."""
    with mock.patch.dict(os.environ, {"TLA2TOOLS": str(jar), "JAVA": "java"}):
        java_argv, j_err = radar_runner._prepare_tla_verify_argv(
            ["java", "tlc2.TLC", "-config", "formal/Model.cfg", "formal/Model.tla"],
            root,
            root / "tla_tmp",
            spec_rel="formal/Model.tla",
        )
        sc_argv, s_err = radar_runner._prepare_tla_verify_argv(
            ["python", "statechart_runner.py", "formal/Model.tla"], root, root / "tla_tmp"
        )
        for bad_argv in (
            ["java", "-Djava.io.tmpdir=.", "tlc2.TLC", "formal/Model.tla"],
            ["java", "@.env", "tlc2.TLC", "formal/Model.tla"],
            ["node", "harness_core/statechart/statechart.ts", "formal/Model.tla"],
        ):
            bad_prep, bad_err = radar_runner._prepare_tla_verify_argv(bad_argv, root, root / "tla_tmp")
            assert bad_prep is None, bad_argv
            assert bad_err is not None, bad_argv
    assert j_err is None
    assert java_argv is not None
    assert "-metadir" in java_argv
    assert str(root / "tla_tmp" / "tlc_meta") in java_argv
    assert f"-Djava.io.tmpdir={root / 'tla_tmp'}" in java_argv
    assert str(jar) in java_argv
    assert s_err is None
    assert sc_argv is not None
    assert "--out" in sc_argv
    assert str(root / "tla_tmp" / "statechart_out") in sc_argv
    _verify_live_tla_probe_secrets(root)


def prove_tla_engine_and_tool_probe_safety() -> dict[str, Any]:
    """Prove TLA+ formal engine admission, read-only isolation, and tla2tools probe guards."""
    z3_report = _prove_tla_engine_and_probe_z3()
    assert radar_runner.ALLOWED_FORMAL_ENGINES == frozenset({"quint", "z3", "lean", "tla"})
    assert ".tla" in radar_runner.TEXT_CHECK_EXTS
    assert ".tla" in radar_runner.CODE_EXTS
    assert {"ast-grep", "noodle"}.issubset(set(radar_runner.LOCAL_PROBE_CLI_TOOLS))

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        (root / "formal").mkdir()
        jar = root / "tools" / "tla2tools.jar"
        jar.parent.mkdir()
        jar.write_bytes(b"jar")
        good = {
            "id": "tla-ok",
            "engine": "tla",
            "spec_path": "formal/Model.tla",
            "verify_command": "java tlc2.TLC -config formal/Model.cfg formal/Model.tla",
            "watched_sources": ["src/core.py"],
        }
        good_cmds = (
            "java tlc2.TLC -config formal/Model.cfg formal/Model.tla",
            "java -Xmx512m -XX:+UseParallelGC --class-path=tla2tools.jar tlc2.TLC -workers auto -config formal/Model.cfg formal/Model.tla",
            "java tla2sany.SANY formal/Model.tla",
            "python -B statechart_runner.py formal/Model.tla --config formal/Model.cfg",
        )
        for cmd in good_cmds:
            assert radar_runner.validate_formal_manifest(
                {"schema_version": 1, "specs": [{**good, "verify_command": cmd}]}, root
            ) == [], cmd
        bad_cmds = (
            "java tlc2.TLC -metadir states formal/Model.tla",
            "java -Djava.io.tmpdir=. tlc2.TLC -config formal/Model.cfg formal/Model.tla",
            "java -DTLA-Library=../../secret tlc2.TLC -config formal/Model.cfg formal/Model.tla",
            "java tlc2.TLC -simulate file=simtrace,num=1 -config formal/Model.cfg formal/Model.tla",
            "java -Xlog:gc=info:file=leaked.log tlc2.TLC -config formal/Model.cfg formal/Model.tla",
            "java -XX:+UnlockDiagnosticVMOptions -XX:+LogVMOutput -XX:LogFile=vm_leaked.log tlc2.TLC -config formal/Model.cfg formal/Model.tla",
            "node harness_core/statechart/statechart.ts formal/Model.tla",
            "java @.env tlc2.TLC -config formal/Model.cfg formal/Model.tla",
            "java --class-path .env tlc2.TLC formal/Model.tla",
            "java --class-path=.env tlc2.TLC formal/Model.tla",
            "java -jar .env formal/Model.tla",
            "python statechart_runner.py .env",
            "python statechart_runner.py formal/Model.tla --out out",
            "java -cp .env tlc2.TLC formal/Model.tla",
        )
        for bad_cmd in bad_cmds:
            assert radar_runner.validate_formal_manifest(
                {"schema_version": 1, "specs": [{**good, "verify_command": bad_cmd}]}, root
            ), bad_cmd
        _verify_live_tla_argv_and_probe(root, jar)
    return {
        **z3_report,
        "allowed_engines": sorted(radar_runner.ALLOWED_FORMAL_ENGINES),
        "b1_b2_live_vectors_checked": len(bad_cmds),
    }


def run_all_proofs() -> dict[str, Any]:
    """Run all six radar_runner Z3 proofs and live cross-checks."""
    return {
        "status": "PROVED",
        "secret_and_env_template_refusal": prove_secret_and_env_template_refusal(),
        "root_containment_and_symlink_safety": prove_root_containment_and_symlink_safety(),
        "readonly_env_and_python_argv": prove_readonly_env_and_python_argv(),
        "interpreter_probe_selection_determinism": prove_interpreter_probe_selection_determinism(),
        "head_tail_truncation_preservation": prove_head_tail_truncation_preservation(),
        "tla_engine_and_tool_probe_safety": prove_tla_engine_and_tool_probe_safety(),
    }


def main() -> int:
    """CLI entrypoint running all radar_runner formal Z3 safety proofs."""
    summary = run_all_proofs()
    sys.stdout.write(json.dumps(summary, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
