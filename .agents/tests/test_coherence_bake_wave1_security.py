"""Wave 1 Coherence Bake Batch 1 TDD tests: security hooks, prek stage, and CI supply chain."""

import base64
import datetime
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
AG_GUARD = REPO_ROOT / ".agents" / "hooks" / "ag_guard.py"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness_core import guard  # noqa: E402


def _eval_cmd(cmd: str, extra_env: dict[str, str] | None = None) -> tuple[str, str]:
    """Evaluate a run_command payload via ag_guard.py under python -S."""
    payload = json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}})
    env = {**os.environ, **(extra_env or {})}
    res = subprocess.run(
        [sys.executable, "-S", str(AG_GUARD), "--harness", "antigravity"],
        input=payload,
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    if res.returncode != 0:
        raise AssertionError(f"ag_guard exited {res.returncode}: {res.stderr}")
    data = json.loads(res.stdout)
    return str(data.get("decision", "")), str(data.get("reason", ""))


def _env_without_dcg() -> dict[str, str]:
    """Return environment with PATH filtered to exclude dcg so Python guard rules are tested directly."""
    env = dict(os.environ)
    parts = [p for p in env.get("PATH", "").split(os.pathsep) if p]
    filtered = [p for p in parts if not ((Path(p) / "dcg").is_file() or (Path(p) / "dcg.exe").is_file())]
    env["PATH"] = os.pathsep.join(filtered)
    return env


class TestCoherenceBakeWave1Security(unittest.TestCase):
    """Red->Green TDD suite for Batch 1 findings COH-1, COH-2, COH-10, DES-1, DES-2, SOTA-5, SOTA-6."""

    def test_coh1_prek_manual_stage_and_ci_no_skip(self):
        pre_txt = (REPO_ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
        block_match = re.search(
            r"- id:\s*antigravity-sync-global-config-check[\s\S]*?(?=\n\s*- id:|\Z)",
            pre_txt,
        )
        self.assertIsNotNone(block_match, "Missing antigravity-sync-global-config-check hook block")
        block = block_match.group(0) if block_match else ""
        self.assertIn("stages: [manual]", block)
        self.assertNotIn("stages: [pre-commit]", block)

        ci_txt = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertNotIn("SKIP: antigravity-sync-global-config-check", ci_txt)
        self.assertNotIn("SKIP=antigravity-sync-global-config-check", ci_txt)

    def test_coh10_ci_betterleaks_linux_x64_asset_glob(self):
        ci_txt = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn('--repo betterleaks/betterleaks --pattern "*linux_x64.tar.gz"', ci_txt)
        self.assertNotIn('--repo betterleaks/betterleaks --pattern "*linux_amd64.tar.gz"', ci_txt)

    def test_coh2_self_tampering_anchored_prefilter(self):
        blocked_paths = (
            "ruff.toml",
            "sub/eslint.config.mjs",
            "prettier.config.js",
            ".stylelintrc.json",
            ".editorconfig",
            ".mypy.ini",
        )
        for path in blocked_paths:
            ctx = {
                "harness": "antigravity",
                "tool": "write_file",
                "args": {"Path": path, "Content": "{}\n"},
                "cwd": str(REPO_ROOT),
                "art_dir": "",
                "conv_id": "c-coh2",
                "paths": [path],
                "texts": ["{}\n"],
                "has_v4a": False,
                "cmd": "",
                "url": "",
            }
            hit = guard._check_self_tampering(ctx)
            self.assertIsNotNone(hit, f"Expected tamper block for {path}")
            self.assertEqual(hit[0], "deny")

        unanchored_lookalikes = (
            "docs/ruff.toml.md",
            "notes/my_mypy.ini.txt",
            "scratch/pyproject.toml.bak",
        )
        for path in unanchored_lookalikes:
            ctx = {
                "harness": "antigravity",
                "tool": "write_file",
                "args": {"Path": path, "Content": "notes\n"},
                "cwd": str(REPO_ROOT),
                "art_dir": "",
                "conv_id": "c-coh2",
                "paths": [path],
                "texts": ["notes\n"],
                "has_v4a": False,
                "cmd": "",
                "url": "",
            }
            self.assertIsNone(guard._check_self_tampering(ctx), f"False positive on {path}")

    def test_des1_git_wrappers_global_flags_inner_and_safe_commands(self):
        blocked_cmds = (
            "env GIT_DIR=.git git reset --hard",
            "env -i -u HOME GIT_DIR=.git /usr/bin/git -C . config user.name evil",
            "VAR=1 git push --force origin main",
            "(git reset --hard HEAD~1)",
            '(VAR=1 /usr/bin/git.exe -C repo --no-pager commit --no-verify -m "x")',
            (
                "git -C . -c foo=bar --git-dir=.git --work-tree=. --namespace=ns "
                "--config-env=a=B --super-prefix=p/ --bare -p --paginate --no-pager "
                "--no-replace-objects --literal-pathspecs --glob-pathspecs "
                "--noglob-pathspecs --icase-pathspecs --no-optional-locks "
                "--exec-path=/tmp reset --hard"
            ),
            (
                "git --git-dir .git --work-tree . --namespace ns --config-env a=B "
                "--super-prefix p/ --exec-path /tmp config user.name bot"
            ),
            "git -C/tmp -ca=b push -f origin master",
            "echo $(git reset --hard HEAD~1)",
            "cat <(git reset --hard HEAD~1)",
            "echo `git reset --hard HEAD~1`",
            'bash -c "git reset --hard"',
            "sh -c 'git config user.name bot'",
            'zsh -c "git push --force origin main"',
            'pwsh -Command "git reset --hard"',
            "pwsh -c 'git config user.name bot'",
            'powershell -Command "git reset --hard"',
            "powershell -c 'git push -f origin main'",
            'cmd /c "git reset --hard"',
            "cmd /c git config user.name bot",
            r"echo C:\& git reset --hard",
            r"echo C:\; git reset --hard",
            r'echo "C:\foo\" & git reset --hard & echo "C:\bar\"',
            r'dir "C:\foo\" & git reset --hard & dir "C:\bar\"',
            'env --split-string="git reset --hard"',
            'env -S"git reset --hard"',
            'cmd /c"git reset --hard"',
            'cmd/c "git reset --hard"',
            'sh -c"git reset --hard"',
            'pwsh -c"git reset --hard"',
            'env "VAR=1" "/usr/bin/git" reset --hard',
            'bash -c "git \\"reset\\" --hard"',
            'echo "a\\"\' $(git reset --hard) \'"',
            'echo "$(\n# )\ngit reset --hard\n)"',
            "echo " + " ".join(f"$(echo {idx})" for idx in range(64)) + " $(git reset --hard)",
            r'echo "C:\foo\" ; git reset --hard # "',
            r'echo "C:\foo\" & git reset --hard & rem "',
            r'git commit -m "foo\" ; git reset --hard # "',
            "env -S git reset --hard",
            "env --split-string=git reset --hard",
            'env -S "git" reset --hard',
            'env -S "git reset" --hard',
            'echo "$(case a in a) git reset --hard ;; esac)"',
        )
        no_dcg_env = _env_without_dcg()
        for cmd in blocked_cmds:
            dec, reason = _eval_cmd(cmd, extra_env=no_dcg_env)
            self.assertEqual(dec, "deny", f"Expected deny for {cmd!r}, got {dec} ({reason})")

        allowed_cmds = (
            "git ls-files .pre-commit-config.yaml",
            "git log .pre-commit-config.yaml -n 5",
            'rg -n "a|git-config-mutation-guard" .',
            'rg -n "^git" .',
            "rg -n '^git' .",
            'git --no-pager grep "^git" .',
            'VAR=1 git commit -m "rm -rf /etc"',
            "git commit -m '$(rm -rf /etc)'",
            "echo $(echo C:\\)",
        )
        for cmd in allowed_cmds:
            dec, reason = _eval_cmd(cmd)
            self.assertEqual(dec, "allow", f"Expected allow for {cmd!r}, got {dec} ({reason})")

        dec_esc, reason_esc = _eval_cmd('rg -n "a\\"|b" .', extra_env=no_dcg_env)
        self.assertEqual(dec_esc, "allow", f"Expected Python guard allow for escaped quote regex, got {reason_esc}")

    def test_des2_encoded_flag_scoped_to_powershell_and_quoted_payloads(self):
        b64_payload = base64.b64encode("Remove-Item -Force C:\\x".encode("utf-16-le")).decode("ascii")
        allowed_cmds = (
            'grep -n -e "NotebookEdit" .',
            "sed -e s/harness/guard/g foo.txt",
            'sed -e "NotebookEdit" foo.txt',
            f'rg -n -e "{b64_payload}" .',
        )
        for cmd in allowed_cmds:
            dec, reason = _eval_cmd(cmd)
            self.assertEqual(dec, "allow", f"Expected allow for {cmd!r}, got {dec} ({reason})")

        blocked_cmds = (
            f'pwsh -e "{b64_payload}"',
            f"powershell -e '{b64_payload}'",
            f"pwsh -en {b64_payload}",
            f'powershell.exe -EncodedCommand "{b64_payload}"',
            f'grep -n -e "NotebookEdit" . && pwsh -e "{b64_payload}"',
            rf"echo C:\& pwsh -e {b64_payload}",
            rf'echo "C:\foo\" ; pwsh -e {b64_payload} # "',
        )
        no_dcg_env = _env_without_dcg()
        for cmd in blocked_cmds:
            dec, reason = _eval_cmd(cmd, extra_env=no_dcg_env)
            self.assertEqual(dec, "deny", f"Expected deny for {cmd!r}, got {dec} ({reason})")

    def test_sota5_taint_ttl_first_cross_conv_and_no_dead_helpers(self):
        self.assertFalse(hasattr(guard, "_taint_other_conv"), "Dead helper _taint_other_conv must be removed")

        with tempfile.TemporaryDirectory() as tmp:
            t_root = Path(tmp)
            scratch = t_root / "scratch"
            scratch.mkdir()
            taint_f = scratch / ".untrusted_web_taint.json"

            now_ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            taint_f.write_text(
                json.dumps({"tainted": True, "conversationId": "conv-1", "timestamp": now_ts, "ttlSeconds": 3600}),
                encoding="utf-8",
            )
            child_ctx = {
                "harness": "antigravity",
                "tool": "run_command",
                "args": {"CommandLine": "curl https://example.com"},
                "cwd": str(t_root),
                "art_dir": str(t_root),
                "conv_id": "conv-2",
                "paths": [],
                "texts": [],
                "has_v4a": False,
                "cmd": "curl https://example.com",
                "url": "",
            }
            dec, rule, _, _ = guard._evaluate_pretool(child_ctx)
            self.assertEqual(dec, "force_ask", "Active conv-1 taint must propagate to child conv-2")
            self.assertEqual(rule, "untrusted-web-egress-taint")
            self.assertTrue(taint_f.is_file())

            # Corrupt TTL inside foreign conv_id must fail closed (deny).
            taint_f.write_text(
                json.dumps({"tainted": True, "conversationId": "conv-1", "timestamp": now_ts, "ttlSeconds": -5}),
                encoding="utf-8",
            )
            dec_bad, rule_bad, _, _ = guard._evaluate_pretool(child_ctx)
            self.assertEqual(dec_bad, "deny")
            self.assertEqual(rule_bad, "corrupt-web-taint-marker")

            # Expired marker owned by conv-1 allows conv-2 without unlinking, then unlinks for conv-1.
            taint_f.write_text(
                json.dumps({"tainted": True, "conversationId": "conv-1", "timestamp": "2020-01-01T00:00:00Z"}),
                encoding="utf-8",
            )
            dec_other, _, _, _ = guard._evaluate_pretool(child_ctx)
            self.assertEqual(dec_other, "allow")
            self.assertTrue(taint_f.is_file())

            owner_ctx = {**child_ctx, "conv_id": "conv-1"}
            dec_owner, _, _, _ = guard._evaluate_pretool(owner_ctx)
            self.assertEqual(dec_owner, "allow")
            self.assertFalse(taint_f.is_file())

    def test_sota6_ssrf_wildcard_domains_and_bounded_dns_resolution(self):
        blocked_hosts = (
            "nip.io",
            "127.0.0.1.nip.io",
            "sslip.io",
            "10.0.0.1.sslip.io",
            "xip.io",
            "a.xip.io",
            "traefik.me",
            "sub.traefik.me",
            "localtest.me",
            "sub.localtest.me",
            "lvh.me",
            "sub.lvh.me",
            "vcap.me",
            "sub.vcap.me",
            "metadata.goog",
            "sub.metadata.goog",
            "metadata.google.internal",
            "sub.metadata.google.internal",
        )
        for host in blocked_hosts:
            self.assertTrue(guard._is_blocked_hostname(host), f"Expected blocked host: {host}")
            self.assertTrue(guard._is_unsafe_url(f"http://{host}/"), f"Expected unsafe URL for {host}")

        pub_addr = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        with mock.patch("socket.getaddrinfo", return_value=pub_addr):
            self.assertFalse(guard._is_blocked_hostname("mynip.io"))
            self.assertFalse(guard._is_unsafe_url("https://mynip.io/"))
            self.assertFalse(guard._is_unsafe_url("https://example.com/"))

        priv_addr = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))]
        with mock.patch("socket.getaddrinfo", return_value=priv_addr):
            self.assertTrue(guard._is_unsafe_url("http://rebind.example.com/"))

        v4mapped_addr = [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::ffff:169.254.169.254", 80, 0, 0))]
        with mock.patch("socket.getaddrinfo", return_value=v4mapped_addr):
            self.assertTrue(guard._is_unsafe_url("http://rebind6.example.com/"))

        def _slow_dns(*_args, **_kwargs):
            time.sleep(2.2)
            return pub_addr

        with mock.patch("socket.getaddrinfo", side_effect=_slow_dns):
            t0 = time.monotonic()
            unsafe_timeout = guard._is_unsafe_url("https://slow.example.com/")
            elapsed = time.monotonic() - t0
            self.assertTrue(unsafe_timeout, "DNS timeout must fail closed")
            self.assertLess(elapsed, 2.0, f"DNS join exceeded bounded 1.5s timeout ({elapsed:.2f}s)")

        with mock.patch("socket.getaddrinfo", side_effect=socket.gaierror("offline")):
            with mock.patch.dict(os.environ, {"AG_GUARD_STRICT_DNS": ""}):
                self.assertFalse(guard._is_unsafe_url("https://example.com/"))
            with mock.patch.dict(os.environ, {"AG_GUARD_STRICT_DNS": "1"}):
                self.assertTrue(guard._is_unsafe_url("https://example.com/"))


if __name__ == "__main__":
    unittest.main()
