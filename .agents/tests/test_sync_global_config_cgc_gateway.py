"""Tests for sync_global_config.py CodeGraphContext loopback gateway compatibility."""
import json
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
SCRIPTS_DIR = REPO_ROOT / ".agents" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import sync_global_config as sgc  # noqa: E402


def _ipv4(*octets: int) -> str:
    """Build an IPv4 dotted-quad string at runtime for test fixtures."""
    return ".".join(str(part) for part in octets)


class TestSyncGlobalConfigCgcGateway(unittest.TestCase):
    """Verify {env:VAR} placeholders and loopback CGC gateway handling across all 4 harnesses."""

    def test_is_safe_secret_placeholder_allows_strict_opencode_env_only(self):
        allowed = (
            "{env:CGC_API_KEY}",
            "{env:_KEY_1}",
            "{env:A}",
            "${CGC_API_KEY}",
            "${env:CGC_API_KEY}",
            "{{vault.key}}",
            "{{ secrets.CGC_API_KEY }}",
            "__REDACTED_IN_WINVAULT__",
        )
        for val in allowed:
            self.assertTrue(sgc._is_safe_secret_placeholder(val), f"Expected allowed: {val!r}")

        rejected = (
            "{env:cgc_api_key}",
            "{env:1KEY}",
            "{env:}",
            "{env:CGC-API-KEY}",
            "{env:CGC_API_KEY}extra",
            "prefix{env:CGC_API_KEY}",
            "{env:CGC_API_KEY}\n",
            " {env:CGC_API_KEY} ",
            "{file:~/.secret}",
            "{env:CGC_API_KEY:fallback}",
            "${CGC_API_KEY}leaked_secret_12345",
            "{{vault}}leaked_secret_12345",
            "${}" + "sk-proj-" + "1234567890abcdef1234",
            "${}",
            "{{}}",
            "${CGC_API_KEY:-fallback}",
            "sk-proj-" + "1234567890abcdef1234",
            "raw-plaintext-secret",
        )
        for val in rejected:
            self.assertFalse(sgc._is_safe_secret_placeholder(val), f"Expected rejected: {val!r}")

    def test_is_valid_cgc_loopback_url_strict(self):
        valid_urls = (
            "http://127.0.0.1:8000/api/v1/mcp",
            "http://localhost:8000/api/v1/mcp",
            "http://127.0.0.1:1/api/v1/mcp",
            "http://localhost:65535/api/v1/mcp",
            "HTTP://LOCALHOST:8000/api/v1/mcp",
        )
        for url in valid_urls:
            self.assertTrue(sgc._is_valid_cgc_loopback_url(url), f"Expected valid loopback URL: {url!r}")

        invalid_urls = (
            "https://127.0.0.1:8000/api/v1/mcp",
            "http://127.0.0.1/api/v1/mcp",
            "http://127.0.0.1:0/api/v1/mcp",
            "http://127.0.0.1:08000/api/v1/mcp",
            "http://127.0.0.1:65536/api/v1/mcp",
            "http://0.0.0.0:8000/api/v1/mcp",
            "http://[::1]:8000/api/v1/mcp",
            f"http://{_ipv4(192, 168, 1, 5)}:8000/api/v1/mcp",
            f"http://{_ipv4(10, 0, 0, 5)}:8000/api/v1/mcp",
            "http://198.51.100.10:8000/api/v1/mcp",
            "http://evil.example:8000/api/v1/mcp",
            "http://127.0.0.1.evil.example:8000/api/v1/mcp",
            "http://localhost.:8000/api/v1/mcp",
            "".join(("http", "://", "user", ":", "pass", "@127.0.0.1:8000/api/v1/mcp")),
            "http://127.0.0.1@evil.example:8000/api/v1/mcp",
            "http://127.0.0.1:8000/api/v1/mcp?token=abc",
            "http://127.0.0.1:8000/api/v1/mcp#frag",
            "http://127.0.0.1:8000/api/v1/mcp/extra",
            "http://127.0.0.1:8000/mcp",
            "http://127.0.0.1:8000/API/V1/MCP",
            "http://127.0.0.1:8000/api/v1/mcp\n",
            "",
            None,
            123,
        )
        for url in invalid_urls:
            self.assertFalse(sgc._is_valid_cgc_loopback_url(url), f"Expected rejected URL: {url!r}")

    def test_opencode_preserves_loopback_gateway_and_rejects_bad_configs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_global = tmp_path / "gemini"
            fake_backup = tmp_path / "backup"
            fake_oc = tmp_path / "opencode"
            fake_oc.mkdir(parents=True, exist_ok=True)

            for host_port in ("127.0.0.1:8000", "localhost:8123"):
                gateway_cfg = {
                    "model": "openrouter/anthropic/claude-sonnet-4",
                    "mcp": {
                        "servers": {
                            "code-graph-context": {
                                "type": "remote",
                                "url": f"http://{host_port}/api/v1/mcp",
                                "headers": {"X-API-Key": "{env:CGC_API_KEY}"},
                            }
                        }
                    },
                }
                raw = (json.dumps(gateway_cfg, indent=2) + "\n").encode("utf-8")
                (fake_oc / "opencode.json").write_bytes(raw)
                errs_chk, msgs_chk = sgc._sync_and_check_opencode_json(
                    REPO_ROOT, fake_oc, apply_changes=False, backup_dir=None
                )
                self.assertEqual(errs_chk, [], f"Expected check OK: {errs_chk} / {msgs_chk}")
                errs_app, _ = sgc._sync_and_check_opencode_json(
                    REPO_ROOT, fake_oc, apply_changes=True, backup_dir=fake_backup
                )
                self.assertEqual(errs_app, [])
                self.assertEqual((fake_oc / "opencode.json").read_bytes(), raw)

                errs_full, _ = sgc.verify_or_sync_opencode(
                    REPO_ROOT, fake_global, fake_oc, apply_changes=True, backup_dir=fake_backup
                )
                self.assertEqual(errs_full, [])
                errs_full_chk, _ = sgc.verify_or_sync_opencode(
                    REPO_ROOT, fake_global, fake_oc, apply_changes=False, backup_dir=None
                )
                self.assertEqual(errs_full_chk, [])
                self.assertEqual((fake_oc / "opencode.json").read_bytes(), raw)

            bad_entries = [
                {
                    "type": "remote",
                    "url": "https://evil.example:8000/api/v1/mcp",
                    "headers": {"X-API-Key": "{env:CGC_API_KEY}"},
                },
                {
                    "type": "remote",
                    "url": "http://127.0.0.1:8000/wrong/path",
                    "headers": {"X-API-Key": "{env:CGC_API_KEY}"},
                },
                {
                    "type": "remote",
                    "url": "http://127.0.0.1:8000/api/v1/mcp",
                    "headers": {"X-API-Key": "plainsecretvalue123"},
                },
                {
                    "type": "remote",
                    "url": "http://127.0.0.1:8000/api/v1/mcp",
                    "headers": {"X-API-Key": "short"},
                },
                {
                    "type": "remote",
                    "url": "http://127.0.0.1:8000/api/v1/mcp",
                    "headers": {"X-API-Key": "{env:cgc_api_key}"},
                },
                {
                    "type": "local",
                    "command": [
                        "python",
                        "bridge.py",
                        "--token",
                        "sk-proj-" + "1234567890abcdef1234",
                    ],
                },
            ]
            for bad_entry in bad_entries:
                payload = {"mcp": {"servers": {"code-graph-context": bad_entry}}}
                raw = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
                (fake_oc / "opencode.json").write_bytes(raw)
                for apply_flag in (False, True):
                    errs, _ = sgc._sync_and_check_opencode_json(
                        REPO_ROOT, fake_oc, apply_changes=apply_flag, backup_dir=fake_backup
                    )
                    self.assertTrue(errs, f"Expected fail-closed for {bad_entry!r} (apply={apply_flag})")
                    self.assertEqual((fake_oc / "opencode.json").read_bytes(), raw)

            # Missing entry still fails --check and syncs canonical stdio on --apply.
            (fake_oc / "opencode.json").write_text(
                json.dumps({"mcp": {"servers": {}}}, indent=2) + "\n", encoding="utf-8"
            )
            errs_miss, _ = sgc._sync_and_check_opencode_json(
                REPO_ROOT, fake_oc, apply_changes=False, backup_dir=None
            )
            self.assertTrue(errs_miss)
            errs_add, _ = sgc._sync_and_check_opencode_json(
                REPO_ROOT, fake_oc, apply_changes=True, backup_dir=fake_backup
            )
            self.assertEqual(errs_add, [])
            synced = json.loads((fake_oc / "opencode.json").read_text(encoding="utf-8"))
            self.assertEqual(
                synced["mcp"]["servers"]["code-graph-context"],
                {"type": "local", "command": ["cgc", "mcp", "start"]},
            )

    def test_antigravity_mcp_config_bridge_and_direct_header_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            launcher = str(tmp_path / "mcp_keyring_launcher.py")
            bridge = str(tmp_path / "cgc_mcp_http_bridge.py")

            valid_entries = [
                {
                    "command": sys.executable,
                    "args": [
                        launcher,
                        "--server",
                        "code-graph-context",
                        "--env",
                        "CGC_API_KEY",
                        "--",
                        sys.executable,
                        bridge,
                        "--url",
                        "http://127.0.0.1:8000/api/v1/mcp",
                    ],
                },
                {
                    "url": "http://127.0.0.1:8000/api/v1/mcp",
                    "headers": {"X-API-Key": "${CGC_API_KEY}"},
                },
                {
                    "serverUrl": "http://localhost:8000/api/v1/mcp",
                    "headers": {"X-API-Key": "${CGC_API_KEY}"},
                },
            ]
            for entry in valid_entries:
                raw = (json.dumps({"mcpServers": {"code-graph-context": entry}}, indent=2) + "\n").encode("utf-8")
                (tmp_path / "mcp_config.json").write_bytes(raw)
                for apply_flag in (False, True):
                    errs, _ = sgc.check_global_mcp_config(REPO_ROOT, tmp_path, apply_changes=apply_flag)
                    self.assertEqual(errs, [], f"Expected valid Antigravity entry {entry!r}: {errs}")
                    self.assertEqual((tmp_path / "mcp_config.json").read_bytes(), raw)

            invalid_entries = [
                {
                    "url": "http://evil.example:8000/api/v1/mcp",
                    "headers": {"X-API-Key": "${CGC_API_KEY}"},
                },
                {
                    "serverUrl": "http://127.0.0.1:8000/api/v1/mcp",
                    "url": "http://evil.example:8000/api/v1/mcp",
                    "headers": {"X-API-Key": "${CGC_API_KEY}"},
                },
                {
                    "command": sys.executable,
                    "args": [
                        launcher,
                        "--server",
                        "code-graph-context",
                        "--env",
                        "CGC_API_KEY",
                        "--",
                        sys.executable,
                        bridge,
                        "--url",
                        f"http://{_ipv4(192, 168, 1, 25)}:8000/api/v1/mcp",
                    ],
                },
                {
                    "command": sys.executable,
                    "args": [
                        launcher,
                        "--server",
                        "code-graph-context",
                        "--env",
                        "CGC_API_KEY",
                        "--",
                        sys.executable,
                        bridge,
                        "--url",
                        "http://127.0.0.1:8000/api/v1/mcp",
                        "--url",
                        "http://evil.example:8000/api/v1/mcp",
                    ],
                },
                {
                    "command": sys.executable,
                    "args": [launcher, "--env", "CGC_API_KEY", "--", sys.executable, bridge, "--url"],
                },
                {
                    "command": sys.executable,
                    "args": [
                        launcher,
                        "--env",
                        "cgc_api_key",
                        "--",
                        sys.executable,
                        bridge,
                        "--url",
                        "http://127.0.0.1:8000/api/v1/mcp",
                    ],
                },
                {
                    "url": "http://127.0.0.1:8000/api/v1/mcp",
                    "headers": {"X-API-Key": "longplaintextsecret123"},
                },
                {
                    "url": "http://127.0.0.1:8000/api/v1/mcp",
                    "headers": {"X-API-Key": "short"},
                },
                {
                    "command": sys.executable,
                    "args": [
                        bridge,
                        "--url",
                        "http://127.0.0.1:8000/api/v1/mcp",
                        "--secret",
                        "sk-proj-" + "1234567890abcdef1234",
                    ],
                },
            ]
            for bad_entry in invalid_entries:
                raw = (json.dumps({"mcpServers": {"code-graph-context": bad_entry}}, indent=2) + "\n").encode("utf-8")
                (tmp_path / "mcp_config.json").write_bytes(raw)
                errs, _ = sgc.check_global_mcp_config(REPO_ROOT, tmp_path, apply_changes=False)
                self.assertTrue(errs, f"Expected Antigravity rejection for {bad_entry!r}")

    def test_claude_mcp_preserves_http_headers_helper_and_rejects_bad_configs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_global = tmp_path / "gemini"
            fake_claude = tmp_path / "claude"
            fake_backup = tmp_path / "backup"
            fake_global.mkdir(parents=True, exist_ok=True)
            (fake_global / "mcp_config.json").write_bytes(
                (REPO_ROOT / ".agents" / "mcp_config.json").read_bytes()
            )
            helper_ps1 = str(tmp_path / "cgc-claude-headers.ps1")
            helper_cmd = f'powershell.exe -NoProfile -WindowStyle Hidden -File "{helper_ps1}"'

            valid_entries = [
                {
                    "type": "http",
                    "url": "http://127.0.0.1:8000/api/v1/mcp",
                    "headersHelper": helper_cmd,
                },
                {
                    "type": "http",
                    "url": "http://localhost:8000/api/v1/mcp",
                    "headers": {"X-API-Key": "${CGC_API_KEY}"},
                },
                {
                    "type": "stdio",
                    "command": sys.executable,
                    "args": [
                        str(tmp_path / "mcp_keyring_launcher.py"),
                        "--env",
                        "CGC_API_KEY",
                        "--",
                        sys.executable,
                        str(tmp_path / "cgc_mcp_http_bridge.py"),
                        "--url",
                        "http://127.0.0.1:8000/api/v1/mcp",
                    ],
                },
            ]
            c_json = tmp_path / "claude.json"
            for entry in valid_entries:
                raw = (json.dumps({"mcpServers": {"code-graph-context": entry}}, indent=2) + "\n").encode("utf-8")
                c_json.write_bytes(raw)
                for apply_flag in (False, True):
                    errs, _ = sgc.check_or_sync_claude_mcp(
                        REPO_ROOT, fake_global, c_json, apply_changes=apply_flag, backup_dir=fake_backup
                    )
                    self.assertEqual(errs, [], f"Expected Claude pass for {entry!r}: {errs}")
                    self.assertEqual(c_json.read_bytes(), raw)

                errs_sync, _ = sgc.verify_or_sync_claude(
                    REPO_ROOT,
                    fake_global,
                    fake_claude,
                    claude_json=c_json,
                    apply_changes=True,
                    backup_dir=fake_backup,
                )
                self.assertEqual(errs_sync, [])
                errs_chk, _ = sgc.verify_or_sync_claude(
                    REPO_ROOT,
                    fake_global,
                    fake_claude,
                    claude_json=c_json,
                    apply_changes=False,
                    backup_dir=None,
                )
                self.assertEqual(errs_chk, [])
                self.assertEqual(c_json.read_bytes(), raw)

            invalid_entries = [
                {
                    "type": "http",
                    "url": "https://remote.example:8000/api/v1/mcp",
                    "headersHelper": helper_cmd,
                },
                {
                    "type": "http",
                    "url": "http://127.0.0.1:8000/api/v1/mcp",
                    "headers": {"X-API-Key": "longplaintextsecret123"},
                },
                {
                    "type": "http",
                    "url": "http://127.0.0.1:8000/api/v1/mcp",
                    "headers": {"X-API-Key": "short"},
                },
                {
                    "type": "http",
                    "url": "http://127.0.0.1:8000/api/v1/mcp",
                    "headersHelper": "echo X-API-Key=supersecret12345",
                },
                {
                    "type": "http",
                    "url": "http://127.0.0.1:8000/api/v1/mcp",
                    "headersHelper": "   ",
                },
                {
                    "type": "http",
                    "url": "http://127.0.0.1:8000/api/v1/mcp",
                    "headersHelper": 123,
                },
            ]
            for bad_entry in invalid_entries:
                raw = (json.dumps({"mcpServers": {"code-graph-context": bad_entry}}, indent=2) + "\n").encode("utf-8")
                c_json.write_bytes(raw)
                for apply_flag in (False, True):
                    errs, _ = sgc.check_or_sync_claude_mcp(
                        REPO_ROOT, fake_global, c_json, apply_changes=apply_flag, backup_dir=fake_backup
                    )
                    self.assertTrue(errs, f"Expected Claude rejection for {bad_entry!r} (apply={apply_flag})")
                    self.assertEqual(c_json.read_bytes(), raw)

    def test_codex_toml_preserves_loopback_gateway_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_global = tmp_path / "gemini"
            fake_codex = tmp_path / "codex"
            fake_backup = tmp_path / "backup"
            fake_codex.mkdir(parents=True, exist_ok=True)
            base_header = (
                'project_doc_fallback_filenames = ["CODEX.md"]\n'
                "project_doc_max_bytes = 65536\n"
                'personality = "none"\n'
                'model_verbosity = "low"\n\n'
                "[features]\nhooks = true\n\n"
            )
            for section_hdr in (
                "[mcp_servers.code-graph-context]",
                '[mcp_servers."code-graph-context"] # gateway',
            ):
                toml_txt = (
                    base_header
                    + f"{section_hdr}\n"
                    + 'url = "http://127.0.0.1:8000/api/v1/mcp"\n'
                    + 'bearer_token_env_var = "CGC_API_KEY"\n'
                    + "startup_timeout_sec = 20\n"
                )
                (fake_codex / "config.toml").write_bytes(toml_txt.encode("utf-8"))
                errs_chk, _ = sgc._sync_and_check_codex_toml(fake_codex, apply_changes=False, backup_dir=None)
                self.assertEqual(errs_chk, [], f"Expected Codex check OK for {section_hdr}: {errs_chk}")
                errs_app, _ = sgc._sync_and_check_codex_toml(fake_codex, apply_changes=True, backup_dir=fake_backup)
                self.assertEqual(errs_app, [])
                parsed = tomllib.loads((fake_codex / "config.toml").read_text(encoding="utf-8"))
                cgc_tbl = parsed["mcp_servers"]["code-graph-context"]
                self.assertEqual(cgc_tbl["url"], "http://127.0.0.1:8000/api/v1/mcp")
                self.assertEqual(cgc_tbl["bearer_token_env_var"], "CGC_API_KEY")
                self.assertNotIn("command", cgc_tbl)

                errs_full, _ = sgc.verify_or_sync_codex(
                    REPO_ROOT, fake_global, fake_codex, apply_changes=True, backup_dir=fake_backup
                )
                self.assertEqual(errs_full, [])
                errs_full_chk, _ = sgc.verify_or_sync_codex(
                    REPO_ROOT, fake_global, fake_codex, apply_changes=False, backup_dir=None
                )
                self.assertEqual(errs_full_chk, [])

            bad_sections = [
                (
                    "[mcp_servers.code-graph-context]\n"
                    'url = "http://evil.example:8000/api/v1/mcp"\n'
                    'bearer_token_env_var = "CGC_API_KEY"\n'
                ),
                (
                    "[mcp_servers.code-graph-context]\n"
                    'url = "http://127.0.0.1:8000/api/v1/mcp"\n'
                    'bearer_token_env_var = "sk-proj-' + '1234567890abcdef1234"\n'
                ),
                (
                    "[mcp_servers.code-graph-context]\n"
                    'url = "http://127.0.0.1:8000/api/v1/mcp"\n'
                    'http_headers = { "X-API-Key" = "plaintext123" }\n'
                ),
                (
                    "[mcp_servers.code-graph-context]\n"
                    'url = "http://127.0.0.1:8000/api/v1/mcp"\n'
                    'env_http_headers = { "X-API-Key" = "bad-var" }\n'
                ),
                (
                    "[mcp_servers.code-graph-context]\n"
                    'url = "http://127.0.0.1:8000/api/v1/mcp"\n'
                    'http_headers = { "X-API-Key" = "{env:bad}" }\n'
                ),
            ]
            for bad_sec in bad_sections:
                raw_bad = (base_header + bad_sec).encode("utf-8")
                (fake_codex / "config.toml").write_bytes(raw_bad)
                for apply_flag in (False, True):
                    errs, _ = sgc._sync_and_check_codex_toml(
                        fake_codex, apply_changes=apply_flag, backup_dir=fake_backup
                    )
                    self.assertTrue(errs, f"Expected Codex rejection for {bad_sec!r} (apply={apply_flag})")
                    self.assertEqual((fake_codex / "config.toml").read_bytes(), raw_bad)

    def test_verify_or_sync_end_to_end_four_harness_cutover_and_public_templates_stdio(self):
        # All 4 public repo templates stay on portable stdio cgc mcp start.
        ag_mcp = json.loads((REPO_ROOT / ".agents" / "mcp_config.json").read_text(encoding="utf-8"))
        self.assertEqual(ag_mcp["mcpServers"]["code-graph-context"], {"command": "cgc", "args": ["mcp", "start"]})
        cl_mcp = json.loads((REPO_ROOT / ".mcp.json").read_text(encoding="utf-8"))
        self.assertEqual(cl_mcp["mcpServers"]["code-graph-context"], {"command": "cgc", "args": ["mcp", "start"]})
        cx_toml = tomllib.loads((REPO_ROOT / ".codex" / "config.toml").read_text(encoding="utf-8"))
        self.assertEqual(
            cx_toml["mcp_servers"]["code-graph-context"],
            {"command": "cgc", "args": ["mcp", "start"], "startup_timeout_sec": 20},
        )
        oc_mcp = json.loads((REPO_ROOT / ".opencode" / "opencode.json").read_text(encoding="utf-8"))
        self.assertEqual(
            oc_mcp["mcp"]["servers"]["code-graph-context"],
            {"type": "local", "command": ["cgc", "mcp", "start"]},
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_global = tmp_path / "gemini" / "config"
            fake_claude = tmp_path / "claude"
            fake_claude_json = tmp_path / "claude.json"
            fake_codex = tmp_path / "codex"
            fake_oc = tmp_path / "opencode"
            fake_backup = tmp_path / "backup"
            for d in (fake_global, fake_claude, fake_codex, fake_oc):
                d.mkdir(parents=True, exist_ok=True)

            (fake_global / "mcp_config.json").write_bytes(
                (
                    json.dumps(
                        {
                            "mcpServers": {
                                "code-graph-context": {
                                    "command": sys.executable,
                                    "args": [
                                        str(tmp_path / "mcp_keyring_launcher.py"),
                                        "--server",
                                        "code-graph-context",
                                        "--env",
                                        "CGC_API_KEY",
                                        "--",
                                        sys.executable,
                                        str(tmp_path / "cgc_mcp_http_bridge.py"),
                                        "--url",
                                        "http://127.0.0.1:8000/api/v1/mcp",
                                    ],
                                }
                            }
                        },
                        indent=2,
                    )
                    + "\n"
                ).encode("utf-8")
            )
            helper_script = tmp_path / "cgc-claude-headers.ps1"
            fake_claude_json.write_bytes(
                (
                    json.dumps(
                        {
                            "mcpServers": {
                                "code-graph-context": {
                                    "type": "http",
                                    "url": "http://127.0.0.1:8000/api/v1/mcp",
                                    "headersHelper": (
                                        f'powershell.exe -NoProfile -WindowStyle Hidden -File "{helper_script}"'
                                    ),
                                }
                            }
                        },
                        indent=2,
                    )
                    + "\n"
                ).encode("utf-8")
            )
            (fake_codex / "config.toml").write_bytes(
                (
                    "[mcp_servers.code-graph-context]\n"
                    'url = "http://127.0.0.1:8000/api/v1/mcp"\n'
                    'bearer_token_env_var = "CGC_API_KEY"\n'
                    "startup_timeout_sec = 20\n"
                ).encode("utf-8")
            )
            (fake_oc / "opencode.json").write_bytes(
                (
                    json.dumps(
                        {
                            "mcp": {
                                "servers": {
                                    "code-graph-context": {
                                        "type": "remote",
                                        "url": "http://127.0.0.1:8000/api/v1/mcp",
                                        "headers": {"X-API-Key": "{env:CGC_API_KEY}"},
                                    }
                                }
                            }
                        },
                        indent=2,
                    )
                    + "\n"
                ).encode("utf-8")
            )

            for apply_flag in (True, True, False):
                code, lines = sgc.verify_or_sync(
                    repo_root=REPO_ROOT,
                    global_config_dir=fake_global,
                    apply_changes=apply_flag,
                    backup_dir=fake_backup if apply_flag else None,
                    claude_dir=fake_claude,
                    claude_json=fake_claude_json,
                    codex_dir=fake_codex,
                    opencode_dir=fake_oc,
                )
                self.assertEqual(code, 0, f"verify_or_sync(apply={apply_flag}) failed: {lines}")

            oc_final = json.loads((fake_oc / "opencode.json").read_text(encoding="utf-8"))
            self.assertEqual(
                oc_final["mcp"]["servers"]["code-graph-context"],
                {
                    "type": "remote",
                    "url": "http://127.0.0.1:8000/api/v1/mcp",
                    "headers": {"X-API-Key": "{env:CGC_API_KEY}"},
                },
            )
            cl_final = json.loads(fake_claude_json.read_text(encoding="utf-8"))
            self.assertEqual(cl_final["mcpServers"]["code-graph-context"]["type"], "http")
            cx_final = tomllib.loads((fake_codex / "config.toml").read_text(encoding="utf-8"))
            self.assertEqual(
                cx_final["mcp_servers"]["code-graph-context"]["url"],
                "http://127.0.0.1:8000/api/v1/mcp",
            )


    def test_b1_headers_helper_auth_schemes_and_escaped_quotes(self):
        tok = "cgc_live_secret_" + "token_1234567890"
        b64 = "dXNlcjpwYXNz" + "MTIzNDU2Nzg="
        live_tok = "my-live-cgc-" + "secret-token-99999"
        esc_xapi = '\\"X-API-Key\\": \\"' + tok + '\\"'
        esc_auth = '\\"Authorization\\": \\"Bearer ' + tok + '\\"'
        bt_xapi = '`"X-API-Key`": `"' + tok + '`"'
        dbl_xapi = '""X-API-Key"": ""' + tok + '""'
        unsafe_cmds = [
            f'echo \'{{"Authorization": "Bearer {tok}"}}\'',
            f'echo \'{{"Authorization": "Basic {b64}"}}\'',
            f'echo \'{{"Authorization": "Token {live_tok}"}}\'',
            'echo \'{"Authorization": "Bearer short"}\'',
            f'echo \'{{"Authorization": "Splunk {live_tok}"}}\'',
            f'powershell -NoProfile -Command "Write-Output \'{{{esc_xapi}}}\'"',
            f'powershell -NoProfile -Command "Write-Output \'{{{esc_auth}}}\'"',
            f'powershell -Command "Write-Output \'{{{bt_xapi}}}\'"',
            f'powershell -Command "Write-Output \'{{{dbl_xapi}}}\'"',
            'echo \'{"X-API-Key": "short"}\'',
            'echo \'{"Authorization": "Bearer ${CGC_API_KEY}leaked"}\'',
        ]
        for cmd in unsafe_cmds:
            self.assertTrue(sgc._has_inline_header_secret(cmd, min_len=1), f"Expected inline catch: {cmd!r}")

        safe_cmds = [
            'echo \'{"Authorization": "Bearer ${CGC_API_KEY}"}\'',
            'echo \'{"Authorization": "Bearer {env:CGC_API_KEY}"}\'',
            'powershell.exe -NoProfile -WindowStyle Hidden -File "cgc-claude-headers.ps1"',
        ]
        for cmd in safe_cmds:
            self.assertFalse(sgc._has_inline_header_secret(cmd, min_len=1), f"Expected safe cmd: {cmd!r}")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_global = tmp_path / "gemini"
            fake_backup = tmp_path / "backup"
            fake_global.mkdir(parents=True, exist_ok=True)
            (fake_global / "mcp_config.json").write_bytes(
                (REPO_ROOT / ".agents" / "mcp_config.json").read_bytes()
            )
            c_json = tmp_path / "claude.json"
            for cmd in unsafe_cmds:
                payload = {
                    "mcpServers": {
                        "code-graph-context": {
                            "type": "http",
                            "url": "http://127.0.0.1:8000/api/v1/mcp",
                            "headersHelper": cmd,
                        }
                    }
                }
                raw = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
                c_json.write_bytes(raw)
                for apply_flag in (False, True):
                    errs, _ = sgc.check_or_sync_claude_mcp(
                        REPO_ROOT, fake_global, c_json, apply_changes=apply_flag, backup_dir=fake_backup
                    )
                    self.assertTrue(errs, f"Expected Claude headersHelper reject for {cmd!r} (apply={apply_flag})")
                    self.assertEqual(c_json.read_bytes(), raw)

            for cmd in safe_cmds:
                payload = {
                    "mcpServers": {
                        "code-graph-context": {
                            "type": "http",
                            "url": "http://127.0.0.1:8000/api/v1/mcp",
                            "headersHelper": cmd,
                        }
                    }
                }
                raw = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
                c_json.write_bytes(raw)
                for apply_flag in (False, True):
                    errs, _ = sgc.check_or_sync_claude_mcp(
                        REPO_ROOT, fake_global, c_json, apply_changes=apply_flag, backup_dir=fake_backup
                    )
                    self.assertEqual(errs, [], f"Expected Claude headersHelper pass for {cmd!r}: {errs}")

    def test_b2_cli_args_and_command_secret_flags_across_harnesses(self):
        tok = "cgc_live_secret_" + "token_1234567890"
        base_url = "http://127.0.0.1:8000/api/v1/mcp"
        unsafe_arg_lists = [
            ["bridge.py", "--url", base_url, "--api-key", tok],
            ["bridge.py", "--url", base_url, f"--api-key={tok}"],
            ["bridge.py", "--url", base_url, f"--api_key={tok}"],
            ["bridge.py", "--url", base_url, "--apikey", tok],
            ["bridge.py", "--url", base_url, "--token", tok],
            ["bridge.py", "--url", base_url, "--secret", tok],
            ["bridge.py", "--url", base_url, "--password", tok],
            ["bridge.py", "--url", base_url, f"--passwd={tok}"],
            ["bridge.py", "--url", base_url, "--authorization", f"Bearer {tok}"],
            ["bridge.py", "--url", base_url, "--bearer", tok],
            ["bridge.py", "--url", base_url, "--api-key", "short"],
            ["bridge.py", "--url", base_url, "--header", f"X-API-Key: {tok}"],
            ["bridge.py", "--url", base_url, "-H", "X-API-Key: short"],
            ["bridge.py", "--url", base_url, f"--header=Authorization: Bearer {tok}"],
            ["bridge.py", "--url", base_url, f"X-API-Key={tok}"],
            ["bridge.py", "--url", base_url, "--header", "X-API-Key: ${CGC_API_KEY}leaked"],
        ]
        safe_arg_lists = [
            ["bridge.py", "--url", base_url, "--env", "CGC_API_KEY"],
            ["bridge.py", "--url", base_url, "--api-key-env", "CGC_API_KEY"],
            ["bridge.py", "--url", base_url, "--api-key-env=CGC_API_KEY"],
            ["bridge.py", "--url", base_url, "--token-env", "MY_TOKEN"],
            ["bridge.py", "--url", base_url, "--api-key", "${CGC_API_KEY}"],
            ["bridge.py", "--url", base_url, "--api-key", "{env:CGC_API_KEY}"],
            ["bridge.py", "--url", base_url, "--header", "X-API-Key: ${CGC_API_KEY}"],
            ["bridge.py", "--url", base_url, "--header", "Authorization: Bearer ${CGC_API_KEY}"],
            ["bridge.py", "--url", base_url, "--header", "Accept: application/json"],
        ]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_global = tmp_path / "gemini"
            fake_codex = tmp_path / "codex"
            fake_oc = tmp_path / "opencode"
            fake_backup = tmp_path / "backup"
            for d in (fake_global, fake_codex, fake_oc):
                d.mkdir(parents=True, exist_ok=True)
            c_json = tmp_path / "claude.json"

            for bad_args in unsafe_arg_lists:
                for srv_key in ("code-graph-context", "other-srv"):
                    ag_servers = {"code-graph-context": {"command": "cgc", "args": ["mcp", "start"]}}
                    ag_servers[srv_key] = {"command": "python", "args": bad_args}
                    (fake_global / "mcp_config.json").write_bytes(
                        (json.dumps({"mcpServers": ag_servers}, indent=2) + "\n").encode("utf-8")
                    )
                    errs, _ = sgc.check_global_mcp_config(REPO_ROOT, fake_global, apply_changes=False)
                    self.assertTrue(errs, f"Expected Antigravity ({srv_key}) reject for {bad_args!r}")

                c_payload = {
                    "mcpServers": {
                        "code-graph-context": {"type": "stdio", "command": "python", "args": bad_args}
                    }
                }
                raw_c = (json.dumps(c_payload, indent=2) + "\n").encode("utf-8")
                c_json.write_bytes(raw_c)
                errs_c, _ = sgc.check_or_sync_claude_mcp(
                    REPO_ROOT, fake_global, c_json, apply_changes=False, backup_dir=fake_backup
                )
                self.assertTrue(errs_c, f"Expected Claude stdio reject for {bad_args!r}")

                cx_txt = (
                    'project_doc_fallback_filenames = ["CODEX.md"]\n'
                    "project_doc_max_bytes = 65536\n"
                    "[features]\nhooks = true\n\n"
                    "[mcp_servers.code-graph-context]\n"
                    'command = "python"\n'
                    f"args = {json.dumps(bad_args)}\n"
                )
                (fake_codex / "config.toml").write_bytes(cx_txt.encode("utf-8"))
                errs_cx, _ = sgc._sync_and_check_codex_toml(fake_codex, apply_changes=False, backup_dir=None)
                self.assertTrue(errs_cx, f"Expected Codex reject for {bad_args!r}")

                for srv_key in ("code-graph-context", "other-srv"):
                    oc_servers = {
                        "code-graph-context": {"type": "local", "command": ["cgc", "mcp", "start"]}
                    }
                    oc_servers[srv_key] = {"type": "local", "command": ["python", *bad_args]}
                    (fake_oc / "opencode.json").write_bytes(
                        (json.dumps({"mcp": {"servers": oc_servers}}, indent=2) + "\n").encode("utf-8")
                    )
                    errs_oc, _ = sgc._sync_and_check_opencode_json(
                        REPO_ROOT, fake_oc, apply_changes=False, backup_dir=None
                    )
                    self.assertTrue(errs_oc, f"Expected OpenCode ({srv_key}) reject for {bad_args!r}")

            for ok_args in safe_arg_lists:
                (fake_global / "mcp_config.json").write_bytes(
                    (
                        json.dumps(
                            {"mcpServers": {"code-graph-context": {"command": "python", "args": ok_args}}},
                            indent=2,
                        )
                        + "\n"
                    ).encode("utf-8")
                )
                errs, _ = sgc.check_global_mcp_config(REPO_ROOT, fake_global, apply_changes=False)
                self.assertEqual(errs, [], f"Expected Antigravity allow for {ok_args!r}: {errs}")

    def test_b3_codex_toml_10_forms_check_apply_parity(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_global = tmp_path / "gemini"
            fake_codex = tmp_path / "codex"
            fake_backup = tmp_path / "backup"
            fake_codex.mkdir(parents=True, exist_ok=True)
            top = (
                'project_doc_fallback_filenames = ["CODEX.md"]\n'
                "project_doc_max_bytes = 65536\n"
                'personality = "none"\n'
                'model_verbosity = "low"\n\n'
            )
            cases = [
                (
                    "[features]\nhooks = true\n\n"
                    "[mcp_servers.'code-graph-context']\n"
                    'url = "http://127.0.0.1:8000/api/v1/mcp"\n'
                    'bearer_token_env_var = "CGC_API_KEY"\n'
                ),
                (
                    "[features]\nhooks = true\n\n"
                    '["mcp_servers"."code-graph-context"]\n'
                    'url = "http://127.0.0.1:8000/api/v1/mcp"\n'
                    'bearer_token_env_var = "CGC_API_KEY"\n'
                ),
                (
                    "[features]\nhooks = true\n\n"
                    "[mcp_servers . code-graph-context]\n"
                    'url = "http://127.0.0.1:8000/api/v1/mcp"\n'
                    'bearer_token_env_var = "CGC_API_KEY"\n'
                ),
                (
                    "[features] # hooks\nhooks = true\n\n"
                    "[mcp_servers]\n"
                    'code-graph-context = { url = "http://127.0.0.1:8000/api/v1/mcp", '
                    'bearer_token_env_var = "CGC_API_KEY" }\n'
                ),
                (
                    'mcp_servers.code-graph-context = { url = "http://127.0.0.1:8000/api/v1/mcp", '
                    'bearer_token_env_var = "CGC_API_KEY" }\n\n'
                    "[features]\nhooks = true\n"
                ),
            ]
            for idx, body in enumerate(cases):
                cfg_path = fake_codex / "config.toml"
                cfg_path.write_bytes((top + body).encode("utf-8"))
                errs_chk, _ = sgc._sync_and_check_codex_toml(fake_codex, apply_changes=False, backup_dir=None)
                self.assertEqual(errs_chk, [], f"Case {idx} --check failed: {errs_chk}")
                errs_app, _ = sgc._sync_and_check_codex_toml(
                    fake_codex, apply_changes=True, backup_dir=fake_backup
                )
                self.assertEqual(errs_app, [], f"Case {idx} --apply failed: {errs_app}")
                parsed = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
                cgc_tbl = parsed["mcp_servers"]["code-graph-context"]
                self.assertEqual(cgc_tbl["url"], "http://127.0.0.1:8000/api/v1/mcp")
                self.assertEqual(cgc_tbl["bearer_token_env_var"], "CGC_API_KEY")
                self.assertNotIn("command", cgc_tbl)

                errs_full, _ = sgc.verify_or_sync_codex(
                    REPO_ROOT, fake_global, fake_codex, apply_changes=True, backup_dir=fake_backup
                )
                self.assertEqual(errs_full, [], f"Case {idx} full sync failed: {errs_full}")
                errs_rechk, _ = sgc.verify_or_sync_codex(
                    REPO_ROOT, fake_global, fake_codex, apply_changes=False, backup_dir=None
                )
                self.assertEqual(errs_rechk, [], f"Case {idx} full recheck failed: {errs_rechk}")

    def test_n2_antigravity_server_url_normalizes_for_fresh_claude_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_global = tmp_path / "gemini"
            fake_global.mkdir(parents=True, exist_ok=True)
            (fake_global / "mcp_config.json").write_bytes(
                (
                    json.dumps(
                        {
                            "mcpServers": {
                                "code-graph-context": {
                                    "serverUrl": "http://127.0.0.1:8000/api/v1/mcp",
                                    "headers": {"X-API-Key": "${CGC_API_KEY}"},
                                }
                            }
                        },
                        indent=2,
                    )
                    + "\n"
                ).encode("utf-8")
            )
            c_json = tmp_path / "claude.json"
            errs_app, _ = sgc.check_or_sync_claude_mcp(REPO_ROOT, fake_global, c_json, apply_changes=True)
            self.assertEqual(errs_app, [], f"Expected fresh Claude init OK: {errs_app}")
            data = json.loads(c_json.read_text(encoding="utf-8"))
            cgc_entry = data["mcpServers"]["code-graph-context"]
            self.assertEqual(
                cgc_entry,
                {
                    "type": "http",
                    "url": "http://127.0.0.1:8000/api/v1/mcp",
                    "headers": {"X-API-Key": "${CGC_API_KEY}"},
                },
            )
            self.assertNotIn("serverUrl", cgc_entry)
            errs_chk, _ = sgc.check_or_sync_claude_mcp(REPO_ROOT, fake_global, c_json, apply_changes=False)
            self.assertEqual(errs_chk, [])

    def test_b1_r2_escaped_quote_regex_linear_time_no_redos(self):
        benign_payloads = (
            "\\" * 50_000,
            "`" * 50_000,
            '"Authorization": "${CGC_API_KEY}" ' + "\\" * 50_000,
            "\\`" * 25_000,
        )
        for payload in benign_payloads:
            t0 = time.perf_counter()
            self.assertFalse(sgc._has_inline_header_secret(payload, min_len=1))
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 0.5, f"ReDoS regression on benign payload ({elapsed:.3f}s)")

        tok_part = "cgc_live_secret_" + "token_12345"
        unsafe_payloads = (
            '"Authorization": ' + "\\" * 50_000 + "x",
            "\\" * 50_000 + f'\\"Authorization\\": \\"Bearer {tok_part}\\"',
        )
        for payload in unsafe_payloads:
            t0 = time.perf_counter()
            self.assertTrue(sgc._has_inline_header_secret(payload, min_len=1))
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 0.5, f"ReDoS regression on unsafe payload ({elapsed:.3f}s)")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_global = tmp_path / "gemini"
            fake_global.mkdir(parents=True, exist_ok=True)
            (fake_global / "mcp_config.json").write_bytes(
                (REPO_ROOT / ".agents" / "mcp_config.json").read_bytes()
            )
            c_json = tmp_path / "claude.json"
            payload = {
                "mcpServers": {
                    "code-graph-context": {
                        "type": "http",
                        "url": "http://127.0.0.1:8000/api/v1/mcp",
                        "headersHelper": "echo " + "\\" * 40_000,
                    }
                }
            }
            c_json.write_bytes((json.dumps(payload, indent=2) + "\n").encode("utf-8"))
            t0 = time.perf_counter()
            errs, _ = sgc.check_or_sync_claude_mcp(REPO_ROOT, fake_global, c_json, apply_changes=False)
            elapsed = time.perf_counter() - t0
            self.assertEqual(errs, [], f"Expected safe 40KB backslash helper OK: {errs}")
            self.assertLess(elapsed, 1.0, f"End-to-end Claude MCP ReDoS ({elapsed:.3f}s)")


if __name__ == "__main__":
    unittest.main()
